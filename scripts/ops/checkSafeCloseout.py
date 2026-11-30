"""Independent mined closeout scenarios for the existing typed Safe operator on isolated local deployments."""

import copy
import json
import os
import subprocess

from web3 import Web3
from web3.exceptions import ContractLogicError

from checkSafeFunding import mineTogether
from deployment import signingEndpoint, wire as receiptWire
from environment import contract, require
from forgeSuite import forgeTransactions, runForge
from safeAccept import newRecord, readRecord
from safeTransaction import localInstance, sepoliaPin
from lifecycle import prepareAction, wire

SCENARIOS = ("draft", "cutoff", "early", "expiry", "manager-failure", "refund-failure")


# Drive the Make targets as distinct actors and compare against the known continuous parity service interval.
def exerciseCloseout(w, m, run, command, make, controlCall, scenario, startAt="draft"):
    a = m["addresses"]
    sender, manager, safe = m["safeLocal"]["executor"], m["manager"], m["treasury"]
    owners = m["safeLocal"]["owners"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    e = contract(w, "CompensationEscrow", a["escrow"]).functions
    hook = contract(w, "ServiceHook", a["hook"]).functions
    tokens = [contract(w, "CustodyToken", a[k]).functions for k in ("token0", "token1")]
    terms = Web3.to_hex(v.termsHash().call())
    proofs = {}
    expectedLegs = [598_173_776, 598_173_776, 0, 0]
    idle = [1_401_826_223, 1_401_826_223]
    budget, principal = 100_000_000, 2_000_000_000

    # Each JSON file is read by the owner or direct caller before they authorize submission.
    def prepare(label, kind):
        path = run / (label + ".json")
        pkg = json.loads(make("safe-prepare", PACKAGE=path, ACTION=kind))
        require(json.loads(make("safe-inspect", PACKAGE=path)) == pkg, "inspection mismatch")
        sigs = []
        if "transaction" in pkg:
            for i in (0, 2):
                file = run / (label + f"-owner-{i}.json")
                make("safe-sign", PACKAGE=path, SIGNATURE=file, OWNER=owners[i], REVIEWED_DIGEST=pkg["safeTxHash"])
                sigs.append(file)
        return path, pkg, sigs

    # Verify the saved package/journal again through a separate process after every successful submission.
    def submit(label, prepared):
        path, pkg, sigs = prepared
        result = (make("safe-execute-local", PACKAGE=path, SIGNATURE_A=sigs[0], SIGNATURE_B=sigs[1]) if sigs
                  else make("safe-execute-direct-local", PACKAGE=path))
        proof = json.loads(result)
        require(proof["outcome"] == "success" and json.loads(make("safe-verify", PACKAGE=path)) == proof,
                "mined receipt verification mismatch")
        proofs[label] = proof
        return proof

    # Independently read token balances, rights and clock projection against the hand-worked cumulative formula.
    def rights(q, paid, refund, terminal):
        earned = budget * q // 300
        require(hook.projectedSeconds().call() == q and e.earned().call() == earned and e.claimed().call() == paid
                and e.refunded().call() == refund and e.reserved().call() == e.claimable().call() == earned - paid
                and e.refundable().call() == (budget - earned - refund if terminal else 0)
                and tokens[1].balanceOf(manager).call() == paid
                and tokens[1].balanceOf(a["escrow"]).call() == budget - paid - refund, "independent rights mismatch")

    # Advance only the owned rehearsal clock, leaving contract time limits and reference rules intact.
    def atTime(stamp):
        w.manager.request_blocking("evm_setNextBlockTimestamp", [stamp])
        w.manager.request_blocking("evm_mine", [])
        require(w.eth.get_block("latest").timestamp == stamp, "unexpected local timestamp")

    # Establish the manager path with valid range, position and timing arguments; match the terminal selector.
    def managerProbe(active):
        now = w.eth.get_block("latest").timestamp
        bounds = (terms, now, now + 10, -120, 120, principal, principal, 0, 0)
        fn = v.remove(v.positionId().call(), 1, bounds)
        if active:
            fn.call({"from": manager})
        else:
            try:
                fn.call({"from": manager})
            except ContractLogicError as error:
                require(error.data == Web3.to_hex(Web3.keccak(text="InvalidPeriod()")[:4]), "wrong manager rejection")
            else:
                raise AssertionError("manager retained authority")

    # Fault only the transfer out of escrow to one recipient, then mine the same typed EOA call with explicit gas.
    def paymentFailure(label, kind, recipient):
        actor = manager if kind == "claim" else sender
        prepared = prepare(label, kind)
        path, pkg, _ = prepared
        # Use a separate fixture account so configuring the fault cannot consume the reviewed EOA nonce.
        control = tokens[1].setFault(a["escrow"], recipient, 1).transact({"from": w.eth.accounts[8]})
        require(w.eth.wait_for_transaction_receipt(control).status == 1, "failed to configure fault")
        height = w.eth.block_number
        command(label + "-preflight", "execute-direct", "--package", path, error="revert")
        require(w.eth.block_number == height, "failed preflight submitted a transaction")
        tx = pkg["directTransaction"]
        intent = {"executor": actor, "executorNonce": int(tx["nonce"]), "afterBlock": height, "direct": tx,
                  "dataHash": Web3.to_hex(Web3.keccak(hexstr=tx["data"]))}
        journal = run / ("direct-" + actor + "-" + tx["nonce"] + ".submission.json")
        newRecord(journal, intent)
        command(label + "-uncertain", "verify", "--package", path, error="submission unresolved")
        fn = getattr(e, kind)()
        failed = w.eth.wait_for_transaction_receipt(fn.transact({"from": actor, "nonce": int(tx["nonce"]), "gas": 500000}))
        require(failed.status == 0, "expected mined payment failure")
        newRecord(run / (label + "-receipt.json"), wire(failed))
        proof = json.loads(command(label + "-reconciled", "verify", "--package", path, error="direct action reverted"))
        require(proof["outcome"] == "outer-revert" and proof["outerHash"] == Web3.to_hex(failed.transactionHash),
                "uncertain direct submission did not reconcile")
        proofs[label] = proof

    # Submit separate exit and withdrawal calls and distinguish parity LP rounding from compensation movements.
    def recoverPrincipal(q, paid, refunded):
        reviewed = prepare("exit", "exitLiquidity")
        require(reviewed[1]["effects"]["estimatedPrincipalBeforeFees"] == list(map(str, expectedLegs[:2])),
                "exit estimate differs from independently priced position")
        exitProof = submit("exit", reviewed)
        exitEvent = exitProof["liquidityExited"]
        require([int(exitEvent[k]) for k in ("principal0", "principal1", "fees0", "fees1")]
                == expectedLegs, "unexpected exit principal or LP fees")
        received = [idle[i] + expectedLegs[i] + expectedLegs[i + 2] for i in range(2)]
        require([t.balanceOf(a["vault"]).call() for t in tokens] == received
                and v.positionLiquidity().call() == 0, "position retirement or idle mismatch")
        rights(q, paid, refunded, True)
        submit("withdraw", prepare("withdraw", "withdrawIdle"))
        require([t.balanceOf(safe).call() for t in tokens] == [received[0], received[1] + refunded]
                and all(t.balanceOf(a["vault"]).call() == 0 for t in tokens), "principal recipient mismatch")
        rights(q, paid, refunded, True)

    if scenario == "draft":
        path, pkg, sigs = prepare("cancel", "cancel")
        try:
            v.cancel().call({"from": manager})
        except ContractLogicError as error:
            require(error.data == Web3.to_hex(Web3.keccak(text="NotTreasury()")[:4]), "wrong cancel rejection")
        else:
            raise AssertionError("manager could cancel before cutoff")
        command("wrong-path", "execute-direct", "--package", path, error="wrong submission path")
        command("one-owner", "execute", "--package", path, "--signature", sigs[0], error="two signatures required")
        controlCall("competing-checkpoint", a["hook"], hook.checkpoint()._encode_transaction_data())
        command("consumed-safe-nonce", "execute", "--package", path, "--signature", *sigs, error="Safe nonce consumed")
        submit("cancel", prepare("fresh-cancel", "cancel"))
        require(v.state().call() == 3 and e.fundedBudget().call() == 0 and v.start().call() == 0, "draft not cancelled")
        command("cancelled-draft", "prepare", "--package", run / "again.json", "--action", "cancel",
                error="closeout action unavailable")
        # Even a zero-value settled refund is an executed EOA transaction. A sibling touching a monitored token
        # prevents attributing the block-wide effects and must never lead to another send of the same intent.
        path, pkg, _ = prepare("shared-refund", "refund")
        direct = pkg["directTransaction"]
        journal = run / ("direct-" + direct["from"] + "-" + direct["nonce"] + ".submission.json")
        gift = {"from": w.eth.accounts[7], "to": a["token0"],
                "data": tokens[0].mint(w.eth.accounts[7], 1)._encode_transaction_data()}
        ambiguous = "Direct receipt outcome success; effect verification: inconclusive: sibling touches agreement accounts"
        other, actual = mineTogether(w, journal, gift,
            lambda: command("shared-direct-outcome", "execute-direct", "--package", path, error=ambiguous),
            lambda: command("submitted-direct-pending", "verify", "--package", path, error="submission unresolved"))
        require(actual.status == 1 and e.refunded().call() == 0, "incorrect shared-block refund outcome")
        command("ambiguous-on-reload", "verify", "--package", path, error=ambiguous)
        command("resend-executed-direct", "execute-direct", "--package", path, error="sender nonce consumed")
        proofs["sharedRefund"] = {"outcome": "success", "effects": "inconclusive", "block": actual.blockNumber,
                                  "outerHash": Web3.to_hex(actual.transactionHash), "sibling": Web3.to_hex(other.transactionHash)}
        return proofs

    require(v.state().call() == {"draft": 0, "funded": 2, "active": 4}[startAt], "wrong rehearsal checkpoint")
    if startAt == "draft":
        submit("accept", prepare("accept", "accept"))
        make("safe-manager-accept-local", TERMS=terms)
        for kind in ("approveA", "approveB", "fund"):
            submit(kind, prepare(kind, kind))
    if scenario == "funding-stage":
        return proofs
    if scenario == "cutoff":
        stale = prepare("before-cutoff", "cancel")
        atTime(v.activationCutoff().call())
        command("expired-treasury-package", "inspect", "--package", stale[0], error="closeout action unavailable")
        submit("cancel", prepare("after-cutoff", "cancelAfterCutoff"))
        require(v.start().call() == 0 and v.state().call() == 3, "funded cancellation failed")
        rights(0, 0, 0, True)
        submit("withdraw", prepare("withdraw", "withdrawIdle"))
        submit("refund", prepare("refund", "refund"))
        require([t.balanceOf(safe).call() for t in tokens] == [principal, principal + budget], "cutoff receipts mismatch")
        rights(0, 0, budget, True)
        return proofs

    if startAt != "active":
        make("safe-refresh-local", TERMS=terms)
        if m["mode"] == "fork-rehearsal":
            preview = json.loads(make("safe-preview"))
            require(preview["preflight"]["seed"]["amount0"] == preview["preflight"]["seed"]["amount1"] == "598173777",
                    "wrong pinned opening preview")
            newRecord(run / "opening-preview.json", preview)
        submit("activate", prepare("activate", "activate"))
    if scenario == "opening-stage":
        return proofs
    start = v.start().call()
    require(start and v.scheduledEnd().call() == start + 300, "wrong period")
    paid = 0

    # Send the manager's reviewed one-unit add through the existing typed Foundry script on the owned fork.
    def forkManagerAdd(adjustment, actor, order):
        require(localInstance(w) == m["safeLocal"]["instance"], "wrong manager rehearsal endpoint")
        bounds = {key: order[key] for key in ("tickLower", "tickUpper", "maxInput0", "maxInput1", "minOutput0", "minOutput1")}
        now = w.eth.get_block("latest").timestamp
        boundsFile = run / "manager-bounds.json"
        newRecord(boundsFile, dict(bounds, validFrom=now))
        env = dict(os.environ, ACTOR=actor, TERMS=terms, POSITION=Web3.to_hex(v.positionId().call()),
                   EXPECTED_STATE="4", DEADLINE=str(now + order["ttl"]), BOUNDS_CONFIG=str(boundsFile),
                   RUN_ID=m["runId"], MANIFEST=str(run / "manifest.json"), CONFIRM_CHAIN=str(m["chainId"]))
        directory = run / "manager-script"
        runForge(w, sepoliaPin(), "script/interact/ManagePosition.s.sol", "add(int24,int24,uint128)",
                 [order["lower"], order["upper"], order["liquidity"]], actor, env, True, directory)
        row, = forgeTransactions(w, directory, actor, True)
        receipt = w.eth.get_transaction_receipt(row["receipt"]["transactionHash"])
        require(receipt.to == a["vault"] and Web3.to_hex(w.eth.get_transaction(receipt.transactionHash).input)
                == adjustment._encode_transaction_data(), "manager script differs from reviewed add")
        return receipt

    # Mine one external in-band order and independently quote the position principal and earned LP fees.
    def tradeAndPrice(expectedLiquidity):
        trader = w.eth.accounts[7]
        routerReceipt = w.eth.wait_for_transaction_receipt(
            contract(w, "ComparisonRouter").constructor(a["core"]).transact({"from": trader}))
        router = contract(w, "ComparisonRouter", routerReceipt.contractAddress).functions
        key = (a["token0"], a["token1"], 3000, 60, a["hook"])
        for fn in (tokens[1].mint(trader, 1_000_000), tokens[1].approve(routerReceipt.contractAddress, 1_000_000)):
            receipt = w.eth.wait_for_transaction_receipt(fn.transact({"from": trader}))
            require(receipt.status == 1, "fixture trader funding failed")
        order = router.order(key, False, 1_000_000, 60)
        if m["mode"] == "fork-rehearsal" and scenario == "early":
            require(localInstance(w) == m["safeLocal"]["instance"], "wrong trader rehearsal endpoint")
            nonce = w.eth.get_transaction_count(trader, "pending")
            newRecord(run / "trader-intent.json", {"runId": m["runId"], "sender": trader, "nonce": nonce,
                "to": routerReceipt.contractAddress, "data": order._encode_transaction_data(),
                "parent": Web3.to_hex(w.eth.get_block("latest").hash)})
            txHash = subprocess.check_output(["cast", "send", "--async", "--unlocked", "--from", trader,
                "--nonce", str(nonce), "--rpc-url", signingEndpoint(w), "--chain", str(m["chainId"]), routerReceipt.contractAddress,
                "order((address,address,uint24,int24,address),bool,uint256,int24)",
                "(" + ",".join(map(str, key)) + ")", "false", "1000000", "60"], text=True).strip()
            newRecord(run / "trader-submission.json", {"outerHash": txHash})
        else:
            txHash = order.transact({"from": trader})
        receipt = w.eth.wait_for_transaction_receipt(txHash)
        require(receipt.status == 1 and receipt["from"] == trader and receipt.to == routerReceipt.contractAddress
                and Web3.to_hex(w.eth.get_transaction(txHash).input) == order._encode_transaction_data(),
                "wrong mined fixture trade")
        newRecord(run / "trade-receipt.json", receiptWire(receipt))
        proofs["feeTrade"] = {"block": receipt.blockNumber, "outerHash": Web3.to_hex(receipt.transactionHash)}
        sqrt, tick, _, liquidity, feeA, feeB, *_ = router.position(key, a["vault"], -120, 120, v.positionSalt().call()).call()
        require(-120 <= tick < 120 and liquidity == expectedLiquidity and feeA == 0 and feeB > 0
                and hook.qualification().call()[0], "in-band LP fee setup failed")
        lo, hi = [router.price(edge).call() for edge in (-120, 120)]
        return [liquidity * (hi - sqrt) * (1 << 96) // (hi * sqrt),
                liquidity * (sqrt - lo) // (1 << 96), feeA, feeB]

    if scenario == "expiry":
        expectedLegs = tradeAndPrice(100_000_000_000)
        atTime(start + 300)
        managerProbe(False)
        rights(300, 0, 0, True)
        atTime(start + 400)
        submit("finalize", prepare("finalize", "finalizeExpiry"))
        require(v.recordedStop().call() == start + 300, "late finalization extended period")
        q = 300
    else:
        if scenario == "manager-failure":
            atTime(start + 119)
            submit("first-claim", prepare("first-claim", "claim"))
            paid = 40_000_000
            rights(120, paid, 0, False)
            paymentFailure("failed-claim", "claim", manager)
        atTime(start + (140 if scenario == "early" else 150))
        stop = prepare("termination", "terminate")
        if scenario == "early":
            # Execute a bounded manager add while both stop signatures already exist. The LP remains qualifying.
            order = {"lower": -120, "upper": 120, "tickLower": -120, "tickUpper": 120, "liquidity": 1,
                     "minOutput0": 0, "minOutput1": 0, "maxInput0": 1, "maxInput1": 1, "ttl": 10}
            adjustment, actor = prepareAction(w, {"network": m["network"]}, m, "add", "manager", terms,
                                              Web3.to_hex(v.positionId().call()), order)
            if m["mode"] == "fork-rehearsal":
                receipt = forkManagerAdd(adjustment, actor, order)
            else:
                receipt = w.eth.wait_for_transaction_receipt(adjustment.transact({"from": actor}))
            require(receipt.status == 1 and w.eth.get_block(receipt.blockNumber).timestamp == v.lastAdjustment().call() == start + 141
                    and v.positionLiquidity().call() == 100_000_000_001
                    and hook.qualification().call()[0], "signed stop prevented manager adjustment")
            proofs["managerAdd"] = {"block": receipt.blockNumber, "outerHash": Web3.to_hex(receipt.transactionHash),
                                    "timestamp": v.lastAdjustment().call(), "position": Web3.to_hex(v.positionId().call())}
            idle = [amount - 1 for amount in idle]
            if m["mode"] == "fork-rehearsal":
                expectedLegs = tradeAndPrice(100_000_000_001)
        atTime(start + 179)
        require(v.state().call() == 4 and v.recordedStop().call() == 0, "proposal stopped service")
        managerProbe(True)
        rights(179, paid, 0, False)
        submit("termination", stop)
        q = 180
        require(v.recordedStop().call() == start + q, "wrong early stop")
        managerProbe(False)
        if scenario == "early":
            # Force the same authorized manager path into a receipt after early close; period rejection rolls it back.
            bounds = (terms, start + q, start + q + 10, -120, 120, principal, principal, 0, 0)
            failed = w.eth.wait_for_transaction_receipt(v.remove(v.positionId().call(), 1, bounds).transact(
                {"from": manager, "gas": 500000}))
            require(failed.status == 0 and v.positionLiquidity().call() == 100_000_000_001,
                    "post-stop manager operation changed liquidity")
            proofs["managerRejected"] = {"block": failed.blockNumber, "outerHash": Web3.to_hex(failed.transactionHash)}
    rights(q, paid, 0, True)
    if scenario == "refund-failure":
        paymentFailure("failed-refund", "refund", safe)
        rights(q, paid, 0, True)
    recoverPrincipal(q, paid, 0)
    if scenario == "refund-failure":
        w.eth.wait_for_transaction_receipt(tokens[1].setFault(a["escrow"], safe, 0).transact({"from": w.eth.accounts[8]}))
    refund = budget - budget * q // 300
    refundPackage = prepare("refund", "refund")
    tampered = copy.deepcopy(refundPackage[1])
    tampered["effects"]["recipient"] = manager
    wrong = run / "wrong-recipient.json"
    newRecord(wrong, tampered)
    command("wrong-recipient", "execute-direct", "--package", wrong, error="package differs")
    submit("refund", refundPackage)
    rights(q, paid, refund, True)
    if scenario == "manager-failure":
        w.eth.wait_for_transaction_receipt(tokens[1].setFault(a["escrow"], manager, 0).transact({"from": w.eth.accounts[8]}))
    submit("claim", prepare("claim", "claim"))
    rights(q, budget - refund, refund, True)
    if scenario == "early":
        for kind in ("exitLiquidity", "withdrawIdle", "claim", "refund"):
            submit("repeat-" + kind, prepare("repeat-" + kind, kind))
        command("repeated-termination", "prepare", "--action", "terminate", "--package", run / "repeat.json",
                error="closeout action unavailable")
    require([t.balanceOf(safe).call() for t in tokens] == [idle[0] + expectedLegs[0] + expectedLegs[2],
            idle[1] + expectedLegs[1] + expectedLegs[3] + refund]
            and all(t.balanceOf(a["vault"]).call() == 0 for t in tokens), "wrong final principal and refund receipt")
    rights(q, budget - refund, refund, True)
    return proofs
