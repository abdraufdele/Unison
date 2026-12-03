"""Exercise the seed page on an offline disposable chain. Only the owned IPC can receive test transactions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from threading import Thread

from web3 import Web3, IPCProvider
from web3.datastructures import AttributeDict
from environment import ROOT, artifact, loadConfig, ownedChain, require
from quoteSepoliaSeed import ORACLE
from seedBrowser import buildScript, seedServer
from seedSession import CREATED, DIGEST, DIRECTORY, TREASURY, SeedSession, checkedPlan


class TestFeeProvider(IPCProvider):
    # Plain Anvil lacks rollup fee receipt fields. Model these two RPC values only in this offline harness.
    def make_request(self, method, params):
        reply = super().make_request(method, params)
        if method == "eth_maxPriorityFeePerGas":
            reply["result"] = hex(1_000_000)
        elif method == "eth_getTransactionReceipt" and reply.get("result"):
            reply["result"]["l1Fee"] = "0x25"
        return reply


# Install the compiled PoolManager at the reviewed address with its NoDelegateCall immutable set.
def fixtureNetwork(w, c):
    core = artifact("PoolManager")["deployedBytecode"]
    code = bytearray.fromhex(core["object"][2:])
    slots = list(core["immutableReferences"].values())
    require(len(slots) == 1, "Unexpected PoolManager immutable layout.")
    for slot in slots[0]:
        start, length = slot["start"], slot["length"]
        code[start:start+length] = int(c["core"],16).to_bytes(length,"big")
    for method, params in [
        ("anvil_setCode", [c["core"], Web3.to_hex(code)]),
        ("anvil_setCode", [ORACLE, "0x601160005260206000f3"]),  # Both test fee getters return 17 wei.
        ("anvil_setNonce", [TREASURY,"0x1"]),
        ("anvil_setBalance",[TREASURY,hex(10**18)]),
        ("anvil_impersonateAccount",[TREASURY]),
        ("anvil_setNextBlockBaseFeePerGas",[hex(500_000)]),
        ("evm_mine",[]),
    ]:
        require("error" not in w.provider.make_request(method,params),"Owned fixture setup failed: " + method)
    b = w.eth.get_block("latest")
    return dict(c, block=b.number, blockHash=Web3.to_hex(b.hash), coreHash=Web3.to_hex(Web3.keccak(bytes(code))),
                rpc="http://owned-fixture.invalid")


# Demonstrate that conflicting evidence blocks approval without creating a wallet request.
def expectStop(action, reason):
    try:
        action()
    except ValueError as exc:
        require(reason in str(exc), "Unexpected admission failure: " + str(exc))
        return
    raise AssertionError("Missing admission failure: " + reason)


# Use an independent journal and a reverted fixture snapshot to exercise fail-closed and restart paths.
def checkAdmission(directory, w, c):
    with TemporaryDirectory(prefix="unison-seed-guards-") as other:
        path = Path(other)/"run"
        shutil.copytree(directory, path)
        session = SeedSession(path,w,c)
        with patch("seedSession.LIMIT", 1):
            require(session.review(1)["status"] == "budgetBlocked" and session.state["pending"] is None, "Budget gate failed.")
        snap = w.provider.make_request("evm_snapshot",[])["result"]
        addr = json.loads((path/"seed.json").read_text())["addresses"]["token1"]
        w.provider.make_request("anvil_setCode", [addr, "0x00"])
        w.provider.make_request("evm_mine", [])
        expectStop(session.review, "Occupied address")
        require(w.provider.make_request("evm_revert", [snap])["result"], "Fixture rollback failed.")
        intent = session.review(1)
        recovered = SeedSession(path,w,c)
        require(recovered.review(1)["status"] == "pending", "Restart unlocked an issued request.")
        recovered.report(intent["id"], "rejected")
        with (path/"unsigned-plan.json").open("ab") as f:
            f.write(b" ")
        expectStop(recovered.review, "Unsigned plan changed.")
        print("PASS budget, occupied prediction, durable restart lock and altered plan")

# Reopen a hashless fourth reservation with three canonical predecessors. Only read operations are modeled.
def checkOutstanding():
    m, rows = checkedPlan(DIRECTORY)
    w = Mock()
    w.eth.block_number = 10_000
    w.eth.get_transaction_count.side_effect = lambda addr, block: 4 if addr == TREASURY else 0
    confirmed = []
    for n in range(1, 4):
        header = n.to_bytes(32, "big")
        runtimes = {role: Web3.to_hex(Web3.keccak(b"fixture runtime")) for role in CREATED[n-1]}
        confirmed.append(dict(receipt=dict(blockNumber=n, blockHash=Web3.to_hex(header)), paidWei=n, runtimes=runtimes))
    occupied = {m["addresses"][role] for entry in confirmed for role in entry["runtimes"]}
    w.eth.get_code.side_effect = lambda addr, block: b"fixture runtime" if addr in occupied else b""
    # Model canonical historical headers and a much later head without using a live RPC.
    def headerAt(number):
        height = w.eth.block_number if number == "latest" else number
        return Mock(number=height, hash=height.to_bytes(32, "big"))
    w.eth.get_block.side_effect = headerAt
    attempt = dict(nonce=4, block=4, id="test-only", cap=2_000_000, tip=1_000_000)
    state = dict(digest=DIGEST, confirmed=confirmed, pending=attempt, rejections=[])
    with TemporaryDirectory() as temp, patch("seedSession.checkedPlan", return_value=(m, rows)), patch("seedSession.checkNetwork"):
        path = Path(temp) / "metamask-progress.json"
        original = json.dumps(state).encode()
        path.write_bytes(original)
        for reserve in (None, None, 4):
            session = SeedSession(path.parent, w, {})
            result = session.review(reserve)
            require(result["status"] == "pending" and result["nonce"] == 4 and result["confirmed"] == 3
                    and result["transactionHash"] is None and "tx" not in result, "Uncertain request was released.")
            require(path.read_bytes() == original, "Review rewrote the outstanding reservation.")
        w.eth.get_transaction_count.assert_called_with(TREASURY, w.eth.block_number)
        ref = result["recoveryRef"]
        require(session.recover(ref)["minedNonce"] == 4 and path.read_bytes() == original, "Preview changed the journal.")
        expectStop(lambda: session.recover(ref, ""), "confirmation")
        expectStop(lambda: session.recover("stale", "RETIRE 4"), "Reservation changed")
        with patch.object(w.eth, "get_transaction_count", side_effect=lambda a,b: 5 if b=="pending" else (4 if a==TREASURY else 0)):
            expectStop(lambda: session.recover(ref, "RETIRE 4"), "Treasury nonce changed")
        occupied.add(m["addresses"]["factory"])
        expectStop(lambda: session.recover(ref, "RETIRE 4"), "Occupied address")
        occupied.remove(m["addresses"]["factory"])
        with patch.dict(session.state["pending"], hash="0x" + "11"*32):
            expectStop(lambda: session.recover(ref, "RETIRE 4"), "hash was recorded")
        require(path.read_bytes() == original, "Failed recovery changed the journal.")
        require(session.recover(ref, "RETIRE 4")["status"] == "retired", "Expected explicit retirement.")
        reopened = SeedSession(path.parent, w, {})
        entry, = reopened.state["retirements"]
        require(reopened.state["pending"] is None and reopened.state["confirmed"] == confirmed
                and entry["attempt"] == attempt and entry["observation"]["pendingNonce"] == 4
                and entry["outcome"] == "unknown", "Retirement lost evidence.")
        expectStop(lambda: reopened.recover(ref, "RETIRE 4"), "Reservation changed")
        reopened.report(attempt["id"], "0x" + "12"*32)
        result = reopened.review(4)
        require(result["status"] == "pending" and result["transactionHash"] == "0x" + "12"*32
                and result["recoveryRef"] is None and entry["attempt"] == attempt, "Late wallet hash failed to lock retry.")
        # A late inclusion must match the retired envelope even if a newer attempt quoted different fees.
        row = rows[3]
        block = 500
        txHash = bytes.fromhex("12"*32)
        blockHash = block.to_bytes(32, "big")
        tx = AttributeDict(dict(chainId=1301, type=2, nonce=4, to=None, value=0, gas=int(row["gas"],16),
                                input=bytes.fromhex(row["input"][2:]), maxFeePerGas=attempt["cap"],
                                maxPriorityFeePerGas=attempt["tip"], hash=txHash, blockHash=blockHash,
                                **{"from": TREASURY}))
        receipt = AttributeDict(dict(status=1, transactionHash=txHash, blockNumber=block, blockHash=blockHash))
        w.eth.get_transaction_receipt.return_value = receipt
        reopened.state["pending"] = dict(attempt, id="newer-attempt", cap=3_000_000, block=600)
        with patch("seedSession.findInclusion", return_value=tx) as lookup, patch("seedSession.verifyEffect") as effect, patch("seedSession.paidFee", return_value=10):
            reopened.reconcile(m, rows)
            lookup.assert_called_once_with(w, 4, attempt["block"], w.eth.block_number)
            effect.assert_called_once_with(w, m, 3, receipt)
        require(len(reopened.state["confirmed"]) == 4 and reopened.state["pending"] is None
                and not reopened.outstandingAttempts(), "Late inclusion did not reconcile exactly once.")
    print("PASS explicit recovery, stale confirmation and nonce/occupancy conflicts, restart history and late-response lock.")


# Exercise the inclusive cumulative cap and missing operator data without issuing a wallet request.
def checkFeeBudget():
    manifest, rows = checkedPlan(DIRECTORY)
    paid = 110411694919768
    limit = 10**15
    w = Mock()
    w.eth.get_transaction_count.return_value = 5
    blockHash = bytes(32)
    w.eth.get_block.return_value = Mock(hash=blockHash)
    with TemporaryDirectory() as tmp, patch("seedSession.checkedPlan", return_value=(manifest, rows)), patch("seedSession.checkNetwork"):
        session = SeedSession(Path(tmp), w, {})
        session.state["confirmed"] = [dict(paidWei=n) for n in (0,0,0,paid)]
        for projected in (957107210656026, limit, limit+1, None):
            remaining = None if projected is None else projected-paid
            quote = dict(block=10, blockHash=Web3.to_hex(blockHash), simulatedSenderBalanceWei=limit,
                         observedSenderNonce=5, pendingSenderNonce=5, feeCapWei=2, sampledTipWei=1,
                         l2AtCapWei=100, l1DataWei=200 if remaining is None else remaining-100,
                         operatorAtGasLimitsWei=None if remaining is None else 0, totalAtCapWei=remaining,
                         rows=[dict(gasLimit=20,operatorFeeWei=0,l1DataWei=5)])
            blocked = projected is None or projected > limit
            with patch.object(session, "reconcile"), patch.object(session, "checkOccupancy"), patch("seedSession.quoteRemaining", return_value=quote) as priced:
                result = session.review(5 if blocked else None)
            priced.assert_called_once_with(w, manifest, rows[4:])
            require(result["status"] == ("budgetBlocked" if blocked else "ready") and result["projected"]
                    == (None if projected is None else str(projected)), "Wrong cumulative budget decision.")
            require("tx" not in result and not session.path.exists(), "Quote unexpectedly reserved a transaction.")
    print("PASS reported total, exact cap, one wei over cap, unavailable operator fee and blocked reservation.")


# Keep the simulation inputs identical; isolate all writable evidence and the impersonated signer.
def checkBrowser():
    c = loadConfig("sepolia", None)
    with TemporaryDirectory(prefix="unison-seed-check-") as tmp, ownedChain(dict(network="local",chainId=1301,runtimeHardfork="optimism:karst")) as owned:
        w = Web3(TestFeeProvider(owned.provider.ipc_path, timeout=15))
        c = fixtureNetwork(w, c)
        require(isinstance(w.provider, IPCProvider), "Test requires an owned Anvil IPC.")
        directory = Path(tmp)
        for name in ("seed.json", "unsigned-plan.json"):
            shutil.copyfile(DIRECTORY/name, directory/name)
        journal = Path("seed.forge/broadcast/DeployUnichainSepolia.s.sol/1301/dry-run/run-latest.json")
        (directory/journal).parent.mkdir(parents=True)
        shutil.copyfile(DIRECTORY/journal, directory/journal)
        checkAdmission(directory, w, c)
        with seedServer(SeedSession(directory,w,c), buildScript(), 0) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                browser = ROOT/".local/verification/browsers/chromium_headless_shell-1193/chrome-linux/headless_shell"
                subprocess.run(["node","seed/check-browser.mjs",f"http://127.0.0.1:{server.server_port}",
                                str(w.provider.ipc_path)],cwd=ROOT/"viewer",check=True,timeout=600,
                               env=dict(os.environ, CHROMIUM_PATH=os.environ.get("CHROMIUM_PATH",str(browser))))
                require((directory/"seed-mined.json").is_file(),"Missing verified manifest.")
                state = json.loads((directory/"metamask-progress.json").read_text())
                for entry in state["confirmed"]:
                    receipt = entry["receipt"]
                    require(entry["paidWei"] == receipt["gasUsed"] * receipt["effectiveGasPrice"] + 37 + 17,
                            "Actual fees omit a modeled receipt charge.")
                require(len(state["confirmed"]) == 9 and len(state["rejections"]) == 1, "Incomplete durable evidence.")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    checkFeeBudget()
    checkOutstanding()
    checkBrowser()
