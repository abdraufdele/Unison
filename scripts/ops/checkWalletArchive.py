"""Probe this coordinator's archive requirements using one pinned public transaction and no writes."""
from web3 import Web3

from environment import checkNetwork, loadConfig, require
from safeAccept import checkSiblingTrace
from walletOperator import SepoliaReads


# Report each historical-read capability independently without exposing a private provider URL.
def checkArchive():
    c = loadConfig("sepolia", None)
    w = Web3(SepoliaReads(c["rpc"], request_kwargs={"timeout": 15, "allow_redirects": False},
                          exception_retry_configuration=None))
    checkNetwork(w, c)
    block = w.eth.get_block(c["block"])
    tx = block.transactions[0]
    print(f"Verified chain {c['chainId']}, core and pinned block {block.number}.")
    ok = True
    for name, check in (
        ("Canonical hash-bound core code", lambda: Web3.to_hex(Web3.keccak(hexstr=w.manager.request_blocking(
            "eth_getCode", [c["core"], {"blockHash": c["blockHash"], "requireCanonical": True}]))) == c["coreHash"]),
        ("Sibling attribution trace", lambda: checkSiblingTrace(w, block, tx, set(), True) is None),
        ("Top-level call trace for failed-claim evidence", lambda: bool(w.manager.request_blocking(
            "debug_traceTransaction", [Web3.to_hex(tx), {"tracer": "callTracer", "tracerConfig": {"onlyTopCall": True}}]).get("type"))),
    ):
        try:
            require(check(), "Incomplete read")
            print(name, "available")
        except Exception as error:
            print(name, "unavailable", type(error).__name__)
            ok = False
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if checkArchive() else 2)
