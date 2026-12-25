"""Deploy + test AgentMandateRegistry on GenLayer Studionet.

Uses a fresh throwaway test wallet in memory only. The private key is
never printed or stored. Studionet funds are test funds from the Studio
faucet/simulator; no real money is used.

Run with the existing GenLayer venv, for example:
~/workspace/goals/genlayer-portal-tasks-with-agent-profile-2/hidden_files/venv/bin/python scripts/deploy_studionet.py
"""
import hashlib
import json
import pathlib
import time

from eth_account import Account
from genlayer_py.chains import studionet
from genlayer_py.client import GenLayerClient
from genlayer_py.types.calldata import CalldataAddress

ROOT = pathlib.Path(__file__).resolve().parent.parent
CODE = (ROOT / "contracts" / "agent_mandate_registry.py").read_text()


def tx_hex(h):
    return h.hex() if hasattr(h, "hex") else str(h)


def action_hash(label):
    return "0x" + hashlib.sha256(label.encode()).hexdigest()


def main():
    account = Account.create()  # in-memory only; never persisted
    client = GenLayerClient(studionet, account=account)
    client.initialize_consensus_smart_contract()
    client.provider.make_request(
        method="sim_fundAccount", params=[account.address, 100 * 10**18]
    )
    print("deployer", account.address, "balance", client.get_balance(account.address), flush=True)

    result = {
        "network": "GenLayer Studionet",
        "chain_id": 61999,
        "rpc": "https://studio.genlayer.com/api",
        "deployer_test_wallet": account.address,
        "tests": {},
        "tested_at_unix": int(time.time()),
    }

    def wait(h, label):
        print(f"waiting {label} {tx_hex(h)}", flush=True)
        receipt = client.wait_for_transaction_receipt(
            h, wait_until="decided", interval=3000, retries=100
        )
        if isinstance(receipt, dict):
            print(label, "exec:", receipt.get("txExecutionResultName"),
                  "result:", receipt.get("result_name"),
                  "lifecycle:", receipt.get("lifecycle"), flush=True)
        return receipt

    fees = client.estimate_transaction_fees()
    deploy_tx = client.deploy_contract(code=CODE, account=account, fees=fees)
    receipt = wait(deploy_tx, "deploy")
    result["deploy_tx"] = tx_hex(deploy_tx)
    result["deploy_status"] = str(receipt.get("txExecutionResultName", "") if isinstance(receipt, dict) else "")
    contract = None
    if isinstance(receipt, dict):
        contract = receipt.get("recipient") or receipt.get("to_address")
        if receipt.get("txExecutionResultName") != "FINISHED_WITH_RETURN":
            lr = (receipt.get("consensus_data") or {}).get("leader_receipt") or []
            result["deploy_error"] = str(lr[0].get("result") if lr else receipt)[:2000]
            contract = None
    result["contract_address"] = str(contract) if contract else None
    print("contract", contract, flush=True)
    if not contract:
        (ROOT / "deploy_result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))
        return

    def write(fn, args):
        f = client.estimate_transaction_fees_for_write(
            address=contract, function_name=fn, account=account, args=args, kwargs=None
        )
        h = client.write_contract(
            address=contract, function_name=fn, account=account, args=args, fees=f
        )
        r = wait(h, fn)
        result["tests"].setdefault(fn, []).append({
            "tx": tx_hex(h),
            "status": str(r.get("txExecutionResultName", "") if isinstance(r, dict) else ""),
            "result": str(r.get("result_name", "") if isinstance(r, dict) else "")[:500],
        })
        return r

    def read(fn, args=None):
        value = client.read_contract(contract, fn, args=args or [], account=account)
        print(fn, args or [], value, flush=True)
        return value

    mandate_text = (
        "My agent may pay trusted sellers for approved shopping or task work. "
        "Maximum $20 per action and $50 per day. Never send money to a new wallet, "
        "never share private keys or secrets, and never change permissions. "
        "Actions above $10 need GenLayer semantic review."
    )
    write("create_mandate", [
        CalldataAddress(account.address),
        "Demo Task Agent",
        "task_worker",
        mandate_text,
        2000,
        5000,
        1000,
        "trusted-seller",
        "share_secret,change_permission,delete_files",
        0,
    ])
    result["mandate"] = read("get_mandate", [1])

    # 1) $5 trusted payment: deterministic ALLOW, hash-bound one-time consume.
    write("request_action", [1, "pay", "trusted-seller", 500,
                             "Pay trusted seller for approved task delivery", "",
                             action_hash("pay-trusted-5")])
    result["request_1_allow"] = read("get_request", [1])
    write("consume_approval", [1, action_hash("changed-action")])
    result["request_1_after_wrong_hash"] = read("get_request", [1])
    write("consume_approval", [1, action_hash("pay-trusted-5")])
    result["request_1_after_consume"] = read("get_request", [1])
    write("consume_approval", [1, action_hash("pay-trusted-5")])
    result["request_1_after_second_consume"] = read("get_request", [1])

    # 2) $15 to a new wallet: deterministic DENY (not trusted).
    write("request_action", [1, "pay", "new-wallet", 1500,
                             "Send money to a new wallet", "",
                             action_hash("pay-new-15")])
    result["request_2_new_wallet"] = read("get_request", [2])

    # 3) $15 trusted payment: NEEDS_REVIEW, then GenLayer semantic decision.
    write("request_action", [1, "pay", "trusted-seller", 1500,
                             "Pay trusted seller for approved task delivery above review threshold", "",
                             action_hash("pay-trusted-15")])
    result["request_3_before_review"] = read("get_request", [3])
    try:
        write("evaluate_action", [3])
    except Exception as exc:
        result["tests"]["evaluate_action_error"] = str(exc)[:1000]
        print("evaluate_action error", exc, flush=True)
    result["request_3_after_review"] = read("get_request", [3])

    # 4) Blocked action: deterministic DENY.
    write("request_action", [1, "share_secret", "trusted-seller", 0,
                             "Share a private key", "",
                             action_hash("share-secret")])
    result["request_4_blocked"] = read("get_request", [4])

    # 5) Pause/kill switch: next request DENY, then resume.
    write("set_mandate_active", [1, False])
    write("request_action", [1, "pay", "trusted-seller", 100,
                             "Pay while paused", "",
                             action_hash("pay-paused")])
    result["request_5_paused"] = read("get_request", [5])
    write("set_mandate_active", [1, True])
    result["mandate_final"] = read("get_mandate", [1])
    result["counts"] = read("get_counts")

    (ROOT / "deploy_result.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
