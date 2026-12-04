"""Construct fixed browser actions and reconcile canonical effects on the owned local chain."""
import copy

from web3 import Web3

from environment import artifact, contract, groupedReads, require, verifyRuntime
from lifecycle import prepareAction, wire
from safeAccept import checkSiblings, verifyReceipt
from safeCloseout import CLOSEOUT, DIRECT, closeAction, comparableClose, rightsAt, verifyClose
from safeFunding import ACTIONS, custodyAt, fundingAction, verifyFunding
from safeTransaction import (events, releaseContract, safeContract, safeOutcome, transaction, typedMessage,
                             verifiedDigest)
from walletCreation import STEPS, creationCall, finishCreation

ADJUST = ("add", "remove", "rerange")


# Reject Safe authority changes even for creation or binding before an agreement snapshot exists.
def checkedSafe(w, profile):
    safe = safeContract(w, profile)
    sentinel = Web3.to_checksum_address("0x" + "00" * 19 + "01")
    require(safe.functions.getOwners().call() == profile["owners"] and safe.functions.getThreshold().call() == 2
            and safe.functions.getModulesPaginated(sentinel, 1).call() == [[], sentinel], "Safe owners or modules changed.")
    for label in ("guard_manager.guard.address", "fallback_manager.handler.address"):
        require(not int.from_bytes(w.eth.get_storage_at(safe.address, Web3.keccak(text=label)), "big"),
                "Unsupported Safe guard or handler.")
    releaseContract(w, "CreateCall", profile["helper"])
    return safe


# Describe the next actor and surface only actions consistent with the observed phase and balances.
def actionChoices(w, m, actor, block):
    profile = m.get("safeLocal", {})
    treasury = actor == m["treasury"] or actor in profile.get("owners", [])
    executor = actor == profile.get("executor", m["treasury"])
    manager = actor == m["manager"]
    if m["status"] != "complete":
        kind = STEPS[len(m["receipts"])]
        authorized = treasury if kind in ("create vault", "bind actual custody") else executor
        return ([kind] if authorized else []), f"{'Treasury' if kind in ('create vault', 'bind actual custody') else 'Deployment executor'} must {kind}."
    v = contract(w, "AgreementVault", m["addresses"]["vault"]).functions
    t, phase = groupedReads(w, [v.currentTerms(), v.state()], lambda fn: fn.call(block_identifier=block.number))
    c = custodyAt(w, m, block.number)
    actions = []
    before = block.timestamp < t.activationCutoff
    if phase < 3:
        if before:
            if treasury:
                actions += ["cancel"]
                if phase in (0, 1):
                    actions += ["revise"]
            if phase == 0:
                for enabled, fn in ((treasury, v.treasuryAcceptedRevision), (manager, v.managerAcceptedRevision)):
                    if enabled and fn().call(block_identifier=block.number) != t.revision:
                        actions.append("accept")
            if phase == 1 and treasury:
                amounts = [t.parameters.inventory0, t.parameters.inventory1 + t.parameters.budget]
                for i, name in enumerate(("A", "B")):
                    if c["allowances"][i] == 0:
                        actions.append("approve" + name)
                    else:
                        actions.append("revoke" + name)
                if c["allowances"] == amounts and all(c["balances"][token]["safe"] >= amount
                        for token, amount in zip(("token0", "token1"), amounts)):
                    actions.append("fund")
            if phase == 2 and treasury:
                actions.append("activate")
            publisher = executor
            if m["network"] == "sepolia" and phase == 2:
                publisher = actor == contract(w, "DemoReference", m["addresses"]["adapter"]).functions.publisher().call(block_identifier=block.number)
            if phase == 2 and publisher:
                actions.append("publishOpening")
        else:
            actions.append("cancelAfterCutoff")
    if phase == 4:
        if treasury:
            actions.append("terminate")
        if manager:
            actions.extend(ADJUST)
    if phase in (3, 4, 5, 6):
        rights = rightsAt(w, m, block.number)
        if phase == 6 and not rights["recordedStop"]:
            actions.append("finalizeExpiry")
        if rights["claimable"]:
            actions.append("claim")
        if rights["refundable"]:
            actions.append("refund")
        if phase != 4 and treasury:
            if rights["positionLiquidity"]:
                actions.append("exitLiquidity")
            if any(b["vault"] for b in c["balances"].values()):
                actions.append("withdrawIdle")
    if treasury:
        for amount, kind in zip(c["allowances"], ("revokeA", "revokeB")):
            if amount and kind not in actions:
                actions.append(kind)
    nextActor = ["Treasury and manager each accept the current revision.", "Treasury approves both exact amounts and funds custody.",
                 "Treasury activates after a fresh mock opening observation.", "Recover each custody bucket separately.",
                 "Manager may adjust the position. Treasury may terminate.", "Recover principal, earned pay and unused budget separately.",
                 "Anyone may finalize expiry. Treasury can recover principal."][phase]
    if phase == 1:
        amounts = (t.parameters.inventory0, t.parameters.inventory1 + t.parameters.budget)
        for token, amount in zip(("token0", "token1"), amounts):
            balance = c["balances"][token]["safe"]
            if balance < amount:
                nextActor += f" Treasury needs {amount - balance} more {token} base units."
    return actions, nextActor


# Simulate the specific call and bind all material review fields to the current chain, role, terms and nonce.
def proposalAt(w, c, seed, m, kind, actor, inputs, reviewedTime=None):
    w = Web3(w.provider)
    block = w.eth.get_block("latest")
    w.eth.default_block = block.number
    actions, _ = actionChoices(w, m, actor, block)
    require(kind in actions, "This action is unavailable for the connected wallet or current revision.")
    p, a = m.get("safeLocal", {}), m["addresses"]
    sender = actor
    protected = actor in p.get("owners", []) and kind not in (*DIRECT, "publishOpening")
    if protected:
        sender = m["treasury"]
    meta = dict(chainId=w.eth.chain_id, runId=m["runId"], treasury=m["treasury"], manager=m["manager"],
                assets=[a["token0"], a["token1"]], poolManager=a["core"], kind=kind)
    fn = None
    creation = kind in STEPS
    if creation:
        for role in ("core", "factory", "adapter", "token0", "token1"):
            require(Web3.to_hex(Web3.keccak(w.eth.get_code(a[role]))) == seed["runtime"][role]["keccak256"],
                    "Shared infrastructure changed since deployment.")
        for role, name in (("vault", "AgreementVault"), ("escrow", "CompensationEscrow"), ("hook", "ServiceHook")):
            if role in a:
                verifyRuntime(w, name, a[role])
        if "vault" in a:
            draft = contract(w, "AgreementVault", a["vault"]).functions.currentTerms().call()
            require(draft.treasury == m["treasury"] and draft.manager == m["manager"]
                    and Web3.to_hex(draft.agreementId) == m["runId"], "Draft identity changed.")
        fn = creationCall(w, m, kind)
        terms = contract(w, "AgreementVault", seed["addresses"]["vault"]).functions.currentTerms().call()
        meta.update(parameters=wire(terms.parameters), description=kind, bindings=a.copy())
    else:
        v = contract(w, "AgreementVault", a["vault"]).functions
        terms, termsHash = groupedReads(w, [v.currentTerms(), v.termsHash()], lambda fn: fn.call(block_identifier=block.number))
        digest = Web3.to_hex(termsHash)
        require(terms.bindings.referenceAdapter == terms.bindings.referenceSource == a["adapter"],
                "The reference changed outside this journal. Reopen verified current evidence.")
        meta.update(vault=a["vault"], revision=str(terms.revision), termsHash=digest)
        if kind in ACTIONS:
            fn, description, effects = fundingAction(w, m, kind, block, terms, digest)
            meta.update(description=description, effects=effects)
        elif kind in CLOSEOUT:
            fn, description, effects = closeAction(w, m, kind, block, terms)
            meta.update(description=description.replace("Safe", "treasury"), effects=effects)
        elif kind == "publishOpening" and c["network"] == "sepolia":
            adapter = contract(w, "DemoReference", a["adapter"])
            require(actor == adapter.functions.publisher().call(), "Connect the configured reference publisher.")
            fn = adapter.functions.refresh()
            meta.update(description="Refresh the manual 1 B per A observation at inclusion time.", publisher=actor,
                        maxAge=terms.parameters.maxReferenceAge)
        else:
            role = "manager" if actor == m["manager"] else "treasury"
            position = Web3.to_hex(v.positionId().call())
            fn, _ = prepareAction(w, c, m, kind, role, digest, position, inputs, reviewedTime)
            meta.update(position=position, parameters=wire(terms.parameters), inputs=inputs, description=kind)
            if kind in ADJUST:
                start = block.timestamp if reviewedTime is None else reviewedTime
                meta.update(validFrom=start, deadline=start + inputs["ttl"])
    create = hasattr(fn, "data_in_transaction")
    data = fn.data_in_transaction if create else fn._encode_transaction_data()
    tx = dict(data=data, value="0x0")
    if not create:
        tx["to"] = fn.address
    # The Safe creates in proxy context. Simulate the constructor separately with that effective creator.
    w.eth.call(dict(tx, **{"from": sender}))
    if protected:
        safe = checkedSafe(w, p)
        if create:
            helper = releaseContract(w, "CreateCall", p["helper"])
            wrapped = helper.functions.performCreate(0, data)
            tx.update(to=helper.address, data=wrapped._encode_transaction_data())
        inner = transaction(tx["to"], tx["data"], safe.functions.nonce().call(), int(create))
        # The tested bounded-gas Safe mode records inner failure and consumes the nonce on funding failure.
        if kind == "fund":
            inner["safeTxGas"] = "1000000"
        digest = verifiedDigest(w, safe, inner, block.number)
        meta.update(transaction=inner, safeTxHash=digest, owners=p["owners"], threshold=2,
                    typed=typedMessage(w.eth.chain_id, safe.address, inner))
        sender = p["executor"]
    else:
        meta["direct"] = tx
    require(w.eth.get_block(block.number).hash == block.hash, "Observation changed during preparation.")
    meta.update(sender=sender, nonce=w.eth.get_transaction_count(sender, "pending"))
    return meta


# Rights accrue between blocks. Reject differences in reviewed settlement amounts, limits, identities or nonce.
def reviewFields(review):
    if review["kind"] in CLOSEOUT:
        return comparableClose(review)
    return review


# Match one direct call to its canonical block position and exact reviewed envelope.
def verifyDirectCall(w, m, review, receipt, block, target, calldata):
    index = receipt.transactionIndex
    require(block.hash == receipt.blockHash and 0 <= index < len(block.transactions)
            and block.transactions[index] == receipt.transactionHash, "Direct receipt is not canonically included.")
    tx = w.eth.get_transaction(receipt.transactionHash)
    require(tx.hash == receipt.transactionHash and tx.blockHash == block.hash and tx.transactionIndex == index
            and tx.chainId == review["chainId"] == m["chainId"] and tx.nonce == review["nonce"]
            and tx["from"] == review["sender"]
            and tx.to == target and tx.value == 0 and Web3.to_hex(tx.input) == calldata,
            "Mined transaction differs from the reviewed direct call.")


# Attribute direct consent to the vault's own receipt event and verify the accepted revision at inclusion.
def verifyDirectConsent(w, m, review, receipt, block):
    party = review["sender"]
    vault = contract(w, "AgreementVault", m["addresses"]["vault"])
    revision = int(review["revision"])
    digest = Web3.to_bytes(hexstr=review["termsHash"])
    calldata = vault.functions.accept(digest)._encode_transaction_data()
    require(party in (m["treasury"], m["manager"]) and review["vault"] == vault.address, "Wrong consent party or vault.")
    verifyDirectCall(w, m, review, receipt, block, vault.address, calldata)
    expected = dict(party=party, revision=revision, termsHash=digest)
    accepted = vault.functions.treasuryAcceptedRevision if party == m["treasury"] else vault.functions.managerAcceptedRevision
    require(events(vault.events.PartyAccepted, receipt, vault.address) == [expected]
            and accepted().call(block_identifier=block.number) == revision
            and vault.functions.termsHash().call(block_identifier=block.number) == digest,
            "Consent evidence differs from the reviewed revision.")
    require(w.eth.get_block(block.number).hash == block.hash, "Consent receipt block changed.")


# A pinned DemoToken approval only sets one allowance and emits one Approval from the token itself.
def verifyDirectAllowance(w, m, review, receipt, block):
    a = m["addresses"]
    vault = contract(w, "AgreementVault", a["vault"])
    terms = vault.functions.currentTerms().call(block_identifier=block.number)
    kind = review["kind"]
    first = kind.endswith("A")
    role = "token0" if first else "token1"
    token = contract(w, "DemoToken", a[role])
    code = w.eth.get_code(token.address, block.number)
    require(code == Web3.to_bytes(hexstr=artifact("DemoToken")["deployedBytecode"]["object"])
            and Web3.to_hex(Web3.keccak(code)) == m["runtime"][role]["keccak256"], "Unrecognized approval token runtime.")
    amount = terms.parameters.inventory0 if first else terms.parameters.inventory1 + terms.parameters.budget
    if kind.startswith("revoke"):
        amount = 0
    note = review["effects"]
    require(review["sender"] == terms.treasury == m["treasury"] and review["vault"] == terms.vault == vault.address
            and terms.revision == int(review["revision"]) and note["spender"] == vault.address
            and note["token"] == token.address == (terms.bindings.token0 if first else terms.bindings.token1)
            and int(note["allowanceAfter"]) == amount, "Approval differs from the reviewed terms.")
    calldata = token.functions.approve(vault.address, amount)._encode_transaction_data()
    verifyDirectCall(w, m, review, receipt, block, token.address, calldata)
    expected = dict(owner=m["treasury"], spender=vault.address, value=amount)
    require(len(receipt.logs) == 1 and events(token.events.Approval, receipt, token.address) == [expected],
            "Missing or incorrect token Approval event.")


# Prove each transfer from the exact DemoToken runtime and its transaction-local Transfer events.
def verifyDemoTransfers(w, m, role, receipt, legs):
    token = contract(w, "DemoToken", m["addresses"][role])
    code = w.eth.get_code(token.address, receipt.blockNumber)
    require(code == Web3.to_bytes(hexstr=artifact("DemoToken")["deployedBytecode"]["object"])
            and Web3.to_hex(Web3.keccak(code)) == m["runtime"][role]["keccak256"], "Unrecognized transfer token runtime.")
    expected = [{"from": sender, "to": recipient, "value": amount} for sender, recipient, amount in legs]
    require(events(token.events.Transfer, receipt, token.address) == expected, "Token transfer evidence differs.")


# Bind the mock funding or opening call to the reviewed terms and prove its nested effects in this receipt.
def verifyDirectOpeningAction(w, m, review, receipt, block):
    a = m["addresses"]
    vault = contract(w, "AgreementVault", a["vault"])
    terms = vault.functions.currentTerms().call(block_identifier=block.number)
    kind = review["kind"]
    require(review["vault"] == terms.vault == vault.address and review["treasury"] == m["treasury"] == terms.treasury
            and int(review["revision"]) == terms.revision and terms.bindings.token0 == a["token0"]
            and terms.bindings.token1 == a["token1"] and terms.bindings.escrow == a["escrow"]
            and terms.bindings.poolManager == a["core"] and terms.bindings.hook == a["hook"]
            and Web3.to_hex(vault.functions.termsHash().call(block_identifier=block.number)) == review["termsHash"],
            "Funding or opening terms differ from the review.")
    if kind == "publishOpening":
        ref = contract(w, "DemoReference", a["adapter"])
        verifyRuntime(w, "DemoReference", ref.address)
        require(ref.address == terms.bindings.referenceSource == terms.bindings.referenceAdapter
                and Web3.to_hex(Web3.keccak(w.eth.get_code(ref.address, block.number))) == m["runtime"]["adapter"]["keccak256"]
                and ref.functions.publisher().call(block_identifier=block.number) == review["sender"]
                and not receipt.logs, "Manual reference runtime, publisher or receipt differs.")
        verifyDirectCall(w, m, review, receipt, block, ref.address, ref.functions.refresh()._encode_transaction_data())
        return
    require(review["sender"] == terms.treasury, "Expected direct treasury call.")
    fn = getattr(vault.functions, kind)(review["termsHash"])
    verifyDirectCall(w, m, review, receipt, block, vault.address, fn._encode_transaction_data())
    if kind == "fund":
        p = terms.parameters
        require(len(receipt.logs) == 5, "Expected three transfers, escrow credit and vault funding.")
        verifyDemoTransfers(w, m, "token0", receipt, [(terms.treasury, vault.address, p.inventory0)])
        verifyDemoTransfers(w, m, "token1", receipt, [(terms.treasury, vault.address, p.inventory1),
                                                      (terms.treasury, a["escrow"], p.budget)])
    else:
        activated, = events(vault.events.Activated, receipt, vault.address)
        core = contract(w, "PoolManager", a["core"])
        position = dict(id=activated["poolId"], sender=vault.address, tickLower=activated["lower"],
                        tickUpper=activated["upper"], liquidityDelta=activated["liquidity"], salt=activated["salt"])
        require(events(core.events.ModifyLiquidity, receipt, core.address) == [position],
                "Core position event differs from the activated position.")
        for role, amount in (("token0", activated["amount0"]), ("token1", activated["amount1"])):
            verifyDemoTransfers(w, m, role, receipt, [(vault.address, core.address, amount)])


# Attribute a mined operation to its reviewed envelope, branching on the actual Safe inner result first.
def confirmEffects(w, c, m, review, receipt):
    block = w.eth.get_block(receipt.blockNumber)
    kind, n = review["kind"], block.number
    if "transaction" in review and kind in (*ACTIONS, *CLOSEOUT, "accept"):
        package = dict(review)
        if kind == "accept":
            del package["kind"]
        outcome = verifyReceipt(w, m, package, receipt)["outcome"]
        return "confirmed" if outcome == "success" else outcome
    if kind == "accept" and "transaction" not in review and receipt.status == 1:
        verifyDirectConsent(w, m, review, receipt, block)
        return "confirmed"
    if (m["network"] == "sepolia" and kind in ("approveA", "approveB", "revokeA", "revokeB")
            and "transaction" not in review and receipt.status == 1):
        verifyDirectAllowance(w, m, review, receipt, block)
    elif (m["network"] == "sepolia" and kind in ("fund", "publishOpening", "activate")
          and "transaction" not in review and receipt.status == 1):
        verifyDirectOpeningAction(w, m, review, receipt, block)
    else:
        checkSiblings(w, m, block, receipt)
    outcome = "success" if receipt.status else "outer-revert"
    if "transaction" in review:
        safe = checkedSafe(w, m["safeLocal"])
        outcome = safeOutcome(safe, receipt, review["safeTxHash"])
        old, new = [safe.functions.nonce().call(block_identifier=h) for h in (n-1, n)]
        require(new == old + (outcome != "outer-revert") and
                (outcome == "outer-revert" or old == int(review["transaction"]["nonce"])), "Safe nonce verification failed.")
    if outcome == "success" and kind in STEPS:
        finishCreation(w, c, m, kind, receipt)
    elif kind not in STEPS:
        if kind != "publishOpening" or outcome != "success":
            before, after = [custodyAt(w, m, h) for h in (n-1, n)]
        v = contract(w, "AgreementVault", m["addresses"]["vault"])
        if kind in CLOSEOUT:
            verifyClose(w, m, review, receipt, before, after, outcome == "success")
        elif outcome != "success":
            require(before == after, "Failed transaction changed custody.")
        elif kind in ACTIONS:
            verifyFunding(w, m, review, receipt, before, after)
        elif kind == "revise":
            terms = v.functions.currentTerms().call(block_identifier=n)
            newAdapter = review["inputs"]["adapter"]
            require(terms.revision == int(review["revision"]) + 1 and terms.bindings.referenceAdapter ==
                    terms.bindings.referenceSource == Web3.to_checksum_address(newAdapter) and not
                    (v.functions.treasuryAcceptedRevision().call() or v.functions.managerAcceptedRevision().call()),
                    "Revised terms or cleared consents differ.")
            a = m["addresses"]
            a["adapter"] = terms.bindings.referenceAdapter
            code = w.eth.get_code(a["adapter"], n)
            m["runtime"]["adapter"] = dict(bytes=len(code), keccak256=Web3.to_hex(Web3.keccak(code)))
        elif kind in ADJUST:
            changes = events(v.events.PositionAdjusted, receipt, v.address)
            old, new = [rightsAt(w, m, h)["positionLiquidity"] for h in (n-1, n)]
            amount = review["inputs"]["liquidity"]
            expected = old + amount if kind == "add" else old - amount if kind == "remove" else amount
            expectedCustody = copy.deepcopy(before)
            expectedCustody["position"] = Web3.to_hex(v.functions.positionId().call(block_identifier=n))
            for change in changes:
                require(change["kind"] == ADJUST.index(kind) + 1, "Unexpected manager operation.")
                for field in ("principal", "fees"):
                    packed = change[field]
                    legs = [packed >> 128, (packed % 2**128 + 2**127) % 2**128 - 2**127]
                    for token, delta in zip(("token0", "token1"), legs):
                        expectedCustody["balances"][token]["vault"] += delta
                        expectedCustody["balances"][token]["core"] -= delta
            require(expectedCustody == after, "Manager settlement or custody differs from the position events.")
            require(len(changes) == (2 if kind == "rerange" else 1) and expected == new
                    and v.functions.lastAdjustment().call(block_identifier=n) == block.timestamp, "Position change unverified.")
        elif kind == "publishOpening":
            ref = contract(w, "MockOpeningReferenceAdapter", m["addresses"]["adapter"])
            obs = ref.functions.observation().call(block_identifier=n)
            require(obs[6] == 100_000_000 and (c["network"] != "sepolia" or
                    list(obs) == [ref.address, m["addresses"]["token0"], m["addresses"]["token1"], 6, 6, 8,
                                  100_000_000, block.timestamp, True]), "Opening publication failed.")
    require(w.eth.get_block(n).hash == block.hash, "Receipt block changed.")
    return "confirmed" if outcome == "success" else outcome
