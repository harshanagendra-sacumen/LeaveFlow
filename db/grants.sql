GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    employees, api_tokens, leave_types, holidays,
    leave_requests, request_workdays, balances TO lf_api;
GRANT SELECT, INSERT, UPDATE ON TABLE
    agent_conversations, agent_actions, agent_audit_events TO lf_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lf_api;
GRANT SELECT ON TABLE alembic_version TO lf_api;
