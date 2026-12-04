"""Prepare, review, separately sign and reconcile typed Safe treasury actions on owned Anvil IPC."""

import argparse
import fcntl
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from web3 import IPCProvider, Web3
from web3.exceptions import TransactionNotFound, Web3Exception
from deployment import checkSigner, deployAgreement, sendOperation, saveJournal, validateDeploymentBindings, verifyConstruction, wire
from environment import checkNetwork, contract, endpointId, require
from safeTransaction import (events, executionCall, localInstance, localSignature, recoverOwner,
                             safeContract, safeOutcome, sepoliaPin, transaction, verifiedDigest)

from lifecycle import prepareAction
from safeCloseout import CLOSEOUT, DIRECT, SCHEMA as CLOSE_SCHEMA, closeAction, closeCall, comparableClose, verifyClose
from safeFunding import ACTIONS, SCHEMA as FUNDING_SCHEMA, custodyAt, fundingAction, openingPreview, verifyFunding

SCHEMA = "unison.safe-accept.v1"


# Reject duplicate keys, including those in nested objects, before interpreting imported JSON.
def uniqueFields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


# Read a bounded regular file and reject ambiguous wire shapes by comparison with regenerated records.
def readRecord(path, limit):
    require(path and stat.S_ISREG(path.stat().st_mode), "expected regular JSON file")
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    require(len(raw) <= limit, "input exceeds size limit")
    value = json.loads(raw, object_pairs_hook=uniqueFields)
    require(type(value) is dict, "expected JSON object")
    return value


# Reserve outputs exclusively, including the submission intent before contacting the node.
def newRecord(path, obj):
    require(path, "output path required")
    with path.open("x") as dest:
        json.dump(obj, dest, indent=2, allow_nan=False)
        dest.write("\n")
        dest.flush()
        os.fsync(dest.fileno())


# Observe the current supported roles, agreement and only authorized calldata at a canonical block.
def packageAt(w, m, block, kind="accept"):
    p, a = m["safeLocal"], m["addresses"]
    safe = safeContract(w, p)
    v = contract(w, "AgreementVault", a["vault"]).functions
    # All decision reads use one historical state, including on later verification.
    def read(fn):
        return fn.call(block_identifier=block.number)

    owners = read(safe.functions.getOwners())
    threshold = read(safe.functions.getThreshold())
    sentinel = Web3.to_checksum_address("0x" + "00" * 19 + "01")
    require(owners == p["owners"] and threshold == 2 and read(safe.functions.getModulesPaginated(sentinel, 1))
            == [[], sentinel], "unexpected Safe authorities")
    for label in ("guard_manager.guard.address", "fallback_manager.handler.address"):
        require(int.from_bytes(w.eth.get_storage_at(safe.address, Web3.keccak(text=label), block.number), "big") == 0,
                "unsupported Safe guard or handler")
    terms = read(v.currentTerms())
    expected = Web3.to_hex(read(v.termsHash()))
    require(terms.treasury == safe.address and terms.manager == m["manager"] and terms.revision >= 2
            and terms.bindings.referenceAdapter == terms.bindings.referenceSource == a["adapter"], "unsupported parties or reference")
    if kind == "accept":
        schema = SCHEMA
        require(read(v.state()) == 0 and read(v.treasuryAcceptedRevision()) == 0
                and block.timestamp < terms.activationCutoff, "treasury acceptance unavailable")
        fn = v.accept(expected)
        description = (f"Record the Safe treasury's consent to AgreementVault revision {terms.revision} "
                       f"with terms hash {expected}. Transfer 0 ETH. Approve no tokens.")
        extra = {}
    elif kind in CLOSEOUT:
        schema = CLOSE_SCHEMA
        fn, description, effects = closeAction(w, m, kind, block, terms)
        extra = {"kind": kind, "effects": effects}
    else:
        schema = FUNDING_SCHEMA
        fn, description, effects = fundingAction(w, m, kind, block, terms, expected)
        extra = {"kind": kind, "effects": effects}
    if kind in DIRECT:
        sender = m["manager"] if kind == "claim" else p["executor"]
        tx = {"from": sender, "to": fn.address, "data": fn._encode_transaction_data(), "value": "0",
              "nonce": str(w.eth.get_transaction_count(sender, block.number))}
        identity = {"directTransaction": tx}
    else:
        tx = transaction(fn.address, fn._encode_transaction_data(), read(safe.functions.nonce()))
        identity = {"transaction": tx, "safeTxHash": verifiedDigest(w, safe, tx, block.number)}
    require(w.eth.get_block(block.number).hash == block.hash, "observation block replaced")
    return {"schema": schema, "chainId": str(w.eth.chain_id), "runId": m["runId"], "safe": safe.address,
            "vault": a["vault"], "manager": m["manager"], "owners": owners, "threshold": str(threshold),
            "deploymentBlockHash": "0x" + m["anchor"]["hash"], "revision": str(terms.revision),
            "termsHash": expected, **identity,
            "observation": {"number": str(block.number), "hash": Web3.to_hex(block.hash)},
            "action": description, **extra}


# Rebuild every field from trusted config, deployed code and the specified canonical observation.
def inspectPackage(w, m, package, live=True):
    number = package["observation"]["number"]
    require(isinstance(number, str) and re.fullmatch(r"[0-9]{1,20}", number)
            and m["anchor"]["number"] <= int(number) <= w.eth.block_number, "invalid observation block")
    kind = package.get("kind", "accept")
    rebuilt = packageAt(w, m, w.eth.get_block(int(number)), kind)
    require(json.dumps(package, sort_keys=True) == json.dumps(rebuilt, sort_keys=True),
            "package differs from verified observation")
    if live:
        current = packageAt(w, m, w.eth.get_block("latest"), kind)
        require(current["termsHash"] == rebuilt["termsHash"], "terms changed")
        key = "directTransaction" if kind in DIRECT else "transaction"
        require(current[key]["nonce"] == rebuilt[key]["nonce"], "sender nonce consumed" if kind in DIRECT else "Safe nonce consumed")
        if kind in CLOSEOUT:
            current = comparableClose(current)
            expected = comparableClose(rebuilt)
        else:
            expected = rebuilt
        require(dict(current, observation=rebuilt["observation"]) == expected, "agreement or wallet changed")
    return rebuilt


# Require an explicitly reviewed digest and recover the same requested owner from either signer facility.
def signPackage(w, m, package, owner, reviewed, account):
    require(reviewed == package["safeTxHash"], "pass the digest from independent inspection")
    require(owner in package["owners"], "signer is not a Safe owner")
    safe = safeContract(w, m["safeLocal"])
    if account:
        checkSigner(account, owner)
        sig = subprocess.check_output(["cast", "wallet", "sign", "--no-hash", "--account", account, reviewed],
                                      text=True).strip()
    else:
        sig = localSignature(w, safe, package["transaction"], owner)
    require(recoverOwner(w.eth.chain_id, safe.address, package["transaction"], sig) == owner, "wrong signer")
    return {"schema": package["schema"] + ".signature", "owner": owner, "safeTxHash": reviewed, "signature": sig}


# Reopen detached records and independently recover their signers before constructing execTransaction.
def signedAction(w, m, package, records):
    safe = safeContract(w, m["safeLocal"])
    tx = package["transaction"]
    require(len(records) == 2, "two signatures required")
    signatures = []
    for record in records:
        sig = record["signature"]
        owner = recoverOwner(w.eth.chain_id, safe.address, tx, sig)
        require(record == {"schema": package["schema"] + ".signature", "owner": owner, "safeTxHash": package["safeTxHash"],
                           "signature": sig}, "altered detached signature")
        signatures.append(sig)
    return executionCall(w, safe, tx, signatures, package["owners"])


# Attribute parent-to-block state changes only when every sibling trace is disjoint from verified accounts.
def checkSiblings(w, m, block, receipt):
    hashes = block.transactions
    require(block.hash == receipt.blockHash and hashes[receipt.transactionIndex] == receipt.transactionHash,
            "receipt is not canonically included")
    require(len(hashes) <= 64, "inconclusive: block exceeds trace limit")
    watched = {address.lower() for address in [*m["addresses"].values(), m["treasury"], m["manager"]]}
    for txHash in hashes:
        if txHash == receipt.transactionHash:
            continue
        checkSiblingTrace(w, block, txHash, watched, m.get("network") == "sepolia")


# Require a complete transaction- and block-bound trace before attributing block-end state to another call.
def checkSiblingTrace(w, block, txHash, watched, sepolia):
    sibling = w.eth.get_transaction(txHash)
    supported = (0, 1, 2, 3, 126) if sepolia else (0, 1, 2, 3)
    require(sibling.type in supported and sibling.blockHash == block.hash and sibling.hash == txHash,
            "inconclusive sibling transaction type or inclusion")
    if sibling.type == 126:
        require(sibling["from"].lower() not in watched, "inconclusive deposit touches a watched account")
    try:
        traces = w.manager.request_blocking("trace_transaction", [Web3.to_hex(txHash)])
    except (Web3Exception, ValueError, OSError) as error:
        raise ValueError("inconclusive: sibling trace unavailable") from error
    require(traces and len(traces) <= 1024, "inconclusive sibling trace")
    paths = {tuple(trace["traceAddress"]) for trace in traces if isinstance(trace.get("traceAddress"), list)}
    require(() in paths and len(paths) == len(traces), "inconclusive sibling call tree")
    for trace in traces:
        path = tuple(trace["traceAddress"])
        children = trace.get("subtraces")
        require(type(children) is int and 0 <= children < len(traces)
                and all((*path, i) in paths for i in range(children))
                and trace.get("transactionHash") == Web3.to_hex(txHash)
                and trace.get("blockHash") == Web3.to_hex(block.hash), "inconclusive sibling trace identity")
        required = {"call": ("from", "to"), "create": ("from",), "suicide": ("address", "refundAddress")}
        kind, action = trace.get("type"), trace.get("action") or {}
        require(kind in required and all(Web3.is_address(action.get(k)) for k in required[kind]),
                "inconclusive sibling effect")
        result = trace.get("result") or {}
        require(kind != "create" or trace.get("error") or Web3.is_address(result.get("address")),
                "inconclusive created address")
        touched = [*action.values(), *result.values()]
        require(not any(isinstance(value, str) and value.lower() in watched for value in touched),
                "inconclusive: sibling touches agreement accounts")


# Isolate the financial action from every sibling before using block-end custody or Safe nonce evidence.
def isolateMovement(w, terms, block, receipt):
    if len(block.transactions) == 1:
        require(receipt.transactionHash == block.transactions[0] and receipt.blockHash == block.hash, "Wrong movement inclusion.")
        return
    require(terms.chainId == 1301, "Cannot isolate transfers in a multi-transaction block.")
    context = dict(network="sepolia", treasury=terms.treasury, manager=terms.manager,
                   addresses=dict(vault=terms.vault, **terms.bindings._asdict()))
    checkSiblings(w, context, block, receipt)


# Reconcile canonical inclusion, exact outer input, Safe outcome, acceptance event, nonce and token custody.
def verifyReceipt(w, m, package, receipt):
    block = w.eth.get_block(receipt.blockNumber)
    safe = safeContract(w, m["safeLocal"])
    outer = w.eth.get_transaction(receipt.transactionHash)
    require(outer["from"] == m["safeLocal"]["executor"] and outer.to == safe.address and outer.value == 0,
            "wrong outer sender, target or value")
    decoded, args = safe.decode_function_input(outer.input)
    require(decoded.fn_name == "execTransaction" and len(args["signatures"]) == 130, "wrong outer call")
    sigs = [Web3.to_hex(args["signatures"][offset:offset + 65]) for offset in (0, 65)]
    fn = executionCall(w, safe, package["transaction"], sigs, package["owners"])
    require(Web3.to_hex(outer.input) == fn._encode_transaction_data(), "mined calldata differs from package")
    outcome = safeOutcome(safe, receipt, package["safeTxHash"])
    try:
        checkSiblings(w, m, block, receipt)
    except ValueError as error:
        raise ValueError(f"Safe receipt outcome {outcome}; effect verification: {error}") from error
    n = block.number
    preNonce, postNonce = [safe.functions.nonce().call(block_identifier=b) for b in (n - 1, n)]
    expectedNonce = int(package["transaction"]["nonce"])
    require(postNonce == preNonce + (outcome != "outer-revert")
            and (outcome == "outer-revert" or preNonce == expectedNonce), "unexpected Safe nonce change")
    vault = contract(w, "AgreementVault", package["vault"])
    party = events(vault.events.PartyAccepted, receipt, vault.address)
    consent = [vault.functions.treasuryAcceptedRevision().call(block_identifier=b) for b in (n - 1, n)]
    before, after = [custodyAt(w, m, height) for height in (n - 1, n)]
    effects = {}
    if package.get("kind") in CLOSEOUT:
        require(not party and consent[0] == consent[1], "unexpected consent change")
        effects = verifyClose(w, m, package, receipt, before, after, outcome == "success")
    elif outcome != "success":
        require(not party and consent[0] == consent[1] and before == after, "failed action changed state")
    elif package.get("kind"):
        require(not party and consent[0] == consent[1], "unexpected consent change")
        effects = verifyFunding(w, m, package, receipt, before, after)
    else:
        expected = {"revision": int(package["revision"]), "termsHash": Web3.to_bytes(hexstr=package["termsHash"]),
                    "party": safe.address}
        require(before == after and all(log.address in (safe.address, vault.address) for log in receipt.logs),
                "unexpected acceptance effects")
        require(party == [expected] and consent == [0, expected["revision"]]
                and vault.functions.termsHash().call(block_identifier=n) == expected["termsHash"],
                "missing or mismatched treasury consent")
    require(w.eth.get_block(n).hash == block.hash, "receipt block replaced")
    return {"outcome": outcome, "safeTxHash": package["safeTxHash"], "outerHash": Web3.to_hex(outer.hash),
            "executorNonce": str(outer.nonce), "safeNonceBefore": str(preNonce), "safeNonceAfter": str(postNonce),
            "block": n, "blockHash": Web3.to_hex(block.hash), "treasuryAcceptedRevision": str(consent[1]), **effects}


# Verify a permissionless transaction by its actual signed EOA envelope and the fixed-recipient product effects.
def verifyDirect(w, m, package, receipt):
    tx = w.eth.get_transaction(receipt.transactionHash)
    reviewed = package["directTransaction"]
    n = receipt.blockNumber
    block = w.eth.get_block(n)
    require(tx["from"] == reviewed["from"] and tx.to == reviewed["to"] and tx.value == 0
            and tx.nonce == int(reviewed["nonce"]) and Web3.to_hex(tx.input) == reviewed["data"],
            "mined direct call differs from reviewed payload")
    outcome = "success" if receipt.status == 1 else "outer-revert"
    try:
        checkSiblings(w, m, block, receipt)
    except ValueError as error:
        raise ValueError(f"Direct receipt outcome {outcome}; effect verification: {error}") from error
    before, after = [custodyAt(w, m, height) for height in (n - 1, n)]
    effects = verifyClose(w, m, package, receipt, before, after, receipt.status == 1)
    require(w.eth.get_block(n).hash == block.hash, "receipt block replaced")
    return dict(outcome=outcome, outerHash=Web3.to_hex(tx.hash), block=n, blockHash=Web3.to_hex(block.hash),
                sender=tx["from"], senderNonce=str(tx.nonce), **effects)


# Journal the intended sender nonce before sending, and keep the full receipt even if reconciliation fails.
def executeAction(w, m, package, records, journal, retryOuter=False):
    direct = package.get("directTransaction")
    if direct:
        require(not records and not retryOuter, "direct call uses its own reviewed sender nonce")
        sender = direct["from"]
        fn = closeCall(w, m, package["kind"])
        require(sender in w.eth.accounts and w.eth.get_transaction_count(sender, "pending") == int(direct["nonce"]),
                "pending or consumed sender nonce")
        fn.call({"from": sender})
    else:
        fn = signedAction(w, m, package, records)
        sender = m["safeLocal"]["executor"]
        require(sender in w.eth.accounts and fn.call({"from": sender}) is True, "Safe preflight failed")
    gas = fn.estimate_gas({"from": sender})
    gasLimit = min(w.eth.get_block("latest").gasLimit, gas + gas // 5)
    nonce = int(direct["nonce"]) if direct else w.eth.get_transaction_count(sender, "pending")
    intent = {"executor": sender, "executorNonce": nonce, "afterBlock": w.eth.block_number,
              **({"direct": direct} if direct else {"safeTxHash": package["safeTxHash"]}), "dataHash": Web3.to_hex(Web3.keccak(hexstr=fn._encode_transaction_data()))}
    if retryOuter:
        prior = recoverReceipt(w, m, package, journal)
        proof = verifyReceipt(w, m, package, prior)
        require(proof["outcome"] == "outer-revert" and proof["safeNonceAfter"] == package["transaction"]["nonce"],
                "retry requires a reconciled outer revert at the current nonce")
        archive = journal.with_suffix("." + proof["outerHash"] + ".json")
        saved = dict(readRecord(journal, 32768), outerHash=proof["outerHash"], receipt=wire(prior))
        if archive.exists():
            require(readRecord(archive, 32768) == saved, "prior submission archive differs")
        else:
            newRecord(archive, saved)
        saveJournal(journal, intent)
    else:
        newRecord(journal, intent)
    txHash = fn.transact({"from": sender, "nonce": nonce, "gas": gasLimit})
    intent["outerHash"] = Web3.to_hex(txHash)
    saveJournal(journal, intent)
    receipt = w.eth.wait_for_transaction_receipt(txHash, timeout=45)
    intent["receipt"] = wire(receipt)
    saveJournal(journal, intent)
    return verifyDirect(w, m, package, receipt) if direct else verifyReceipt(w, m, package, receipt)


# Resolve an interrupted submission by recorded hash or sender/nonce; this path performs reads only.
def recoverReceipt(w, m, package, journal):
    intent = readRecord(journal, 32768)
    direct = package.get("directTransaction")
    if direct:
        require(intent.get("direct") == direct and intent["executor"] == direct["from"]
                and intent["executorNonce"] == int(direct["nonce"]), "wrong direct submission journal")
    else:
        require(intent["safeTxHash"] == package["safeTxHash"] and intent["executor"] == m["safeLocal"]["executor"],
                "wrong submission journal")
    txHash = intent.get("outerHash")
    if not txHash:
        start, end = intent["afterBlock"], w.eth.block_number
        require(type(start) is int and 0 <= start <= end <= start + 256, "uncertain submission needs manual reconciliation")
        found = [tx for n in range(start + 1, end + 1) for tx in w.eth.get_block(n, full_transactions=True).transactions
                 if tx["from"] == intent["executor"] and tx.nonce == intent["executorNonce"]]
        require(len(found) == 1, "submission unresolved; inspect pending executor nonce before any retry")
        txHash = found[0].hash
    try:
        tx = w.eth.get_transaction(txHash)
        receipt = w.eth.get_transaction_receipt(txHash)
    except TransactionNotFound as error:
        raise ValueError("submission unresolved: canonical receipt unavailable; preserve the journal") from error
    require(tx.nonce == intent["executorNonce"] and Web3.to_hex(Web3.keccak(tx.input)) == intent["dataHash"],
            "executor transaction replaced or journal mismatch")
    return receipt


# Dispatch the owned local fixture, block-pinned reads and typed transaction workflows.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("draft", "prepare", "inspect", "sign", "execute", "verify", "preview",
                                           "manager-accept", "refresh-local", "execute-direct"))
    for field in ("manifest", "package", "output", "ipc"):
        parser.add_argument("--" + field, type=Path, required=field in ("manifest", "ipc"))
    parser.add_argument("--signature", type=Path, nargs="*", default=[])
    parser.add_argument("--owner")
    parser.add_argument("--reviewed-digest")
    parser.add_argument("--account")
    parser.add_argument("--action", choices=("accept", *ACTIONS, *CLOSEOUT), default="accept")
    parser.add_argument("--terms")
    parser.add_argument("--retry-outer", action="store_true")
    opts = parser.parse_args()
    ipc = opts.ipc.resolve(strict=True)
    w = Web3(IPCProvider(str(ipc), timeout=45))
    instance = localInstance(w)
    config = {"network": "local", "chainId": 31337, "rpc": str(ipc), "fixtureAssets": True}
    mode = "local"
    if w.eth.chain_id == 1301:
        config = dict(sepoliaPin(), rpc=str(ipc))
        mode = "fork-rehearsal"
        require(not opts.account, "fork rehearsal uses disposable owners only")
    if opts.command == "draft":
        if mode == "fork-rehearsal":
            checkNetwork(w, config)
        result = deployAgreement(w, config, opts.manifest, mode, localSafe=True)
        print("Mined local Safe draft", result["runId"], result["addresses"]["vault"])
        return
    m = readRecord(opts.manifest, 2_000_000)
    require(m["status"] == "complete" and m["mode"] == mode and m["safeLocal"]["instance"] == instance
            and m["endpointId"] == endpointId(config), "wrong endpoint or deployment identity")
    if mode == "fork-rehearsal":
        require(m["forkPin"] == {k: config[k] for k in ("block", "blockHash", "coreHash")}, "wrong manifest fork pin")
    validateDeploymentBindings(w, config, m)
    verifyConstruction(w, m, localSafe=True)
    if opts.command == "preview":
        block = w.eth.get_block("latest")
        vault = contract(w, "AgreementVault", m["addresses"]["vault"]).functions
        terms = Web3.to_hex(vault.termsHash().call(block_identifier=block.number))
        result = dict(openingPreview(vault, terms, block.number), termsHash=terms, block=block.number,
                      blockHash=Web3.to_hex(block.hash), activationCutoff=str(vault.activationCutoff().call(block_identifier=block.number)))
        require(w.eth.get_block(block.number).hash == block.hash, "preview block replaced")
    elif opts.command in ("manager-accept", "refresh-local"):
        manager = opts.command == "manager-accept"
        action, role = ("accept", "manager") if manager else ("publishOpening", "treasury")
        fn, actor = prepareAction(w, config, m, action, role, opts.terms, None, {})
        vault = contract(w, "AgreementVault", m["addresses"]["vault"])
        if manager:
            require(vault.functions.managerAcceptedRevision().call() != vault.functions.revision().call(),
                    "manager has already accepted")
        receipt = sendOperation(w, config, fn, actor if manager else m["safeLocal"]["executor"])
        if manager:
            checkSiblings(w, m, w.eth.get_block(receipt.blockNumber), receipt)
            require(vault.functions.managerAcceptedRevision().call(block_identifier=receipt.blockNumber)
                    == vault.functions.revision().call(block_identifier=receipt.blockNumber) and events(vault.events.PartyAccepted, receipt, vault.address) ==
                    [{"party": actor, "termsHash": Web3.to_bytes(hexstr=opts.terms),
                      "revision": vault.functions.revision().call(block_identifier=receipt.blockNumber)}],
                    "manager acceptance missing")
        result = {"action": action, "receipt": Web3.to_hex(receipt.transactionHash)}
    elif opts.command == "prepare":
        result = packageAt(w, m, w.eth.get_block("latest"), opts.action)
        newRecord(opts.package, result)
    else:
        result = inspectPackage(w, m, readRecord(opts.package, 8192), live=opts.command != "verify")
        direct = result.get("directTransaction")
        if opts.command == "sign":
            require(not direct, "permissionless call uses direct EOA submission")
            output = signPackage(w, m, result, opts.owner, opts.reviewed_digest, opts.account)
            newRecord(opts.output, output)
            print("Saved verified signature for", output["owner"])
            return
        if opts.command in ("execute", "execute-direct", "verify"):
            identity = ("direct-" + direct["from"] + "-" + direct["nonce"]) if direct else "safe-" + result["safeTxHash"]
            journal = opts.manifest.parent / (identity + ".submission.json")
            if opts.command != "verify":
                require((opts.command == "execute-direct") == bool(direct), "wrong submission path for action")
                require(len(opts.signature) == (0 if direct else 2), "two signatures required" if not direct else "unexpected signatures")
                with opts.manifest.open() as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    result = inspectPackage(w, m, result)
                    result = executeAction(w, m, result, [readRecord(p, 1024) for p in opts.signature],
                                           journal, opts.retry_outer)
            else:
                receipt = recoverReceipt(w, m, result, journal)
                result = verifyDirect(w, m, result, receipt) if direct else verifyReceipt(w, m, result, receipt)
            print(json.dumps(result, indent=2))
            require(result["outcome"] == "success", "direct action reverted" if direct else "Safe action was not executed")
            return
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
