# Agent Mandate Registry — testnet prototype

GitHub: https://github.com/Umarkhamis44/agent-mandate-platform
Demo: https://umarkhamis44.github.io/agent-mandate-platform/

A no-code, pump.fun-style factory idea for AI-agent supervision: anyone connects an agent, chooses a template, sets plain-English rules and hard limits, and high-risk actions must be approved before a guarded wallet/tool gateway executes them.

## What is built here

- `contracts/agent_mandate_registry.py` — GenLayer Intelligent Contract prototype.
  - Anyone can create a mandate for a registered agent address.
  - Owner-only rule updates, pause/resume kill switch, mandate versioning.
  - Deterministic pre-checks: active/expiry, blocked action, per-action limit, daily limit, trusted recipient.
  - Higher-value actions that pass hard limits enter `NEEDS_REVIEW`; GenLayer validators judge purpose/evidence against the owner's mandate and return `ALLOW`, `DENY`, or `ASK_HUMAN`.
  - Approvals are bound to an action hash, expire in 15 minutes, and can be consumed once.
  - Holds no funds and executes no external action itself.
- `scripts/deploy_studionet.py` — deploys and tests on GenLayer Studionet with a fresh in-memory throwaway wallet and test funds only. It writes `deploy_result.json` with addresses, transaction hashes, and test states; it never stores a private key.
- Web prototype — no-code mandate builder + demo-agent simulator (separate Muse Space).

## Demo rules

Template: task worker. Max $20/action, $50/day, review above $10, trusted recipient `trusted-seller`, blocked `share_secret`, `change_permission`, `delete_files`.

Expected checks:
1. Pay $5 to trusted seller -> `ALLOW`; wrong hash cannot consume; correct hash consumes once; second consume fails.
2. Pay $15 to new wallet -> `DENY` (not trusted).
3. Pay $15 to trusted seller -> `NEEDS_REVIEW`, then GenLayer semantic decision.
4. Share secret -> `DENY`.
5. Pause mandate -> next payment `DENY`; resume restores owner control.

## Security boundary

Telling an agent to ask first is not enforcement. Production needs a guarded execution path:
- money through smart-account delegation/session-key caveats;
- tools/APIs through an MCP/API gateway that holds credentials;
- gateway requires a valid, unconsumed, hash-bound approval before signing/calling;
- private mandate details encrypted off-chain with hashes/version proofs on-chain where possible.

## Not yet production

No audit, no real funds, no mainnet claim, no bridge/attestation to an external EVM wallet yet, and Studionet behaviour/latency/fees must not be presented as mainnet guarantees.

## Studionet deployment proof (v0.1.1)

- Network: GenLayer Studionet, chain 61999
- Contract: `0x8fBB7764bc5D41C04A1512CC14245d4Ad97eaff1`
- Deploy tx: `0x8abc11e38ac0f931f8452d58bf646a6c98522ddb3cfbcf104afb1ce07d015e99`
- Studio import: https://studio.genlayer.com/?import-contract=0x8fBB7764bc5D41C04A1512CC14245d4Ad97eaff1
- Explorer: https://explorer-studio.genlayer.com/address/0x8fBB7764bc5D41C04A1512CC14245d4Ad97eaff1
- Deployer was a fresh throwaway in-memory test wallet; no real money, key not stored.
- Live tests: $5 trusted `ALLOW` and hash-bound one-time consume; $15 new wallet `DENY`; $15 trusted `NEEDS_REVIEW` then GenLayer semantic `ALLOW`; share secret `DENY`; paused mandate `DENY`; final counts 1 mandate / 5 requests. Full evidence in `deploy_result.json`.

## v0.1.2 live wiring + MCP gateway

- Current Studionet contract: `0x92B79762a170cFeF354b786eDDeA927d719E8AC0`
- Deploy tx: `0x3c2067afe3281b688dbe761e35d635f216dbb530675393e06f9ae5c3d1322d4b`
- Studio import: https://studio.genlayer.com/?import-contract=0x92B79762a170cFeF354b786eDDeA927d719E8AC0
- Explorer: https://explorer-studio.genlayer.com/address/0x92B79762a170cFeF354b786eDDeA927d719E8AC0
- Prompt fix: validator is told it IS the semantic review; exceeding the review threshold alone is not ASK_HUMAN.
- Retest: $5 trusted CONSUMED, $15 new wallet DENY, $15 trusted semantic ALLOW, share-secret DENY, paused DENY.
- Web Space `agent-mandate-testnet-prototype` now has Simulator / Live on Studionet modes, wallet connect/chain switch, live reads/writes, hash-bound consume, pause/resume/update, and MCP connect panel. Live reads verified; wallet-signed write not probe-verified (no wallet in builder probe).
- MCP gateway in `gateway/mcp_server.py`: agent sees tools only; gateway holds wallet, hashes exact action, asks GenLayer, executes demo handler only after ALLOW + one-time consume; DENY/ASK_HUMAN never execute; idempotency ledger prevents double execution. Unit tests 4/4. See `gateway/README.md` and `gateway_demo_result.json`.

## Wallet modes

Both wallet types are supported in the prototype design/code:
- Normal wallet (EOA): browser wallet in web Live mode; gateway-held EOA in MCP gateway. Agent never receives the key.
- Smart wallet (session key): `wallets/smart_wallet.py` policy checks in gateway (`AGENT_WALLET_MODE=smart`) plus minimal `wallets/SmartMandateWallet.sol` teaching contract (not audited/deployed). Smart-policy denial returns `WALLET_DENY` before GenLayer/execution.
See `wallets/README.md`.
