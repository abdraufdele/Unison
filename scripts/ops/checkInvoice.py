"""Exercise the standalone reader on statements from the existing owned-chain fixture."""

import argparse
import copy
import json
import os
import subprocess
import tempfile
from pathlib import Path

from web3 import Web3

from verifyInvoice import InvoiceRPC, ROOT, verifyFile
from artifacts import fixture
import demo
from journey import Journey
from statement import statement


# Record only the methods used by verification, and optionally disrupt one independent evidence source.
class ObservedRPC(InvoiceRPC):
    def __init__(self, endpoint, fault=None, last=None):
        super().__init__(endpoint)
        self.methods = set()
        self.fault = fault
        self.last = last
        self.reads = 0

    # Apply faults to the response after the read-only transport has obtained the real evidence.
    def make_request(self, method, params):
        self.methods.add(method)
        reply = super().make_request(method, params)
        if self.fault == "missing logs" and method == "eth_getLogs" and reply["result"]:
            return reply | {"result": reply["result"][1:]}
        if self.fault == "duplicate logs" and method == "eth_getLogs" and reply["result"]:
            return reply | {"result": [*reply["result"], reply["result"][0]]}
        if (self.fault == "terms state" and method == "eth_call" and params[-1] == hex(self.last)
                and params[0]["data"] == Web3.to_hex(Web3.keccak(text="currentTerms()")[:4])):
            return reply | {"result": reply["result"][:-64] + "00"*32}
        if self.fault == "short storage" and method == "eth_getStorageAt":
            return reply | {"result":"0x"}
        if self.fault == "archive" and method == "eth_getStorageAt":
            raise ConnectionError("private URL must never be echoed")
        if self.fault == "reorg" and method == "eth_getBlockByNumber" and params[0] == hex(self.last):
            self.reads += 1
            if self.reads >= 3:
                return reply | {"result": reply["result"] | {"hash": "0x" + "ff"*32}}
        return reply


# Use mined fixture actions only to generate input. The verifier gets just the file, endpoint and pins.
def runCases(w, folder, case):
    r = fixture.Run(w)
    marker = Web3.keccak(text="independent invoice fixture")
    r.setup("C", agreement_id=marker, funded_only=True)
    manifest = demo.manifest(r, marker)
    start = r.v.events.TermsPublished().get_logs(from_block=0)[0].blockNumber
    pin = Web3.to_hex(w.eth.get_block(start).hash)
    session = Journey(r, manifest, lambda: None)
    endpoint = str(w.provider.ipc_path)
    path = folder / "statement.json"
    counts = {"exports": 0, "challenges": 0}

    # Check the returned classification and the specific field or coverage gap that triggered it.
    def verify(obj, status="verified", field=None, fault=None, **pins):
        path.write_text(json.dumps(obj))
        head = w.eth.get_block("latest")
        rpc = ObservedRPC(endpoint, fault, head.number)
        try:
            result = verifyFile(rpc, path, pins.get("chain",31337), pins.get("vault",r.v.address),
                                start, pins.get("pin",pin), Web3.to_hex(head.hash))
        finally:
            rpc.http.close()
        assert result["status"] == status, (case, status, result.get("finding"), result["differences"][:4])
        fields = [row["field"] for row in result["differences"]] + [result.get("finding",{}).get("field","")]
        if field:
            assert field in fields, (field, fields)
        assert rpc.methods <= {"eth_chainId","eth_getBlockByNumber","eth_getCode","eth_getTransactionByHash",
                               "eth_getTransactionReceipt","eth_getLogs","eth_call","eth_getStorageAt","debug_traceTransaction"}
        assert w.eth.get_block("latest").hash == head.hash
        counts["exports" if status == "verified" else "challenges"] += 1
        return result

    # Produce the existing v1 file and compare reconstructed rights to hand-worked base units.
    def checkExport(q, paid=0, refunded=0):
        head = w.eth.get_block("latest")
        obj = statement(session, manifest["runId"], head.number, Web3.to_hex(head.hash))
        result = verify(obj)
        rights = result["reconstructed"]["rights"]
        earned = q * 100_000_000 // 300
        assert [int(rights[k]) for k in ("q","earned","claimed","reserved","refunded","escrowB")] == [
            q, earned, paid, earned-paid, refunded, 100_000_000-paid-refunded]
        if refunded:
            custody = result["reconstructed"]["custody"]
            assert custody[r.a.address]["vault"] == custody[r.b.address]["vault"] == "0"
            assert int(custody[r.b.address]["manager"]) == paid
            amounts = result["reconstructed"]["withdrawn"]
            if q == 0:
                assert amounts == ["2000000000", "2000000000"]
            print("  treasury withdrawal in A/B base units", *amounts, flush=True)
        print("  block",head.number,Web3.to_hex(head.hash),"Q/earned/paid/refunded",q,earned,paid,refunded,flush=True)
        return obj

    # Replay established contract actions with independent fixture actors and exact timestamps.
    def act(*actions):
        for action in actions:
            session.perform(dict(action=action, runId=manifest["runId"], version=len(session.history),
                                 positionId=Web3.to_hex(r.v.functions.positionId().call())))

    if case == "funded":
        checkExport(0)
        env = os.environ | dict(UNISON_INVOICE_RPC=endpoint, STATEMENT=str(path), CHAIN="31337",
                                VAULT=r.v.address, DEPLOYMENT_BLOCK=str(start), DEPLOYMENT_HASH=pin)
        out = subprocess.run(["make","--no-print-directory","verify-invoice"], cwd=ROOT, env=env,
                             capture_output=True, check=True, timeout=60)
        assert json.loads(out.stdout)["status"] == "verified"
        checkCli(env, path)
        assert w.eth.block_number == int(manifest["anchor"]["number"])
    elif case == "shared-block":
        head = w.eth.get_block("latest")
        obj = statement(session, manifest["runId"], head.number, Web3.to_hex(head.hash))
        r.tx("treasury","cancel",r.v.functions.cancel(),1995)
        r.rpc("evm_setAutomine",[False])
        try:
            withdrawal = r.v.functions.withdrawIdle().transact({"from":r.owner,"gas":1_000_000})
            sibling = r.b.functions.mint(r.actors["manager"],1).transact({"from":r.trader,"gas":100_000})
            r.rpc("evm_mine",[])
        finally:
            r.rpc("evm_setAutomine",[True])
        head = w.eth.get_block("latest")
        assert all(w.eth.get_transaction_receipt(tx).blockHash == head.hash and
                   w.eth.get_transaction_receipt(tx).status == 1 for tx in (withdrawal,sibling))
        obj["coverage"]["asOf"].update(number=str(head.number),hash=Web3.to_hex(head.hash))
        verify(obj,"incomplete",f"block/{head.number}/movements")
    elif case == "cancel":
        r.tx("treasury","cancel",r.v.functions.cancel(),1995)
        r.tx("treasury","withdraw",r.v.functions.withdrawIdle(),1996)
        r.tx("treasury","refund",r.esc.functions.refund(),1997)
        checkExport(0, refunded=100_000_000)
    elif case == "expiry":
        act("activate")
        r.rpc("evm_setNextBlockTimestamp",[2307])
        r.rpc("evm_mine",[])
        checkExport(300)
        r.tx("trader","finalize expiry",r.v.functions.finalizeExpiry(),2308)
        checkExport(300)
    elif case == "range":
        act("activate","prepareRange","rerange")
        checkExport(31)
        act("rangeSwap","rangeClose","rangeExit","rangeWithdraw")
        checkExport(180)
    elif case == "same-time":
        act("activate","interrupt")
        r.tx("trader","restore at identical time",r.router.functions.order(r.key,True,700*fixture.UNIT,0),2090)
        r.tx("treasury","close",r.v.functions.terminate(),2100)
        obj = checkExport(100)
        assert len([i for i in obj["intervals"] if i["qualified"] is False]) == 0
    elif case == "swap":
        act("activate","interrupt","return","returnClose")
        checkExport(90+30)
    elif case == "payment":
        act("activate","trade","claim40","checkpoint","block","failedClaim","terminate","revoked",
            "remove","withdraw","refund")
        obj = checkExport(180,40_000_000,40_000_000)
        challenges(obj,verify)
        act("restore","claim20","repeatClaim","repeatRefund")
        checkExport(180,60_000_000,40_000_000)
    return counts


# Mutate one field at a time while the authoritative receipt order, recipients and balances stay fixed.
def challenges(obj, verify):
    for group, key, value in (
        ("derived","earned","60000001"), ("contractReads","reserved","0"),
        ("terms","managerRecipient",obj["addresses"]["vault"]),
        ("movements",-1, obj["movements"][-1] | {"recipient":obj["addresses"]["vault"]}),
        ("events",0,obj["events"][0] | {"transactionHash":"0x"+"00"*32}),
    ):
        altered = copy.deepcopy(obj)
        altered[group][key] = value
        suffix = f".{key}" if isinstance(key,str) else (
            f"[{len(altered[group])-1}].recipient" if key == -1 else "[0].transactionHash")
        verify(altered,"mismatch","statement."+group+suffix)
    for group, change in (("movements","duplicate"),("movements","omit"),("intervals","omit"),("events","reorder")):
        altered = copy.deepcopy(obj)
        values = altered[group]
        if change == "duplicate":
            values.append(values[-1])
        elif change == "omit":
            values.pop()
        else:
            values.reverse()
        field = "statement."+group+(".length" if change != "reorder" else "[0].name")
        verify(altered,"mismatch",field)
    fake = copy.deepcopy(obj)
    payment = next(m for m in fake["movements"] if m["kind"] == "CompensationClaimed")
    fake["movements"].append(payment | {"amount":"20000000"})
    fake["derived"].update(claimed="60000000", reserved="0", claimable="0")
    verify(fake,"mismatch","statement.movements.length")
    verify(obj | {"knownFailedReceipts":[obj["knownFailedReceipts"][0]]*2},"mismatch","knownFailedReceipts[1]")
    verify(obj | {"buildId":"unknown"},"unsupported","buildId")
    verify(obj | {"schema":"other"},"unsupported","schema")
    verify(obj,"mismatch","chainId",chain=1)
    verify(obj,"mismatch","addresses.vault",vault=obj["addresses"]["hook"])
    verify(obj,"mismatch","coverage.deployment.hash",pin="0x"+"00"*32)
    bad = copy.deepcopy(obj)
    bad["coverage"]["asOf"]["hash"] = "0x"+"00"*32
    verify(bad,"mismatch","coverage.asOf.hash")
    for fault, field in (("duplicate logs","coverage.logs"),("missing logs","coverage.logs"),("archive","evidence"),("reorg","coverage")):
        verify(obj,"incomplete",field,fault)
    last = int(obj["coverage"]["asOf"]["number"])
    verify(obj,"incomplete",f"block/{last}/terms","terms state")
    parent = int(obj["coverage"]["deployment"]["number"]) - 1
    verify(obj,"incomplete",f"block/{parent}/tick","short storage")
    conflict = copy.deepcopy(obj)
    conflict["derived"]["earned"] = "1"
    result = verify(conflict,"incomplete","coverage","reorg")
    assert result["differenceCount"] and result["differences"][0]["field"] == "statement.derived.earned"


# Exercise actual CLI exits, malformed/oversize inputs, redaction and denial of non-read RPC methods.
def checkCli(env, path):
    command = ["python3","-B",str(ROOT/"scripts/ops/verifyInvoice.py"),"--statement",str(path),
               "--chain","31337","--vault",env["VAULT"],"--deployment-block",env["DEPLOYMENT_BLOCK"],
               "--deployment-hash",env["DEPLOYMENT_HASH"]]
    original = path.read_bytes()
    for data, options, rpc, code, marker in (
        (original, ["--human"], env["UNISON_INVOICE_RPC"], 0, "Invoice verified"),
        (b'{"schema":1,"schema":2}', [], "", 1, "duplicate JSON member"),
        (original, [], "private-endpoint-marker", 2, "expected HTTP(S)"),
        (b"x" * (2*1024*1024+1), [], "", 3, "invoice exceeds 2 MiB"),
    ):
        path.write_bytes(data)
        proc = subprocess.run(command+options, env=env | {"UNISON_INVOICE_RPC":rpc},
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == code and marker in proc.stdout and "private-endpoint-marker" not in proc.stdout+proc.stderr
    rpc = InvoiceRPC(env["UNISON_INVOICE_RPC"])
    try:
        from invoiceEvidence import Finding
        for name in ("eth_sendTransaction","eth_sign","evm_mine"):
            try:
                rpc.make_request(name, [])
            except Finding as e:
                assert e.field == "rpc"
            else:
                raise AssertionError("non-read RPC method permitted")
    finally:
        rpc.http.close()


# Use the operator's actual deployment/export paths to test revision two and the two v1 coverage gaps.
def operatorCase(w, folder, case):
    from deployment import deployAgreement, sendOperation, signingEndpoint
    from environment import contract
    from invoiceEvidence import BUILD
    from lifecycle import exportStatement
    from safeDraft import submitFixtureCall

    endpoint = signingEndpoint(w)
    config = dict(network="local", chainId=31337, fixtureAssets=True, rpc=endpoint)
    nested = case == "safe"
    m = deployAgreement(w, config, folder/"manifest.json", "local", localSafe=nested)
    vault = contract(w, "AgreementVault", m["addresses"]["vault"])
    tx = next(row["receipt"] for row in m["receipts"] if row["step"] == "create vault")
    first, treasury, manager = tx["blockNumber"], m["treasury"], m["manager"]
    creation = w.eth.get_transaction_receipt(tx["transactionHash"])
    if nested:
        assert creation.contractAddress is None and creation.to == treasury
        assert vault.functions.treasury().call() == treasury

    # Keep fixture signing in setup; the verification below uses a separate restrictive transport.
    def submit(label, fn):
        return sendOperation(w, config, fn, w.eth.accounts[0])

    if case == "unfunded":
        submit("cancel", vault.functions.cancel())
        expectedError = "expected one funded agreement"
    else:
        terms = vault.functions.termsHash().call()
        sendOperation(w, config, vault.functions.accept(terms), manager)
        calls = [vault.functions.accept(terms)]
        for role, amount in (("token0",2_000_000_000),("token1",2_100_000_000)):
            calls.append(contract(w,"CustodyToken",m["addresses"][role]).functions.approve(vault.address,amount))
        calls.append(vault.functions.fund(terms))
        for fn in calls:
            if nested:
                submitFixtureCall(w,m["safeLocal"],submit,"fund fixture",fn,0)
            else:
                submit("fund fixture",fn)
        expectedError = "Missing creation receipt" if nested else None

    head = w.eth.get_block("latest")
    try:
        obj = exportStatement(w,config,m,version=1)
    except ValueError as error:
        assert expectedError and expectedError in str(error), error
        # No genuine v1 export exists here. Exercise admission using only the minimum hostile envelope.
        obj = dict(schema="unison.c1.statement.v1", chainId="31337", buildId=BUILD, addresses=m["addresses"],
                   coverage=dict(asOf=dict(number=str(head.number),hash=Web3.to_hex(head.hash))))
    else:
        assert expectedError is None
    path = folder/"statement.json"
    path.write_text(json.dumps(obj))
    rpc = InvoiceRPC(endpoint)
    try:
        result = verifyFile(rpc,path,31337,vault.address,first,Web3.to_hex(creation.blockHash),Web3.to_hex(head.hash))
    finally:
        rpc.http.close()
    if expectedError:
        assert result["status"] == "unsupported", result
        assert result["finding"]["field"] == ("coverage.deployment" if nested else "coverage.fundedAnchor")
    else:
        assert result["status"] == "verified", (result.get("finding"),result["differences"][:4])
        assert obj["terms"]["revision"] == "2" and result["reconstructed"]["rights"]["funded"] == "100000000"
    if case == "unfunded":
        extended = exportStatement(w, config, m)
        assert extended["schema"] == "unison.c1.statement.v2" and extended["creation"]["kind"] == "direct-create"
        path.write_text(json.dumps(extended))
        rpc = InvoiceRPC(endpoint)
        try:
            current = verifyFile(rpc, path, 31337, vault.address, first, Web3.to_hex(creation.blockHash), Web3.to_hex(head.hash))
        finally:
            rpc.http.close()
        assert current["status"] == "verified" and current["reconstructed"]["rights"]["funded"] == "0", current.get("finding")
    return {"exports": int(not expectedError), "challenges": int(bool(expectedError)), "v2Direct": int(case == "unfunded")}


if __name__ == "__main__":
    cases = ("funded","cancel","expiry","swap","range","payment","same-time","shared-block","operator","unfunded","safe")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    selected = parser.parse_args().cases or cases
    if any(case not in cases for case in selected):
        parser.error("unknown scenario")
    for case in selected:
        with tempfile.TemporaryDirectory() as folder, fixture.chain(viewer=True) as w:
            execute = operatorCase if case in ("operator","unfunded","safe") else runCases
            print(case,execute(w,Path(folder),case),flush=True)
