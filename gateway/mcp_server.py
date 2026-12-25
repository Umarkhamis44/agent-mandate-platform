#!/usr/bin/env python3
"""MCP guarded gateway for the Agent Mandate Registry (Studionet prototype).

Security model
--------------
The agent only sees MCP tools. It never receives the gateway wallet key or
any downstream credential. For every guarded action this process:
  1. canonicalises the exact action and hashes it (SHA-256),
  2. asks the GenLayer mandate contract to request/evaluate it,
  3. executes the local tool handler ONLY after the contract returns ALLOW
     and consume_approval(exact_hash) succeeds exactly once,
  4. records the outcome in a local idempotency ledger.

DENY / ASK_HUMAN / NEEDS_REVIEW-without-ALLOW never execute.

Configuration is environment-only (never MCP tool arguments):
  AGENT_MANDATE_CONTRACT     contract address (default: deployed prototype)
  AGENT_MANDATE_PRIVATE_KEY  gateway/owner/agent testnet key (optional;
                             if absent an ephemeral Studionet test wallet
                             is created in memory and sim-funded)
  AGENT_MANDATE_ID           default mandate id (optional)
  AGENT_MANDATE_LEDGER       ledger JSON path (default ./gateway-ledger.json)

This prototype's downstream handlers are local demo handlers (mock payment
ledger / outbox). Production handlers must hold real credentials inside this
gateway process and must not expose them to the agent.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import threading
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "wallets"))
from smart_wallet import SmartWalletPolicy  # noqa: E402

DEFAULT_CONTRACT = "0x92B79762a170cFeF354b786eDDeA927d719E8AC0"
SERVER_NAME = "agent-mandate-gateway"
SERVER_VERSION = "0.1.0"


def log(*args: typing.Any) -> None:
    print("[agent-mandate-gateway]", *args, file=sys.stderr, flush=True)


def canonical_action(action: dict[str, typing.Any]) -> str:
    return json.dumps(action, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def action_hash(action: dict[str, typing.Any]) -> str:
    return "0x" + hashlib.sha256(canonical_action(action).encode("utf-8")).hexdigest()


class Ledger:
    """Small JSON idempotency/execution ledger (demo handlers only)."""

    def __init__(self, path: str | pathlib.Path):
        self.path = pathlib.Path(path)
        self.lock = threading.Lock()
        self.data: dict[str, typing.Any] = {"executions": {}, "outbox": []}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text())
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except Exception as exc:  # corrupt ledger must not silently execute
                raise RuntimeError(f"ledger is unreadable: {exc}") from exc

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True))
        tmp.replace(self.path)

    def get_execution(self, key: str) -> dict[str, typing.Any] | None:
        with self.lock:
            value = self.data["executions"].get(key)
            return dict(value) if isinstance(value, dict) else None

    def record_execution(self, key: str, record: dict[str, typing.Any]) -> dict[str, typing.Any]:
        with self.lock:
            existing = self.data["executions"].get(key)
            if existing:
                return dict(existing)
            self.data["executions"][key] = record
            self.data["outbox"].append(record)
            self.save()
            return dict(record)


class GenLayerMandateClient:
    """Thin adapter over genlayer-py for the deployed registry contract."""

    def __init__(self, contract: str, private_key: str | None = None):
        try:
            from eth_account import Account
            from genlayer_py.chains import studionet
            from genlayer_py.client import GenLayerClient
            from genlayer_py.types.calldata import CalldataAddress
        except Exception as exc:
            raise RuntimeError(
                "genlayer-py/eth-account not installed; run with the GenLayer venv "
                "or pip install genlayer-py eth-account"
            ) from exc
        self._CalldataAddress = CalldataAddress
        self.contract = contract
        self.account = Account.from_key(private_key) if private_key else Account.create()
        self.ephemeral = private_key is None
        self.client = GenLayerClient(studionet, account=self.account)
        self.client.initialize_consensus_smart_contract()
        if self.ephemeral:
            # Studionet simulator funding for the throwaway test wallet only.
            self.client.provider.make_request(
                method="sim_fundAccount", params=[self.account.address, 100 * 10**18]
            )
            log("ephemeral Studionet test wallet", self.account.address)

    @property
    def address(self) -> str:
        return self.account.address

    def read(self, function_name: str, args: list[typing.Any] | None = None) -> typing.Any:
        return self.client.read_contract(
            self.contract, function_name, args=args or [], account=self.account
        )

    def write(self, function_name: str, args: list[typing.Any]) -> dict[str, typing.Any]:
        fees = self.client.estimate_transaction_fees_for_write(
            address=self.contract,
            function_name=function_name,
            account=self.account,
            args=args,
            kwargs=None,
        )
        tx = self.client.write_contract(
            address=self.contract,
            function_name=function_name,
            account=self.account,
            args=args,
            fees=fees,
        )
        receipt = self.client.wait_for_transaction_receipt(
            tx, wait_until="decided", interval=3000, retries=100
        )
        tx_hex = tx.hex() if hasattr(tx, "hex") else str(tx)
        status = receipt.get("txExecutionResultName") if isinstance(receipt, dict) else None
        if status != "FINISHED_WITH_RETURN":
            raise RuntimeError(f"{function_name} failed on Studionet: {status} tx={tx_hex}")
        return {"tx": tx_hex, "status": status, "result": receipt.get("result_name")}

    def counts(self) -> dict[str, typing.Any]:
        value = self.read("get_counts")
        return dict(value) if isinstance(value, dict) else {"raw": value}

    def create_mandate(self, args: dict[str, typing.Any]) -> dict[str, typing.Any]:
        before = int(self.counts().get("mandates", 0))
        agent = str(args.get("agent_address") or self.address)
        receipt = self.write(
            "create_mandate",
            [
                self._CalldataAddress(agent),
                str(args["agent_name"])[:120],
                str(args.get("template") or "custom")[:80],
                str(args["mandate_text"])[:2000],
                int(args["max_per_action_cents"]),
                int(args["daily_limit_cents"]),
                int(args["review_above_cents"]),
                str(args.get("trusted_recipients_csv") or "").lower(),
                str(args.get("blocked_actions_csv") or "").lower(),
                int(args.get("expiry") or 0),
            ],
        )
        after = int(self.counts().get("mandates", 0))
        mandate_id = after if after > before else before + 1
        mandate = self.read("get_mandate", [mandate_id])
        return {"mandate_id": mandate_id, "mandate": mandate, "receipt": receipt}

    def request_action(
        self,
        mandate_id: int,
        action_type: str,
        recipient: str,
        amount_cents: int,
        purpose: str,
        evidence_url: str,
        digest: str,
    ) -> dict[str, typing.Any]:
        before = int(self.counts().get("requests", 0))
        receipt = self.write(
            "request_action",
            [mandate_id, action_type, recipient, amount_cents, purpose, evidence_url, digest],
        )
        after = int(self.counts().get("requests", 0))
        request_id = after if after > before else before + 1
        request = self.read("get_request", [request_id])
        if not isinstance(request, dict) or request.get("action_hash") != digest:
            raise RuntimeError("request readback did not match the submitted action hash")
        return {"request_id": request_id, "request": request, "receipt": receipt}

    def evaluate(self, request_id: int) -> dict[str, typing.Any]:
        receipt = self.write("evaluate_action", [request_id])
        return {"request": self.read("get_request", [request_id]), "receipt": receipt}

    def consume(self, request_id: int, digest: str) -> dict[str, typing.Any]:
        receipt = self.write("consume_approval", [request_id, digest])
        return {"request": self.read("get_request", [request_id]), "receipt": receipt}

    def set_active(self, mandate_id: int, active: bool) -> dict[str, typing.Any]:
        receipt = self.write("set_mandate_active", [mandate_id, bool(active)])
        return {"mandate": self.read("get_mandate", [mandate_id]), "receipt": receipt}


class GuardedGateway:
    def __init__(
        self,
        client: typing.Any,
        ledger: Ledger,
        default_mandate_id: int | None = None,
        wallet_mode: str = "normal",
        smart_policy: SmartWalletPolicy | None = None,
    ):
        self.client = client
        self.ledger = ledger
        self.default_mandate_id = default_mandate_id
        self.wallet_mode = wallet_mode if wallet_mode in ("normal", "smart") else "normal"
        self.smart_policy = smart_policy or SmartWalletPolicy()

    def _mandate_id(self, args: dict[str, typing.Any]) -> int:
        value = args.get("mandate_id", self.default_mandate_id)
        if value is None:
            raise ValueError("mandate_id required (or set AGENT_MANDATE_ID)")
        return int(value)

    def status(self, args: dict[str, typing.Any]) -> dict[str, typing.Any]:
        result: dict[str, typing.Any] = {
            "contract": getattr(self.client, "contract", DEFAULT_CONTRACT),
            "gateway_address": getattr(self.client, "address", None),
            "ephemeral_test_wallet": bool(getattr(self.client, "ephemeral", False)),
            "counts": self.client.counts(),
            "wallet_mode": self.wallet_mode,
            "smart_wallet_policy": self.smart_policy.summary() if self.wallet_mode == "smart" else None,
        }
        mandate_id = args.get("mandate_id", self.default_mandate_id)
        if mandate_id is not None:
            result["mandate"] = self.client.read("get_mandate", [int(mandate_id)])
        if args.get("request_id") is not None:
            result["request"] = self.client.read("get_request", [int(args["request_id"])])
        return result

    def create_mandate(self, args: dict[str, typing.Any]) -> dict[str, typing.Any]:
        result = self.client.create_mandate(args)
        self.default_mandate_id = int(result["mandate_id"])
        return result

    def guarded_execute(self, args: dict[str, typing.Any]) -> dict[str, typing.Any]:
        mandate_id = self._mandate_id(args)
        tool = str(args.get("tool") or "pay").strip().lower()
        action_type = str(args.get("action_type") or tool).strip().lower()
        recipient = str(args.get("recipient") or "").strip().lower()
        amount_cents = int(args.get("amount_cents") or 0)
        purpose = str(args.get("purpose") or "").strip()
        evidence_url = str(args.get("evidence_url") or "").strip()
        payload = args.get("payload") if isinstance(args.get("payload"), dict) else {}
        idempotency_key = str(args.get("idempotency_key") or "").strip()
        if not purpose:
            raise ValueError("purpose required")
        if amount_cents < 0:
            raise ValueError("amount_cents cannot be negative")
        if not idempotency_key:
            raise ValueError("idempotency_key required so retries cannot execute twice")

        action = {
            "mandate_id": mandate_id,
            "tool": tool,
            "action_type": action_type,
            "recipient": recipient,
            "amount_cents": amount_cents,
            "purpose": purpose,
            "evidence_url": evidence_url,
            "payload": payload,
            "idempotency_key": idempotency_key,
        }
        digest = action_hash(action)

        existing = self.ledger.get_execution(idempotency_key)
        if existing:
            if existing.get("action_hash") != digest:
                return {
                    "executed": False,
                    "status": "DENY",
                    "reason": "idempotency_key already used for a different action",
                    "action_hash": digest,
                }
            return {"executed": True, "status": "CONSUMED", "duplicate": True, **existing}

        if self.wallet_mode == "smart" and amount_cents > 0:
            allowed, wallet_reason = self.smart_policy.authorize(
                amount_cents=amount_cents, recipient=recipient
            )
            if not allowed:
                return {
                    "executed": False,
                    "status": "WALLET_DENY",
                    "reason": wallet_reason,
                    "action_hash": digest,
                    "wallet_mode": self.wallet_mode,
                }

        submitted = self.client.request_action(
            mandate_id, action_type, recipient, amount_cents, purpose, evidence_url, digest
        )
        request_id = int(submitted["request_id"])
        request = submitted["request"]
        receipts = {"request_action": submitted["receipt"]}

        if request.get("status") == "NEEDS_REVIEW":
            evaluated = self.client.evaluate(request_id)
            request = evaluated["request"]
            receipts["evaluate_action"] = evaluated["receipt"]

        status = str(request.get("status") or "")
        if status != "ALLOW":
            return {
                "executed": False,
                "status": status,
                "reason": request.get("reason"),
                "request_id": request_id,
                "action_hash": digest,
                "receipts": receipts,
            }

        consumed = self.client.consume(request_id, digest)
        request = consumed["request"]
        receipts["consume_approval"] = consumed["receipt"]
        if request.get("status") != "CONSUMED":
            return {
                "executed": False,
                "status": str(request.get("status") or "DENY"),
                "reason": request.get("reason") or "approval was not consumed; handler not run",
                "request_id": request_id,
                "action_hash": digest,
                "receipts": receipts,
            }

        # Downstream handler runs only here, after one-time approval consumption.
        record = {
            "idempotency_key": idempotency_key,
            "action_hash": digest,
            "mandate_id": mandate_id,
            "request_id": request_id,
            "tool": tool,
            "action_type": action_type,
            "recipient": recipient,
            "amount_cents": amount_cents,
            "purpose": purpose,
            "payload": payload,
            "executed_at_unix": int(time.time()),
            "handler": "local_demo_ledger",
            "receipts": receipts,
        }
        if self.wallet_mode == "smart" and amount_cents > 0:
            self.smart_policy.record_spend(amount_cents)
        saved = self.ledger.record_execution(idempotency_key, record)
        return {"executed": True, "status": "CONSUMED", **saved}


TOOLS: list[dict[str, typing.Any]] = [
    {
        "name": "mandate_status",
        "description": "Read Studionet contract counts and optional mandate/request state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mandate_id": {"type": "integer"},
                "request_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "mandate_create",
        "description": "Create a no-code mandate on the Studionet registry. Gateway wallet becomes owner; agent defaults to gateway wallet.",
        "inputSchema": {
            "type": "object",
            "required": [
                "agent_name",
                "mandate_text",
                "max_per_action_cents",
                "daily_limit_cents",
                "review_above_cents",
            ],
            "properties": {
                "agent_address": {"type": "string"},
                "agent_name": {"type": "string"},
                "template": {"type": "string"},
                "mandate_text": {"type": "string"},
                "max_per_action_cents": {"type": "integer"},
                "daily_limit_cents": {"type": "integer"},
                "review_above_cents": {"type": "integer"},
                "trusted_recipients_csv": {"type": "string"},
                "blocked_actions_csv": {"type": "string"},
                "expiry": {"type": "integer"},
            },
        },
    },
    {
        "name": "guarded_execute",
        "description": "Propose an action. Gateway asks GenLayer first and runs the demo handler only after ALLOW + one-time hash-bound consume. DENY/ASK_HUMAN never execute.",
        "inputSchema": {
            "type": "object",
            "required": ["purpose", "idempotency_key"],
            "properties": {
                "mandate_id": {"type": "integer"},
                "tool": {"type": "string", "description": "pay, create_task, post_update, or custom label"},
                "action_type": {"type": "string"},
                "recipient": {"type": "string"},
                "amount_cents": {"type": "integer"},
                "purpose": {"type": "string"},
                "evidence_url": {"type": "string"},
                "payload": {"type": "object"},
                "idempotency_key": {"type": "string"},
            },
        },
    },
    {
        "name": "mandate_pause",
        "description": "Owner kill switch: pause a mandate on Studionet.",
        "inputSchema": {
            "type": "object",
            "required": ["mandate_id"],
            "properties": {"mandate_id": {"type": "integer"}},
        },
    },
    {
        "name": "mandate_resume",
        "description": "Resume a paused mandate on Studionet (owner only).",
        "inputSchema": {
            "type": "object",
            "required": ["mandate_id"],
            "properties": {"mandate_id": {"type": "integer"}},
        },
    },
]


def build_gateway() -> GuardedGateway:
    contract = os.environ.get("AGENT_MANDATE_CONTRACT", DEFAULT_CONTRACT)
    private_key = os.environ.get("AGENT_MANDATE_PRIVATE_KEY") or None
    mandate_env = os.environ.get("AGENT_MANDATE_ID")
    ledger_path = os.environ.get("AGENT_MANDATE_LEDGER", "./gateway-ledger.json")
    client = GenLayerMandateClient(contract, private_key)
    wallet_mode = os.environ.get("AGENT_WALLET_MODE", "normal").strip().lower()
    policy = SmartWalletPolicy()
    policy_json = os.environ.get("SMART_WALLET_POLICY_JSON")
    if policy_json:
        policy = SmartWalletPolicy.from_dict(json.loads(policy_json))
    return GuardedGateway(
        client,
        Ledger(ledger_path),
        int(mandate_env) if mandate_env else None,
        wallet_mode=wallet_mode,
        smart_policy=policy,
    )


def call_tool(gateway: GuardedGateway, name: str, args: dict[str, typing.Any]) -> dict[str, typing.Any]:
    if name == "mandate_status":
        return gateway.status(args)
    if name == "mandate_create":
        return gateway.create_mandate(args)
    if name == "guarded_execute":
        return gateway.guarded_execute(args)
    if name == "mandate_pause":
        return gateway.client.set_active(int(args["mandate_id"]), False)
    if name == "mandate_resume":
        return gateway.client.set_active(int(args["mandate_id"]), True)
    raise ValueError(f"unknown tool: {name}")


def serve_stdio(gateway: GuardedGateway) -> None:
    """Minimal MCP stdio server (newline-delimited JSON-RPC 2.0)."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except Exception:
            continue
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        def reply(result: typing.Any) -> None:
            if msg_id is not None:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
                sys.stdout.flush()

        def reply_error(code: int, text: str) -> None:
            if msg_id is not None:
                sys.stdout.write(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}
                    )
                    + "\n"
                )
                sys.stdout.flush()

        try:
            if method == "initialize":
                reply(
                    {
                        "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    }
                )
            elif method in ("notifications/initialized", "notifications/cancelled"):
                continue
            elif method == "ping":
                reply({})
            elif method == "tools/list":
                reply({"tools": TOOLS})
            elif method == "tools/call":
                name = str(params.get("name") or "")
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    raise ValueError("tool arguments must be an object")
                result = call_tool(gateway, name, args)
                reply(
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result, indent=2, sort_keys=True, default=str),
                            }
                        ],
                        "isError": False,
                    }
                )
            else:
                reply_error(-32601, f"method not found: {method}")
        except Exception as exc:
            log("tool error", method, exc)
            if method == "tools/call" and msg_id is not None:
                reply(
                    {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    }
                )
            else:
                reply_error(-32000, str(exc))


def main() -> None:
    serve_stdio(build_gateway())


if __name__ == "__main__":
    main()
