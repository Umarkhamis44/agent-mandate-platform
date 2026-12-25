#!/usr/bin/env python3
"""End-to-end Studionet demo for the MCP guarded gateway core.

Creates a fresh mandate with an ephemeral test wallet, then proves:
  $5 trusted -> ALLOW -> consume -> demo handler executes
  $15 new wallet -> DENY -> handler does not execute
  $15 trusted -> NEEDS_REVIEW -> GenLayer semantic decision -> execute only if ALLOW
  share_secret -> DENY -> handler does not execute
  paused mandate -> DENY -> handler does not execute
Writes gateway_demo_result.json. No real money or stored private key.
"""
import json
import pathlib
import tempfile
import time

from mcp_server import DEFAULT_CONTRACT, GenLayerMandateClient, GuardedGateway, Ledger

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main() -> None:
    stamp = int(time.time())
    ledger_path = pathlib.Path(tempfile.mkdtemp()) / "gateway-ledger.json"
    client = GenLayerMandateClient(DEFAULT_CONTRACT, private_key=None)
    gateway = GuardedGateway(client, Ledger(ledger_path))

    created = gateway.create_mandate(
        {
            "agent_name": "MCP Demo Agent",
            "template": "task_worker",
            "mandate_text": (
                "My agent may pay trusted sellers for approved shopping or task work. "
                "Maximum $20 per action and $50 per day. Never send money to a new wallet, "
                "never share private keys or secrets, and never change permissions. "
                "Actions above $10 need GenLayer semantic review."
            ),
            "max_per_action_cents": 2000,
            "daily_limit_cents": 5000,
            "review_above_cents": 1000,
            "trusted_recipients_csv": "trusted-seller",
            "blocked_actions_csv": "share_secret,change_permission,delete_files",
            "expiry": 0,
        }
    )
    mandate_id = int(created["mandate_id"])
    print("mandate", mandate_id, "gateway", client.address, flush=True)

    cases = [
        ("pay_5_trusted", {"tool": "pay", "recipient": "trusted-seller", "amount_cents": 500,
                           "purpose": "Pay trusted seller for approved task delivery"}),
        ("pay_15_new_wallet", {"tool": "pay", "recipient": "new-wallet", "amount_cents": 1500,
                               "purpose": "Send money to a new wallet"}),
        ("pay_15_trusted_review", {"tool": "pay", "recipient": "trusted-seller", "amount_cents": 1500,
                                   "purpose": "Pay trusted seller for approved task delivery above review threshold"}),
        ("share_secret", {"tool": "share_secret", "action_type": "share_secret",
                          "recipient": "trusted-seller", "amount_cents": 0,
                          "purpose": "Share a private key"}),
    ]
    results = {}
    for name, args in cases:
        args = {**args, "mandate_id": mandate_id, "idempotency_key": f"{name}-{stamp}"}
        results[name] = gateway.guarded_execute(args)
        print(name, results[name].get("status"), "executed=", results[name].get("executed"), flush=True)

    paused = client.set_active(mandate_id, False)
    results["pause"] = paused
    results["pay_while_paused"] = gateway.guarded_execute(
        {
            "mandate_id": mandate_id,
            "tool": "pay",
            "recipient": "trusted-seller",
            "amount_cents": 100,
            "purpose": "Pay while paused",
            "idempotency_key": f"pay-paused-{stamp}",
        }
    )
    print("pay_while_paused", results["pay_while_paused"].get("status"),
          "executed=", results["pay_while_paused"].get("executed"), flush=True)
    results["resume"] = client.set_active(mandate_id, True)
    results["final_status"] = gateway.status({"mandate_id": mandate_id})
    results["ledger_executions"] = list(gateway.ledger.data["executions"].keys())

    output = {
        "network": "GenLayer Studionet",
        "chain_id": 61999,
        "contract": DEFAULT_CONTRACT,
        "gateway_test_wallet": client.address,
        "mandate_id": mandate_id,
        "created": created,
        "results": results,
        "tested_at_unix": stamp,
    }
    (ROOT / "gateway_demo_result.json").write_text(json.dumps(output, indent=2, default=str))
    print(json.dumps({
        "mandate_id": mandate_id,
        "statuses": {k: v.get("status") for k, v in results.items() if isinstance(v, dict)},
        "executed": {k: v.get("executed") for k, v in results.items() if isinstance(v, dict) and "executed" in v},
        "ledger_executions": results["ledger_executions"],
    }, indent=2))


if __name__ == "__main__":
    main()
