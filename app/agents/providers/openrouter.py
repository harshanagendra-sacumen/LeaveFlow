"""OpenRouter tool-calling provider, catalog validator, privacy guard, and fallback."""

import argparse
from dataclasses import dataclass, field
import json
import os
import sys
import time
from typing import Any

import httpx

from app.agents.policy import scrub_secrets
from app.agents.providers.base import ProviderResponse, ProviderToolCall

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODEL = "openai/gpt-4o-mini"
_UNSUPPORTED_PARALLEL_MODELS: set[str] = set()


class OpenRouterError(RuntimeError):
    """Base error raised for OpenRouter configuration, validation, or transport failures."""


class OpenRouterConfigError(OpenRouterError):
    """Raised when required OpenRouter settings (e.g., API key) are missing or invalid."""


class OpenRouterModelUnsupportedError(OpenRouterError):
    """Raised when a configured model is absent or lacks required tool/parameter support."""


class OpenRouterUnavailableError(OpenRouterError):
    """Raised when OpenRouter times out, rate-limits, errors, or returns malformed tool output."""


@dataclass(frozen=True)
class OpenRouterSettings:
    """Server-side OpenRouter configuration read strictly from environment variables."""

    api_key: str = field(repr=False)
    base_url: str = DEFAULT_OPENROUTER_BASE_URL
    model_employee: str = DEFAULT_OPENROUTER_MODEL
    model_manager: str = DEFAULT_OPENROUTER_MODEL
    model_hr: str = DEFAULT_OPENROUTER_MODEL
    fallback_model: str | None = None
    data_collection: str | None = None
    timeout_seconds: float = 20.0
    max_tokens: int = 1024

    @classmethod
    def from_env(cls) -> "OpenRouterSettings":
        """Load and validate OpenRouter configuration from process environment variables."""
        api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise OpenRouterConfigError(
                "OPENROUTER_API_KEY must be set on the server when using the OpenRouter provider"
            )
        default_model = (
            os.environ.get("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL).strip()
            or DEFAULT_OPENROUTER_MODEL
        )
        timeout_raw = os.environ.get("OPENROUTER_TIMEOUT_SECONDS", "20").strip()
        max_tokens_raw = os.environ.get("OPENROUTER_MAX_TOKENS", "1024").strip()
        data_collection = os.environ.get("OPENROUTER_DATA_COLLECTION", "").strip() or None
        if data_collection is not None and data_collection not in ("allow", "deny"):
            raise OpenRouterConfigError(
                "OPENROUTER_DATA_COLLECTION must be 'allow', 'deny', or unset"
            )
        fallback = os.environ.get("OPENROUTER_FALLBACK_MODEL", "").strip() or None
        return cls(
            api_key=api_key,
            base_url=(
                os.environ.get("OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL)
                .strip()
                .rstrip("/")
                or DEFAULT_OPENROUTER_BASE_URL
            ),
            model_employee=(
                os.environ.get("OPENROUTER_MODEL_EMPLOYEE", "").strip() or default_model
            ),
            model_manager=(
                os.environ.get("OPENROUTER_MODEL_MANAGER", "").strip() or default_model
            ),
            model_hr=(
                os.environ.get("OPENROUTER_MODEL_HR", "").strip() or default_model
            ),
            fallback_model=fallback,
            data_collection=data_collection,
            timeout_seconds=max(1.0, float(timeout_raw)),
            max_tokens=max(64, int(max_tokens_raw)),
        )

    def model_for_workspace(self, workspace: str) -> str:
        """Select the approved model slug for the target agent workspace."""
        if workspace == "manager":
            return self.model_manager
        if workspace == "hr":
            return self.model_hr
        return self.model_employee


class OpenRouterProvider:
    """Server-side HTTP OpenRouter chat-completions provider enforcing tool and privacy rules."""

    requires_reason_redaction: bool = True

    def __init__(
        self,
        settings: OpenRouterSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def model_for_workspace(self, workspace: str) -> str:
        """Return the configured OpenRouter model slug for the given workspace."""
        return self._settings.model_for_workspace(workspace)

    def _client(self) -> httpx.Client:
        headers = {
            "Authorization": f"Bearer {self._settings.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://leaveflow.local",
            "X-Title": "LeaveFlow Agents",
        }
        kwargs: dict[str, Any] = {
            "base_url": self._settings.base_url,
            "headers": headers,
            "timeout": self._settings.timeout_seconds,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _provider_preferences(self) -> dict[str, Any]:
        prefs: dict[str, Any] = {"require_parameters": True}
        if self._settings.data_collection:
            prefs["data_collection"] = self._settings.data_collection
        return prefs

    def fetch_model_catalog(self) -> dict[str, dict[str, Any]]:
        """Query OpenRouter /models catalog and index entries by model ID."""
        try:
            with self._client() as client:
                resp = client.get("/models")
        except httpx.HTTPError as exc:
            raise OpenRouterUnavailableError(
                f"Failed to query OpenRouter model catalog: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code >= 400:
            raise OpenRouterUnavailableError(
                f"OpenRouter catalog returned HTTP {resp.status_code}"
            )
        payload = resp.json()
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        return {
            str(entry["id"]): entry
            for entry in entries
            if isinstance(entry, dict) and "id" in entry
        }

    def validate_configured_models(self) -> dict[str, dict[str, Any]]:
        """Verify all configured role and fallback models exist and support tool calling."""
        catalog = self.fetch_model_catalog()
        required_models = {
            "employee": self._settings.model_employee,
            "manager": self._settings.model_manager,
            "hr": self._settings.model_hr,
        }
        if self._settings.fallback_model:
            required_models["fallback"] = self._settings.fallback_model

        validated: dict[str, dict[str, Any]] = {}
        for role_key, slug in required_models.items():
            entry = catalog.get(slug)
            if entry is None:
                raise OpenRouterModelUnsupportedError(
                    f"Model '{slug}' configured for '{role_key}' was not found in OpenRouter catalog"
                )
            supported_params = set(entry.get("supported_parameters") or [])
            if "tools" not in supported_params:
                raise OpenRouterModelUnsupportedError(
                    f"Model '{slug}' configured for '{role_key}' does not declare 'tools' support"
                )
            validated[role_key] = entry
        return validated

    def verify_tool_call_roundtrip(self, model_slug: str) -> ProviderResponse:
        """Run a synthetic tool-calling check against OpenRouter before enabling a model."""
        probe_schema = [
            {
                "type": "function",
                "function": {
                    "name": "get_leave_types",
                    "description": "List configured leave types.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                        "additionalProperties": False,
                    },
                },
            }
        ]
        response = self._request_completion(
            model_slug=model_slug,
            messages=[
                {
                    "role": "system",
                    "content": "Always invoke get_leave_types when asked for active leave categories.",
                },
                {"role": "user", "content": "List active leave types."},
            ],
            tool_schemas=probe_schema,
        )
        if not response.tool_calls or response.tool_calls[0].name != "get_leave_types":
            raise OpenRouterModelUnsupportedError(
                f"Model '{model_slug}' failed synthetic tool-call roundtrip"
            )
        return response

    def _sanitize_messages(
        self,
        messages: list[dict[str, Any]],
        system_prompt: str,
        workspace: str,
        actor_context: dict[str, Any],
    ) -> list[dict[str, Any]]:
        header_note = (
            f"{system_prompt}\n"
            f"Runtime context: workspace={workspace}, "
            f"org_today={actor_context.get('org_today')}, "
            f"actor_id={actor_context.get('actor_id')}."
        )
        selected_choice = actor_context.get("selected_choice")
        api_messages: list[dict[str, Any]] = [{"role": "system", "content": header_note}]
        for msg in messages:
            role = msg.get("role")
            if role == "user":
                content = scrub_secrets(str(msg.get("content") or ""))
                if selected_choice is not None and not content:
                    content = f"Selected option: {json.dumps(selected_choice)}"
                api_messages.append({"role": "user", "content": content})
            elif role == "assistant":
                out_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.get("content"),
                }
                if msg.get("tool_calls"):
                    out_msg["tool_calls"] = msg["tool_calls"]
                api_messages.append(out_msg)
            elif role == "tool":
                api_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(msg.get("tool_call_id", "")),
                        "content": scrub_secrets(str(msg.get("content") or "{}")),
                    }
                )
        return api_messages

    def _request_completion(
        self,
        *,
        model_slug: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> ProviderResponse:
        body: dict[str, Any] = {
            "model": model_slug,
            "messages": messages,
            "tools": tool_schemas,
            "max_tokens": self._settings.max_tokens,
            "provider": self._provider_preferences(),
        }
        if model_slug not in _UNSUPPORTED_PARALLEL_MODELS:
            body["parallel_tool_calls"] = False
        try:
            with self._client() as client:
                resp = client.post("/chat/completions", json=body)
                if resp.status_code in (400, 404) and "parallel_tool_calls" in body:
                    # Some tool-capable OpenRouter models do not declare 'parallel_tool_calls'
                    # in supported_parameters, which fails under require_parameters=true.
                    # Remember this model and retry once without parallel_tool_calls.
                    _UNSUPPORTED_PARALLEL_MODELS.add(model_slug)
                    fallback_body = {
                        k: v for k, v in body.items() if k != "parallel_tool_calls"
                    }
                    resp = client.post("/chat/completions", json=fallback_body)
        except httpx.TimeoutException as exc:
            raise OpenRouterUnavailableError("OpenRouter request timed out") from exc
        except httpx.HTTPError as exc:
            raise OpenRouterUnavailableError(
                f"OpenRouter transport error: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise OpenRouterUnavailableError(
                f"OpenRouter returned retryable HTTP {resp.status_code}"
            )
        if resp.status_code >= 400:
            raise OpenRouterModelUnsupportedError(
                f"OpenRouter rejected request with HTTP {resp.status_code}"
            )

        try:
            data = resp.json()
            choice = data["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise OpenRouterUnavailableError(
                "Malformed response envelope from OpenRouter"
            ) from exc

        raw_tool_calls = message.get("tool_calls") or []
        parsed_calls: list[ProviderToolCall] = []
        if raw_tool_calls:
            # Enforce serial execution even if an upstream provider returns >1 tool call.
            first_tc = raw_tool_calls[0]
            try:
                fn = first_tc["function"]
                raw_args = fn.get("arguments") or "{}"
                args_obj = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                if not isinstance(args_obj, dict):
                    raise ValueError("Tool arguments must decode to a JSON object")
                parsed_calls.append(
                    ProviderToolCall(
                        id=str(first_tc.get("id") or "call_0"),
                        name=str(fn["name"]),
                        arguments=args_obj,
                    )
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise OpenRouterUnavailableError(
                    "Model returned malformed tool-call JSON arguments"
                ) from exc

        content = message.get("content")
        cleaned_content = str(content) if content is not None else None
        if not parsed_calls and not (cleaned_content and cleaned_content.strip()):
            raise OpenRouterUnavailableError(
                "OpenRouter returned an empty response without tool calls"
            )
        return ProviderResponse(
            content=cleaned_content,
            tool_calls=tuple(parsed_calls),
            finish_reason=str(choice.get("finish_reason") or "stop"),
        )

    def propose(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
        system_prompt: str,
        workspace: str,
        actor_context: dict[str, Any],
    ) -> ProviderResponse:
        """Send sanitized conversation to role-appropriate OpenRouter model with fallback."""
        api_messages = self._sanitize_messages(
            messages, system_prompt, workspace, actor_context
        )
        primary_model = self._settings.model_for_workspace(workspace)
        try:
            return self._request_completion(
                model_slug=primary_model,
                messages=api_messages,
                tool_schemas=tool_schemas,
            )
        except OpenRouterError as primary_exc:
            fallback = self._settings.fallback_model
            if fallback and fallback != primary_model:
                try:
                    return self._request_completion(
                        model_slug=fallback,
                        messages=api_messages,
                        tool_schemas=tool_schemas,
                    )
                except OpenRouterUnavailableError:
                    if self._transport is None:
                        time.sleep(1.5)
                        return self._request_completion(
                            model_slug=fallback,
                            messages=api_messages,
                            tool_schemas=tool_schemas,
                        )
                    raise
            if (
                isinstance(primary_exc, OpenRouterUnavailableError)
                and self._transport is None
            ):
                time.sleep(1.5)
                return self._request_completion(
                    model_slug=primary_model,
                    messages=api_messages,
                    tool_schemas=tool_schemas,
                )
            raise


def main(argv: list[str] | None = None) -> int:
    """CLI utility to validate OpenRouter model catalog support and synthetic tool roundtrip."""
    parser = argparse.ArgumentParser(description="OpenRouter provider verification CLI")
    parser.add_argument(
        "--check-models",
        action="store_true",
        help="Validate configured models and run a synthetic tool-call probe",
    )
    args = parser.parse_args(argv)
    if not args.check_models:
        parser.print_help()
        return 0
    try:
        settings = OpenRouterSettings.from_env()
        provider = OpenRouterProvider(settings)
        validated = provider.validate_configured_models()
        for role_key, entry in validated.items():
            provider.verify_tool_call_roundtrip(str(entry["id"]))
            print(f"OK {role_key}: {entry['id']}")
        return 0
    except OpenRouterError as exc:
        print(f"OPENROUTER_CHECK_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
