"""Phase 6 tests: OpenRouter transport, model validation, privacy boundary, fallback, and R01."""

from datetime import date
import json

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.agents.providers.openrouter import (
    OpenRouterConfigError,
    OpenRouterModelUnsupportedError,
    OpenRouterProvider,
    OpenRouterSettings,
)
from app.db.models import AgentAuditEvent, LeaveRequest
from app.main import create_app


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_openrouter_config_validation_catalog_and_synthetic_roundtrip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate missing key error, /models catalog check, and synthetic tool roundtrip."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(OpenRouterConfigError):
        OpenRouterSettings.from_env()

    settings = OpenRouterSettings(
        api_key="sk-or-test-key-000",
        model_employee="model/emp",
        model_manager="model/mgr",
        model_hr="model/hr",
        fallback_model="model/fallback",
        data_collection="deny",
    )
    assert "sk-or-test-key-000" not in repr(settings)

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-or-test-key-000"
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "model/emp", "supported_parameters": ["tools", "max_tokens"]},
                        {"id": "model/mgr", "supported_parameters": ["tools"]},
                        {"id": "model/hr", "supported_parameters": ["tools"]},
                        {"id": "model/fallback", "supported_parameters": ["tools"]},
                    ]
                },
            )
        body = json.loads(request.content)
        assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
        assert body["parallel_tool_calls"] is False
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "tc_probe",
                                    "type": "function",
                                    "function": {"name": "get_leave_types", "arguments": "{}"},
                                }
                            ],
                        },
                    }
                ]
            },
        )

    provider = OpenRouterProvider(settings, transport=httpx.MockTransport(_handler))
    validated = provider.validate_configured_models()
    assert set(validated.keys()) == {"employee", "manager", "hr", "fallback"}
    probe = provider.verify_tool_call_roundtrip("model/emp")
    assert probe.tool_calls[0].name == "get_leave_types"

    # Unsupported model without 'tools' parameter fails cleanly
    bad_transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={"data": [{"id": "model/emp", "supported_parameters": ["temperature"]}]},
        )
    )
    bad_provider = OpenRouterProvider(settings, transport=bad_transport)
    with pytest.raises(OpenRouterModelUnsupportedError):
        bad_provider.validate_configured_models()


def test_openrouter_role_models_privacy_boundary_and_seeded_e2e_commit(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify role-specific model slugs, privacy redaction of medical reasons, serial tools, and DB commit without LLM."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            tokens = {
                "mira": issue_employee_token(session, 11),
                "sam": issue_employee_token(session, 10),
                "kim": issue_employee_token(session, 30),
            }

    captured_requests: list[dict[str, object]] = []
    settings = OpenRouterSettings(
        api_key="sk-or-secret-xyz",
        model_employee="emp/model-v1",
        model_manager="mgr/model-v2",
        model_hr="hr/model-v3",
        data_collection="deny",
    )

    def _mock_or(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured_requests.append(payload)
        model = payload["model"]
        msgs = payload["messages"]
        if model == "emp/model-v1":
            # Ensure sensitive reason and employee token never leaked to OpenRouter
            serialized = json.dumps(msgs)
            assert "knee surgery recovery" not in serialized
            assert tokens["mira"] not in serialized
            assert "[REASON_REF_1]" in serialized
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "tc1",
                                        "type": "function",
                                        "function": {
                                            "name": "prepare_apply_leave",
                                            "arguments": json.dumps(
                                                {
                                                    "leave_type_code": "annual",
                                                    "start_date": "2027-01-15",
                                                    "end_date": "2027-01-19",
                                                    "reason": "[REASON_REF_1]",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "tc2_extra_parallel_ignored",
                                        "type": "function",
                                        "function": {"name": "get_holidays", "arguments": "{}"},
                                    },
                                ],
                            },
                        }
                    ]
                },
            )
        if model == "mgr/model-v2":
            if not any(m.get("role") == "tool" for m in msgs):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "id": "m1",
                                            "type": "function",
                                            "function": {"name": "list_direct_reports", "arguments": "{}"},
                                        }
                                    ],
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": "Mira reports to you."}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "HR model verified."}}]},
        )

    provider = OpenRouterProvider(settings, transport=httpx.MockTransport(_mock_or))
    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        agent_provider=provider,
        require_confirmation=True,
    )
    with TestClient(app) as client:
        # Employee flow with medical reason restored locally -> persisted in DB, absent from OpenRouter & audit
        c_emp = client.post(
            "/v1/agent/conversations", json={}, headers=_auth(tokens["mira"])
        ).json()["conversation_id"]
        turn = client.post(
            f"/v1/agent/conversations/{c_emp}/messages",
            json={
                "message": "Apply for annual leave from 2027-01-15 to 2027-01-19 due to knee surgery recovery",
                "client_turn_id": "or1",
            },
            headers=_auth(tokens["mira"]),
        ).json()
        assert turn["kind"] == "needs_confirmation"
        action_id = turn["action"]["action_id"]

        # Switch OpenRouter to fail on any call during confirm -> confirm still succeeds in app code!
        app.state.agent_provider = OpenRouterProvider(
            settings,
            transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={})),
        )
        confirmed = client.post(
            f"/v1/agent/actions/{action_id}/confirm",
            json={},
            headers=_auth(tokens["mira"]),
        ).json()
        assert confirmed["status"] == "succeeded"
        req_id = confirmed["receipt"]["id"]

        # Restore working mock provider for Manager & HR workspace model slug verification
        app.state.agent_provider = provider
        c_mgr = client.post(
            "/v1/agent/conversations", json={"workspace": "manager"}, headers=_auth(tokens["sam"])
        ).json()["conversation_id"]
        t_mgr = client.post(
            f"/v1/agent/conversations/{c_mgr}/messages",
            json={"message": "Who reports to me?", "client_turn_id": "or_m1"},
            headers=_auth(tokens["sam"]),
        ).json()
        assert t_mgr["kind"] == "answer" and "Mira" in t_mgr["message"]

        c_hr = client.post(
            "/v1/agent/conversations", json={"workspace": "hr"}, headers=_auth(tokens["kim"])
        ).json()["conversation_id"]
        t_hr = client.post(
            f"/v1/agent/conversations/{c_hr}/messages",
            json={"message": "Status check", "client_turn_id": "or_h1"},
            headers=_auth(tokens["kim"]),
        ).json()
        assert t_hr["kind"] == "answer" and "HR model verified." in t_hr["message"]

    assert [req["model"] for req in captured_requests] == [
        "emp/model-v1",
        "mgr/model-v2",
        "mgr/model-v2",
        "hr/model-v3",
    ]
    with app_session_factory() as session:
        with session.begin():
            saved = session.get(LeaveRequest, req_id)
            assert saved is not None and saved.reason == "knee surgery recovery"
            audits = list(session.query(AgentAuditEvent).all())
            for ev in audits:
                assert "knee surgery recovery" not in json.dumps(ev.detail_json)
                assert "sk-or-secret-xyz" not in json.dumps(ev.detail_json)


def test_r01_openrouter_fallback_timeout_and_malformed_json_guard(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R01: Verify fallback on 429/timeout, unavailable on total outage, malformed argument safety, and 503 env guard."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
    mira_h = _auth(mira_token)

    # Env mode = openrouter without OPENROUTER_API_KEY -> 503 cleanly
    monkeypatch.setenv("LEAVEFLOW_AGENT_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    app_no_key = create_app(database_url=test_database_url)
    with TestClient(app_no_key) as client:
        cid = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        res = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "Show my balance", "client_turn_id": "nk1"},
            headers=mira_h,
        )
        assert res.status_code == 503
        assert res.json()["code"] == "OPENROUTER_NOT_CONFIGURED"

    monkeypatch.delenv("LEAVEFLOW_AGENT_PROVIDER", raising=False)
    settings = OpenRouterSettings(
        api_key="sk-or-fallback-test",
        model_employee="primary/m",
        fallback_model="fallback/m",
        data_collection="deny",
    )

    call_log: list[str] = []

    def _fallback_transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        call_log.append(body["model"])
        if body["model"] == "primary/m":
            return httpx.Response(429, json={"error": "rate_limited"})
        assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "Answered by fallback."}}]},
        )

    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        agent_provider=OpenRouterProvider(settings, transport=httpx.MockTransport(_fallback_transport)),
    )
    with TestClient(app) as client:
        cid = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        fb = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "Show leave types", "client_turn_id": "fb1"},
            headers=mira_h,
        ).json()
        assert fb["kind"] == "answer" and "Answered by fallback." in fb["message"]
        assert call_log == ["primary/m", "fallback/m"]

        # Malformed JSON tool arguments from OpenRouter -> unavailable, zero crash/write
        app.state.agent_provider = OpenRouterProvider(
            settings,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "id": "bad",
                                            "type": "function",
                                            "function": {
                                                "name": "prepare_apply_leave",
                                                "arguments": "{not valid json",
                                            },
                                        }
                                    ],
                                },
                            }
                        ]
                    },
                )
            ),
        )
        mal = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "Apply", "client_turn_id": "mal1"},
            headers=mira_h,
        ).json()
        assert mal["kind"] == "unavailable"
        assert mal["action"] is None

        # Timeout outage -> unavailable, zero crash
        def _timeout(_r: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        app.state.agent_provider = OpenRouterProvider(
            settings, transport=httpx.MockTransport(_timeout)
        )
        to = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "Show balance", "client_turn_id": "to1"},
            headers=mira_h,
        ).json()
        assert to["kind"] == "unavailable"


def test_openrouter_multiturn_history_parallel_tool_retry_and_provider_metadata(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify multi-turn LLM history with reason redaction, parallel_tool_calls 404 retry, and provider metadata."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
    mira_h = _auth(mira_token)

    settings = OpenRouterSettings(
        api_key="sk-or-history-test",
        model_employee="nvidia/nemotron-3-ultra-550b-a55b:free",
    )
    seen_payloads: list[dict[str, object]] = []

    def _transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_payloads.append(body)
        # Simulate OpenRouter rejecting parallel_tool_calls under require_parameters
        if "parallel_tool_calls" in body:
            return httpx.Response(404, json={"error": {"message": "No endpoints found"}})
        msgs = body["messages"]
        last_user = next(
            m["content"] for m in reversed(msgs) if m.get("role") == "user"
        )
        if not any(m.get("role") == "tool" for m in msgs):
            if "available" in str(last_user).lower():
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "id": "call_bal",
                                            "type": "function",
                                            "function": {
                                                "name": "get_own_balance",
                                                "arguments": '{"year": 2027}',
                                            },
                                        }
                                    ],
                                },
                            }
                        ]
                    },
                )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": f"Turn answered for: {last_user}",
                        },
                    }
                ]
            },
        )

    provider = OpenRouterProvider(settings, transport=httpx.MockTransport(_transport))
    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        agent_provider=provider,
        require_confirmation=True,
    )
    with TestClient(app) as client:
        convo = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()
        assert convo["provider_mode"] == "openrouter"
        assert convo["model_name"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
        cid = convo["conversation_id"]

        t1 = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={
                "message": "how many leaves are available due to family wedding?",
                "client_turn_id": "mt1",
            },
            headers=mira_h,
        ).json()
        assert t1["kind"] == "answer"

        t2 = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "can i apply leave manually?", "client_turn_id": "mt2"},
            headers=mira_h,
        ).json()
        assert t2["kind"] == "answer"

    # Turn 2 saw Turn 1 history while keeping raw private reason redacted
    last_call_msgs = seen_payloads[-1]["messages"]
    roles = [m["role"] for m in last_call_msgs]  # type: ignore[index]
    assert roles == ["system", "user", "assistant", "user"]
    serialized = json.dumps(last_call_msgs)
    assert "family wedding" not in serialized
    assert "[REASON_REF_1]" in serialized

    # Verify default scripted mode metadata & fallback replies when OPENROUTER_API_KEY is unset
    app_scripted = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
    )
    with TestClient(app_scripted) as client:
        sc = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()
        assert sc["provider_mode"] == "scripted"
        assert sc["model_name"] is None
        scid = sc["conversation_id"]
        s1 = client.post(
            f"/v1/agent/conversations/{scid}/messages",
            json={"message": "how many leaves are available?", "client_turn_id": "sc1"},
            headers=mira_h,
        ).json()
        assert s1["kind"] == "answer" and "remaining in 2027" in s1["message"]
        s2 = client.post(
            f"/v1/agent/conversations/{scid}/messages",
            json={"message": "cann i apply leave mannually?", "client_turn_id": "sc2"},
            headers=mira_h,
        ).json()
        assert s2["kind"] == "answer" and "Request leave" in s2["message"]


def test_openrouter_synthetic_reason_placeholder_stripped_and_weekend_breakdown_shown(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify hallucinated [REASON_REF_*] placeholders are stripped and weekend exclusions are explained."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
    mira_h = _auth(mira_token)

    settings = OpenRouterSettings(
        api_key="sk-or-phantom-test",
        model_employee="nvidia/nemotron-3-ultra-550b-a55b:free",
    )

    def _transport(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call_phantom",
                                    "type": "function",
                                    "function": {
                                        "name": "prepare_apply_leave",
                                        "arguments": json.dumps(
                                            {
                                                "leave_type_code": "sick",
                                                "start_date": "2026-12-25",
                                                "end_date": "2026-12-27",
                                                "reason": "[REASON_REF_USER_PROVIDED]",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                    }
                ]
            },
        )

    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2026, 12, 5),
        agent_provider=OpenRouterProvider(settings, transport=httpx.MockTransport(_transport)),
        require_confirmation=True,
    )
    with TestClient(app) as client:
        cid = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        turn = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "apply leave on 25 dec 2026 to 27 dec : sick leave", "client_turn_id": "ph1"},
            headers=mira_h,
        ).json()
    assert turn["kind"] == "needs_confirmation"
    assert "[REASON_REF_USER_PROVIDED]" not in turn["message"]
    assert "reason:" not in turn["message"].lower()
    assert "3 calendar days" in turn["message"]
    assert "1 working day" in turn["message"]
    assert "2026-12-26 (Sat)" in turn["message"]
    assert "2026-12-27 (Sun)" in turn["message"]
    assert turn["action"]["effects"][-1].startswith("Covers 3 calendar days -> 1 working day")


def test_employee_get_own_profile_manager_lookup_and_unassigned_case(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify employees can query their own assigned direct manager via get_own_profile."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
            sam_token = issue_employee_token(session, 10)

    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
    )
    with TestClient(app) as client:
        mira_h = _auth(mira_token)
        c_mira = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        t_mira = client.post(
            f"/v1/agent/conversations/{c_mira}/messages",
            json={"message": "who is my manager?", "client_turn_id": "mgr1"},
            headers=mira_h,
        ).json()
        assert t_mira["kind"] == "answer"
        assert "Sam" in t_mira["message"]
        assert "sam@leaveflow.example" in t_mira["message"]

        sam_h = _auth(sam_token)
        c_sam = client.post(
            "/v1/agent/conversations",
            json={"workspace": "employee"},
            headers=sam_h,
        ).json()["conversation_id"]
        t_sam = client.post(
            f"/v1/agent/conversations/{c_sam}/messages",
            json={"message": "who is my manager?", "client_turn_id": "mgr2"},
            headers=sam_h,
        ).json()
        assert t_sam["kind"] == "answer"
        assert "do not have a direct manager" in t_sam["message"].lower()


def test_openrouter_followup_reason_redacted_and_restored_in_proposal(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify follow-up reason replies after an agent 'reason' prompt stay redacted to OpenRouter and restore locally."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
    mira_h = _auth(mira_token)

    settings = OpenRouterSettings(
        api_key="sk-or-followup-reason",
        model_employee="nvidia/nemotron-3-ultra-550b-a55b:free",
    )
    seen_bodies: list[dict[str, object]] = []

    def _transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_bodies.append(body)
        msgs = body["messages"]
        serialized = json.dumps(msgs)
        assert "viral fever" not in serialized
        if len([m for m in msgs if m.get("role") == "user"]) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "What is the reason for your sick leave? (Or say 'skip' to leave it blank.)",
                            },
                        }
                    ]
                },
            )
        assert "[REASON_REF_1]" in serialized
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call_apply_r",
                                    "type": "function",
                                    "function": {
                                        "name": "prepare_apply_leave",
                                        "arguments": json.dumps(
                                            {
                                                "leave_type_code": "sick",
                                                "start_date": "2027-01-15",
                                                "end_date": "2027-01-15",
                                                "reason": "[REASON_REF_1]",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                    }
                ]
            },
        )

    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        agent_provider=OpenRouterProvider(settings, transport=httpx.MockTransport(_transport)),
        require_confirmation=True,
    )
    with TestClient(app) as client:
        cid = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        t1 = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "apply sick leave for 2027-01-15", "client_turn_id": "fr1"},
            headers=mira_h,
        ).json()
        assert t1["kind"] == "answer"
        assert "reason" in t1["message"].lower()

        t2 = client.post(
            f"/v1/agent/conversations/{cid}/messages",
            json={"message": "viral fever", "client_turn_id": "fr2"},
            headers=mira_h,
        ).json()
        assert t2["kind"] == "needs_confirmation"
        assert "viral fever" in t2["action"]["summary"]


def test_direct_execution_without_confirmation_and_manager_bulk_reject(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Verify default direct execution (no Confirm step) for apply, bulk reject all, and HR writes."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            mira_token = issue_employee_token(session, 11)
            sam_token = issue_employee_token(session, 10)
            lee_token = issue_employee_token(session, 20)
            kim_token = issue_employee_token(session, 30)

    mira_h = _auth(mira_token)
    sam_h = _auth(sam_token)
    lee_h = _auth(lee_token)
    kim_h = _auth(kim_token)

    app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2026, 12, 5),
    )
    with TestClient(app) as client:
        # 1. Employee submits 2 requests directly without confirmation
        c_emp = client.post("/v1/agent/conversations", json={}, headers=mira_h).json()["conversation_id"]
        t1 = client.post(
            f"/v1/agent/conversations/{c_emp}/messages",
            json={
                "message": "Apply for sick leave on 2026-12-25 due to fever",
                "client_turn_id": "de1",
            },
            headers=mira_h,
        ).json()
        assert t1["kind"] == "answer"
        assert t1["action"] is None
        assert t1["data"]["action_status"] == "succeeded"
        r1_id = t1["data"]["receipt"]["id"]

        t2 = client.post(
            f"/v1/agent/conversations/{c_emp}/messages",
            json={
                "message": "Apply for annual leave from 2026-12-28 to 2026-12-29",
                "client_turn_id": "de2",
            },
            headers=mira_h,
        ).json()
        assert t2["kind"] == "answer"
        r2_id = t2["data"]["receipt"]["id"]

        # Unrelated manager Lee's request stays untouched
        annual_id = next(
            lt["id"]
            for lt in client.get("/v1/leave-types", headers=lee_h).json()
            if lt["code"] == "annual"
        )
        lee_req = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2026-12-28", "end_date": "2026-12-29"},
            headers=lee_h,
        ).json()["id"]

        # 2. Direct manager Sam asks to "reject the all leaves" -> rejects both of Mira's pending requests immediately
        c_mgr = client.post(
            "/v1/agent/conversations", json={"workspace": "manager"}, headers=sam_h
        ).json()["conversation_id"]
        t_bulk = client.post(
            f"/v1/agent/conversations/{c_mgr}/messages",
            json={"message": "reject the all leaves", "client_turn_id": "bulk1"},
            headers=sam_h,
        ).json()
        assert t_bulk["kind"] == "answer"
        assert t_bulk["action"] is None
        receipt = t_bulk["data"]["receipt"]
        assert receipt["status"] == "REJECTED"
        assert set(receipt["request_ids"]) == {r1_id, r2_id}

        assert client.get(f"/v1/leave-requests/{r1_id}", headers=mira_h).json()["status"] == "REJECTED"
        assert client.get(f"/v1/leave-requests/{r2_id}", headers=mira_h).json()["status"] == "REJECTED"
        assert client.get(f"/v1/leave-requests/{lee_req}", headers=lee_h).json()["status"] == "PENDING"

        # 3. HR write executes directly without confirmation
        c_hr = client.post(
            "/v1/agent/conversations", json={"workspace": "hr"}, headers=kim_h
        ).json()["conversation_id"]
        t_hr = client.post(
            f"/v1/agent/conversations/{c_hr}/messages",
            json={"message": "Add holiday 2027-03-19 Spring Holiday", "client_turn_id": "hr_de1"},
            headers=kim_h,
        ).json()
        assert t_hr["kind"] == "answer"
        assert t_hr["action"] is None
        assert t_hr["data"]["receipt"]["day"] == "2027-03-19"
