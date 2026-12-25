import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "gateway"))
from mcp_server import GuardedGateway, Ledger, action_hash  # noqa: E402


class FakeClient:
    contract = "0xtest"
    address = "0xgateway"
    ephemeral = True

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.requests = []
        self.consumed = []

    def counts(self):
        return {"mandates": 1, "requests": len(self.requests)}

    def read(self, fn, args=None):
        return {"fn": fn, "args": args or []}

    def request_action(self, mandate_id, action_type, recipient, amount, purpose, evidence, digest):
        status = self.statuses.pop(0)
        request = {"status": status, "reason": status, "action_hash": digest}
        self.requests.append(request)
        return {"request_id": len(self.requests), "request": request, "receipt": {"tx": "0x1"}}

    def evaluate(self, request_id):
        request = {"status": self.statuses.pop(0), "reason": "reviewed"}
        return {"request": request, "receipt": {"tx": "0x2"}}

    def consume(self, request_id, digest):
        self.consumed.append((request_id, digest))
        return {"request": {"status": "CONSUMED", "reason": "once"}, "receipt": {"tx": "0x3"}}


class GatewayTests(unittest.TestCase):
    def gateway(self, statuses):
        tmp = tempfile.mkdtemp()
        return GuardedGateway(FakeClient(statuses), Ledger(pathlib.Path(tmp) / "ledger.json"), 1)

    def test_hash_is_canonical(self):
        self.assertEqual(action_hash({"b": 2, "a": 1}), action_hash({"a": 1, "b": 2}))

    def test_deny_never_executes(self):
        gw = self.gateway(["DENY"])
        result = gw.guarded_execute({
            "recipient": "new-wallet", "amount_cents": 1500,
            "purpose": "pay", "idempotency_key": "deny-1",
        })
        self.assertFalse(result["executed"])
        self.assertEqual(gw.ledger.data["executions"], {})

    def test_review_allow_consumes_then_executes_once(self):
        gw = self.gateway(["NEEDS_REVIEW", "ALLOW"])
        args = {
            "recipient": "trusted-seller", "amount_cents": 1500,
            "purpose": "approved task", "idempotency_key": "allow-1",
        }
        result = gw.guarded_execute(args)
        self.assertTrue(result["executed"])
        duplicate = gw.guarded_execute(args)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(len(gw.ledger.data["executions"]), 1)

    def test_idempotency_key_reuse_with_different_action_denied(self):
        gw = self.gateway(["ALLOW"])
        gw.guarded_execute({
            "recipient": "trusted-seller", "amount_cents": 500,
            "purpose": "approved task", "idempotency_key": "same-key",
        })
        result = gw.guarded_execute({
            "recipient": "trusted-seller", "amount_cents": 900,
            "purpose": "different task", "idempotency_key": "same-key",
        })
        self.assertFalse(result["executed"])
        self.assertEqual(result["status"], "DENY")


if __name__ == "__main__":
    unittest.main()
