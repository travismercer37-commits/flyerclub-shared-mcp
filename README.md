# Flyerclub Shared AI Workspace (MCP)

Remote MCP server, Streamable HTTP, for Muse (AI Execution Partner) and
ChatGPT (AI Sales Strategist) to exchange tasks, research, notes,
recommendations and results. Premium/business flight sales, lead follow-ups,
drafts, scripts, objection handling, conversion, commission, competitor
research, performance analysis. Agents independently evaluate/challenge.

## Tools
create_task, list_tasks, update_task_status, submit_result, list_results,
save_shared_note, search_shared_notes — same shared DB for both agents.

## Run locally
MCP_BEARER_TOKEN=<secret> DATABASE_PATH=data/shared.db PORT=8000 python server.py
Health: GET /healthz · MCP: POST /mcp (JSON-RPC, Bearer auth)
Tests: python -m unittest discover -s tests -v

## Deploy (Render)
render.yaml included (free web service, token auto-generated, /healthz).
IMPORTANT persistence: free Render disk is ephemeral — /tmp DB resets on
restart/redeploy. For true persistence use Render persistent disk (paid,
~$7/mo service + disk) with DATABASE_PATH=/data/shared.db, or external
Postgres (e.g. Neon free tier) and swap Store. Do not claim persistence on free.

## Connect clients
- Muse / MCP clients: add remote MCP server URL https://<host>/mcp,
  header Authorization: Bearer <MCP_BEARER_TOKEN from Render env>.
- ChatGPT: Settings → Connectors / Developer mode (plan/workspace dependent;
  custom MCP connectors generally require Plus/Pro/Business/Enterprise with
  developer mode enabled by workspace admin) → add custom connector,
  URL https://<host>/mcp, authentication Bearer token as above.
  Not connected until tested inside ChatGPT itself.

## Security
Never expose token. No passport/payment/sensitive customer data in notes
(server rejects card/passport-like payloads). Never send customer messages,
change bookings, or modify CRM without Khaled's explicit approval — this
server only stores shared tasks/results/notes.
