"""Abstract model-provider protocol and typed tool-call structures."""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ProviderToolCall:
    """Normalized function tool invocation proposed by a provider."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ProviderResponse:
    """Provider turn output: either tool proposals or a final message / clarification."""

    content: str | None = None
    tool_calls: tuple[ProviderToolCall, ...] = field(default_factory=tuple)
    finish_reason: str = "stop"
    needs_input: bool = False
    denied: bool = False


class AgentProvider(Protocol):
    """Server-side model transport interface (scripted in Ph3-5, OpenRouter in Ph6)."""

    def propose(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
        system_prompt: str,
        workspace: str,
        actor_context: dict[str, Any],
    ) -> ProviderResponse:
        """Return tool proposals or final assistant content from sanitized messages."""
