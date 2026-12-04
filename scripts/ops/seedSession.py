"""Admission and durable receipt reconciliation for the single reviewed MetaMask seed."""
import hashlib
import json
import os
import secrets
import re
from tempfile import NamedTemporaryFile

from web3 import Web3

from deployment import saveJournal, validateDeploymentBindings, verifyConstruction, wire
from environment import ROOT, checkNetwork, contract, endpointId, require, verifyRuntime
from quoteSepoliaSeed import loadPlan, planDigest, quoteRemaining, readFee

DIRECTORY = ROOT / ".local/ops/sepolia-release-plan-y6fYXW"
DIGEST = "1a2a2c12785a854e564239f316cd8873ba05be24b655da791f444a6f0525fcb9"
MANIFEST = "9eb10ed10a2b36c3e687c058f45232e3ea54dcd1cfb70b6ba6becad42f1c6d9f"
TREASURY = "0x8e1ab2E805Ef3CC7941Ee9009a9461e5FB039b25"
LIMIT = 10**15
CREATED = (("token1",), ("token0",), ("adapter",), ("factory",), ("vault", "quote"), ("escrow",), ("hook",), (), ())
PURPOSE = ("Deploy compensation token B", "Deploy principal token A", "Deploy manual reference",
           "Deploy hook installer", "Deploy agreement vault and quote helper", "Deploy compensation escrow",
           "Install permission-bound hook", "Publish draft revision two", "Initialize fixed-fee mock pool")


# Bind both retained artifacts to the reviewed public session, including its predictions and parties.
def checkedPlan(directory):
    path = directory / "seed.json"
    require(hashlib.sha256(path.read_bytes()).hexdigest() == MANIFEST, "Seed manifest changed.")
    require(hashlib.sha256((directory / "unsigned-plan.json").read_bytes()).hexdigest() == DIGEST,
            "Unsigned plan changed.")
    manifest, rows = loadPlan(path)
    require(planDigest(rows) == DIGEST and manifest["treasury"] == TREASURY, "Forge plan differs from review.")
    return manifest, rows


# Locate a mined sender nonce even if the browser never returned the transaction hash.
def findInclusion(w, nonce, start, head):
    if w.eth.get_transaction_count(TREASURY, head) <= nonce:
        return None
    while start < head:
        middle = (start + head) // 2
        if w.eth.get_transaction_count(TREASURY, middle) > nonce:
            head = middle
        else:
            start = middle + 1
    for tx in w.eth.get_block(head, full_transactions=True).transactions:
        if tx["from"] == TREASURY and tx.nonce == nonce:
            return tx
    raise ValueError("Consumed nonce has no attributable transaction. Inspect the journal.")


# Compare each included envelope to the one issued for this attempt, including wallet-editable fees.
def verifyEnvelope(tx, row, attempt):
    require(tx["from"] == TREASURY and tx.chainId == 1301 and tx.type == 2
            and tx.nonce == int(row["nonce"], 16) and tx.value == 0 and tx.gas == int(row["gas"], 16)
            and (tx.to or "").lower() == (row["to"] or "").lower()
            and Web3.to_hex(tx.input) == row["input"] and not tx.get("accessList")
            and tx.maxFeePerGas == attempt["cap"] and tx.maxPriorityFeePerGas == attempt["tip"],
            "Mined transaction differs from the reviewed request. Stop for inspection.")


# Account for execution, receipt L1 data and the operator charge at the inclusion block.
def paidFee(w, receipt):
    require("l1Fee" in receipt, "Receipt lacks the L1 fee. The next approval is locked.")
    fee = receipt["l1Fee"]
    l1 = int(fee, 16) if isinstance(fee, str) else fee
    operator = readFee(w, receipt.blockNumber, "getOperatorFee(uint256)", "uint256", receipt.gasUsed)
    return receipt.gasUsed * receipt.effectiveGasPrice + l1 + operator


# Verify runtime and transaction-specific effects at canonical inclusion before releasing the next nonce.
def verifyEffect(w, m, index, receipt):
    block = receipt.blockNumber
    a = m["addresses"]
    roles = CREATED[index]
    if index < 6:
        require(receipt.contractAddress == a[roles[0]], "Unexpected CREATE address.")
    for role in roles:
        if role == "vault":
            # createdAt and cutoff are immutable and depend on the actual inclusion timestamp.
            verifyRuntime(w, "AgreementVault", a[role])
        else:
            require(Web3.to_hex(Web3.keccak(w.eth.get_code(a[role], block))) == m["predictedRuntimeHashes"][role],
                    "Unexpected deployed runtime for " + role)
    if index < 2:
        token = contract(w, "DemoToken", a[roles[0]]).functions
        require(token.balanceOf(TREASURY).call(block_identifier=block) == 10_000_000_000, "Mock inventory mismatch.")
    if index == 2:
        require(contract(w, "DemoReference", a["adapter"]).functions.publisher().call(block_identifier=block)
                == TREASURY, "Reference publisher mismatch.")
    if index in (4, 7):
        v = contract(w, "AgreementVault", a["vault"]).functions
        terms = v.currentTerms().call(block_identifier=block)
        require(terms.treasury == TREASURY and terms.manager == m["manager"] and terms.chainId == 1301
                and Web3.to_hex(terms.agreementId) == m["runId"] and terms.revision == (1 if index == 4 else 2)
                and v.state().call(block_identifier=block) == 0, "Draft identity or revision mismatch.")
        if index == 7:
            require(list(terms.bindings) == [a[k] for k in ("core","token0","token1","hook","escrow","adapter","adapter")],
                    "Published custody bindings mismatch.")
    if index == 5:
        escrow = contract(w, "CompensationEscrow", a["escrow"]).functions
        require([fn().call(block_identifier=block) for fn in
                 (escrow.vault, escrow.treasuryRecipient, escrow.managerRecipient, escrow.paymentToken)]
                == [a["vault"], TREASURY, m["manager"], a["token1"]], "Escrow custody mismatch.")
    if index == 6:
        hook = contract(w, "ServiceHook", a["hook"]).functions
        require(hook.vault().call(block_identifier=block) == a["vault"]
                and hook.poolManager().call(block_identifier=block) == a["core"]
                and int(a["hook"],16) & 0x3fff == 0x840, "Hook ownership or permissions mismatch.")
    if index == 8:
        key = [a["token0"], a["token1"], 3000, 60, a["hook"]]
        pool = Web3.keccak(w.codec.encode(["address","address","uint24","int24","address"], key))
        event = Web3.keccak(text="Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")
        logs = [log for log in receipt.logs if log.address == a["core"] and log.topics[:2] == [event, pool]]
        require(len(logs) == 1 and w.codec.decode(["uint24","int24","address","uint160","int24"], logs[0].data)
                == (3000, 60, a["hook"].lower(), 2**96, 0), "Missing expected pool initialization.")


class SeedSession:
    # The launcher holds one process lock and serializes requests for this journal.
    def __init__(self, directory, w, config):
        self.directory, self.w, self.config = directory, w, config
        self.path = directory / "metamask-progress.json"
        checkedPlan(directory)
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {
            "digest": DIGEST, "confirmed": [], "pending": None, "rejections": []}
        require(self.state["digest"] == DIGEST, "Journal belongs to a different plan.")

    # Sync the file and directory before returning any request that can reach a wallet.
    def persist(self):
        with NamedTemporaryFile(mode="w", dir=self.directory, prefix=".seed-progress-", delete=False) as f:
            json.dump(self.state, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, self.path)
        fd = os.open(self.directory, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    # Revalidate earlier blocks and recover one uncertain inclusion by sender and nonce.
    def reconcile(self, m, rows):
        w, confirmed = self.w, self.state["confirmed"]
        for item in confirmed:
            r = item["receipt"]
            require(Web3.to_hex(w.eth.get_block(r["blockNumber"]).hash) == r["blockHash"],
                    "A previously verified receipt was reorganized. Stop for inspection.")
        attempts = self.outstandingAttempts()
        if not attempts:
            return
        i = len(confirmed)
        nonce = int(rows[i]["nonce"], 16)
        require(all(a["nonce"] == nonce for a in attempts), "Outstanding nonce differs from the next reviewed row.")
        tx = findInclusion(w, nonce, min(a["block"] for a in attempts), w.eth.block_number)
        if tx is None:
            return
        # An older request can arrive after retirement. Attribute only an exactly reviewed envelope.
        attempt = next((a for a in attempts if tx.maxFeePerGas == a["cap"] and tx.maxPriorityFeePerGas == a["tip"]), None)
        require(attempt is not None, "Mined fees differ from all reviewed requests.")
        verifyEnvelope(tx, rows[i], attempt)
        for issued in attempts:
            if issued.get("hash"):
                require(Web3.to_hex(tx.hash) == issued["hash"], "Wallet hash was replaced.")
                verifyEnvelope(tx, rows[i], issued)
        r = w.eth.get_transaction_receipt(tx.hash)
        require(r.status == 1 and r.transactionHash == tx.hash and r.blockHash == tx.blockHash
                and w.eth.get_block(r.blockNumber).hash == r.blockHash, "Reverted or noncanonical receipt.")
        verifyEffect(w, m, i, r)
        runtimes = {k: Web3.to_hex(Web3.keccak(w.eth.get_code(m["addresses"][k], r.blockNumber))) for k in CREATED[i]}
        item = dict(receipt=wire(r), paidWei=paidFee(w, r), runtimes=runtimes, step="install hook" if i==6 else PURPOSE[i])
        require(w.eth.get_block(r.blockNumber).hash == r.blockHash, "Receipt changed during verification.")
        self.state["confirmed"] = [*confirmed, item]
        self.state["pending"] = None
        self.persist()

    # Include retired attempts at the next nonce so late evidence survives reloads and retries.
    def outstandingAttempts(self):
        nonce = len(self.state["confirmed"]) + 1
        attempts = [dict(entry["attempt"], hash=entry.get("lateHash")) for entry in self.state.get("retirements", [])
                    if entry["attempt"]["nonce"] == nonce]
        if self.state["pending"]:
            attempts.append(self.state["pending"])
        return attempts

    # Use a separate identifier for recovery. The wallet response credential stays with its issuing tab.
    def recoveryRef(self, attempt):
        return hashlib.sha256(attempt["id"].encode()).hexdigest()

    # Check the same reservation again at confirmation time, and archive it without preparing a transaction.
    def recover(self, ref, confirmation=None):
        m, rows = checkedPlan(self.directory)
        w = self.w
        checkNetwork(w, self.config)
        self.reconcile(m, rows)
        attempt = self.state["pending"]
        require(attempt and self.recoveryRef(attempt) == ref, "Reservation changed. Review again.")
        require(not any(a.get("hash") for a in self.outstandingAttempts()), "A wallet hash was recorded. Reconcile after inclusion.")
        nonce = attempt["nonce"]
        head = w.eth.get_block("latest")
        require(head.number >= attempt["block"], "RPC is behind the reservation.")
        self.checkOccupancy(m, head.number)
        mined = w.eth.get_transaction_count(TREASURY, head.number)
        pending = w.eth.get_transaction_count(TREASURY, "pending")
        require(mined == pending == nonce, "Treasury nonce changed. Keep the lock and reconcile.")
        require(w.eth.get_block(head.number).hash == head.hash, "Recovery observation was reorganized.")
        evidence = dict(block=head.number, blockHash=Web3.to_hex(head.hash), nonce=nonce,
                        minedNonce=mined, pendingNonce=pending)
        if confirmation is None:
            return evidence
        require(confirmation == f"RETIRE {nonce}", "Explicit nonce-specific confirmation is required.")
        entry = dict(attempt=dict(attempt), observation=evidence, confirmation=confirmation,
                     walletChecked=True, outcome="unknown")
        previous = self.state
        self.state = dict(previous, pending=None, retirements=[*previous.get("retirements", []), entry])
        try:
            self.persist()
        except OSError:
            self.state = previous
            raise
        return {"status": "retired", "nonce": nonce}

    # Write a separate mined record only after the existing whole-deployment verifiers pass.
    def complete(self, m):
        w = self.w
        receipts = [dict(step=item["step"], receipt=item["receipt"]) for item in self.state["confirmed"]]
        b = w.eth.get_block(receipts[-1]["receipt"]["blockNumber"])
        runtime = {k: dict(bytes=len(code), keccak256=Web3.to_hex(Web3.keccak(code)))
                   for k, addr in m["addresses"].items() for code in [w.eth.get_code(addr, b.number)]}
        m.update(mode="broadcast", receipts=receipts, anchor=dict(number=b.number, hash=b.hash.hex()),
                 runtime=runtime, coreHash=runtime["core"]["keccak256"], endpointId=endpointId(self.config),
                 termsHash=Web3.to_hex(contract(w, "AgreementVault", m["addresses"]["vault"]).functions
                                       .termsHash().call(block_identifier=b.number)))
        validateDeploymentBindings(w, self.config, m)
        verifyConstruction(w, m)
        m["status"] = "complete"
        saveJournal(self.directory / "seed-mined.json", m)

    # Reprice all outstanding rows, verify every prediction, and reserve exactly one reviewed nonce.
    def review(self, reserve=None):
        m, rows = checkedPlan(self.directory)
        w = self.w
        checkNetwork(w, self.config)
        self.reconcile(m, rows)
        confirmed = self.state["confirmed"]
        i = len(confirmed)
        paid = sum(r["paidWei"] for r in confirmed)
        base = dict(confirmed=i, paid=str(paid), account=TREASURY, digest=DIGEST)
        attempt = next((a for a in self.outstandingAttempts() if a.get("hash")), self.state["pending"])
        if attempt:
            return dict(base, status="pending", nonce=attempt["nonce"], purpose=PURPOSE[i],
                        reservedBlock=attempt["block"], transactionHash=attempt.get("hash"),
                        recoveryRef=None if attempt.get("hash") else self.recoveryRef(attempt))
        if i == len(rows):
            self.complete(m)
            return dict(base, status="complete")
        q = quoteRemaining(w, m, rows[i:])
        block = q["block"]
        self.checkOccupancy(m, block)
        remaining = q["totalAtCapWei"]
        operator = q["operatorAtGasLimitsWei"]
        projected = None if remaining is None else paid + remaining
        base.update(block=block, nonce=i+1, limit=str(LIMIT), l2=str(q["l2AtCapWei"]), l1=str(q["l1DataWei"]),
                    operator=None if operator is None else str(operator),
                    remaining=None if remaining is None else str(remaining),
                    projected=None if projected is None else str(projected))
        if projected is None or projected > LIMIT:
            return dict(base, status="budgetBlocked")
        require(q["simulatedSenderBalanceWei"] >= q["totalAtCapWei"], "Treasury balance is insufficient.")
        require(q["observedSenderNonce"] == q["pendingSenderNonce"] == w.eth.get_transaction_count(TREASURY, "pending")
                == i + 1, "Treasury nonce conflict. Inspect prior transactions.")
        require(Web3.to_hex(w.eth.get_block(block).hash) == q["blockHash"], "Fee observation was reorganized.")
        row = rows[i]
        fee = q["rows"][0]
        single = fee["gasLimit"] * q["feeCapWei"] + fee["operatorFeeWei"] + fee["l1DataWei"]
        result = dict(base, status="ready", purpose=PURPOSE[i], target=row["to"] or m["addresses"][CREATED[i][0]],
                      create=row["to"] is None, gas=int(row["gas"],16), fee=str(single), blockHash=q["blockHash"],
                      cap=q["feeCapWei"], tip=q["sampledTipWei"])
        if reserve is not None:
            require(reserve == i+1, "Review changed. Read the next transaction before approving.")
            attempt = dict(id=secrets.token_hex(16), nonce=i+1, block=block, cap=result["cap"], tip=result["tip"])
            self.state["pending"] = attempt
            self.persist()
            result.update(id=attempt["id"], tx=dict(chainId="0x515", type="0x2", nonce=row["nonce"], value="0x0",
                          gas=row["gas"], data=row["input"], **{"from": TREASURY},
                          maxFeePerGas=hex(attempt["cap"]), maxPriorityFeePerGas=hex(attempt["tip"])))
            if row["to"]:
                result["tx"]["to"] = row["to"]
        return result

    # Verify each occupied or vacant prediction against the durable confirmed prefix.
    def checkOccupancy(self, m, block):
        expected = {role: value for r in self.state["confirmed"] for role, value in r["runtimes"].items()}
        for roles in CREATED:
            for role in roles:
                addr = m["addresses"][role]
                code = self.w.eth.get_code(addr, block)
                if role in expected:
                    require(Web3.to_hex(Web3.keccak(code)) == expected[role], "Confirmed runtime changed: " + role)
                else:
                    require(not code and self.w.eth.get_transaction_count(addr, block) == 0, "Occupied address: " + role)

    # Only an explicit wallet rejection can withdraw an unseen intent. All ambiguous responses stay locked.
    def report(self, key, outcome):
        attempt = self.state["pending"]
        if not attempt or attempt["id"] != key:
            archived = next((e for e in self.state.get("retirements", []) if e["attempt"]["id"] == key), None)
            require(archived and isinstance(outcome, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", outcome)
                    and archived.get("lateHash", outcome) == outcome, "This wallet request is no longer current.")
            archived["lateHash"] = outcome
            self.persist()
            return {"status": "recorded"}
        require(attempt and secrets.compare_digest(key, attempt["id"]), "This wallet request is no longer current.")
        if outcome == "rejected":
            require(not attempt.get("hash") and self.w.eth.get_transaction_count(TREASURY,"pending") == attempt["nonce"],
                    "Pending nonce changed. Reconcile before retrying.")
            self.state["rejections"].append(attempt)
            self.state["pending"] = None
        else:
            require(isinstance(outcome, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", outcome)
                    and attempt.get("hash", outcome)==outcome, "Invalid wallet hash.")
            attempt["hash"] = outcome
        self.persist()
        return {"status": "recorded"}
