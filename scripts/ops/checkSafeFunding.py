"""Mined local approval, atomic funding, recovery and opening scenarios for the existing Safe rehearsal."""

import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor

from web3 import Web3

from deployment import wire
from environment import contract, require
from safeAccept import newRecord, readRecord, signedAction, verifyReceipt
from safeFunding import custodyAt
from safeTransaction import safeContract, safeOutcome


# Exercise the funding actions on the same verified draft and use only owned-chain fixture controls.
def exerciseFunding(w, m, run, command, make, controlCall):
    safe = safeContract(w, m["safeLocal"])
    a = m["addresses"]
    sender = m["safeLocal"]["executor"]
    vault = contract(w, "AgreementVault", a["vault"])
    tokens = [contract(w, "CustodyToken", a[key]) for key in ("token0", "token1")]
    terms = Web3.to_hex(vault.functions.termsHash().call())
    proofs = {}

    # Keep the exact approved package and each owner's detached signature in separate files.
    def prepare(label, kind):
        path = run / (label + ".json")
        package = json.loads(make("safe-prepare", ACTION=kind, PACKAGE=path))
        return path, package

    # Each signing process reviews the file against the live chain and supplies its own owner and digest.
    def sign(path, index):
        package = json.loads(make("safe-inspect", PACKAGE=path))
        sig = path.with_suffix(f".owner-{index}.json")
        make("safe-sign", PACKAGE=path, OWNER=package["owners"][index], REVIEWED_DIGEST=package["safeTxHash"],
             SIGNATURE=sig)
        return sig

    # Save receipt verification results and repeat the independent journal-based read on demand.
    def execute(kind, path, sigs, target="safe-execute-local"):
        result = json.loads(make(target, PACKAGE=path, SIGNATURE_A=sigs[0], SIGNATURE_B=sigs[1]))
        require(result["outcome"] == "success", kind)
        proofs[kind] = result
        return result

    # Anchor each rejection to unchanged signer nonces and an unchanged local block.
    def reject(label, verb, error, *args):
        block = w.eth.get_block("latest")
        command(label, verb, *args, error=error)
        require(w.eth.get_block("latest").hash == block.hash, "rejection submitted a transaction")

    # Reject a new package without overwriting any previously prepared file.
    def rejectPrepare(label, action, error):
        reject(label, "prepare", error, "--action", action, "--package", run / (label + ".json"))

    # Mine a local test-only fixture operation and preserve its actual receipt.
    def fixture(label, fn, actor=sender):
        receipt = w.eth.wait_for_transaction_receipt(fn.transact({"from": actor}))
        require(receipt.status == 1, label)
        newRecord(run / (label + "-receipt.json"), wire(receipt))
        return receipt

    # Move chain time only on this run's private Anvil instance.
    def atTime(stamp):
        w.manager.request_blocking("evm_setNextBlockTimestamp", [stamp])
        w.manager.request_blocking("evm_mine", [])

    rejectPrepare("missing-manager", "fund", "both current acceptances")
    make("safe-manager-accept-local", TERMS=terms)
    stale, _ = prepare("approval-before-revision", "approveA")
    staleSigs = [sign(stale, i) for i in (0, 2)]
    controlCall("funding-revision", a["vault"], vault.functions.revise(vault.functions.currentTerms().call().bindings)._encode_transaction_data())
    reject("obsolete-approval", "execute", "both current acceptances", "--package", stale, "--signature", *staleSigs)
    terms = Web3.to_hex(vault.functions.termsHash().call())
    path, _ = prepare("current-consent", "accept")
    execute("renewed consent", path, [sign(path, i) for i in (0, 2)])
    make("safe-manager-accept-local", TERMS=terms)
    reject("changed-approval-terms", "inspect", "terms changed", "--package", stale)
    rejectPrepare("incomplete-funding", "activate", "wrong funding or activation state")
    rejectPrepare("missing-allowances", "fund", "exact vault allowances required")
    controlCall("preexisting-allowance", tokens[0].address, tokens[0].functions.approve(a["vault"], 1)._encode_transaction_data())
    rejectPrepare("nonzero-allowance", "approveA", "explicitly revoke")
    path, _ = prepare("explicit-revocation", "revokeA")
    execute("revokeA", path, [sign(path, i) for i in (0, 2)])
    path, approval = prepare("approve-a", "approveA")
    sigs = [sign(path, i) for i in (0, 2)]
    for field, fn in (("spender", tokens[0].functions.approve(a["escrow"], 2_000_000_000)),
                      ("amount", tokens[0].functions.approve(a["vault"], 2_000_000_001)),
                      ("token", None)):
        altered = copy.deepcopy(approval)
        if fn:
            altered["transaction"]["data"] = fn._encode_transaction_data()
        else:
            altered["transaction"]["to"] = tokens[1].address
        other = run / ("changed-" + field + ".json")
        newRecord(other, altered)
        reject("changed-" + field, "execute", "package differs", "--package", other, "--signature", *sigs)

    # Challenge the same receipt verifier with disjoint and overlapping siblings mined in genuine shared blocks.
    def mineTogether(package, siblingTx, operation, pendingPackage=None):
        journal = run / ("safe-" + package["safeTxHash"] + ".submission.json")
        with ThreadPoolExecutor(max_workers=1) as pool:
            w.manager.request_blocking("evm_setAutomine", [False])
            try:
                sibling = w.eth.send_transaction(siblingTx)
                job = pool.submit(operation)
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline and not job.done():
                    try:
                        if journal.is_file() and readRecord(journal, 32768).get("outerHash"):
                            break
                    except (FileNotFoundError, json.JSONDecodeError):
                        pass
                    time.sleep(0.1)
                require(journal.is_file() and readRecord(journal, 32768).get("outerHash"), "missing pending submission")
                if pendingPackage is not None:
                    reject("pending-receipt", "verify", "submission unresolved", "--package", pendingPackage)
                w.manager.request_blocking("evm_mine", [])
            finally:
                w.manager.request_blocking("evm_setAutomine", [True])
            job.result()
        other = w.eth.get_transaction_receipt(sibling)
        actual = w.eth.get_transaction_receipt(readRecord(journal, 32768)["outerHash"])
        require(actual.blockHash == other.blockHash and len(w.eth.get_block(actual.blockNumber).transactions) == 2,
                "transactions did not share a block")
        return other, actual

    unrelated, _ = mineTogether(approval, {"from": w.eth.accounts[7], "to": w.eth.accounts[8], "value": 1},
                                lambda: execute("approveA", path, sigs), pendingPackage=path)
    rejectPrepare("already-approved", "approveA", "already in effect")
    rejectPrepare("only-a-approved", "fund", "exact vault allowances")
    controlCall("residual-b", tokens[1].address, tokens[1].functions.approve(a["vault"], 1)._encode_transaction_data())
    path, revoke = prepare("revoke-b", "revokeB")
    sigs = [sign(path, i) for i in (0, 2)]
    gift = tokens[0].functions.mint(m["manager"], 1)._encode_transaction_data()
    giftReceipt, revokeReceipt = mineTogether(revoke, {"from": w.eth.accounts[7], "to": tokens[0].address, "data": gift},
        lambda: command("overlapping-balance-change", "execute", "--package", path, "--signature", *sigs,
                        error="inconclusive: sibling touches agreement accounts"))
    reject("ambiguous-on-reload", "verify", "inconclusive: sibling touches agreement accounts", "--package", path)
    require(safeOutcome(safe, revokeReceipt, revoke["safeTxHash"]) == "success"
            and tokens[0].functions.balanceOf(m["manager"]).call() == 1
            and tokens[1].functions.allowance(safe.address, a["vault"]).call() == 0, "unexpected shared-block outcome")
    proofs["overlappingSibling"] = {"block": revokeReceipt.blockNumber, "outerHash": Web3.to_hex(revokeReceipt.transactionHash),
                                    "siblingHash": Web3.to_hex(giftReceipt.transactionHash), "verification": "inconclusive"}
    path, _ = prepare("approve-b", "approveB")
    execute("approveB", path, [sign(path, i) for i in (0, 2)])

    # Move one unit through an actual signed transfer, then return it from its independent recipient.
    recipient = w.eth.accounts[6]
    controlCall("one-unit-short", tokens[1].address, tokens[1].functions.transfer(recipient, 1)._encode_transaction_data())
    rejectPrepare("insufficient-balance", "fund", "insufficient Safe token balance")
    fixture("restore-unit", tokens[1].functions.transfer(safe.address, 1), recipient)
    path, funding = prepare("fund", "fund")
    sigs = [sign(path, i) for i in (0, 2)]
    fixture("block-final-budget-leg", tokens[1].functions.setFault(safe.address, a["escrow"], 1))
    reject("blocked-funding-preflight", "execute", "GS013", "--package", path, "--signature", *sigs)
    # Force inclusion of the failing signed call with explicit gas to observe atomic rollback after the last leg.
    fn = signedAction(w, m, funding, [readRecord(file, 1024) for file in sigs])
    journal = run / ("safe-" + funding["safeTxHash"] + ".submission.json")
    before = custodyAt(w, m, w.eth.block_number)
    nonce = w.eth.get_transaction_count(sender)
    newRecord(journal, {"executor": sender, "executorNonce": nonce, "afterBlock": w.eth.block_number,
              "safeTxHash": funding["safeTxHash"], "dataHash": Web3.to_hex(Web3.keccak(hexstr=fn._encode_transaction_data()))})
    failed = w.eth.wait_for_transaction_receipt(fn.transact({"from": sender, "gas": 2_000_000, "nonce": nonce}))
    newRecord(run / "atomic-fund-revert.json", wire(failed))
    proofs["fundRevert"] = verifyReceipt(w, m, funding, failed)
    require(failed.status == 0 and custodyAt(w, m, failed.blockNumber) == before, "partial custody persisted")
    reject("recovered-outer-revert", "verify", "Safe action was not executed", "--package", path)
    fixture("restore-budget-leg", tokens[1].functions.setFault(safe.address, a["escrow"], 0))
    execute("fund", path, sigs, target="safe-retry-local")
    require(json.loads(make("safe-verify", PACKAGE=path)) == proofs["fund"], "funding verification mismatch")
    rejectPrepare("repeated-funding", "fund", "wrong funding or activation state")
    make("safe-refresh-local", TERMS=terms)
    preview = json.loads(make("safe-preview"))
    require(preview["preflight"]["seed"]["amount0"] == "598173777", "unexpected opening quote")
    path, pkg = prepare("delayed-activation", "activate")
    sign(path, 0)
    atTime(int(pkg["effects"]["opening"]["reference"]["updatedAt"]) + 61)
    reject("stale-second-signature", "sign", "invalid opening observation", "--package", path,
           "--owner", pkg["owners"][2], "--reviewed-digest", pkg["safeTxHash"], "--output", run / "stale-sig.json")
    require(contract(w, "CompensationEscrow", a["escrow"]).functions.earned().call() == 0
            and vault.functions.start().call() == 0, "premature entitlement")
    make("safe-refresh-local", TERMS=terms)
    path, activation = prepare("activate", "activate")
    sigs = [sign(path, i) for i in (0, 2)]
    # Explore the exclusive cutoff on an isolated snapshot of the same fully funded, signed draft.
    snapshot = w.manager.request_blocking("evm_snapshot", [])
    cutoff = int(activation["effects"]["activationCutoff"])
    adapter = contract(w, "MockOpeningReferenceAdapter", a["adapter"]).functions
    observation = list(adapter.observation().call())
    observation[7] = cutoff
    w.manager.request_blocking("evm_setNextBlockTimestamp", [cutoff])
    fresh = fixture("cutoff-branch-reference", adapter.publish(observation))
    require(w.eth.get_block(fresh.blockNumber).timestamp == adapter.observation().call()[7] == cutoff,
            "cutoff control requires a fresh reference")
    reject("missed-activation-cutoff", "execute", "activation cutoff reached", "--package", path, "--signature", *sigs)
    require(w.manager.request_blocking("evm_revert", [snapshot]), "failed to restore pre-cutoff branch")
    execute("activate", path, sigs)
    # At a later block only the projection grows without a checkpoint. Verification still reads the receipt block.
    activationProof = proofs["activate"]
    atTime(int(activationProof["activated"]["start"]) + 17)
    hook = contract(w, "ServiceHook", a["hook"]).functions
    require(hook.qualifyingSeconds().call() == 0 and hook.projectedSeconds().call() == 17,
            "persisted and projected service not distinguished")
    require(json.loads(make("safe-verify", PACKAGE=path)) == activationProof, "opening verification mismatch")
    rejectPrepare("repeated-activation", "activate", "wrong funding or activation state")
    # Historical funding proofs still reconcile after the later activation drained some vault idle assets.
    require(json.loads(make("safe-verify", PACKAGE=run / "fund.json")) == proofs["fund"], "later state attributed to funding")
    proofs["preview"] = preview
    proofs["approvalSibling"] = Web3.to_hex(unrelated.transactionHash)
    newRecord(run / "funding-summary.json", proofs)
    return proofs
