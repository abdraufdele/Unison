"""Block-pinned C1 closeout packages and receipt accounting for the local Safe operator."""

import copy
from decimal import Decimal, ROUND_CEILING, localcontext

from web3 import Web3

from environment import contract, require
from safeFunding import corePosition, custodyAt
from safeTransaction import events
from lifecycle import wire

PROTECTED = ("terminate", "cancel", "exitLiquidity", "withdrawIdle")
DIRECT = ("finalizeExpiry", "cancelAfterCutoff", "claim", "refund")
CLOSEOUT = PROTECTED + DIRECT
SCHEMA = "unison.safe-closeout.v1"
ZERO_POSITION = "0x" + "00" * 32


# Fix the target and selector. Permissionless settlement always pays the contract's fixed recipient.
def closeCall(w, m, kind):
    require(kind in CLOSEOUT, "unknown closeout action")
    escrow = kind in ("claim", "refund")
    instance = contract(w, "CompensationEscrow" if escrow else "AgreementVault",
                        m["addresses"]["escrow" if escrow else "vault"])
    return getattr(instance.functions, "cancel" if kind == "cancelAfterCutoff" else kind)()


# Read rights separately from token balances and verify the core liquidity under the vault's exact key.
def rightsAt(w, m, block):
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    e = contract(w, "CompensationEscrow", a["escrow"]).functions
    h = contract(w, "ServiceHook", a["hook"]).functions
    rights = {}
    for source, fields in ((v, ("state", "recordedStop", "effectiveStop", "positionLiquidity")),
                           (h, ("storedQualified", "qualifyingSeconds", "projectedSeconds", "lastCheckpoint")),
                           (e, ("earned", "claimed", "refunded", "reserved", "refundable", "claimable", "accounted"))):
        rights.update({key: getattr(source, key)().call(block_identifier=block) for key in fields})
    fields = [getattr(v, key)().call(block_identifier=block)
              for key in ("positionPoolId", "positionLower", "positionUpper", "positionSalt")]
    require(corePosition(w, a["core"], fields[0], a["vault"], *fields[1:], block) == rights["positionLiquidity"],
            "core position differs from vault")
    return rights


# Estimate the two principal legs of a full burn at the observed core price. Fees settle separately on exit.
def exitEstimate(w, m, block, liquidity):
    if liquidity == 0:
        return ["0", "0"]
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    pool = v.positionPoolId().call(block_identifier=block)
    slot = int.from_bytes(Web3.keccak(pool + (6).to_bytes(32, "big")), "big")
    sqrt = int.from_bytes(w.eth.get_storage_at(a["core"], slot, block)[-20:], "big")
    ticks = [fn.call(block_identifier=block) for fn in (v.positionLower(), v.positionUpper())]
    q96 = 1 << 96
    with localcontext() as context:
        context.prec = 100
        lo, hi = [int((Decimal("1.0001") ** (Decimal(tick) / 2) * q96).to_integral_value(rounding=ROUND_CEILING))
                  for tick in ticks]
    price = min(max(sqrt, lo), hi)
    return [str(liquidity * (hi - price) * q96 // (hi * price)), str(liquidity * (price - lo) // q96)]


# Package a single legitimate call with the observed custody, state, amounts due and fixed beneficiaries.
def closeAction(w, m, kind, block, terms):
    r = rightsAt(w, m, block.number)
    custody = custodyAt(w, m, block.number)
    state = r["state"]
    terminal = state in (3, 5, 6)
    available = {"terminate": state == 4, "cancel": state < 3 and block.timestamp < terms.activationCutoff,
                 "cancelAfterCutoff": state < 3 and block.timestamp >= terms.activationCutoff,
                 "finalizeExpiry": state == 6 and not r["recordedStop"],
                 "claim": state >= 3, "refund": terminal, "exitLiquidity": terminal, "withdrawIdle": terminal}
    require(available[kind], "closeout action unavailable in this state")
    receiver = {"claim": m["manager"], "refund": m["treasury"], "exitLiquidity": terms.vault,
                "withdrawIdle": m["treasury"]}.get(kind)
    note = {"rights": wire(r), "custody": wire(custody), "recipient": receiver}
    if kind == "exitLiquidity":
        note["estimatedPrincipalBeforeFees"] = exitEstimate(w, m, block.number, r["positionLiquidity"])
    descriptions = {"terminate": "Stop manager authority and checkpoint earnings at execution.",
                    "finalizeExpiry": "Record the original scheduled end and checkpoint the clipped service time.",
                    "cancel": "Cancel the unactivated agreement as treasury. Assets remain in custody.",
                    "cancelAfterCutoff": "Cancel the unactivated agreement after cutoff. Assets remain in custody.",
                    "exitLiquidity": "Remove the full position into the vault, including realized LP fees.",
                    "withdrawIdle": "Pay both idle token balances to the Safe treasury.",
                    "claim": "Pay all currently earned unpaid B to the fixed manager.",
                    "refund": "Pay only final unearned B to the Safe, preserving earned unpaid B."}
    return closeCall(w, m, kind), descriptions[kind], note


# Recheck action-specific identities and settled counters. Independent claims cannot invalidate principal recovery.
def comparableClose(package):
    kind, effects = package["kind"], package["effects"]
    r, c = effects["rights"], effects["custody"]
    reviewed = {"recipient": effects["recipient"], "state": r["state"], "recordedStop": r["recordedStop"]}
    if kind == "exitLiquidity":
        reviewed.update(position=c["position"], liquidity=r["positionLiquidity"])
    elif kind == "withdrawIdle":
        reviewed["idle"] = [c["balances"][token]["vault"] for token in ("token0", "token1")]
    elif kind in ("claim", "refund"):
        field = "claimed" if kind == "claim" else "refunded"
        reviewed.update(budget=c["budget"], paid=r[field])
    return dict(package, effects=reviewed)


# Attribute receipt-block rights to the previous qualification and exact elapsed interval, including late expiry.
def verifyClose(w, m, package, receipt, before, after, success):
    kind, a = package["kind"], m["addresses"]
    n = receipt.blockNumber
    block = w.eth.get_block(n)
    v = contract(w, "AgreementVault", a["vault"])
    e = contract(w, "CompensationEscrow", a["escrow"])
    old, new = [rightsAt(w, m, height) for height in (n - 1, n)]
    q = old["qualifyingSeconds"]
    if old["storedQualified"]:
        q += min(block.timestamp, before["end"]) - old["lastCheckpoint"]
    duration = before["end"] - before["start"]
    earned = before["budget"] * q // duration if duration else 0
    terminal = new["state"] in (3, 5, 6)
    expected = copy.deepcopy(before)
    paid, refunded = old["claimed"], old["refunded"]
    collateral = old["positionLiquidity"]
    recorded = old["recordedStop"]
    details = {}
    require(not success or Web3.to_hex(v.functions.termsHash().call(block_identifier=n)) == package["termsHash"],
            "different agreement terms at receipt")
    if success and kind in ("cancel", "cancelAfterCutoff"):
        caller = m["treasury"] if kind == "cancel" else m["safeLocal"]["executor"]
        require(old["state"] < 3 and new["state"] == 3 and events(v.events.Cancelled, receipt, v.address) ==
                [{"revision": int(package["revision"]), "termsHash": Web3.to_bytes(hexstr=package["termsHash"]),
                  "caller": caller}], "cancellation event or state mismatch")
    elif success and kind in ("terminate", "finalizeExpiry"):
        recorded = min(block.timestamp, before["end"])
        reason = 5 if recorded < before["end"] else 6
        require(new["state"] == reason and new["effectiveStop"] == recorded and new["qualifyingSeconds"] == q
                and not new["storedQualified"] and events(v.events.PeriodClosed, receipt, v.address) ==
                [{"reason": reason, "effectiveStop": recorded}], "incorrect effective close")
    elif success and kind == "exitLiquidity":
        exits = events(v.events.LiquidityExited, receipt, v.address)
        require(len(exits) == int(collateral > 0), "missing or unexpected exit")
        if collateral:
            event = exits[0]
            require(event["liquidity"] == collateral
                    and event["poolId"] == v.functions.positionPoolId().call(block_identifier=n - 1)
                    and event["salt"] == v.functions.positionSalt().call(block_identifier=n - 1),
                    "exit position mismatch")
            for i, token in enumerate(("token0", "token1")):
                total = event[f"principal{i}"] + event[f"fees{i}"]
                expected["balances"][token]["vault"] += total
                expected["balances"][token]["core"] -= total
            expected["position"] = ZERO_POSITION
            details["liquidityExited"] = wire(event)
        collateral = 0
    elif success and kind == "withdrawIdle":
        amounts = [before["balances"][token]["vault"] for token in ("token0", "token1")]
        for token, amount in zip(("token0", "token1"), amounts):
            expected["balances"][token]["vault"] = 0
            expected["balances"][token]["safe"] += amount
        log = {"recipient": m["treasury"], "amount0": amounts[0], "amount1": amounts[1]}
        require(events(v.events.IdleWithdrawn, receipt, v.address) == ([log] if any(amounts) else []),
                "incorrect idle recipient or amounts")
        details["withdrawn"] = wire(amounts)
    elif success and kind in ("claim", "refund"):
        claim = kind == "claim"
        amount = earned - paid if claim else before["budget"] - earned - refunded
        recipient = m["manager" if claim else "treasury"]
        event = e.events.CompensationClaimed if claim else e.events.BudgetRefunded
        require(events(event, receipt, e.address) == ([{"recipient": recipient, "amount": amount}] if amount else []),
                "incorrect settlement event")
        paid += amount if claim else 0
        refunded += 0 if claim else amount
        expected["balances"]["token1"]["manager" if claim else "safe"] += amount
        expected["balances"]["token1"]["escrow"] -= amount
        details.update(amount=str(amount), recipient=recipient)
    if not success:
        fields = ("qualifyingSeconds", "lastCheckpoint", "storedQualified")
        require(all(old[key] == new[key] for key in fields), "failed call mutated the service clock")
    elif kind in ("claim", "refund", "exitLiquidity") and before["start"]:
        require(new["qualifyingSeconds"] == q, "settlement missed the final checkpoint")
    require(expected == after and new["positionLiquidity"] == collateral and new["recordedStop"] == recorded,
            "principal, custody or stop reconciliation failed")
    require(new["projectedSeconds"] == q and new["earned"] == earned and new["claimed"] == paid
            and new["refunded"] == refunded and new["reserved"] == new["claimable"] == earned - paid
            and new["refundable"] == (before["budget"] - earned - refunded if terminal else 0)
            and new["accounted"] == before["budget"] - paid - refunded, "compensation rights mismatch")
    return dict(kind=kind, before=wire(before), after=wire(after), rightsBefore=wire(old), rightsAfter=wire(new), **details)
