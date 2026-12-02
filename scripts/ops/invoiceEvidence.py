"""Bounded canonical chain evidence for the independent C1 invoice reader."""

from collections.abc import Mapping

import rlp
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

from environment import artifact, contract
from safeTransaction import sepoliaPin

BUILD = "a658d4c513c543cbca1f753c93f2180b5d6c2592af7e97a3be13e6ba0daae65b"
ZERO = bytes(32)


class Finding(Exception):
    """A classified limitation or contradiction, with a safe field path and source reference."""

    def __init__(self, status, field, detail):
        super().__init__(detail)
        self.status, self.field = status, field


# Fail closed when the required evidence is unavailable or inconsistent.
def need(condition, field, detail, status="incomplete"):
    if not condition:
        raise Finding(status, field, detail)


# Encode independently read ABI values in the existing decimal-string statement convention.
def jsonValue(x):
    if isinstance(x, bytes):
        return Web3.to_hex(x)
    if type(x) is int:
        return str(x)
    if hasattr(x, "_asdict"):
        x = x._asdict()
    if isinstance(x, Mapping):
        return {k: jsonValue(v) for k, v in x.items()}
    if isinstance(x, (tuple, list)):
        return [jsonValue(v) for v in x]
    return x


# Commit all canonical receipt/log fields, including the block in which the transaction was included.
def logIdentity(log):
    return (log.blockNumber, log.transactionIndex, log.logIndex, log.blockHash, log.transactionHash,
            log.address, tuple(log.topics), log.data)


# Read contiguous headers and every receipt, then independently query the same product and pool logs.
def scanHistory(w, first, last, contracts, pool):
    headers, receipts, timeline = {}, {}, []
    verifiedLogs = []
    decoders = {c.address: {bytes.fromhex(event.topic[2:]): event for event in c.events} for c in contracts}
    core = contracts[-1].address
    topics = {bytes.fromhex(getattr(contracts[-1].events, name).topic[2:])
              for name in ("Initialize", "Swap", "ModifyLiquidity")}
    addresses = [c.address for c in contracts[:-1]]
    perBlock = 64 if w.eth.chain_id == 1301 else 8
    for n in range(first, last + 1):
        b = w.eth.get_block(n)
        need(b.number == n and (n == first or b.parentHash == headers[n-1].hash), f"block/{n}", "header discontinuity")
        need(len(b.transactions) <= perBlock, f"block/{n}", "receipt scan exceeds supported transactions per block")
        headers[n] = b
        previous = -1
        for i, txHash in enumerate(b.transactions):
            r = w.eth.get_transaction_receipt(txHash)
            need(txHash not in receipts and (r.blockNumber, r.blockHash, r.transactionIndex, r.transactionHash)
                 == (n, b.hash, i, txHash) and r.status in (0, 1) and (r.status or not r.logs),
                 f"block/{n}/receipt/{i}", "invalid or duplicate receipt inclusion")
            receipts[txHash] = r
            need(len(r.logs) <= 256, f"block/{n}", "receipt log limit exceeded")
            for log in r.logs:
                need((log.blockNumber, log.blockHash, log.transactionHash, log.transactionIndex) ==
                     (n, b.hash, txHash, i) and log.logIndex == previous + 1 and not log.get("removed"),
                     f"block/{n}/logs", "receipt log index or inclusion disagrees")
                previous = log.logIndex
                if log.address not in addresses and not (
                    log.address == core and len(log.topics) >= 2 and log.topics[0] in topics and log.topics[1] == pool
                ):
                    continue
                decoder = decoders[log.address].get(log.topics[0])
                need(decoder is not None, f"block/{n}/logs", "unknown event for pinned build", "unsupported")
                event = decoder.process_log(log)
                verifiedLogs.append(logIdentity(log))
                timeline.append(dict(name=event.event, args=dict(event.args), address=log.address,
                                     block=n, blockHash=b.hash, timestamp=b.timestamp, transactionHash=txHash,
                                     transactionIndex=i, logIndex=log.logIndex))
        need(len(timeline) <= 2048, "coverage.logs", "combined log limit exceeded")
    fetched = []
    for lo in range(first, last + 1, 8):
        window = {"fromBlock": lo, "toBlock": min(lo + 7, last)}
        for query in (dict(address=addresses), dict(address=core, topics=[[Web3.to_hex(t) for t in topics], Web3.to_hex(pool)])):
            logs = w.eth.get_logs(window | query)
            need(len(logs) <= 2048 and all(not x.get("removed") for x in logs), "coverage.logs", "invalid query response")
            need(all(lo <= x.blockNumber <= window["toBlock"] for x in logs), "coverage.logs", "log outside query window")
            fetched.extend(logIdentity(x) for x in logs)
            need(len(fetched) <= 2048, "coverage.logs", "query limit exceeded")
    need(sorted(fetched) == verifiedLogs, "coverage.logs", "range queries and canonical receipts disagree")
    need(sum(e["address"] != core for e in timeline) <= 1024, "coverage.logs", "v1 product log limit exceeded")
    return headers, receipts, timeline


# Compare compiled runtime including concrete immutables where known. Vault immutables also require exact CREATE.
def checkCode(w, address, name, block, immutable=None):
    runtime = artifact(name)["deployedBytecode"]
    expected = bytearray.fromhex(runtime["object"][2:])
    actual = w.eth.get_code(address, block)
    for group in runtime.get("immutableReferences", {}).values():
        for slot in group:
            lo, size = slot["start"], slot["length"]
            expected[lo:lo+size] = actual[lo:lo+size] if immutable is None else int(immutable, 16).to_bytes(size, "big")
    need(actual and actual == expected, "deployment." + name, "runtime differs from reviewed artifact", "unsupported")


# Derive contracts from the selected vault, never from token or custody addresses in the export.
def deployment(w, addr, first, last):
    checkCode(w, addr, "AgreementVault", last)
    v = contract(w, "AgreementVault", addr)
    t = v.functions.currentTerms().call(block_identifier=last)
    b = t.bindings
    names = {"hook": ("ServiceHook", b.hook), "escrow": ("CompensationEscrow", b.escrow),
             "core": ("PoolManager", b.poolManager), "token0": ("CustodyToken", b.token0),
             "token1": ("CustodyToken", b.token1), "adapter": ("MockOpeningReferenceAdapter", b.referenceAdapter)}
    public = w.eth.chain_id == 1301
    if public:
        pin = sepoliaPin()
        need(w.eth.get_block(pin["block"]).hash == Web3.to_bytes(hexstr=pin["blockHash"]) and
             b.poolManager.lower() == pin["core"].lower() and
             Web3.to_hex(Web3.keccak(w.eth.get_code(b.poolManager, last))) == pin["coreHash"],
             "deployment.core", "wrong pinned Sepolia history or official core")
        names.update(token0=("DemoToken", b.token0), token1=("DemoToken", b.token1), adapter=("DemoReference", b.referenceAdapter))
    cs = {"vault": v}
    for role, (name, address) in names.items():
        if role != "core" or not public:
            checkCode(w, address, name, last, address if role == "core" else None)
        cs[role] = contract(w, name, address)
    quote = Web3.to_checksum_address(Web3.keccak(rlp.encode([bytes.fromhex(addr[2:]), 1]))[-20:])
    checkCode(w, quote, "OpeningQuote", last)
    pool = Web3.keccak(w.codec.encode(["address", "address", "uint24", "int24", "address"],
                                      [b.token0, b.token1, 3000, 60, b.hook]))
    h, e = cs["hook"].functions, cs["escrow"].functions
    bindings = [(h.vault(), addr), (h.poolManager(), b.poolManager), (h.poolId(), pool), (e.vault(), addr),
                (e.paymentToken(), b.token1), (e.treasuryRecipient(), t.treasury), (e.managerRecipient(), t.manager)]
    need(all(fn.call(block_identifier=last) == value for fn, value in bindings)
         and t.vault == addr and t.chainId == w.eth.chain_id and t.treasury == t.treasuryRecipient
         and t.manager == t.managerRecipient and b.referenceAdapter == b.referenceSource
         and int(b.token0, 16) < int(b.token1, 16) and int(b.hook, 16) & 0x3fff == 0x840
         and all(cs[k].functions.decimals().call(block_identifier=last) == 6 for k in ("token0","token1")),
         "deployment.bindings", "historical role, token or pool binding differs")
    need(not w.eth.get_code(addr, first-1), "coverage.deployment", "vault already existed before supplied anchor", "mismatch")
    need(w.eth.get_code(addr, first), "coverage.deployment", "vault absent at supplied creation anchor", "mismatch")
    return cs, t, pool, quote


# Check direct constructor bytes, parties and each published revision against historical ABI-encoded terms.
def verifyConsent(w, cs, t, events, headers, receipts, extended=False):
    v = cs["vault"]
    first = min(headers)
    pubs = [e for e in events if e["name"] == "TermsPublished"]
    need(pubs and pubs[0]["block"] == first and len(pubs) == t.revision, "terms.revision", "publication sequence incomplete")
    receipt = receipts[pubs[0]["transactionHash"]]
    direct = receipt.contractAddress == v.address
    need(direct or extended, "coverage.deployment", "v1 requires a top-level vault creation receipt", "unsupported")
    tx = w.eth.get_transaction(receipt.transactionHash)
    need(tx.hash == receipt.transactionHash and tx.blockHash == headers[first].hash, "deployment.creator", "creation inclusion differs")
    if direct:
        computed = Web3.to_checksum_address(Web3.keccak(rlp.encode([bytes.fromhex(tx["from"][2:]), tx.nonce]))[-20:])
        need(tx.to is None and tx["from"] == t.treasury and computed == v.address, "deployment.creator", "direct CREATE differs")
    typeName = collapse_if_tuple(next(f for f in v.abi if f.get("name") == "currentTerms")["outputs"][0])
    schema = Web3.keccak(text="Unison.AgreementVault.Terms.v1")
    digest = None
    for revision, event in enumerate(pubs, 1):
        n = event["block"]
        historical = v.functions.currentTerms().call(block_identifier=n)
        need(historical.revision == revision, f"block/{n}/terms", "cannot isolate revision at block end")
        digest = Web3.keccak(w.codec.encode(["bytes32", typeName], [schema, historical]))
        need(event["args"] == {"revision": revision, "termsHash": digest} and
             v.functions.termsHash().call(block_identifier=n) == digest, f"block/{n}/terms", "terms digest disagreement")
        if revision == 1:
            init = v.constructor(historical.agreementId, historical.manager, historical.bindings).data_in_transaction
            creation = dict(transactionHash=tx.hash, creator=t.treasury, vault=v.address, initCodeHash=Web3.keccak(hexstr=init))
            need(historical.treasury == t.treasury and historical.manager == t.manager, "creation.parties", "initial parties differ")
            if not direct:
                from invoiceSafe import nestedCreation
                creation.update(nestedCreation(w, v.address, historical, init, receipt, headers[first]))
            else:
                creation["kind"] = "direct-create"
                need(bytes(tx.input) == Web3.to_bytes(hexstr=init), "deployment.initCode", "constructor differs", "unsupported")
    last = max(headers)
    need(historical == t and v.functions.termsHash().call(block_identifier=last) == digest,
         f"block/{last}/terms", "as-of terms differ from the last authenticated revision")
    fund = [e for e in events if e["name"] == "Funded"]
    if extended:
        # Revisions clear consent. Check the event domain for every acceptance, including obsolete revisions.
        parties = set()
        for event in events:
            args = event["args"]
            if event["name"] == "TermsPublished":
                revision, current = args["revision"], args["termsHash"]
                parties.clear()
            elif event["name"] == "PartyAccepted":
                party = args["party"]
                need(args["termsHash"] == current and args["revision"] == revision and party in (t.manager,t.treasury)
                     and party not in parties, "terms.acceptance", "invalid revision consent")
                parties.add(party)
            elif event["name"] == "Cancelled":
                need(args["termsHash"] == current and args["revision"] == revision and
                     (args["caller"] == t.treasury or event["timestamp"] >= t.activationCutoff), "cancel", "cancellation domain differs")
        for fn, party in ((v.functions.managerAcceptedRevision(), t.manager), (v.functions.treasuryAcceptedRevision(), t.treasury)):
            need(fn.call(block_identifier=last) == (t.revision if party in parties else 0), "terms.acceptance", "stored consent differs")
        if not fund:
            need(any(e["name"] == "Cancelled" for e in events), "coverage.fundedAnchor", "unfunded observation requires cancellation", "unsupported")
            need(not any(e["name"] in ("Activated","BudgetCredited","CompensationClaimed","BudgetRefunded") for e in events)
                 and all(fn.call(block_identifier=last) == 0 for fn in (v.functions.fundedPrincipal0(),
                     v.functions.fundedPrincipal1(), cs["escrow"].functions.fundedBudget())), "funding", "unexpected funding or service")
            return digest, None, creation
    need(len(fund) == 1, "coverage.fundedAnchor", "v1 requires exactly one successful funding", "unsupported")
    funding = fund[0]
    accepted = [e for e in events[events.index(pubs[-1])+1:events.index(funding)] if e["name"] == "PartyAccepted"]
    need(len(accepted) == 2 and {e["args"]["party"] for e in accepted} == {t.manager, t.treasury}
         and all(e["args"]["revision"] == t.revision and e["args"]["termsHash"] == digest for e in accepted)
         and funding["args"] == dict(revision=t.revision, termsHash=digest, escrow=t.bindings.escrow,
                  principal0=t.parameters.inventory0, principal1=t.parameters.inventory1, budget=t.parameters.budget),
         "funding", "current consent or funded obligations disagree")
    credit = [e for e in events if e["name"] == "BudgetCredited"]
    need(len(credit) == 1 and credit[0]["transactionHash"] == funding["transactionHash"] and
         credit[0]["args"] == dict(token=t.bindings.token1, amount=t.parameters.budget), "funding.credit", "escrow credit differs")
    n = funding["block"]
    for fn, value in ((v.functions.managerAcceptedRevision(), t.revision), (v.functions.treasuryAcceptedRevision(), t.revision),
                      (v.functions.fundedPrincipal0(), t.parameters.inventory0), (v.functions.fundedPrincipal1(), t.parameters.inventory1),
                      (cs["escrow"].functions.fundedBudget(), t.parameters.budget)):
        need(fn.call(block_identifier=n) == value, f"block/{n}/funding", "funding state differs")
    return digest, n, creation
