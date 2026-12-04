"""Read-only proof of the supported SafeL2 v1.4.1 single-operation invoice path."""

import rlp
from web3 import Web3
from web3.logs import DISCARD

from invoiceEvidence import need
from safeTransaction import ZERO, executionCall, releaseContract, transaction, verifiedDigest

# Slot defined by v1.4.1 GuardManager. A guard can run additional calls during execution.
GUARD_SLOT = int("4a204f620c8c5ccdca3fd54d003badd85ba500436a431f0cbda4f558c93c34c8", 16)


# Bind the reviewed proxy/singleton and signed operation to the canonical single-transaction receipt.
def checkedExecution(w, receipt, header, terms):
    from safeAccept import isolateMovement
    isolateMovement(w, terms, header, receipt)
    proxy = terms.treasury
    n = header.number
    need(receipt.transactionHash == header.transactions[receipt.transactionIndex]
         and receipt.blockHash == header.hash and receipt.status == 1 and receipt.to == proxy,
         f"block/{n}/safe", "cannot isolate successful outer Safe transaction")
    releaseContract(w, "SafeProxy", proxy, n-1)
    slot = w.eth.get_storage_at(proxy, 0, n-1)
    need(len(slot) == 32 and slot[:12] == bytes(12), "creation.singleton", "invalid proxy singleton slot")
    singleton = Web3.to_checksum_address(slot[-20:])
    impl = releaseContract(w, "SafeL2", singleton, n-1)
    safe = w.eth.contract(address=proxy, abi=impl.abi)
    need(w.eth.get_storage_at(proxy, GUARD_SLOT, n-1) == bytes(32), "safe.guard", "unsupported guarded execution", "unsupported")
    outer = w.eth.get_transaction(receipt.transactionHash)
    need(outer.hash == receipt.transactionHash and outer.blockHash == header.hash and outer.to == proxy and outer.value == 0,
         "safe.outer", "Safe transaction inclusion or value differs")
    fn, args = safe.decode_function_input(outer.input)
    need(fn.fn_name == "execTransaction" and args["value"] == args["gasPrice"] == args["baseGas"] == 0
         and args["gasToken"] == args["refundReceiver"] == ZERO, "safe.payload", "unsupported Safe operation", "unsupported")
    owners = safe.functions.getOwners().call(block_identifier=n-1)
    nonce = safe.functions.nonce().call(block_identifier=n-1)
    need(len(set(owners)) == 3 and safe.functions.getThreshold().call(block_identifier=n-1) == 2 and
         safe.functions.nonce().call(block_identifier=n) == nonce+1 and len(args["signatures"]) == 130,
         "safe.authorization", "unsupported threshold, nonce or signature format")
    tx = transaction(args["to"], Web3.to_hex(args["data"]), nonce, args["operation"])
    tx["safeTxGas"] = str(args["safeTxGas"])
    digest = verifiedDigest(w, safe, tx, n-1)
    signatures = [Web3.to_hex(args["signatures"][i:i+65]) for i in (0,65)]
    canonical = executionCall(w, safe, tx, signatures, owners)
    need(Web3.to_hex(outer.input) == canonical._encode_transaction_data(), "safe.authorization", "signed payload differs")
    success = [e for e in safe.events.ExecutionSuccess().process_receipt(receipt, errors=DISCARD) if e.address == proxy]
    failures = [e for e in safe.events.ExecutionFailure().process_receipt(receipt, errors=DISCARD) if e.address == proxy]
    need(len(success) == 1 and not failures and Web3.to_hex(success[0].args.txHash) == digest and success[0].args.payment == 0,
         "safe.execution", "no matching successful inner execution")
    return args, dict(safe=proxy, singleton=singleton, safeTxHash=digest, executionLogIndex=success[0].logIndex)


# A reviewed delegatecall with these exact constructor bytes creates in the proxy context and emits there.
def nestedCreation(w, vault, terms, init, receipt, header):
    args, proof = checkedExecution(w, receipt, header, terms)
    need(args["operation"] == 1, "creation.operation", "creation requires Safe delegatecall")
    helper = releaseContract(w, "CreateCall", args["to"], header.number-1)
    expected = helper.functions.performCreate(0, init)._encode_transaction_data()
    need(Web3.to_hex(args["data"]) == expected, "creation.initCode", "helper payload differs from revision-one constructor")
    found = [e for e in helper.events.ContractCreation().process_receipt(receipt, errors=DISCARD) if e.address == terms.treasury]
    need(len(found) == 1 and found[0].args.newContract == vault and found[0].logIndex < proof["executionLogIndex"],
         "creation.event", "missing matching creation event from Safe")
    creator = bytes.fromhex(terms.treasury[2:])
    accountNonce = w.eth.get_transaction_count(terms.treasury, header.number-1)
    derived = Web3.to_checksum_address(Web3.keccak(rlp.encode([creator, accountNonce]))[-20:])
    need(derived == vault, "creation.address", "Safe account CREATE nonce yields another vault")
    return dict(kind="safe-create", helper=helper.address, creationLogIndex=found[0].logIndex, **proof)


# Admit only a direct Safe CALL to the product entry point corresponding to each observed action.
def safeActions(w, cs, terms, product, receipts, headers, creationHash):
    methods = {"Funded":"fund", "Activated":"activate", "PartyAccepted":"accept", "TermsPublished":"revise",
               "Cancelled":"cancel", "LiquidityExited":"exitLiquidity", "IdleWithdrawn":"withdrawIdle",
               "CompensationClaimed":"claim", "BudgetRefunded":"refund"}
    verified = set()
    for e in product:
        key, name = e["transactionHash"], e["name"]
        r = receipts[key]
        if key == creationHash or name not in (*methods, "PeriodClosed"):
            continue
        if r.to != terms.treasury:
            protected = (name in ("Funded","Activated","TermsPublished","LiquidityExited","IdleWithdrawn")
                         or name == "PartyAccepted" and e["args"]["party"] == terms.treasury
                         or name == "Cancelled" and e["args"]["caller"] == terms.treasury
                         or name == "PeriodClosed" and e["args"]["reason"] == 5)
            need(not protected, "safe.target", "treasury action lacks a supported outer Safe call", "unsupported")
            continue
        args, _ = checkedExecution(w, r, headers[r.blockNumber], terms)
        target = cs["escrow"] if name in ("CompensationClaimed","BudgetRefunded") else cs["vault"]
        need(args["operation"] == 0 and args["to"] == target.address, "safe.target", "expected single product CALL")
        fn, _ = target.decode_function_input(args["data"])
        allowed = ("terminate","finalizeExpiry") if name == "PeriodClosed" else (methods[name],)
        need(fn.fn_name in allowed, "safe.action", "inner selector differs from product event")
        verified.add(key)
    return verified
