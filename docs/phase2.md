# Phase 2 — Mock agents and registry

The mock services share `POST /agent/execute` and `GET /health`. Each service validates its action-specific request and returns the typed common response envelope. Planner, Dispatcher and the optional Yard mock read the synthetic working database.

## Run locally

Install dependencies with `python -m pip install -e ".[dev]"`, then generate the working database with `python -m data.prepare_data`. The generator refuses to overwrite an existing output.

Start each service in a separate PowerShell terminal from the repository root.

```powershell
$env:AGENT_KIND = "planner"
python -m uvicorn agents.service:app --port 8001
```

```powershell
$env:AGENT_KIND = "dispatcher"
python -m uvicorn agents.service:app --port 8002
```

Use `AGENT_KIND=yard` for the optional Yard service. Set `SYNTHETIC_DB` to override the default `data/synthetic.db` path and `AGENT_ID` to override the service identity. Each service exposes its OpenAPI schema at `/docs`.

## Registry and client

`config/agents.toml` maps capabilities to actions, endpoints and individual timeout values. Its service names are intended for the later Compose deployment. For local calls, use a copy with endpoints pointing to `http://localhost:8001/agent/execute` and `http://localhost:8002/agent/execute`.

The asynchronous client validates the action contract and response correlation. Timeouts, transport errors and HTTP 502/503/504 receive one retry. Other HTTP errors, invalid responses and `not_found` do not retry. Each attempt records its duration, retry flag, timeout flag, HTTP status and error for later audit integration.

To register the Yard mock, append an entry to the registry configuration and start its service at the configured endpoint.

```toml
[[agents]]
id = "yard"
version = "0.1-mock"
endpoint = "http://localhost:8003/agent/execute"
timeout_seconds = 2.0
max_retries = 1
[agents.capabilities]
yard_status = "get_yard_status"
```

The Yard action schema is already registered in `app/action_contracts.py`. New action types require an action schema entry. Adding the Yard instance requires no change to the client or registry logic.

Run `python -m pytest` for the full test suite. Orchestration routing, durable audit storage and Compose deployment remain later phases.
