"""Prepare, review, separately sign and reconcile one Safe treasury acceptance on owned Anvil IPC."""

import argparse
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from web3 import IPCProvider, Web3
from deployment import checkSigner, deployAgreement, saveJournal, validateDeploymentBindings, verifyConstruction, wire
from environment import contract, endpointId, require
from safeTransaction import (events, executionCall, localInstance, localSignature, recoverOwner,
                             safeContract, safeOutcome, transaction, verifiedDigest)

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
def packageAt(w, m, block):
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
            and terms.bindings.referenceAdapter == terms.bindings.referenceSource == a["adapter"]
            and read(v.state()) == 0 and read(v.treasuryAcceptedRevision()) == 0
            and block.timestamp < terms.activationCutoff, "treasury acceptance unavailable")
    data = v.accept(expected)._encode_transaction_data()
    tx = transaction(a["vault"], data, read(safe.functions.nonce()))
    digest = verifiedDigest(w, safe, tx, block.number)
    require(w.eth.get_block(block.number).hash == block.hash, "observation block replaced")
    return {"schema": SCHEMA, "chainId": str(w.eth.chain_id), "runId": m["runId"], "safe": safe.address,
            "vault": a["vault"], "manager": m["manager"], "owners": owners, "threshold": str(threshold),
            "deploymentBlockHash": "0x" + m["anchor"]["hash"], "revision": str(terms.revision),
            "termsHash": expected, "transaction": tx, "safeTxHash": digest,
            "observation": {"number": str(block.number), "hash": Web3.to_hex(block.hash)},
            "action": f"Record the Safe treasury's consent to AgreementVault revision {terms.revision} "
                      f"with terms hash {expected}. Transfer 0 ETH. Approve no tokens."}


# Rebuild every field from trusted config, deployed code and the specified canonical observation.
def inspectPackage(w, m, package, live=True):
    number = package["observation"]["number"]
    require(isinstance(number, str) and re.fullmatch(r"[0-9]{1,20}", number)
            and m["anchor"]["number"] <= int(number) <= w.eth.block_number, "invalid observation block")
    rebuilt = packageAt(w, m, w.eth.get_block(int(number)))
    require(package == rebuilt, "package differs from verified observation")
    if live:
        current = packageAt(w, m, w.eth.get_block("latest"))
        require(current["termsHash"] == rebuilt["termsHash"], "terms changed")
        require(current["transaction"]["nonce"] == rebuilt["transaction"]["nonce"], "Safe nonce consumed")
        require(dict(current, observation=rebuilt["observation"]) == rebuilt, "agreement or wallet changed")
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
    return {"schema": SCHEMA + ".signature", "owner": owner, "safeTxHash": reviewed, "signature": sig}


# Reopen detached records and independently recover their signers before constructing execTransaction.
def signedAcceptance(w, m, package, records):
    safe = safeContract(w, m["safeLocal"])
    tx = package["transaction"]
    require(len(records) == 2, "two signatures required")
    signatures = []
    for record in records:
        sig = record["signature"]
        owner = recoverOwner(w.eth.chain_id, safe.address, tx, sig)
        require(record == {"schema": SCHEMA + ".signature", "owner": owner, "safeTxHash": package["safeTxHash"],
                           "signature": sig}, "altered detached signature")
        signatures.append(sig)
    return executionCall(w, safe, tx, signatures, package["owners"])


# Compare contract-backed custody and both token balances on each side of a single mined transaction.
def custodyAt(w, m, block):
    a = m["addresses"]
    vault = contract(w, "AgreementVault", a["vault"]).functions
    escrow = contract(w, "CompensationEscrow", a["escrow"]).functions
    reads = [vault.fundedPrincipal0(), vault.fundedPrincipal1(), vault.start(), vault.scheduledEnd(),
             vault.positionId(), escrow.fundedBudget(), vault.managerAcceptedRevision()]
    for role in ("token0", "token1"):
        token = contract(w, "CustodyToken", a[role]).functions
        reads.extend(token.balanceOf(addr) for addr in (m["treasury"], m["manager"], a["vault"], a["escrow"]))
        reads.append(token.allowance(m["treasury"], a["vault"]))
    return [fn.call(block_identifier=block) for fn in reads]


# Reconcile canonical inclusion, exact outer input, Safe outcome, acceptance event, nonce and token custody.
def verifyReceipt(w, m, package, receipt):
    block = w.eth.get_block(receipt.blockNumber)
    require(block.hash == receipt.blockHash and list(block.transactions) == [receipt.transactionHash],
            "verification requires a canonical single-transaction local block")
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
    n = block.number
    preNonce, postNonce = [safe.functions.nonce().call(block_identifier=b) for b in (n - 1, n)]
    expectedNonce = int(package["transaction"]["nonce"])
    require(postNonce == preNonce + (outcome != "outer-revert")
            and (outcome == "outer-revert" or preNonce == expectedNonce), "unexpected Safe nonce change")
    vault = contract(w, "AgreementVault", package["vault"])
    party = events(vault.events.PartyAccepted, receipt, vault.address)
    consent = [vault.functions.treasuryAcceptedRevision().call(block_identifier=b) for b in (n - 1, n)]
    require(custodyAt(w, m, n - 1) == custodyAt(w, m, n), "custody, activation or manager consent changed")
    require(all(log.address in (safe.address, vault.address) for log in receipt.logs), "unexpected emitting contract")
    if outcome == "success":
        expected = {"revision": int(package["revision"]), "termsHash": Web3.to_bytes(hexstr=package["termsHash"]),
                    "party": safe.address}
        require(party == [expected] and consent == [0, expected["revision"]]
                and vault.functions.termsHash().call(block_identifier=n) == expected["termsHash"],
                "missing or mismatched treasury consent")
    else:
        require(not party and consent[0] == consent[1], "failed action changed consent")
    require(w.eth.get_block(n).hash == block.hash, "receipt block replaced")
    return {"outcome": outcome, "safeTxHash": package["safeTxHash"], "outerHash": Web3.to_hex(outer.hash),
            "executorNonce": str(outer.nonce), "safeNonceBefore": str(preNonce), "safeNonceAfter": str(postNonce),
            "block": n, "blockHash": Web3.to_hex(block.hash), "treasuryAcceptedRevision": str(consent[1])}


# Journal the intended sender nonce before sending, and keep the full receipt even if reconciliation fails.
def executeAcceptance(w, m, package, records, journal):
    fn = signedAcceptance(w, m, package, records)
    sender = m["safeLocal"]["executor"]
    require(sender in w.eth.accounts and fn.call({"from": sender}) is True, "Safe preflight failed")
    nonce = w.eth.get_transaction_count(sender, "pending")
    intent = {"executor": sender, "executorNonce": nonce, "afterBlock": w.eth.block_number,
              "safeTxHash": package["safeTxHash"], "dataHash": Web3.to_hex(Web3.keccak(hexstr=fn._encode_transaction_data()))}
    newRecord(journal, intent)
    txHash = fn.transact({"from": sender, "nonce": nonce})
    intent["outerHash"] = Web3.to_hex(txHash)
    saveJournal(journal, intent)
    receipt = w.eth.wait_for_transaction_receipt(txHash, timeout=45)
    intent["receipt"] = wire(receipt)
    saveJournal(journal, intent)
    return verifyReceipt(w, m, package, receipt)


# Resolve an interrupted submission by recorded hash or sender/nonce; this path performs reads only.
def recoverReceipt(w, m, package, journal):
    intent = readRecord(journal, 32768)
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
    tx = w.eth.get_transaction(txHash)
    require(tx.nonce == intent["executorNonce"] and Web3.to_hex(Web3.keccak(tx.input)) == intent["dataHash"],
            "executor transaction replaced or journal mismatch")
    return w.eth.get_transaction_receipt(txHash)


# Dispatch only the local fixture and typed accept workflow; all paths are supplied by the operator.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("draft", "prepare", "inspect", "sign", "execute", "verify"))
    for field in ("manifest", "package", "output", "ipc"):
        parser.add_argument("--" + field, type=Path, required=field in ("manifest", "ipc"))
    parser.add_argument("--signature", type=Path, nargs="*", default=[])
    parser.add_argument("--owner")
    parser.add_argument("--reviewed-digest")
    parser.add_argument("--account")
    opts = parser.parse_args()
    ipc = opts.ipc.resolve(strict=True)
    w = Web3(IPCProvider(str(ipc), timeout=45))
    instance = localInstance(w)
    config = {"network": "local", "chainId": 31337, "rpc": str(ipc), "fixtureAssets": True}
    if opts.command == "draft":
        result = deployAgreement(w, config, opts.manifest, "local", localSafe=True)
        print("Mined local Safe draft", result["runId"], result["addresses"]["vault"])
        return
    m = readRecord(opts.manifest, 2_000_000)
    require(m["status"] == "complete" and m["mode"] == "local" and m["safeLocal"]["instance"] == instance
            and m["endpointId"] == endpointId(config), "wrong endpoint or deployment identity")
    validateDeploymentBindings(w, config, m)
    verifyConstruction(w, m, localSafe=True)
    if opts.command == "prepare":
        result = packageAt(w, m, w.eth.get_block("latest"))
        newRecord(opts.package, result)
    else:
        result = inspectPackage(w, m, readRecord(opts.package, 8192), live=opts.command != "verify")
        if opts.command == "sign":
            output = signPackage(w, m, result, opts.owner, opts.reviewed_digest, opts.account)
            newRecord(opts.output, output)
            print("Saved verified signature for", output["owner"])
            return
        if opts.command in ("execute", "verify"):
            journal = opts.manifest.parent / ("safe-" + result["safeTxHash"] + ".submission.json")
            if opts.command == "execute":
                require(len(opts.signature) == 2, "two signatures required")
                result = executeAcceptance(w, m, result, [readRecord(p, 1024) for p in opts.signature], journal)
            else:
                result = verifyReceipt(w, m, result, recoverReceipt(w, m, result, journal))
            print(json.dumps(result, indent=2))
            require(result["outcome"] == "success", "Safe acceptance was not executed")
            return
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
