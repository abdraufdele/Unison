"""Price a completed nine-transaction mock seed simulation using read-only Sepolia fee calls."""
import argparse
import hashlib
import json
from pathlib import Path

import rlp
from web3 import Web3
from web3.exceptions import Web3Exception

from environment import OperatorRpc, checkNetwork, loadConfig, require

ORACLE = Web3.to_checksum_address("0x420000000000000000000000000000000000000f")


# Read a single uint256 fee at the observation block and reject missing or malformed oracle responses.
def readFee(w, block, signature, argType, argument):
    data = Web3.keccak(text=signature)[:4] + w.codec.encode([argType], [argument])
    result = w.eth.call({"to": ORACLE, "data": data}, block_identifier=block)
    require(len(result) == 32, "Fee oracle returned no valid amount.")
    return int.from_bytes(result, "big")


# Load only the unsigned Forge dry-run journal paired with this fixed mock deployment recipe.
def loadPlan(path):
    m = json.loads(path.read_text())
    require(m["schema"] == "unison.deployment.v1" and m["workflow"] == "forge-script" and m["chainId"] == 1301
            and m["network"] == "sepolia" and m["mode"] == "simulation" and m["status"] == "simulated"
            and m["fixtureAssets"] is True and not m.get("localFaultDemo") and not m["receipts"], "Expected an unsent mock seed.")
    plan = path.with_suffix(".forge") / "broadcast/DeployUnichainSepolia.s.sol/1301/dry-run/run-latest.json"
    journal = json.loads(plan.read_text())
    rows = journal["transactions"]
    require(journal["chain"] == 1301 and not journal["receipts"] and not journal["pending"] and len(rows) == 9,
            "Expected nine unsigned seed transactions.")
    txs = [row["transaction"] for row in rows]
    first = int(txs[0]["nonce"], 16)
    for i, tx in enumerate(txs):
        require(Web3.to_checksum_address(tx["from"]) == m["treasury"] and int(tx["chainId"], 16) == 1301
                and int(tx["nonce"], 16) == first + i and int(tx["value"], 16) == 0 and not rows[i].get("hash"),
                "Seed sender, nonce, value or chain mismatch.")
    targets = [None] * 6 + [m["addresses"][role] for role in ("factory", "vault", "core")]
    require([Web3.to_checksum_address(tx["to"]) if tx.get("to") else None for tx in txs] == targets,
            "Unexpected seed transaction destinations.")
    return m, txs


# Fingerprint the reviewed transaction fields in nonce order, including the Forge gas limits.
def planDigest(txs):
    fields = ("chainId", "from", "nonce", "to", "value", "input", "gas")
    plan = [{key: tx[key] for key in fields} for tx in txs]
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":")) + "\n"
    return hashlib.sha256(encoded.encode()).hexdigest()


# Price the unsigned EIP-1559 bytes at one header; never pass the bytes to an execution or signing method.
def quoteSeed(path):
    m, txs = loadPlan(path)
    c = loadConfig("sepolia", None)
    w = Web3(OperatorRpc(c["rpc"], request_kwargs={"timeout": 15, "allow_redirects": False},
                         exception_retry_configuration=None))
    checkNetwork(w, c)
    return quoteRemaining(w, m, txs)


# Price only the supplied outstanding rows at one canonical block, using the same fee assumptions.
def quoteRemaining(w, m, txs):
    b = w.eth.get_block("latest")
    tip = w.eth.max_priority_fee
    cap = 2 * b.baseFeePerGas + tip
    require(w.eth.get_code(ORACLE, b.number), "Missing L1 fee oracle.")
    rows = []
    for tx in txs:
        gas = int(tx["gas"], 16)
        to = bytes.fromhex(tx["to"][2:]) if tx.get("to") else b""
        envelope = b"\x02" + rlp.encode([1301, int(tx["nonce"], 16), tip, cap, gas, to, 0,
                                        bytes.fromhex(tx["input"][2:]), []])
        rows.append({"gasLimit": gas, "l1DataWei": readFee(w, b.number, "getL1Fee(bytes)", "bytes", envelope)})
    gas = sum(row["gasLimit"] for row in rows)
    l1 = sum(row["l1DataWei"] for row in rows)
    try:
        for row in rows:
            row["operatorFeeWei"] = readFee(w, b.number, "getOperatorFee(uint256)", "uint256", row["gasLimit"])
        operatorFee = sum(row["operatorFeeWei"] for row in rows)
    except (ValueError, Web3Exception, OSError):
        operatorFee = None
    sender = m["treasury"]
    result = dict(planSha256=planDigest(txs), block=b.number, blockHash=Web3.to_hex(b.hash), baseFeeWei=b.baseFeePerGas, sampledTipWei=tip,
                  feeCapWei=cap, rows=rows, gasLimitTotal=gas, l2AtBasePlusTipWei=gas*(b.baseFeePerGas+tip),
                  l2AtCapWei=gas*cap, l1DataWei=l1, subtotalAtCapWei=gas*cap+l1,
                  operatorAtGasLimitsWei=operatorFee, totalAtCapWei=None if operatorFee is None else gas*cap+l1+operatorFee,
                  simulationFirstNonce=int(txs[0]["nonce"], 16), observedSenderNonce=w.eth.get_transaction_count(sender, b.number),
                  pendingSenderNonce=w.eth.get_transaction_count(sender, "pending"),
                  simulatedSenderBalanceWei=w.eth.get_balance(sender, b.number),
                  simulatedManagerBalanceWei=w.eth.get_balance(m["manager"], b.number))
    require(w.eth.get_block(b.number).hash == b.hash, "Observation replaced.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    try:
        print(json.dumps(quoteSeed(parser.parse_args().manifest), indent=2))
    except (KeyError, ValueError, OSError, Web3Exception) as error:
        raise SystemExit("Seed fee quote unavailable (" + type(error).__name__ + "). Check the dry run and archive RPC.")
