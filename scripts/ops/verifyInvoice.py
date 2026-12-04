"""Verify a supported C1 invoice against independently selected read-only chain evidence."""

import argparse
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests
from web3 import Web3
from web3.providers.base import BaseProvider

from environment import ROOT, contract
from invoiceEvidence import BUILD, Finding, checkCode, deployment, jsonValue, need, scanHistory, verifyConsent
from invoiceLedger import reconstructClock, reconstructMoney

sys.path.insert(0, str(ROOT / "scripts/viewer"))
from artifacts import buildId

LIMIT = 2 * 1024 * 1024
EXIT = {"verified": 0, "mismatch": 1, "incomplete": 2, "unsupported": 3}
READS = {"eth_chainId", "eth_getBlockByNumber", "eth_getCode", "eth_getStorageAt", "eth_getTransactionByHash",
         "eth_getTransactionReceipt", "eth_getTransactionCount", "eth_getLogs", "eth_call", "trace_transaction", "debug_traceTransaction"}


class InvoiceRPC(BaseProvider):
    """Bound transport work and reject all methods outside the historical read set."""

    def __init__(self, endpoint, public=False):
        super().__init__()
        self.endpoint = endpoint
        self.headers = {}
        self.count = 0
        self.maxRequests = 100000 if public else 6000
        self.deadline = time.monotonic() + (7200 if public else 180)
        self.http = requests.Session()

    # Web3's transport interface. Neither redirects nor application-level retries may change evidence sources.
    def make_request(self, method, params):
        self.count += 1
        remaining = self.deadline - time.monotonic()
        need(method in READS and self.count <= self.maxRequests and remaining > 0, "rpc", "method or work budget exceeded")
        timeout = min(10, remaining)
        if method in ("eth_getCode", "eth_call", "eth_getStorageAt", "eth_getTransactionCount"):
            number = params[-1]
            need(number in self.headers, "rpc.block", "no independently read header for historical state")
            params = [*params[:-1], {"blockHash": self.headers[number], "requireCanonical": True}]
        request = dict(jsonrpc="2.0", id=self.count, method=method, params=params)
        if self.endpoint.startswith("/"):
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(timeout)
                sock.connect(self.endpoint)
                sock.sendall(json.dumps(request).encode() + b"\n")
                with sock.makefile("rb") as source:
                    raw = source.readline(LIMIT + 1)
        else:
            need(urlsplit(self.endpoint).scheme in ("https", "http"), "rpc", "expected HTTP(S) or absolute IPC path")
            with self.http.post(self.endpoint, json=request, timeout=timeout, stream=True, allow_redirects=False) as response:
                need(response.status_code == 200, "rpc", "provider HTTP error")
                raw = bytearray()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    need(len(raw) <= LIMIT and time.monotonic() < self.deadline, "rpc", "response exceeds read budget")
        need(0 < len(raw) <= LIMIT, "rpc", "missing or oversized response")
        reply = json.loads(raw)
        need(reply.get("id") == self.count and reply.get("jsonrpc") == "2.0" and "result" in reply and "error" not in reply,
             "rpc." + method, "provider lacks requested history, trace or read")
        if method == "eth_getBlockByNumber" and reply["result"] is not None:
            header = reply["result"]
            need(header["number"] == params[0] and re.fullmatch(r"0x[0-9a-fA-F]{64}", header["hash"]),
                 "coverage", "provider returned an unexpected header")
            prior = self.headers.setdefault(params[0], header["hash"])
            need(prior == header["hash"], "coverage", "canonical header changed during verification")
        return reply


# Only safe, bounded scalar values can appear in diagnostics. Never echo arbitrary invoice prose or endpoints.
def display(value):
    if isinstance(value, (bool,int)) or value is None:
        return value
    if isinstance(value,str) and re.fullmatch(r"(?:0x[0-9a-fA-F]{0,64}|[0-9a-f]{64}|-?\d{1,80}|[A-Za-z -]{1,48})", value):
        return value
    return "value omitted"


# Compare the existing wire fields without accepting reordered event indexes or treating bool as an integer.
def compare(report, path, expected, actual):
    if type(expected) is type(actual):
        if isinstance(expected,dict):
            for key in expected:
                if key in actual:
                    compare(report, path+"."+key, expected[key], actual[key])
                else:
                    difference(report, path+"."+key, "present", "missing")
            if actual.keys() - expected.keys():
                difference(report, path, "known fields", "extra fields")
            return
        if isinstance(expected,list):
            if len(expected) != len(actual):
                difference(report, path+".length", len(expected), len(actual))
            for index, (left,right) in enumerate(zip(expected, actual)):
                compare(report, f"{path}[{index}]", left, right)
            return
        if expected == actual:
            return
    difference(report, path, display(expected), display(actual))


# Bound the findings returned for a hostile input while retaining the total number of differences.
def difference(report, path, expected, actual):
    report["differenceCount"] += 1
    if len(report["differences"]) < 64:
        report["differences"].append(dict(field=path, expected=expected, supplied=actual))


# Detect ambiguous JSON before it can collapse contradictory terms, amounts or identity fields.
def uniqueObject(pairs):
    obj = dict(pairs)
    need(len(obj) == len(pairs), "statement", "duplicate JSON member", "mismatch")
    return obj


# Read a bounded regular file, independent of the producer or its cache.
def readExport(path):
    need(path.is_file(), "statement", "regular invoice file required")
    with path.open("rb") as stream:
        data = stream.read(LIMIT+1)
    need(len(data) <= LIMIT, "statement", "invoice exceeds 2 MiB", "unsupported")
    try:
        obj = json.loads(data, object_pairs_hook=uniqueObject,
                         parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid number")))
    except (ValueError, RecursionError):
        raise Finding("mismatch", "statement", "invalid JSON") from None
    need(isinstance(obj,dict), "statement", "expected JSON object", "mismatch")
    return obj


# Preserve the top-level schema's header spelling, using only fetched block contents.
def headerFields(b):
    return dict(number=b.number, hash=b.hash, parentHash=b.parentHash, timestamp=b.timestamp,
                transactionCount=len(b.transactions))


# Authenticate optional journal claims against failed inclusions and read-only call traces, never replay a transfer.
def failedReceipts(w, supplied, receipts, headers, cs, extended):
    need(isinstance(supplied,list) and len(supplied) <= 128, "knownFailedReceipts", "invalid failure list", "mismatch")
    if extended:
        # Even an omitted failure record must be recovered for a direct manager claim in this window.
        indexed = {entry.get("hash") for entry in supplied if isinstance(entry,dict) and isinstance(entry.get("hash"),str)}
        supplied = list(supplied)
        manager = cs["vault"].functions.manager().call(block_identifier=max(headers))
        for r in receipts.values():
            if r.status == 0 and r.to == cs["escrow"].address and r["from"] == manager:
                tx = w.eth.get_transaction(r.transactionHash)
                need(tx.blockHash == r.blockHash, "knownFailedReceipts", "failed claim inclusion changed")
                if tx.input == Web3.keccak(text="claim()")[:4] and Web3.to_hex(tx.hash) not in indexed:
                    supplied.append({"hash": Web3.to_hex(tx.hash)})
        need(len(supplied) <= 128, "knownFailedReceipts", "failure history exceeds supported window")
    expected, seen = [], set()
    for i, entry in enumerate(supplied):
        field = f"knownFailedReceipts[{i}]"
        need(isinstance(entry,dict) and isinstance(entry.get("hash"),str) and
             re.fullmatch("0x[0-9a-fA-F]{64}",entry["hash"]), field, "invalid transaction hash", "mismatch")
        key = Web3.to_bytes(hexstr=entry["hash"])
        r = receipts.get(key)
        need(key not in seen and r is not None and r.status == 0 and not r.logs, field, "missing or duplicate failed receipt", "mismatch")
        seen.add(key)
        tx = w.eth.get_transaction(key)
        need(tx.blockHash == r.blockHash, field, "failed transaction inclusion changed")
        action = {("claim()",cs["escrow"].address): ("failedClaim","TransferFailed(address)"),
                  ("remove(bytes32,uint128,(bytes32,uint256,uint256,int24,int24,uint256,uint256,uint256,uint256))",
                   cs["vault"].address): ("revoked","InvalidPeriod()")}
        known = [names for (sig,target),names in action.items() if r.to == target and tx.input[:4] == Web3.keccak(text=sig)[:4]]
        need(len(known) == 1, field, "unsupported failed-action explanation", "unsupported")
        label, error = known[0]
        manager = cs["vault"].functions.manager().call(block_identifier=r.blockNumber)
        need(r["from"] == manager and (label != "revoked" or
             cs["vault"].functions.state().call(block_identifier=r.blockNumber) in (5, 6)), field,
             "failed journal action does not match manager or terminal state", "unsupported")
        trace = w.manager.request_blocking("debug_traceTransaction",[entry["hash"], {"tracer":"callTracer","tracerConfig":{"onlyTopCall":True}}])
        data = Web3.to_hex(Web3.keccak(text=error)[:4])
        if label == "failedClaim":
            data += cs["token1"].address[2:].lower().zfill(64)
        need(trace.get("error") and trace.get("output","").lower() == data, field, "trace cannot substantiate failure explanation")
        expected.append(dict(action=label,hash=key,sender=r["from"],target=r.to,error=error,revertData=data,
                             block=r.blockNumber,blockHash=r.blockHash,timestamp=headers[r.blockNumber].timestamp,
                             transactionIndex=r.transactionIndex,status="reverted"))
    return sorted(expected,key=lambda r:(r["block"],r["transactionIndex"]))


# Verify all financial and identity fields using records selected by independent chain/vault/creation pins.
def inspectInvoice(w, obj, chain, vault, first, firstHash, asOfHash, report):
    extended = obj.get("schema") == "unison.c1.statement.v2"
    need(extended or obj.get("schema") == "unison.c1.statement.v1", "schema", "unsupported statement schema", "unsupported")
    need(__debug__ and obj.get("buildId") == BUILD and buildId() == BUILD, "buildId", "unsupported or unavailable source/build", "unsupported")
    need(w.eth.chain_id == chain, "chainId", "selected provider serves another chain", "mismatch")
    need(obj.get("chainId") == str(chain), "chainId", "invoice names another chain", "mismatch")
    need(Web3.is_address(vault), "vault", "invalid selected vault", "mismatch")
    vault = Web3.to_checksum_address(vault)
    addr = obj.get("addresses")
    need(isinstance(addr,dict) and addr.get("vault") == vault, "addresses.vault", "invoice names another vault", "mismatch")
    coverage = obj.get("coverage")
    need(isinstance(coverage,dict) and isinstance(coverage.get("asOf"),dict), "coverage", "missing observation", "mismatch")
    asOf = coverage["asOf"].get("number")
    need(isinstance(asOf,str) and re.fullmatch(r"[0-9]{1,20}",asOf), "coverage.asOf.number", "invalid height", "mismatch")
    last = int(asOf)
    need(first > 0 and last >= first, "coverage", "observation precedes deployment", "mismatch")
    need(last-first < (4096 if chain == 1301 and extended else 128), "coverage", "scan exceeds bounded block window", "unsupported")
    need(Web3.to_hex(w.eth.get_block(first).hash) == firstHash, "coverage.deployment.hash", "selected creation anchor differs", "mismatch")
    block = w.eth.get_block(last)
    need(Web3.to_hex(block.hash) == coverage["asOf"].get("hash") and (not asOfHash or Web3.to_hex(block.hash) == asOfHash),
         "coverage.asOf.hash", "observation hash differs from selected chain or pin", "mismatch")
    parent = w.eth.get_block(first - 1)
    need(parent.hash == w.eth.get_block(first).parentHash, "coverage.deployment", "creation parent changed")
    cs, terms, pool, quote = deployment(w, vault, first, last)
    headers, receipts, timeline = scanHistory(w,first,last,[cs[k] for k in ("vault","escrow","hook","core")],pool)
    need(headers[first].hash == Web3.to_bytes(hexstr=firstHash) and headers[last].hash == block.hash,
         "coverage", "chain changed during receipt scan")
    report["coverage"] = jsonValue(dict(chainId=chain,vault=vault,first=first,deploymentHash=headers[first].hash,last=last,asOfHash=block.hash,
                                  blocks=len(headers),receipts=len(receipts),productAndCoreLogs=len(timeline),
                                  revertedReceipts=sum(r.status == 0 for r in receipts.values())))
    digest, funded, creation = verifyConsent(w,cs,terms,timeline,headers,receipts,extended)
    events, intervals, clock, closed, positionHistory = reconstructClock(w,cs,terms,pool,timeline,headers)
    routed = set()
    if creation["kind"] == "safe-create":
        from invoiceSafe import safeActions
        routed = safeActions(w,cs,terms,events,receipts,headers,creation["transactionHash"])
    rows, custody, derived, observed, withdrawn = reconstructMoney(cs,terms,events,intervals,clock,headers,receipts,
                                                                  routed, funded is None)
    addresses = {k:cs[k].address for k in ("vault","escrow","core","hook","adapter")}
    if "tokenA" in addr or "lens" in addr:
        addresses.update(tokenA=cs["token0"].address,tokenB=cs["token1"].address)
        lens = addr.get("lens")
        need(Web3.is_checksum_address(lens), "addresses.lens", "invalid auxiliary lens address","mismatch")
        checkCode(w,lens,"ComparisonRouter",last,cs["core"].address)
        addresses["lens"] = lens
    else:
        addresses.update(token0=cs["token0"].address,token1=cs["token1"].address,quote=quote)
        # The operator profile deploys its hook after the vault. Recover the install target from mined calldata.
        hookInit = contract(w,"ServiceHook").constructor(vault,cs["core"].address,*[cs[k].address for k in ("token0","token1")])
        initHash = Web3.keccak(hexstr=hookInit.data_in_transaction)
        factory = None
        for r in receipts.values():
            if r.blockNumber > (funded or last) or not r.to or not r.status:
                continue
            tx = w.eth.get_transaction(r.transactionHash)
            need(tx.blockHash == r.blockHash, "deployment.factory", "transaction inclusion changed")
            if tx.input[:4] == Web3.keccak(text="install(bytes32,address,address,address,address)")[:4]:
                salt = tx.input[4:36]
                target = Web3.keccak(b"\xff"+bytes.fromhex(r.to[2:])+salt+initHash)[-20:]
                if target == bytes.fromhex(cs["hook"].address[2:]):
                    installer = contract(w, "HookInstaller", r.to)
                    call = installer.functions.install(salt, vault, cs["core"].address, cs["token0"].address, cs["token1"].address)
                    need(bytes(tx.input) == Web3.to_bytes(hexstr=call._encode_transaction_data()),
                         "deployment.factory", "CREATE2 installation arguments disagree")
                    factory = r.to
                    break
        need(factory, "deployment.factory", "missing CREATE2 installation evidence")
        checkCode(w,factory,"HookInstaller",last)
        addresses["factory"] = factory
    failures = failedReceipts(w,obj.get("knownFailedReceipts"),receipts,headers,cs,extended)
    expected = dict(schema=obj["schema"], chainId=chain, buildId=BUILD, runId=terms.agreementId,
        addresses=addresses, terms=terms, termsHash=digest,
        coverage=dict(deployment=headerFields(headers[first]), fundedAnchor=headerFields(headers[funded]) if funded else None,
                      asOf=headerFields(block), blocks=[headerFields(b) for b in headers.values()]),
        tokens=[dict(symbol="Mock "+letter,address=cs[k].address,decimals=6) for k,letter in (("token0","A"),("token1","B"))],
        events=events,intervals=intervals,movements=rows,derived=derived,contractReads=observed,custodyAtAsOf=custody,
        closeEventEmitted=closed,calculation="floor(funded * q / originalDuration)",reconciliation="matched",
        knownFailedReceipts=failures)
    if extended:
        expected["creation"] = creation
    # Descriptive producer metadata has no chain commitment and is never evaluated or echoed.
    for key in ("endpoint","provenance","limitations"):
        need(key in obj and isinstance(obj[key], list if key=="limitations" else str), key, "missing annotation", "mismatch")
    evidence = {k:v for k,v in obj.items() if k not in ("endpoint","provenance","limitations")}
    compare(report,"statement",jsonValue(expected),evidence)
    need(w.eth.get_block(last).hash == block.hash and Web3.to_hex(w.eth.get_block(first).hash) == firstHash,
         "coverage", "canonical anchors changed during historical reads")
    report["references"] = jsonValue([{k: event[k] for k in ("name","block","blockHash","transactionHash","logIndex")}
                                     for event in events])
    report["reconstructed"] = jsonValue(dict(rights=derived,withdrawn=withdrawn,custody=custody,
            intervals=intervals,positionHistory=positionHistory,fundingBlock=funded,vault=vault,termsHash=digest))


# Keep source/coverage failures separate from authenticated differences in the exported values.
def verifyFile(provider, path, chain, vault, first, firstHash, asOfHash=None):
    report = dict(schema="unison.invoice-verification.v1", supportedStatement="unison.c1.statement.v1",
                  supportedStatements=["unison.c1.statement.v1","unison.c1.statement.v2"], supportedBuild=BUILD, coverage={}, differences=[], differenceCount=0,
                  assumptions=["Caller-selected chain, vault and canonical creation hash.",
                      "Archive provider faithfully serves headers, receipts, logs, code, traces and storage.",
                      "Final header recheck only. Finality and provider independence require external evidence.",
                      "Producer endpoint, prose and journal completeness are not authenticated."])
    try:
        need(isinstance(provider, InvoiceRPC), "rpc", "hash-bound read-only transport required")
        obj = readExport(path)
        if obj.get("schema") in report["supportedStatements"]:
            report["supportedStatement"] = obj["schema"]
        inspectInvoice(Web3(provider),obj,chain,vault,first,firstHash,asOfHash,report)
        report["status"] = "mismatch" if report["differenceCount"] else "verified"
    except Finding as error:
        report.update(status=error.status, finding=dict(field=error.field,detail=str(error)))
    except Exception as error:
        # Provider exceptions may embed private URLs and request bodies. Emit only their class.
        report.update(status="incomplete",finding=dict(field="evidence",detail=type(error).__name__))
    return report


# Keep credentials in an environment variable and the default stdout suitable for machine consumers.
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--statement",type=Path,required=True)
    p.add_argument("--chain",type=int,required=True)
    p.add_argument("--vault",required=True)
    p.add_argument("--deployment-block",type=int,required=True)
    p.add_argument("--deployment-hash",required=True)
    p.add_argument("--as-of-hash")
    p.add_argument("--human",action="store_true")
    args = p.parse_args()
    rpc = InvoiceRPC(os.environ.get("UNISON_INVOICE_RPC",""), public=args.chain == 1301)
    try:
        result = verifyFile(rpc,args.statement,args.chain,args.vault,args.deployment_block,args.deployment_hash,args.as_of_hash)
    finally:
        rpc.http.close()
    if args.human:
        print("Invoice",result["status"],"under the stated coverage assumptions.")
        coverage = result["coverage"]
        if coverage:
            print(f"Chain {coverage['chainId']} vault {coverage['vault']} at block {coverage['last']} {coverage['asOfHash']}")
        if "reconstructed" in result:
            rights = result["reconstructed"]["rights"]
            print(f"{rights['lifecycle']}, {rights['q']} qualifying seconds. Compensation in token1 base units:")
            for name in ("funded", "earned", "claimed", "reserved", "refunded", "refundable", "escrowB"):
                print(f"  {name:12} {rights[name]}")
            print("Withdrawn in token0/token1 base units:", *result["reconstructed"]["withdrawn"])
        if "finding" in result:
            print(result["finding"]["field"], result["finding"]["detail"])
        if result["differences"]:
            print(result["differenceCount"], "field differences")
            for row in result["differences"]:
                print(f"  {row['field']} expected {row['expected']!r}, supplied {row['supplied']!r}")
        for assumption in result["assumptions"]:
            print(assumption)
    else:
        print(json.dumps(result,indent=2))
    return EXIT[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
