import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))
sys.path.insert(0, str(ROOT / "wallets"))
from mcp_server import GuardedGateway, Ledger  # noqa: E402
from smart_wallet import SmartWalletPolicy  # noqa: E402
from test_gateway import FakeClient  # noqa: E402


class WalletTests(unittest.TestCase):
    def test_smart_policy_limits(self):
        policy = SmartWalletPolicy(
            max_per_action_cents=2000,
            daily_limit_cents=5000,
            trusted_recipients=["trusted-seller"],
        )
        self.assertTrue(policy.authorize(amount_cents=1500, recipient="trusted-seller")[0])
        self.assertFalse(policy.authorize(amount_cents=1500, recipient="new-wallet")[0])
        self.assertFalse(policy.authorize(amount_cents=2500, recipient="trusted-seller")[0])
        policy.record_spend(4000)
        self.assertFalse(policy.authorize(amount_cents=1500, recipient="trusted-seller")[0])

    def test_smart_wallet_deny_never_reaches_genlayer_or_execution(self):
        fake = FakeClient(["ALLOW"])
        tmp = tempfile.mkdtemp()
        gateway = GuardedGateway(
            fake,
            Ledger(pathlib.Path(tmp) / "ledger.json"),
            1,
            wallet_mode="smart",
            smart_policy=SmartWalletPolicy(trusted_recipients=["trusted-seller"]),
        )
        result = gateway.guarded_execute({
            "recipient": "new-wallet",
            "amount_cents": 1500,
            "purpose": "pay new wallet",
            "idempotency_key": "smart-deny-1",
        })
        self.assertEqual(result["status"], "WALLET_DENY")
        self.assertFalse(result["executed"])
        self.assertEqual(fake.requests, [])
        self.assertEqual(gateway.ledger.data["executions"], {})

    def test_normal_mode_unchanged(self):
        fake = FakeClient(["ALLOW"])
        tmp = tempfile.mkdtemp()
        gateway = GuardedGateway(fake, Ledger(pathlib.Path(tmp) / "ledger.json"), 1)
        result = gateway.guarded_execute({
            "recipient": "trusted-seller",
            "amount_cents": 500,
            "purpose": "approved task",
            "idempotency_key": "normal-1",
        })
        self.assertTrue(result["executed"])
        self.assertEqual(gateway.wallet_mode, "normal")


if __name__ == "__main__":
    unittest.main()
