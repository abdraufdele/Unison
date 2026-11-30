"""Exercise statement v2 with genuine threshold executions on one disposable chain and isolated branches."""

import argparse
import copy
import json
import os
import subprocess
import tempfile
from pathlib import Path

from web3 import Web3

from checkInvoice import fixture
from deployment import deployAgreement, sendOperation, signingEndpoint
from environment import ROOT, contract
from invoiceEvidence import Finding
from invoiceSafe import checkedExecution, nestedCreation
from lifecycle import prepareAction
from safeAccept import executeAction, inspectPackage, packageAt, signPackage
from safeDraft import createSafeVault
from safeTransaction import executionCall, localSignature, releaseContract, safeContract, safeOutcome, transaction, verifiedDigest
from verifyInvoice import InvoiceRPC, verifyFile


# Exercise the normal Make export and a separate read-only verifier process at each observed block.
def exercise(w, folder, focused):
    ipc = signingEndpoint(w)
    config = dict(network="local", chainId=31337, fixtureAssets=True, rpc=ipc)
    path = folder/"manifest.json"
    w.manager.request_blocking("anvil_setBlockTimestampInterval",[1])
    m = deployAgreement(w,config,path,"local",localSafe=True)
    a, profile = m["addresses"], m["safeLocal"]
    v = contract(w,"AgreementVault",a["vault"])
    escrow = contract(w,"CompensationEscrow",a["escrow"])
    tokens = [contract(w,"CustodyToken",a[key]) for key in ("token0","token1")]
    terms = Web3.to_hex(v.functions.termsHash().call())
    create = next(step["receipt"] for step in m["receipts"] if step["step"] == "create vault")
    receipt = w.eth.get_transaction_receipt(create["transactionHash"])
    assert receipt.to == m["treasury"] and receipt.contractAddress is None
    first, pin = receipt.blockNumber, Web3.to_hex(receipt.blockHash)
    env = dict(os.environ, IPC=ipc, MANIFEST=str(path), UNISON_INVOICE_RPC=ipc, CHAIN="31337", VAULT=v.address,
               DEPLOYMENT_BLOCK=str(first), DEPLOYMENT_HASH=pin, NETWORK="local", CONFIG="config/local.json", HUMAN="")
    invoice = folder/"invoice.json"
    sequence = 0

    # Use the installed operator's typed package, real signatures, journal and receipt reconciler.
    def action(kind):
        nonlocal sequence
        sequence += 1
        pkg = inspectPackage(w,m,packageAt(w,m,w.eth.get_block("latest"),kind))
        sigs = [signPackage(w,m,pkg,owner,pkg["safeTxHash"],None) for owner in profile["owners"][:2]] if "transaction" in pkg else []
        assert executeAction(w,m,pkg,sigs,folder/f"action-{sequence}.json")["outcome"] == "success"

    # Publish a fixture observation or accept through the independent manager using the existing typed call builder.
    def ordinary(kind, role):
        fn, sender = prepareAction(w,config,m,kind,role,terms,None,{})
        return sendOperation(w,config,fn,profile["executor"] if kind=="publishOpening" else sender)

    # A fresh verifier RPC gets only the file and independent pins, including for each corrupted input.
    def challenge(obj, field, status="mismatch", rpcType=InvoiceRPC):
        invoice.write_text(json.dumps(obj))
        rpc = rpcType(ipc)
        try:
            result = verifyFile(rpc,invoice,31337,v.address,first,pin,Web3.to_hex(w.eth.get_block("latest").hash))
        finally:
            rpc.http.close()
        assert result["status"] == status and (result.get("finding",{}).get("field")==field or
            any(row["field"]==field for row in result["differences"])), (field,result.get("finding"),result["differences"][:2])

    # Check cumulative rights independently in base units and keep snapshots pinned even after other branches run.
    def observe(label, q, paid, refund, funded=True):
        head = w.eth.get_block("latest")
        output = subprocess.check_output(["make","-s","statement"],cwd=ROOT,env=env,timeout=80)
        invoice.write_bytes(output)
        obj = json.loads(output)
        assert obj["schema"] == "unison.c1.statement.v2"
        proc = subprocess.run(["make","-s","verify-invoice"],cwd=ROOT,
                              env=env | dict(STATEMENT=str(invoice),AS_OF_HASH=Web3.to_hex(head.hash)),
                              capture_output=True,timeout=100)
        result = json.loads(proc.stdout)
        assert proc.returncode == 0 and result["status"] == "verified", (label,result.get("finding"),result["differences"][:4])
        assert result["supportedStatement"] == obj["schema"]
        rights = result["reconstructed"]["rights"]
        budget = 100_000_000 if funded else 0
        earned = budget*q//300
        assert [int(rights[k]) for k in ("q","funded","earned","claimed","reserved","refunded","refundable")] == [
            q,budget,earned,paid,earned-paid,refund,
            budget-earned-refund if rights["lifecycle"] in ("Cancelled","Terminated","Expired") else 0]
        assert w.eth.get_block("latest").hash == head.hash
        print(label,head.number,Web3.to_hex(head.hash),rights["lifecycle"],q,paid,earned-paid,refund,flush=True)
        return obj

    # Only the fixture controls time, snapshots, unsolicited token holdings and the deliberately reverted payment.
    def control(method, *args):
        return w.manager.request_blocking(method,list(args))

    # Move the observation block to an exact second, including before a one-second-later operator transaction.
    def mineAt(timestamp):
        control("evm_setNextBlockTimestamp",timestamp)
        control("evm_mine")

    # Keep all other Safe executions authentic when challenging the selected creation receipt.
    def submit(label, fn):
        return sendOperation(w,config,fn,profile["executor"])

    ordinary("accept","manager")
    draft = control("evm_snapshot")
    for token, to, amount in ((tokens[0],v.address,17),(tokens[1],escrow.address,23)):
        submit("gift",token.functions.mint(to,amount))
    action("cancel")
    obj = observe("unfunded cancellation",0,0,0,False)
    assert obj["coverage"]["fundedAnchor"] is None and obj["derived"]["escrowB"] == "23"
    assert obj["custodyAtAsOf"][tokens[0].address]["outsideProductNet"]["vault"] == "17"
    assert obj["custodyAtAsOf"][tokens[1].address]["outsideProductNet"]["escrow"] == "23"
    if not focused:
        omitted = copy.deepcopy(obj)
        omitted["events"] = [e for e in omitted["events"] if e["name"]!="Cancelled"]
        challenge(omitted,"statement.events.length")
    action("withdrawIdle")
    obj = observe("unfunded withdrawal",0,0,0,False)
    assert obj["custodyAtAsOf"][tokens[0].address]["vault"] == "0" and obj["derived"]["escrowB"] == "23"
    assert control("evm_revert",draft)
    action("accept")
    for kind in ("approveA","approveB","fund"):
        action(kind)
    obj = observe("funded draft",0,0,0)
    if focused:
        return
    initial = v.functions.currentTerms().call(block_identifier=first)
    init = v.constructor(initial.agreementId,initial.manager,initial.bindings).data_in_transaction
    other = createSafeVault(w,profile,submit,init)
    unrelated = w.eth.get_transaction_receipt(w.eth.get_block("latest").transactions[0])
    assert other != v.address
    try:
        nestedCreation(w,v.address,initial,init,unrelated,w.eth.get_block(unrelated.blockNumber))
    except Finding as error:
        assert error.field == "creation.event"
    else:
        raise AssertionError("unrelated nested creation accepted")
    safe = safeContract(w,profile)
    helper = releaseContract(w,"CreateCall",profile["helper"])
    inner = helper.functions.performCreate(1,init)
    tx = transaction(helper.address,inner._encode_transaction_data(),safe.functions.nonce().call(),1)
    tx["safeTxGas"] = "500000"
    sigs = [localSignature(w,safe,tx,owner) for owner in profile["owners"][:2]]
    failed = submit("unsatisfied create value",executionCall(w,safe,tx,sigs,profile["owners"]))
    assert safeOutcome(safe,failed,verifiedDigest(w,safe,tx,failed.blockNumber-1)) == "inner-failure"
    try:
        checkedExecution(w,failed,w.eth.get_block(failed.blockNumber),safe.address)
    except Finding as error:
        assert error.field == "safe.execution"
    else:
        raise AssertionError("inner failure accepted")
    obj = observe("funded after unrelated executions",0,0,0)
    for key, value in (("safe",other),("vault",other),("helper",safe.address),("singleton",other),
                       ("creationLogIndex","999"),("safeTxHash",terms),("transactionHash",Web3.to_hex(unrelated.transactionHash)),
                       ("transactionHash",Web3.to_hex(failed.transactionHash))):
        altered = copy.deepcopy(obj)
        altered["creation"][key] = value
        challenge(altered,"statement.creation."+key)
    class WrongEmitter(InvoiceRPC):
        # Change only the creation log's emitter in the returned receipt, leaving the exported document intact.
        def make_request(self, method, params):
            reply = super().make_request(method, params)
            if method == "eth_getTransactionReceipt" and params[0] == Web3.to_hex(receipt.transactionHash):
                log = next(row for row in reply["result"]["logs"] if
                           int(row["logIndex"],16) == int(obj["creation"]["creationLogIndex"]))
                log["address"] = helper.address
            return reply

    challenge(obj,"creation.event","incomplete",WrongEmitter)
    altered = copy.deepcopy(obj)
    altered["coverage"]["deployment"]["hash"] = terms
    challenge(altered,"statement.coverage.deployment.hash")
    altered = copy.deepcopy(obj)
    altered["events"] = [e for e in altered["events"] if e["name"]!="Funded"]
    challenge(altered,"statement.events.length")
    funded = control("evm_snapshot")
    action("cancel")
    action("withdrawIdle")
    action("refund")
    observe("funded cancellation",0,0,100_000_000)
    assert control("evm_revert",funded)
    ordinary("publishOpening","treasury")
    action("activate")
    start = v.functions.start().call()
    observe("active",0,0,0)
    active = control("evm_snapshot")
    mineAt(start+89)
    action("terminate")
    for kind in ("claim","refund","exitLiquidity","withdrawIdle"):
        action(kind)
    observe("normal early settlement",90,30_000_000,70_000_000)
    assert control("evm_revert",active)
    active = control("evm_snapshot")
    mineAt(start+307)
    action("finalizeExpiry")
    observe("late expiry",300,0,0)
    assert control("evm_revert",active)
    mineAt(start+119)
    action("claim")
    submit("block manager",tokens[1].functions.setFault(escrow.address,m["manager"],1))
    mineAt(start+178)
    failure = w.eth.wait_for_transaction_receipt(escrow.functions.claim().transact({"from":m["manager"],"gas":1_000_000}))
    assert failure.status == 0 and not failure.logs
    action("terminate")
    assert v.functions.effectiveStop().call() == start+180
    action("exitLiquidity")
    action("withdrawIdle")
    action("refund")
    protected = observe("blocked manager after recovery",180,40_000_000,40_000_000)
    assert [row["hash"] for row in protected["knownFailedReceipts"]] == [Web3.to_hex(failure.transactionHash)]
    challenge(protected | {"knownFailedReceipts":[]},"statement.knownFailedReceipts.length")
    class MissingTrace(InvoiceRPC):
        # Preserve the actual failed receipt and balances while withholding only its historical revert explanation.
        def make_request(self, method, params):
            if method == "debug_traceTransaction":
                raise Finding("incomplete", "rpc.debug_traceTransaction", "trace unavailable")
            return super().make_request(method, params)

    challenge(protected,"rpc.debug_traceTransaction","incomplete",MissingTrace)
    assert all(protected["custodyAtAsOf"][token.address]["vault"] == "0" for token in tokens)
    submit("restore manager",tokens[1].functions.setFault(escrow.address,m["manager"],0))
    action("claim")
    observe("settled early close",180,60_000_000,40_000_000)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--focused",action="store_true")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory, fixture.chain(viewer=True) as chain:
        exercise(chain,Path(directory),opts.focused)
