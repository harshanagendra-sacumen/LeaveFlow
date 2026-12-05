import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  confirmAgentAction,
  createAgentConversation,
  dismissAgentAction,
  postAgentMessage,
} from "../../api/client";
import type {
  AgentActionPreview,
  AgentChoice,
  AgentTurnKind,
  AgentWorkspace,
  EmployeeResponse,
} from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";

interface ChatEntry {
  id: string;
  sender: "user" | "assistant";
  kind?: AgentTurnKind | "receipt" | "dismissed";
  text: string;
  choices?: AgentChoice[];
  action?: AgentActionPreview | null;
  actionSettled?: "succeeded" | "dismissed" | "failed" | "expired" | "outcome_unknown";
  receipt?: Record<string, unknown> | null;
}

interface AssistantWorkspaceProps {
  token: string;
  actor: EmployeeResponse;
  onUnauthorized: () => void;
  onDomainMutation: () => void;
}

function allowedWorkspaces(role: EmployeeResponse["role"]): AgentWorkspace[] {
  if (role === "manager") return ["manager", "employee"];
  if (role === "hr") return ["hr", "employee"];
  return ["employee"];
}

function defaultWorkspace(role: EmployeeResponse["role"]): AgentWorkspace {
  if (role === "manager") return "manager";
  if (role === "hr") return "hr";
  return "employee";
}

function nextTurnId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `turn-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function AssistantWorkspace({
  token,
  actor,
  onUnauthorized,
  onDomainMutation,
}: AssistantWorkspaceProps) {
  const workspaces = allowedWorkspaces(actor.role);
  const [workspace, setWorkspace] = useState<AgentWorkspace>(() =>
    defaultWorkspace(actor.role),
  );
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [providerMode, setProviderMode] = useState<"openrouter" | "scripted" | null>(null);
  const [modelName, setModelName] = useState<string | null>(null);
  const [initializing, setInitializing] = useState(false);
  const [sending, setSending] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [inputText, setInputText] = useState("");
  const [entries, setEntries] = useState<ChatEntry[]>([]);

  const startConversation = useCallback(
    async (targetWs: AgentWorkspace) => {
      setInitializing(true);
      setErrorMsg(null);
      try {
        const res = await createAgentConversation(token, targetWs);
        setConversationId(res.conversation_id);
        setProviderMode(res.provider_mode ?? "scripted");
        setModelName(res.model_name ?? null);
        setEntries([]);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setErrorMsg(
          err instanceof Error ? err.message : "Failed to start assistant session.",
        );
      } finally {
        setInitializing(false);
      }
    },
    [token, onUnauthorized],
  );

  useEffect(() => {
    void startConversation(workspace);
  }, [workspace, startConversation]);

  async function sendTurn(opts: { message?: string; choice_id?: string; label?: string }) {
    if (!conversationId) return;
    setSending(true);
    setErrorMsg(null);
    const turnId = nextTurnId();
    const userDisplay = opts.label ?? opts.message ?? "";
    setEntries((prev) => [
      ...prev,
      { id: `${turnId}-u`, sender: "user", text: userDisplay },
    ]);
    try {
      const resp = await postAgentMessage(token, conversationId, {
        message: opts.message,
        choice_id: opts.choice_id,
        client_turn_id: turnId,
      });
      const dataObj =
        resp.data && typeof resp.data === "object" ? resp.data : null;
      const receiptObj =
        dataObj && "receipt" in dataObj && dataObj.receipt && typeof dataObj.receipt === "object"
          ? (dataObj.receipt as Record<string, unknown>)
          : null;
      setEntries((prev) => [
        ...prev,
        {
          id: `${turnId}-a`,
          sender: "assistant",
          kind: resp.kind,
          text: resp.message,
          choices: resp.choices,
          action: resp.action,
          receipt: receiptObj,
        },
      ]);
      if (resp.kind === "answer" && receiptObj) {
        onDomainMutation();
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "Assistant turn failed.");
    } finally {
      setSending(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = inputText.trim();
    if (!trimmed || sending || !conversationId) return;
    setInputText("");
    await sendTurn({ message: trimmed });
  }

  async function handleConfirm(entryId: string, actionId: string) {
    setActingId(actionId);
    setErrorMsg(null);
    try {
      const res = await confirmAgentAction(token, actionId);
      setEntries((prev) => [
        ...prev.map((e) =>
          e.id === entryId
            ? {
                ...e,
                actionSettled:
                  res.status === "succeeded"
                    ? ("succeeded" as const)
                    : res.status === "expired"
                      ? ("expired" as const)
                      : res.status === "outcome_unknown"
                        ? ("outcome_unknown" as const)
                        : ("failed" as const),
              }
            : e,
        ),
        {
          id: `${actionId}-receipt`,
          sender: "assistant",
          kind: "receipt",
          text: res.message,
          receipt: res.receipt,
        },
      ]);
      if (res.status === "succeeded") {
        onDomainMutation();
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to confirm action.",
      );
    } finally {
      setActingId(null);
    }
  }

  async function handleDismiss(entryId: string, actionId: string) {
    setActingId(actionId);
    setErrorMsg(null);
    try {
      const res = await dismissAgentAction(token, actionId);
      setEntries((prev) => [
        ...prev.map((e) =>
          e.id === entryId ? { ...e, actionSettled: "dismissed" as const } : e,
        ),
        {
          id: `${actionId}-dismiss`,
          sender: "assistant",
          kind: "dismissed",
          text: res.message,
        },
      ]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to dismiss action.",
      );
    } finally {
      setActingId(null);
    }
  }

  return (
    <section aria-labelledby="assistant-heading">
      <div className="page-header">
        <div>
          <h1 id="assistant-heading">AI Assistant</h1>
          <p className="helper-text">
            Authenticated natural-language workspace scoped to your LeaveFlow permissions.
            {providerMode === "openrouter" && (
              <>
                {" "}
                · Engine: <strong>OpenRouter LLM</strong>
                {modelName ? ` (${modelName})` : ""}
              </>
            )}
            {providerMode === "scripted" && (
              <>
                {" "}
                · Engine: <strong>Offline scripted fallback</strong> (set{" "}
                <code>OPENROUTER_API_KEY</code> and <code>LEAVEFLOW_AGENT_PROVIDER=openrouter</code>{" "}
                in <code>.env</code> for LLM mode)
              </>
            )}
          </p>
        </div>
        <div className="year-controls">
          <label htmlFor="agent-workspace-select">Workspace</label>
          <select
            id="agent-workspace-select"
            value={workspace}
            onChange={(e) => setWorkspace(e.target.value as AgentWorkspace)}
            disabled={initializing || sending || actingId !== null}
          >
            {workspaces.map((ws) => (
              <option key={ws} value={ws}>
                {ws}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => void startConversation(workspace)}
            disabled={initializing || sending}
          >
            New chat
          </button>
        </div>
      </div>

      {errorMsg && (
        <AlertBanner
          kind="error"
          message={errorMsg}
          onDismiss={() => setErrorMsg(null)}
        />
      )}

      <div className="card assistant-card">
        <div className="assistant-messages" aria-live="polite">
          {initializing ? (
            <div className="loading-state" role="status">
              Starting {workspace} assistant session...
            </div>
          ) : entries.length === 0 ? (
            <div className="empty-state">
              <p>
                Ask a leave question or propose an action in your{" "}
                <strong>{workspace}</strong> workspace.
              </p>
            </div>
          ) : (
            entries.map((entry) => (
              <div
                key={entry.id}
                className={`chat-bubble ${
                  entry.sender === "user" ? "chat-bubble-user" : "chat-bubble-assistant"
                } ${entry.kind === "denied" ? "chat-bubble-denied" : ""}`}
              >
                <div className="chat-role-label">
                  {entry.sender === "user" ? actor.name : `Assistant (${workspace})`}
                </div>
                <div className="chat-text">{entry.text}</div>

                {entry.choices && entry.choices.length > 0 && (
                  <div className="chat-choices">
                    {entry.choices.map((ch) => (
                      <button
                        key={ch.choice_id}
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={sending}
                        onClick={() =>
                          void sendTurn({ choice_id: ch.choice_id, label: ch.label })
                        }
                      >
                        {ch.label}
                      </button>
                    ))}
                  </div>
                )}

                {entry.action && (
                  <div className="confirm-proposal-card">
                    <div className="proposal-title">Confirmation required</div>
                    <ul className="proposal-effects">
                      {entry.action.effects.map((eff) => (
                        <li key={eff}>{eff}</li>
                      ))}
                    </ul>
                    {entry.actionSettled ? (
                      <div className="helper-text">
                        Proposal status: <strong>{entry.actionSettled}</strong>
                      </div>
                    ) : (
                      <div className="actions-cell">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={actingId === entry.action.action_id}
                          onClick={() =>
                            void handleConfirm(entry.id, entry.action!.action_id)
                          }
                        >
                          {actingId === entry.action.action_id
                            ? "Confirming..."
                            : "Confirm"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={actingId === entry.action.action_id}
                          onClick={() =>
                            void handleDismiss(entry.id, entry.action!.action_id)
                          }
                        >
                          Dismiss
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {entry.receipt && entry.receipt.id !== undefined && (
                  <div className="helper-text">
                    Receipt: Request #{String(entry.receipt.id)} · Status:{" "}
                    <strong>{String(entry.receipt.status ?? "")}</strong>
                  </div>
                )}
                {entry.receipt &&
                  entry.receipt.id === undefined &&
                  Array.isArray(entry.receipt.request_ids) && (
                    <div className="helper-text">
                      Receipt: {entry.receipt.request_ids.length} request(s) · Status:{" "}
                      <strong>{String(entry.receipt.status ?? "")}</strong>
                    </div>
                  )}
              </div>
            ))
          )}
        </div>

        <form className="assistant-input-bar" onSubmit={handleSubmit}>
          <label htmlFor="assistant-prompt-input" className="sr-only">
            Message to LeaveFlow Assistant
          </label>
          <input
            id="assistant-prompt-input"
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder={`Ask in ${workspace} workspace...`}
            disabled={!conversationId || initializing || sending}
          />
          <button
            type="submit"
            className="btn btn-primary"
            disabled={!conversationId || initializing || sending || !inputText.trim()}
          >
            {sending ? "Sending..." : "Send"}
          </button>
        </form>
      </div>
    </section>
  );
}
