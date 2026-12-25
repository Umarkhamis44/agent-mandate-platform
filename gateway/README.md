# MCP Guarded Gateway — Agent Mandate prototype

The agent talks to MCP tools only. This gateway holds the Studionet wallet
(and, in production, downstream API credentials) inside its own process.
The agent never receives those secrets.

For every `guarded_execute` call the gateway:

1. Canonicalises the exact action JSON and hashes it with SHA-256.
2. Calls `request_action` on the GenLayer Studionet mandate contract.
3. If `NEEDS_REVIEW`, calls `evaluate_action` for GenLayer semantic review.
4. Runs the downstream handler **only** if the result is `ALLOW` and
   `consume_approval(request_id, exact_hash)` returns `CONSUMED`.
5. Records the execution in a local idempotency ledger, so a retry with the
   same `idempotency_key` cannot execute twice, and reusing that key for a
   different action is denied.

`DENY` and `ASK_HUMAN` never execute.

## Tools

- `mandate_status` — contract counts, mandate/request readback
- `mandate_create` — create a mandate (gateway wallet is owner; agent defaults to gateway wallet)
- `guarded_execute` — propose pay/tool action; executes demo handler only after approval
- `mandate_pause` / `mandate_resume` — owner kill switch

## Run (Studionet test wallet, no stored key)

```bash
cd ~/workspace/agent-mandate-prototype/gateway
~/workspace/goals/genlayer-portal-tasks-with-agent-profile-2/hidden_files/venv/bin/python mcp_server.py
```

Without `AGENT_MANDATE_PRIVATE_KEY`, the gateway creates an ephemeral
Studionet test wallet in memory and sim-funds it. That is for testing only:
mandates created by that wallet cannot be owner-controlled after restart.

## Environment

```bash
AGENT_MANDATE_CONTRACT=0x92B79762a170cFeF354b786eDDeA927d719E8AC0
AGENT_MANDATE_ID=1
AGENT_MANDATE_LEDGER=./gateway-ledger.json
# AGENT_MANDATE_PRIVATE_KEY=...   # environment/secret manager only, never chat/tool args
```

## MCP client config example

```json
{
  "mcpServers": {
    "agent-mandate-gateway": {
      "command": "/path/to/genlayer-venv/bin/python",
      "args": ["/path/to/agent-mandate-prototype/gateway/mcp_server.py"],
      "env": {
        "AGENT_MANDATE_CONTRACT": "0x92B79762a170cFeF354b786eDDeA927d719E8AC0",
        "AGENT_MANDATE_LEDGER": "/path/to/gateway-ledger.json"
      }
    }
  }
}
```

## Demo + tests

```bash
cd ~/workspace/agent-mandate-prototype
python3 -m unittest tests/test_gateway.py
cd gateway
~/workspace/goals/genlayer-portal-tasks-with-agent-profile-2/hidden_files/venv/bin/python demo_studionet.py
```

Downstream handlers in this prototype are local demo ledger/outbox handlers.
Production must replace them with credential-holding handlers (payments,
APIs, posting) inside the gateway, plus smart-account delegation for money,
auth/rate limits, encrypted mandate storage, and an audit. Not mainnet.
