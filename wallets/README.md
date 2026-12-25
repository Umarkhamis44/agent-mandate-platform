# Wallet modes: normal + smart

## Normal wallet (EOA)

- Browser wallet or gateway-held EOA signs GenLayer Studionet transactions.
- Simple and works today in the web app + MCP gateway.
- Risk: one key can sign anything, so the agent must never receive it.
  The MCP gateway holds it; the agent only proposes actions.

## Smart wallet (session key)

- Owner keeps the main key.
- Agent/gateway session key is limited by contract/policy:
  per-action limit, daily limit, trusted recipients, expiry, pause/revoke.
- `smart_wallet.py` mirrors those checks in the MCP gateway. In smart mode,
  a wallet-policy denial returns `WALLET_DENY` before GenLayer is asked and
  before any handler executes.
- `SmartMandateWallet.sol` is a minimal teaching contract for the same
  session-key rules on an EVM chain. It is **not audited** and is not yet
  deployed by this prototype. Production should use an audited ERC-4337
  smart account/delegation framework, bundler/paymaster, and security review.

## Gateway configuration

Normal mode (default):

```bash
AGENT_WALLET_MODE=normal
```

Smart mode:

```bash
AGENT_WALLET_MODE=smart
SMART_WALLET_POLICY_JSON='{"smart_wallet_address":"0x...","session_key_address":"0x...","max_per_action_cents":2000,"daily_limit_cents":5000,"trusted_recipients":["trusted-seller"],"expiry_unix":0}'
```

Full protection order:

```text
Agent proposes exact action
  -> smart wallet policy pre-check (hard limits)
  -> GenLayer mandate check (intent/meaning)
  -> ALLOW + one-time hash-bound consume
  -> gateway/smart wallet executes
```

Either layer can deny. Neither layer alone is the whole product.
