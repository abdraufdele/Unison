"""Measure two matched C1 journeys on fresh, owned IPC chains using the installed operators."""

import json
import os
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from web3 import IPCProvider, Web3

from deployment import deployAgreement, sendOperation, signingEndpoint
from environment import ROOT, contract, require
from lifecycle import exportStatement, prepareAction
from artifacts import fixture
from safeAccept import executeAction, inspectPackage, packageAt, signPackage
from safeTransaction import safeContract
from tradePreview import tradePreview
from verifyInvoice import InvoiceRPC, verifyFile


# Separate reusable infrastructure, mock controls and dedicated agreement receipts at deployment.
def deploymentPhase(step):
    if step in ("create SafeL2", "create SafeProxyFactory", "create CreateCall"):
        return "Safe infrastructure"
    if step == "initialize Safe":
        return "Safe setup"
    if step == "create core":
        return "shared core/router"
    if step.startswith("mint fixture") or step in ("create first", "create second"):
        return "fixture"
    return "deployment"


# Exercise an identical service schedule and record the canonical outer receipt of every transaction.
def exercise(w, folder, useSafe):
    folder.mkdir()
    ipc = signingEndpoint(w)
    config = dict(network="local", chainId=31337, fixtureAssets=True, rpc=ipc)
    path = folder / "manifest.json"
    w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
    # The local Safe deployer mines four reusable setup receipts before starting the common sequence.
    if not useSafe:
        w.manager.request_blocking("evm_setNextBlockTimestamp", [1004])
        w.manager.request_blocking("evm_mine", [])
    m = deployAgreement(w, config, path, "local", localSafe=useSafe)
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    e = contract(w, "CompensationEscrow", a["escrow"]).functions
    tokens = [contract(w, "CustodyToken", a[k]).functions for k in ("token0", "token1")]
    terms = m["termsHash"]
    payer, trader, control = (w.eth.accounts[i] for i in (0, 7, 8))
    manager, treasury = m["manager"], m["treasury"]
    roles = {payer: "executor" if useSafe else "treasury", manager: "manager", trader: "trader", control: "fixture"}
    rows, invoices = [], {}
    env = dict(os.environ, NETWORK="local", CONFIG="config/local.json", IPC=ipc, MANIFEST=str(path), HUMAN="")
    create, = [r["receipt"] for r in m["receipts"] if r["step"] == "create vault"]
    pins = dict(CHAIN="31337", VAULT=a["vault"], DEPLOYMENT_BLOCK=str(create["blockNumber"]),
                DEPLOYMENT_HASH=create["blockHash"], UNISON_INVOICE_RPC=ipc)

    # Attribute gas and threshold signatures from mined outer transactions; validate their chain inclusion.
    def record(label, phase, txHash):
        r = w.eth.wait_for_transaction_receipt(txHash, timeout=45)
        b = w.eth.get_block(r.blockNumber)
        assert r.blockHash == b.hash and list(b.transactions) == [r.transactionHash]
        assert r.status == int(label != "failed claim")
        signatures = 0
        if useSafe and r.to == treasury:
            safe = safeContract(w, m["safeLocal"])
            fn, args = safe.decode_function_input(w.eth.get_transaction(txHash).input)
            assert fn.fn_name == "execTransaction" and len(args["signatures"]) == 130
            signatures = 2
        rows.append(dict(action=label, phase=phase, payer=roles[r["from"]], gas=r.gasUsed,
                         signatures=signatures, status=r.status, block=b.number, timestamp=b.timestamp,
                         blockHash=Web3.to_hex(b.hash), hash=Web3.to_hex(r.transactionHash)))
        return r

    for row in m["receipts"]:
        record(row["step"], deploymentPhase(row["step"]), row["receipt"]["transactionHash"])

    # Use the existing Make commands in separate processes with the owned IPC endpoint and explicit block pins.
    def readCommand(target, **values):
        proc = subprocess.run(["make", "--no-print-directory", "-s", target], cwd=ROOT, env=env | values,
                              capture_output=True, text=True, timeout=120)
        require(proc.returncode == 0, f"{target} exited {proc.returncode}: {proc.stderr} {proc.stdout[-2000:]}")
        return json.loads(proc.stdout)

    # Send one typed transaction through the designated local actor and account for its receipt.
    def send(label, phase, fn, actor):
        receipt = sendOperation(w, config, fn, actor)
        return record(label, phase, receipt.transactionHash)

    # Execute treasury calls through the real threshold path or direct EOA and keep permissionless pulls separate.
    def action(kind, phase, role="treasury"):
        if useSafe and (role == "treasury" or kind == "claim") and kind != "publishOpening":
            pkg = inspectPackage(w, m, packageAt(w, m, w.eth.get_block("latest"), kind))
            sigs = [signPackage(w, m, pkg, owner, pkg["safeTxHash"], None)
                    for owner in m["safeLocal"]["owners"][:2]] if "transaction" in pkg else []
            result = executeAction(w, m, pkg, sigs, folder / f"submission-{len(rows)}.json")
            require(result["outcome"] == "success", f"unreconciled {kind}")
            return record(kind, phase, result["outerHash"])
        fn, sender = prepareAction(w, config, m, kind, role, terms, None, {})
        return send(kind, phase, fn, payer if kind == "publishOpening" else sender)

    # Set the parent of the next action so both preparation and mining observe the same relative times.
    def nextAt(stamp):
        w.manager.request_blocking("evm_setNextBlockTimestamp", [stamp - 1])
        w.manager.request_blocking("evm_mine", [])
        assert w.eth.get_block("latest").timestamp == stamp - 1

    # Keep each invoice and its independent verifier result bound to this arm's own observed header.
    def invoice(label, paid):
        head = w.eth.get_block("latest")
        statement = readCommand("statement") if useSafe else exportStatement(w, config, m, version=2)
        invoicePath = folder / (label + ".json")
        invoicePath.write_text(json.dumps(statement))
        result = readCommand("verify-invoice", **pins, STATEMENT=str(invoicePath), AS_OF_HASH=Web3.to_hex(head.hash))
        assert result["status"] == "verified" and w.eth.get_block("latest").hash == head.hash
        # Measure a separate read-only verification at the same pins and compare the complete CLI report.
        rpc = InvoiceRPC(ipc)
        try:
            measured = verifyFile(rpc, invoicePath, 31337, a["vault"], create["blockNumber"],
                                  create["blockHash"], Web3.to_hex(head.hash))
            assert measured == result
        finally:
            rpc.http.close()
        report = result["reconstructed"]
        rights = report["rights"]
        assert [int(rights[k]) for k in ("q", "funded", "earned", "claimed", "reserved", "refunded", "refundable")] == [
            180, 100_000_000, 60_000_000, paid, 60_000_000 - paid, 40_000_000, 0]
        assert [r["hash"] for r in statement["knownFailedReceipts"]] == [Web3.to_hex(failure.transactionHash)]
        assert tokens[1].balanceOf(manager).call() == paid
        assert tokens[1].balanceOf(a["escrow"]).call() == 60_000_000 - paid
        assert rights["lifecycle"] == "Terminated"
        assert [int(n) for n in report["withdrawn"]] == received
        assert v.positionLiquidity().call() == 0 and all(t.balanceOf(a["vault"]).call() == 0 for t in tokens)
        assert [t.balanceOf(treasury).call() for t in tokens] == [received[0], received[1] + 40_000_000]
        (folder / (label + "-verification.json")).write_text(json.dumps(result))
        invoices[label] = dict(block=head.number, hash=Web3.to_hex(head.hash), schema=statement["schema"],
                               verified=result["status"], rpcReads=rpc.count, reserve=60_000_000 - paid)

    class PreviewIPC(IPCProvider):
        reads = 0

        # Count transport requests for the replay of the identical pinned preview.
        def make_request(self, method, params):
            self.reads += 1
            return super().make_request(method, params)

    # Check both directional estimates at the named block and keep exact input sizing for the order below.
    def preview(liquidity):
        head = w.eth.get_block("latest")
        result = readCommand("trade-preview", BLOCK=Web3.to_hex(head.hash), MOVEMENT_BPS="100",
                             INPUT0="1000000", INPUT1="1000000")
        counted = PreviewIPC(ipc)
        assert tradePreview(counted, config, m, Web3.to_hex(head.hash), 100, 1_000_000, 1_000_000) == result
        print(folder.name, "preview", head.number, result["blockHash"], "RPC requests", counted.reads, flush=True)
        assert result["blockHash"] == Web3.to_hex(head.hash) and result["vault"] == a["vault"]
        assert int(result["position"]["liquidity"]) == liquidity and result["qualification"]["qualified"]
        assert all(int(d["grossInput"]) == 1_000_000 and int(d["output"]) > 0 for d in result["directions"].values())
        (folder / f"preview-{head.number}.json").write_text(json.dumps(result))
        return result

    action("accept", "consent")
    action("accept", "consent", "manager")
    action("approveA", "approvals")
    action("approveB", "approvals")
    assert [t.allowance(treasury, a["vault"]).call() for t in tokens] == [2_000_000_000, 2_100_000_000]
    action("fund", "funding")
    assert [t.balanceOf(a["vault"]).call() for t in tokens] == [2_000_000_000] * 2
    assert all(t.allowance(treasury, a["vault"]).call() == 0 for t in tokens)
    assert tokens[1].balanceOf(a["escrow"]).call() == 100_000_000
    routerReceipt = send("create router", "shared core/router", contract(w, "ComparisonRouter").constructor(a["core"]), trader)
    router = contract(w, "ComparisonRouter", routerReceipt.contractAddress)
    send("mint trader B", "fixture", tokens[1].mint(trader, 1_000_000), control)
    send("approve router", "trader setup", tokens[1].approve(router.address, 1_000_000), trader)
    nextAt(1199)
    action("publishOpening", "opening reference")
    action("activate", "activation")
    start = v.start().call()
    assert start == 1200
    opening = preview(100_000_000_000)
    nextAt(start + 120)
    action("claim", "interim claim", "manager")
    assert e.claimed().call() == 40_000_000
    nextAt(start + 141)
    order = dict(lower=-120, upper=120, tickLower=-120, tickUpper=120, liquidity=1,
                 minOutput0=0, minOutput1=0, maxInput0=1, maxInput1=1, ttl=10)
    fn, actor = prepareAction(w, config, m, "add", "manager", terms, Web3.to_hex(v.positionId().call()), order)
    send("add", "management", fn, actor)
    assert v.lastAdjustment().call() == start + 141
    sized = preview(100_000_000_001)
    direction = sized["directions"]["oneForZero"]
    key = (a["token0"], a["token1"], 3000, 60, a["hook"])
    send("swap B for A", "swap", router.functions.order(key, False, 1_000_000, 60), trader)
    sqrt, tick, _, liquidity, *_ = router.functions.position(key, a["vault"], -120, 120, v.positionSalt().call()).call()
    assert liquidity == 100_000_000_001 and -120 <= tick < 120 and int(direction["endSqrtPriceX96"]) == sqrt
    assert [t.balanceOf(trader).call() for t in tokens] == [int(direction["output"]), 0]
    send("block manager payment", "fixture", tokens[1].setFault(a["escrow"], manager, 1), control)
    nextAt(start + 179)
    failure = record("failed claim", "failed claim", e.claim().transact({"from": manager, "gas": 500_000}))
    action("terminate", "termination")
    assert v.effectiveStop().call() == start + 180 and e.reserved().call() == 20_000_000
    action("exitLiquidity", "principal recovery")
    received = [t.balanceOf(a["vault"]).call() for t in tokens]
    assert all(n > 0 for n in received)
    action("withdrawIdle", "principal recovery")
    action("refund", "refund")
    invoice("protected", 40_000_000)
    send("restore manager payment", "fixture", tokens[1].setFault(a["escrow"], manager, 0), control)
    action("claim", "restored claim", "manager")
    invoice("settled", 60_000_000)

    # Cover every mined transaction exactly once, including mock and infrastructure setup.
    hashes = [Web3.to_hex(tx) for n in range(1, w.eth.block_number + 1) for tx in w.eth.get_block(n).transactions]
    assert [r["hash"] for r in rows] == hashes and len(set(hashes)) == len(rows)
    current = v.currentTerms().call()
    outcome = dict(start=start, principal=received, termsParameters=list(current.parameters),
                   createdAt=current.createdAt, activationCutoff=current.activationCutoff,
                   opening=opening["directions"], sized=sized["directions"],
                   timeline=[(r["action"], r["timestamp"] - start) for r in rows if r["timestamp"] >= start])
    (folder / "gas.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(folder.name, json.dumps(dict(principal=received, invoices=invoices)), flush=True)
    return outcome, rows


# Print mined receipt totals by phase and payer alongside the per-agreement and reusable setup boundaries.
def summarize(arms):
    excluded = {"fixture", "Safe infrastructure", "Safe setup", "shared core/router", "trader setup"}
    phases, payers, dedicated = {}, {}, {}
    for name, rows in arms.items():
        phases[name], payers[name] = Counter(), Counter()
        dedicated[name] = [r for r in rows if r["phase"] not in excluded]
        for row in rows:
            phases[name][row["phase"]] += row["gas"]
        for row in dedicated[name]:
            payers[name][row["payer"]] += row["gas"]
    print(f"{'Mined gas by phase':24} {'EOA':>12} {'Safe':>12} {'Safe - EOA':>12}")
    for phase in dict.fromkeys([*phases["Safe"], *phases["EOA"]]):
        eoa, safe = phases["EOA"][phase], phases["Safe"][phase]
        print(f"{phase:24} {eoa:12,d} {safe:12,d} {safe - eoa:+12,d}")
    eoa, safe = (sum(payers[name].values()) for name in ("EOA", "Safe"))
    print(f"{'Per agreement':24} {eoa:12,d} {safe:12,d} {safe - eoa:+12,d}")
    for name, rows in arms.items():
        signatures = sum(r["signatures"] for r in rows)
        print(name, "agreement gas by payer", dict(payers[name]), "agreement transactions", len(dedicated[name]),
              "all transactions", len(rows), "additional owner signatures", signatures, flush=True)


# Keep private journals under a fresh ignored path, including diagnostic evidence if either arm stops.
def main():
    parent = ROOT / ".local/verification"
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="combined-", dir=parent))
    print("Local evidence", folder.relative_to(ROOT), flush=True)
    outcomes, arms = {}, {}
    for name in ("Safe", "EOA"):
        with fixture.chain(viewer=True) as w:
            outcomes[name], arms[name] = exercise(w, folder / name, name == "Safe")
    assert outcomes["Safe"] == outcomes["EOA"], "economic terms, preview, schedule or terminal receipts differ"
    summarize(arms)


if __name__ == "__main__":
    main()
