"""C1 invoice reconstruction from canonical receipt order and historical custody reads."""

from collections import Counter, defaultdict
from functools import lru_cache

from web3 import Web3

from invoiceEvidence import ZERO, need


# Decode the signed token0 and token1 components of the v4 int256 BalanceDelta.
def deltaLegs(packed):
    low = (packed % (1 << 128)).to_bytes(16, "big")
    return packed >> 128, int.from_bytes(low, "big", signed=True)


# Rebuild liquidity from core modifications and integrate the predicate over consecutive observation times.
def reconstructClock(w, cs, terms, pool, timeline, headers):
    product = [e for e in timeline if e["address"] != cs["core"].address]
    index = {id(e): i for i, e in enumerate(product)}
    byName = defaultdict(list)
    for event in product:
        byName[event["name"]].append(event)
    for name in ("Activated", "PeriodClosed", "Cancelled", "OpeningFixed"):
        need(len(byName[name]) <= 1, name, "repeated lifecycle transition")
    opening = byName["Activated"]
    close = byName["PeriodClosed"]
    cancelled = bool(byName["Cancelled"])
    need(bool(opening) == bool(byName["OpeningFixed"]) and not (opening and cancelled)
         and (opening or not close), "lifecycle", "inconsistent lifecycle transitions")
    first, last = min(headers), max(headers)
    start = opening[0]["timestamp"] if opening else 0
    end = start + terms.parameters.duration if opening else 0
    stop = min(close[0]["timestamp"], end) if close else (end if opening and headers[last].timestamp >= end else 0)
    phase = ("Cancelled" if cancelled else "Funded") if not opening else (
        "Active" if not stop else "Expired" if stop == end else "Terminated")
    if opening:
        a = opening[0]["args"]
        need(a["start"] == start and a["end"] == end and a["poolId"] == pool and
             opening[0]["transactionHash"] == byName["OpeningFixed"][0]["transactionHash"]
             and a["termsHash"] == cs["vault"].functions.termsHash().call(block_identifier=last),
             "activation", "activation domain, opening or duration disagrees")
    if close:
        need(close[0]["args"] == dict(reason=5 if stop < end else 6, effectiveStop=stop), "close", "wrong effective stop")

    base = int.from_bytes(Web3.keccak(pool + (6).to_bytes(32, "big")), "big")
    core, vault = cs["core"].address, cs["vault"].address

    # Read the signed stored tick, including the v4 downward-crossing convention.
    def coreTick(n):
        slot = w.eth.get_storage_at(core, base, n)
        need(len(slot) == 32, f"block/{n}/tick", "missing full core slot0 word")
        return int.from_bytes(slot[9:12], "big", signed=True)

    tick = coreTick(first - 1)
    positions, balances = {}, Counter()
    positionHistory = []
    intervals, byBlock = [], defaultdict(list)
    for e in timeline:
        byBlock[e["block"]].append(e)
    persisted, previous, source, qualified, reasons = 0, start, None, False, []

    # Advance using only the predicate established at the preceding observation.
    def advance(to, target):
        nonlocal previous, persisted
        need(previous <= to, "intervals", "checkpoint time moved backwards")
        if to > previous:
            credit = to - previous if qualified else 0
            persisted += credit
            intervals.append(dict(secondsCredited=credit, cumulativeQ=persisted, qualified=qualified,
                                  reasons=reasons, kind="projected" if target is None else "persisted",
                                  fromEvent=source, toEvent=target, **{"from": previous, "to": to}))
        previous = to

    modified = {}
    observedTick = None
    for n, group in byBlock.items():
        checked = set()
        for e in group:
            x, name = e["args"], e["name"]
            if name in ("Initialize", "Swap"):
                tick = x["tick"]
            elif name == "ModifyLiquidity" and x["sender"] == vault:
                lo, hi, salt = x["tickLower"], x["tickUpper"], x["salt"]
                identity = Web3.keccak(w.codec.encode(["bytes32","address","int24","int24","bytes32"],
                                                      [pool, vault, lo, hi, salt]))
                positions[identity] = (lo, hi, salt)
                balances[identity] += x["liquidityDelta"]
                need(balances[identity] >= 0, f"block/{n}/position", "missing core position history")
                positionHistory.append(dict(positionId=identity, lower=lo, upper=hi, salt=salt,
                                            liquidityDelta=x["liquidityDelta"], liquidity=balances[identity],
                                            block=n, transactionHash=e["transactionHash"], logIndex=e["logIndex"]))
                checked.add(identity)
                need(e["transactionHash"] not in modified, f"block/{n}/position", "unmatched prior core leg")
                modified[e["transactionHash"]] = (identity, x["liquidityDelta"])
            elif name in ("Activated", "PositionAdjusted", "LiquidityExited"):
                leg = modified.pop(e["transactionHash"], None)
                need(leg, f"block/{n}/position", "missing preceding core liquidity leg")
                identity, delta = leg
                lo, hi, salt = positions[identity]
                if name == "LiquidityExited":
                    valid = (x["poolId"], x["salt"], x["liquidity"], balances[identity]) == (pool, salt, -delta, 0)
                else:
                    valid = (x["lower"], x["upper"], x["salt"], x["liquidity"]) == (lo, hi, salt, balances[identity])
                need(valid, f"block/{n}/position", "installed position or exit differs from core leg")
            elif name == "ServiceCheckpoint":
                need(opening and (source is not None or e["transactionHash"] == opening[0]["transactionHash"]),
                     f"block/{n}/clock", "missing activation checkpoint")
                at = min(e["timestamp"], stop or end)
                atClose = bool(close and (n, e["transactionIndex"]) >= (close[0]["block"], close[0]["transactionIndex"]))
                activeIds = [key for key, amount in balances.items() if amount]
                need(len(activeIds) <= 1, f"block/{n}/position", "multiple managed positions")
                identity = activeIds[0] if activeIds else ZERO
                liquidity = balances[identity]
                if not atClose and at < end:
                    observedTick = tick
                need(x["positionId"] == identity and x["liquidity"] == liquidity and x["tick"] == observedTick, f"block/{n}/checkpoint",
                     "checkpoint observation cannot be established from ordered core evidence")
                advance(at, index[id(e)])
                need(x["at"] == at and x["oldQualified"] == qualified and x["qualifyingSeconds"] == persisted,
                     f"block/{n}/checkpoint", "persisted clock contradicts integrated service")
                reasons = []
                if atClose:
                    reasons.append("period closed")
                if at >= end:
                    reasons.append("scheduled end reached")
                if not liquidity:
                    reasons.append("no matching live position")
                if liquidity < terms.parameters.minLiquidity:
                    reasons.append("below minimum liquidity")
                if liquidity:
                    lo, hi, _ = positions[identity]
                    if not lo <= x["tick"] < hi:
                        reasons.append("tick outside position")
                    if lo > a["lower"] or hi < a["upper"]:
                        reasons.append("opening band uncovered")
                    if (lo < a["lower"] - terms.parameters.maxEdgeExtensionTicks or
                        hi > a["upper"] + terms.parameters.maxEdgeExtensionTicks or hi-lo > terms.parameters.maxWidthTicks
                        or lo % terms.parameters.tickSpacing or hi % terms.parameters.tickSpacing):
                        reasons.append("range outside permitted bounds")
                qualified, source = not reasons, index[id(e)]
                need(x["newQualified"] == qualified, f"block/{n}/qualification", "historical predicate unresolved")
                e["qualificationReasons"] = reasons
                if liquidity:
                    checked.add(identity)
        need(tick == coreTick(n), f"block/{n}/tick", "core event tick disagrees with historical storage")
        for identity in checked:
            lo, hi, salt = positions[identity]
            key = Web3.solidity_keccak(["address","int24","int24","bytes32"], [vault, lo, hi, salt])
            slot = Web3.keccak(key + ((base + 6) % (1 << 256)).to_bytes(32, "big"))
            word = w.eth.get_storage_at(core, int.from_bytes(slot, "big"), n)
            need(len(word) == 32, f"block/{n}/position", "missing full core position word")
            actual = int.from_bytes(word[-16:], "big")
            need(actual == balances[identity], f"block/{n}/position", "core event liquidity disagrees with storage")
    need(not modified, "position", "unmatched vault liquidity change")
    stored = persisted
    if opening:
        need(source is not None, "intervals", "no activation observation")
        advance(min(headers[last].timestamp, stop or end), None)
    owned = sum(balances.values())
    activeId = next((k for k,v in balances.items() if v), ZERO)
    need(cs["vault"].functions.positionId().call(block_identifier=last) == activeId, "position.id", "final position mismatch")
    return product, intervals, dict(start=start, end=end, effectiveStop=stop, lifecycle=phase,
                                   persistedQ=stored, q=persisted, ownedLiquidity=owned), bool(close), positionHistory


# Use event legs, fixed beneficiaries, historical two-sided balances and independent entitlement at payment time.
def reconstructMoney(cs, t, events, intervals, clock, headers, receipts, routed, unfunded):
    vault, escrow, core = (cs[k].address for k in ("vault","escrow","core"))
    tokens = [cs["token0"], cs["token1"]]
    treasury, manager, budget, duration = t.treasuryRecipient, t.managerRecipient, t.parameters.budget, t.parameters.duration
    if unfunded:
        budget = 0
    paid = returned = 0
    rows, changes = [], defaultdict(Counter)
    withdrawn = [0, 0]

    # Accumulate raw deltas before looking at any balanceOf values.
    def transfer(kind, asset, sender, recipient, amount, **legs):
        need(amount >= 0, "movements", "negative movement")
        token = tokens[asset].address
        changes[n][asset, sender] -= amount
        changes[n][asset, recipient] += amount
        rows.append(dict(kind=kind, token=token, sender=sender, recipient=recipient, amount=amount, eventIndex=i, **legs))

    for i, event in enumerate(events):
        x, name, n = event["args"], event["name"], event["block"]
        if name == "Funded":
            transfer("Fund principal", 0, treasury, vault, x["principal0"])
            transfer("Fund principal", 1, treasury, vault, x["principal1"])
            transfer("Fund compensation", 1, treasury, escrow, budget)
        elif name in ("BudgetRefunded","CompensationClaimed"):
            q = sum(max(0, min(event["timestamp"], segment["to"]) - segment["from"])
                    for segment in intervals if segment["qualified"])
            earned = budget * q // duration
            if name == "CompensationClaimed":
                recipient, amount = manager, earned - paid
                paid += amount
            else:
                need(clock["lifecycle"] == "Cancelled" or clock["effectiveStop"] and event["timestamp"] >= clock["effectiveStop"],
                     f"block/{n}/refund", "unearned refund before close")
                recipient, amount = treasury, budget - earned - returned
                returned += amount
            need(x == dict(amount=amount, recipient=recipient) and amount > 0, f"block/{n}/payment",
                 "payment event disagrees with cumulative rights")
            transfer(name, 1, escrow, recipient, amount)
        elif name == "IdleWithdrawn":
            need(x["recipient"] == treasury, "withdrawal.recipient", "unexpected recipient")
            for asset in range(2):
                amount = x[f"amount{asset}"]
                transfer("Treasury withdrawal", asset, vault, treasury, amount)
                withdrawn[asset] += amount
        elif name in ("Activated","PositionAdjusted","LiquidityExited"):
            if name == "PositionAdjusted":
                principal, fees = deltaLegs(x["principal"]), deltaLegs(x["fees"])
            elif name == "Activated":
                principal, fees = (-x["amount0"], -x["amount1"]), (0, 0)
            else:
                principal, fees = (x["principal0"], x["principal1"]), (x["fees0"], x["fees1"])
            for asset, (p, f) in enumerate(zip(principal, fees)):
                net = p + f
                sender, recipient = (vault, core) if net < 0 else (core, vault)
                transfer(name, asset, sender, recipient, abs(net), vaultPrincipalDelta=p, vaultFeeDelta=f)
        else:
            continue
        from safeAccept import isolateMovement
        isolateMovement(cs["vault"].w3, t, headers[n], receipts[event["transactionHash"]])
        need((receipts[event["transactionHash"]].to in (vault, escrow)
             or event["transactionHash"] in routed),
             f"block/{n}/movements", "cannot attribute movement within this block/transaction")

    # Reuse only identical historical balance reads during this verification.
    @lru_cache(None)
    def balance(asset, address, n):
        return tokens[asset].functions.balanceOf(address).call(block_identifier=n)

    for n, accounts in changes.items():
        for (asset, address), delta in accounts.items():
            need(balance(asset,address,n) - balance(asset,address,n-1) == delta,
                 f"block/{n}/balance", "balance delta cannot substantiate transfer")
    last = max(headers)
    custody = {}
    for asset, token in enumerate(tokens):
        balances = {role: balance(asset,addr,last) for role,addr in
                    (("vault",vault),("escrow",escrow),("treasury",treasury),("manager",manager))}
        balances["vaultBeforeDeploymentBlock"] = balance(asset, vault, min(headers)-1)
        for role, addr in (("vault",vault),("escrow",escrow)):
            expected = balance(asset, addr, min(headers)-1)
            outside = expected
            for number in headers:
                expected += changes[number][asset, addr]
                actual = balance(asset, addr, number)
                if unfunded and actual > expected:
                    need(len(headers[number].transactions) == 1, f"block/{number}/custody", "ambiguous unsolicited balance change")
                    outside += actual - expected
                    expected = actual
                need(actual == expected, f"block/{number}/custody/{role}",
                     "unexplained custody movement")
            if unfunded:
                balances.setdefault("outsideProductNet", {})[role] = outside
        custody[token.address] = balances
    earned = budget * clock["q"] // duration
    terminal = clock["lifecycle"] in ("Expired","Cancelled","Terminated")
    derived = dict(clock, funded=budget, earned=earned, claimed=paid, refunded=returned, reserved=earned-paid,
                   claimable=earned-paid, refundable=budget-earned-returned if terminal else 0, escrowB=budget-paid-returned)
    if unfunded:
        derived["escrowB"] = custody[tokens[1].address]["outsideProductNet"]["escrow"]
    e, v, h = (cs[k].functions for k in ("escrow","vault","hook"))
    reads = {key: fn.call(block_identifier=last) for key,fn in dict(
        start=v.start(),end=v.scheduledEnd(),effectiveStop=v.effectiveStop(),ownedLiquidity=v.positionLiquidity(),
        funded=e.fundedBudget(),claimed=e.claimed(),earned=e.earned(),reserved=e.reserved(),claimable=e.claimable(),
        refunded=e.refunded(),refundable=e.refundable(),q=h.projectedSeconds(),persistedQ=h.qualifyingSeconds()).items()}
    reads.update(escrowB=custody[tokens[1].address]["escrow"],
                 lifecycle=("Draft","Accepted","Funded","Cancelled","Active","Terminated","Expired")[v.state().call(block_identifier=last)])
    for key, value in derived.items():
        need(value == reads[key], "contractReads." + key, "historical state disagrees with reconstruction")
    return rows, custody, derived, reads, withdrawn
