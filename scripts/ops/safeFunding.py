"""Typed C1 approval, funding and opening actions sharing the local Safe operator and deployment record."""

import copy

from web3 import Web3
from web3.exceptions import ContractLogicError

from environment import contract, groupedReads, require
from lifecycle import wire
from safeTransaction import events

ACTIONS = ("approveA", "approveB", "revokeA", "revokeB", "fund", "activate")
SCHEMA = "unison.safe-funding.v1"


# Quote the reference on accepted terms, adding the complete vault preflight only once funded.
def openingPreview(v, termsHash, block):
    try:
        observation, lower, upper = v.previewOpeningReference().call(block_identifier=block)
    except ContractLogicError as error:
        if error.data == Web3.to_hex(Web3.keccak(text="InvalidObservation()")[:4]):
            raise ValueError("invalid opening observation (check completeness, price and freshness)") from error
        raise
    preview = {"reference": wire(observation), "lower": str(lower), "upper": str(upper)}
    if v.state().call(block_identifier=block) == 2:
        preview["preflight"] = wire(v.preflightActivation(termsHash).call(block_identifier=block))
    return preview


# Read each custody bucket and vault allowance independently, using only the specified block's state.
def custodyAt(w, m, block):
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    escrow = contract(w, "CompensationEscrow", a["escrow"]).functions
    holders = {"safe": m["treasury"], "manager": m["manager"], **{k: a[k] for k in ("vault", "escrow", "core")}}
    calls = {"principal0": v.fundedPrincipal0(), "principal1": v.fundedPrincipal1(), "budget": escrow.fundedBudget(),
             "start": v.start(), "end": v.scheduledEnd(), "position": v.positionId(), "managerRevision": v.managerAcceptedRevision()}
    assets = ("token0", "token1")
    for asset in assets:
        token = contract(w, "CustodyToken", a[asset]).functions
        calls.update({(asset, key): token.balanceOf(owner) for key, owner in holders.items()})
        for spender in ("vault", "escrow"):
            calls[asset, "allowance", spender] = token.allowance(m["treasury"], a[spender])
    values = dict(zip(calls, groupedReads(w, calls.values(), lambda fn: fn.call(block_identifier=block)), strict=True))
    return dict(principal=[values["principal0"], values["principal1"]], budget=values["budget"],
                start=values["start"], end=values["end"], position=Web3.to_hex(values["position"]),
                managerRevision=values["managerRevision"],
                balances={asset: {k: values[asset, k] for k in holders} for asset in assets},
                allowances=[values[asset, "allowance", "vault"] for asset in assets],
                escrowAllowances=[values[asset, "allowance", "escrow"] for asset in assets])


# Derive the only supported token/spender and vault calls from the verified terms and live funding rights.
def fundingAction(w, m, action, block, terms, termsHash):
    require(action in ACTIONS, "unsupported Safe action")
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    p = terms.parameters
    custody = custodyAt(w, m, block.number)
    amounts = [p.inventory0, p.inventory1 + p.budget]
    state = v.state().call(block_identifier=block.number)
    note = {"activationCutoff": str(terms.activationCutoff), "custody": wire(custody)}
    revoke = action in ("revokeA", "revokeB")
    if not revoke:
        require(block.timestamp < terms.activationCutoff, "activation cutoff reached")
        require(custody["managerRevision"] == terms.revision
                and v.treasuryAcceptedRevision().call(block_identifier=block.number) == terms.revision,
                "both current acceptances required")
        require(state == (2 if action == "activate" else 1), "wrong funding or activation state")
    if action in ("approveA", "approveB", "revokeA", "revokeB"):
        index = 0 if action.endswith("A") else 1
        asset = [terms.bindings.token0, terms.bindings.token1][index]
        previous = custody["allowances"][index]
        amount = 0 if revoke else amounts[index]
        require(previous != amount, "requested allowance already in effect")
        require(revoke or previous == 0, "nonzero allowance; explicitly revoke and inspect before approving")
        fn = contract(w, "CustodyToken", asset).functions.approve(terms.vault, amount)
        note.update(token=asset, spender=terms.vault, allowanceBefore=str(previous), allowanceAfter=str(amount))
        description = f"Set token {asset} allowance for vault {terms.vault} from {previous} to {amount} base units."
    elif action == "fund":
        require(custody["allowances"] == amounts, "exact vault allowances required")
        require(all(custody["balances"][role]["safe"] >= amount for role, amount in zip(("token0", "token1"), amounts)),
                "insufficient Safe token balance")
        fn = v.fund(termsHash)
        note.update(principal0=str(p.inventory0), principal1=str(p.inventory1), budget=str(p.budget), escrow=a["escrow"])
        description = (f"Fund revision {terms.revision}: send {p.inventory0} A and {p.inventory1} B base units to "
                       f"vault {terms.vault}, and {p.budget} separate B base units to escrow {a['escrow']}.")
    else:
        note["opening"] = openingPreview(v, termsHash, block.number)
        fn = v.activate(termsHash)
        description = (f"Activate revision {terms.revision} for {p.duration} seconds using the execution-time "
                       "reference and actual core price. The displayed seed amounts are estimates.")
    return fn, description, note


# Read the pinned v4 StateLibrary position slot under the actual owner, salt and signed ticks.
def corePosition(w, core, pool, owner, lower, upper, salt, block):
    poolSlot = int.from_bytes(Web3.keccak(pool + (6).to_bytes(32, "big")), "big")
    key = Web3.solidity_keccak(["address", "int24", "int24", "bytes32"], [owner, lower, upper, salt])
    slot = Web3.keccak(key + ((poolSlot + 6) % 2**256).to_bytes(32, "big"))
    return int.from_bytes(w.eth.get_storage_at(core, int.from_bytes(slot, "big"), block), "big") % 2**128


# Reconcile the receipt's seed and actual core slot, frozen observation, hook qualification and start time.
def verifyOpening(w, m, vault, terms, receipt, package, expected):
    a = m["addresses"]
    block = w.eth.get_block(receipt.blockNumber)
    hook = contract(w, "ServiceHook", a["hook"])
    # Read the closing state of this canonical block after sibling attribution has been checked.
    def read(fn):
        return fn.call(block_identifier=block.number)

    require(expected["start"] == expected["end"] == 0 and
            contract(w, "CompensationEscrow", a["escrow"]).functions.earned().call(block_identifier=block.number - 1) == 0,
            "service existed before activation")
    event, = events(vault.events.Activated, receipt, vault.address)
    fixed, = events(vault.events.OpeningFixed, receipt, vault.address)
    observed = read(vault.functions.openingObservation())
    pool = Web3.keccak(w.codec.encode(["address", "address", "uint24", "int24", "address"],
                         [a["token0"], a["token1"], terms.parameters.fee, terms.parameters.tickSpacing, a["hook"]]))
    lower, upper, salt = event["lower"], event["upper"], event["salt"]
    position = Web3.keccak(w.codec.encode(["bytes32", "address", "int24", "int24", "bytes32"],
                                          [pool, vault.address, lower, upper, salt]))
    liquidity = corePosition(w, a["core"], pool, vault.address, lower, upper, salt, block.number)
    checkpoint, = events(hook.events.ServiceCheckpoint, receipt, hook.address)
    require(event["termsHash"] == Web3.to_bytes(hexstr=package["termsHash"])
            and event["poolId"] == read(hook.functions.poolId()) == read(vault.functions.positionPoolId()) == pool
            and read(hook.functions.positionId()) == read(vault.functions.positionId()) == position
            and event["liquidity"] == liquidity == terms.parameters.seedLiquidity == read(vault.functions.positionLiquidity())
            and event["start"] == block.timestamp and event["end"] == block.timestamp + terms.parameters.duration,
            "activation identity, liquidity or time mismatch")
    persisted = read(hook.functions.qualifyingSeconds())
    projected = read(hook.functions.projectedSeconds())
    require(tuple(read(hook.functions.qualification())) == (True, 0) and persisted == projected == 0
            and checkpoint["newQualified"] and checkpoint["positionId"] == position and checkpoint["qualifyingSeconds"] == 0
            and checkpoint["liquidity"] == liquidity and checkpoint["at"] == block.timestamp
            and read(contract(w, "CompensationEscrow", a["escrow"]).functions.earned()) == 0, "incorrect initial service")
    slot = Web3.keccak(pool + (6).to_bytes(32, "big"))
    slot0 = w.eth.get_storage_at(a["core"], int.from_bytes(slot, "big"), block.number)
    require(fixed["sqrtPriceX96"] == int.from_bytes(slot0[-20:], "big")
            and fixed["tick"] == int.from_bytes(slot0[-23:-20], "big", signed=True)
            and fixed["tick"] == checkpoint["tick"] and lower == read(hook.functions.bandLower())
            and upper == read(hook.functions.bandUpper()), "opening differs from core or hook")
    require(list(observed) == list(read(contract(w, "MockOpeningReferenceAdapter", a["adapter"]).functions.observation()))
            and fixed["answer"] == observed[6] and fixed["observedAt"] == observed[7]
            and 0 <= block.timestamp - fixed["observedAt"] <= terms.parameters.maxReferenceAge,
            "opening observation mismatch")
    expected.update(position=Web3.to_hex(position), start=event["start"], end=event["end"])
    for role, amount in (("token0", event["amount0"]), ("token1", event["amount1"])):
        expected["balances"][role]["vault"] -= amount
        expected["balances"][role]["core"] += amount
    return {"activated": wire(event), "openingFixed": wire(fixed), "position": Web3.to_hex(position),
            "hook": hook.address, "coreLiquidity": str(liquidity), "initialQualified": True, "initialEarned": "0",
            "persistedSeconds": str(persisted), "projectedSeconds": str(projected)}


# Compare independent parent and receipt-block measurements to the exact deltas authorized by this action.
def verifyFunding(w, m, package, receipt, before, after):
    action = package["kind"]
    a = m["addresses"]
    vault = contract(w, "AgreementVault", a["vault"])
    n = receipt.blockNumber
    terms = vault.functions.currentTerms().call(block_identifier=n)
    require(Web3.to_hex(vault.functions.termsHash().call(block_identifier=n)) == package["termsHash"],
            "terms differ at receipt")
    expected = copy.deepcopy(before)
    result = {}
    if action in ("approveA", "approveB", "revokeA", "revokeB"):
        index = 0 if action.endswith("A") else 1
        note = package["effects"]
        require(before["allowances"][index] == int(note["allowanceBefore"]), "allowance changed before inclusion")
        expected["allowances"][index] = int(note["allowanceAfter"])
    elif action == "fund":
        p = terms.parameters
        escrow = contract(w, "CompensationEscrow", a["escrow"])
        funded = events(vault.events.Funded, receipt, vault.address)
        credit = events(escrow.events.BudgetCredited, receipt, escrow.address)
        require(funded == [{"revision": terms.revision, "termsHash": Web3.to_bytes(hexstr=package["termsHash"]),
                            "escrow": escrow.address, "principal0": p.inventory0, "principal1": p.inventory1,
                            "budget": p.budget}] and credit == [{"token": a["token1"], "amount": p.budget}],
                "funding or credit event mismatch")
        require(before["allowances"] == [p.inventory0, p.inventory1 + p.budget]
                and before["principal"] == [0, 0] and before["budget"] == 0
                and before["managerRevision"] == vault.functions.treasuryAcceptedRevision().call(block_identifier=n) == terms.revision
                and vault.functions.state().call(block_identifier=n - 1) == 1
                and vault.functions.state().call(block_identifier=n) == 2, "incorrect funding state or allowances")
        expected.update(allowances=[0, 0], principal=[p.inventory0, p.inventory1], budget=p.budget)
        for role, principal in (("token0", p.inventory0), ("token1", p.inventory1)):
            expected["balances"][role]["safe"] -= principal
            expected["balances"][role]["vault"] += principal
        expected["balances"]["token1"]["safe"] -= p.budget
        expected["balances"]["token1"]["escrow"] += p.budget
    else:
        require(action == "activate" and vault.functions.state().call(block_identifier=n) == 4,
                "incorrect activation state")
        result = verifyOpening(w, m, vault, terms, receipt, package, expected)
    require(expected == after, "custody or allowance reconciliation failed")
    return dict(result, kind=action, before=wire(before), after=wire(after))
