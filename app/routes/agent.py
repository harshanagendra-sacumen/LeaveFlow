"""FastAPI router for authenticated AI agent conversations, turns, and confirmations."""

from collections.abc import Callable
from datetime import date
import os
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.agents.actions import (
    confirm_agent_action,
    create_agent_conversation,
    dismiss_agent_action,
    get_agent_conversation_detail,
)
from app.agents.adapters.leaveflow import MAX_SCAN_PAGES, SCAN_PAGE_SIZE
from app.agents.gateway import post_conversation_message
from app.agents.providers.base import AgentProvider
from app.agents.providers.openrouter import (
    OpenRouterConfigError,
    OpenRouterProvider,
    OpenRouterSettings,
)
from app.agents.providers.scripted import ScriptedAgentProvider
from app.agents.schemas import (
    ActionConfirmRequest,
    ActionConfirmResponse,
    ActionDismissResponse,
    AgentTurnResponse,
    ConversationDetailResponse,
    ConversationResponse,
    CreateConversationRequest,
    PostMessageRequest,
)
from app.auth import get_bearer_token
from app.calendar_rules import current_org_date
from app.errors import LeaveFlowError
from app.schemas import ErrorResponse

router = APIRouter(
    prefix="/v1/agent",
    tags=["agent"],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        501: {"model": ErrorResponse},
    },
)


def _get_session_factory(request: Request) -> sessionmaker[Session]:
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state,
        "session_factory",
        None,
    )
    if session_factory is None:
        raise LeaveFlowError(
            503,
            "DATABASE_NOT_CONFIGURED",
            "Application database URL is not configured",
        )
    return session_factory


def _get_today_provider(request: Request) -> Callable[[], date]:
    return getattr(request.app.state, "today_provider", current_org_date)


def _get_require_confirmation(request: Request) -> bool:
    configured = getattr(request.app.state, "agent_require_confirmation", None)
    if configured is not None:
        return bool(configured)
    raw = os.environ.get("LEAVEFLOW_AGENT_REQUIRE_CONFIRMATION", "").strip().lower()
    return raw in ("1", "true", "yes")


def _describe_agent_provider(
    request: Request,
    workspace: str,
) -> tuple[str, str | None]:
    """Return active provider mode ('openrouter' or 'scripted') and non-secret model slug."""
    configured: AgentProvider | None = getattr(
        request.app.state,
        "agent_provider",
        None,
    )
    if configured is not None:
        if isinstance(configured, OpenRouterProvider):
            return "openrouter", configured.model_for_workspace(workspace)
        return "scripted", None
    mode = os.environ.get("LEAVEFLOW_AGENT_PROVIDER", "").strip().lower()
    has_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    if mode == "openrouter" or (not mode and has_key):
        default_model = os.environ.get("OPENROUTER_MODEL", "").strip() or "openai/gpt-4o-mini"
        env_key = {
            "employee": "OPENROUTER_MODEL_EMPLOYEE",
            "manager": "OPENROUTER_MODEL_MANAGER",
            "hr": "OPENROUTER_MODEL_HR",
        }.get(workspace, "OPENROUTER_MODEL_EMPLOYEE")
        return "openrouter", os.environ.get(env_key, "").strip() or default_model
    return "scripted", None


def _get_agent_provider(request: Request) -> AgentProvider:
    configured: AgentProvider | None = getattr(
        request.app.state,
        "agent_provider",
        None,
    )
    if configured is not None:
        return configured
    mode = os.environ.get("LEAVEFLOW_AGENT_PROVIDER", "").strip().lower()
    if mode == "openrouter" or (not mode and os.environ.get("OPENROUTER_API_KEY", "").strip()):
        try:
            return OpenRouterProvider(OpenRouterSettings.from_env())
        except OpenRouterConfigError as exc:
            raise LeaveFlowError(503, "OPENROUTER_NOT_CONFIGURED", str(exc)) from exc
    return ScriptedAgentProvider()


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Open an owner-bound AI agent conversation",
)
def create_conversation_endpoint(
    payload: CreateConversationRequest,
    request: Request,
    token: str = Depends(get_bearer_token),
) -> ConversationResponse:
    """Authenticate caller and open an authorized workspace conversation."""
    convo = create_agent_conversation(
        _get_session_factory(request),
        token,
        payload.workspace,
    )
    provider_mode, model_name = _describe_agent_provider(request, convo.workspace)
    return convo.model_copy(
        update={"provider_mode": provider_mode, "model_name": model_name}
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Get agent conversation state, actions, and audit timeline",
)
def get_conversation_endpoint(
    conversation_id: UUID,
    request: Request,
    token: str = Depends(get_bearer_token),
) -> ConversationDetailResponse:
    """Return owner-scoped conversation state, pending/completed actions, and audit log."""
    return get_agent_conversation_detail(
        _get_session_factory(request),
        token,
        conversation_id,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AgentTurnResponse,
    summary="Submit a chat turn or disambiguation choice",
)
def post_message_endpoint(
    conversation_id: UUID,
    payload: PostMessageRequest,
    request: Request,
    token: str = Depends(get_bearer_token),
) -> AgentTurnResponse:
    """Interpret a turn using bounded tools and return grounded text, choices, or a confirmation preview."""
    return post_conversation_message(
        _get_session_factory(request),
        token,
        conversation_id,
        payload,
        provider=_get_agent_provider(request),
        today_provider=_get_today_provider(request),
        max_scan_pages=getattr(request.app.state, "agent_max_scan_pages", MAX_SCAN_PAGES),
        scan_page_size=getattr(request.app.state, "agent_scan_page_size", SCAN_PAGE_SIZE),
        require_confirmation=_get_require_confirmation(request),
        dispatch_hook=getattr(request.app.state, "agent_dispatch_hook", None),
    )


@router.post(
    "/actions/{action_id}/confirm",
    response_model=ActionConfirmResponse,
    summary="Confirm and execute a pending agent write proposal once",
)
def confirm_action_endpoint(
    action_id: UUID,
    request: Request,
    payload: ActionConfirmRequest | None = None,
    token: str = Depends(get_bearer_token),
) -> ActionConfirmResponse:
    """Atomically claim a single-use proposal and commit the bound LeaveFlow operation."""
    del payload
    dispatch_hook = getattr(request.app.state, "agent_dispatch_hook", None)
    return confirm_agent_action(
        _get_session_factory(request),
        token,
        action_id,
        today_provider=_get_today_provider(request),
        dispatch_hook=dispatch_hook,
    )


@router.post(
    "/actions/{action_id}/dismiss",
    response_model=ActionDismissResponse,
    summary="Dismiss a pending agent write proposal without side effects",
)
def dismiss_action_endpoint(
    action_id: UUID,
    request: Request,
    token: str = Depends(get_bearer_token),
) -> ActionDismissResponse:
    """Dismiss a confirmation proposal cleanly without mutating domain records."""
    return dismiss_agent_action(
        _get_session_factory(request),
        token,
        action_id,
    )
