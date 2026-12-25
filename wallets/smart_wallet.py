"""Smart-wallet session-key policy used by the MCP gateway prototype.

Normal wallet mode: one EOA key can sign anything; the gateway must hold it
and the agent must never receive it.

Smart wallet mode: the owner keeps the main key and delegates a limited
session key. This policy mirrors the on-chain checks in
SmartMandateWallet.sol: per-action limit, daily limit, trusted recipients,
expiry, pause/revoke. The gateway pre-checks it before asking GenLayer and
records spend only after GenLayer approval is consumed and execution runs.
"""
from __future__ import annotations

import dataclasses
import time
import typing


@dataclasses.dataclass
class SmartWalletPolicy:
    owner_address: str = ""
    smart_wallet_address: str = ""
    session_key_address: str = ""
    max_per_action_cents: int = 2000
    daily_limit_cents: int = 5000
    trusted_recipients: list[str] = dataclasses.field(default_factory=lambda: ["trusted-seller"])
    expiry_unix: int = 0
    paused: bool = False
    spend_day: int = 0
    spent_cents: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, typing.Any]) -> "SmartWalletPolicy":
        allowed = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def summary(self) -> dict[str, typing.Any]:
        return dataclasses.asdict(self)

    def authorize(
        self, *, amount_cents: int, recipient: str, now_unix: int | None = None
    ) -> tuple[bool, str]:
        now = int(now_unix if now_unix is not None else time.time())
        today = now // 86400
        spent = self.spent_cents if self.spend_day == today else 0
        recipient_clean = recipient.strip().lower()
        trusted = {item.strip().lower() for item in self.trusted_recipients if item.strip()}
        if self.paused:
            return False, "Smart wallet session key is paused or revoked."
        if self.expiry_unix and now >= self.expiry_unix:
            return False, "Smart wallet session key has expired."
        if amount_cents > self.max_per_action_cents:
            return False, "Amount exceeds smart wallet per-action limit."
        if spent + amount_cents > self.daily_limit_cents:
            return False, "Amount would exceed smart wallet daily limit."
        if amount_cents > 0 and recipient_clean not in trusted:
            return False, "Recipient is not trusted by the smart wallet."
        return True, "Smart wallet session-key policy allows this action."

    def record_spend(self, amount_cents: int, now_unix: int | None = None) -> None:
        now = int(now_unix if now_unix is not None else time.time())
        today = now // 86400
        if self.spend_day != today:
            self.spend_day = today
            self.spent_cents = 0
        self.spent_cents += int(amount_cents)
