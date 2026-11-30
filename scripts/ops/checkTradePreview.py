"""Focused integer regressions and paired, mined swaps on a disposable C1 deployment."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from web3 import Web3

from deployment import deployAgreement, signingEndpoint
from environment import ROOT, SOURCES, contract, loadConfig, ownedChain
from tradeMath import MAX_INPUT, Q96, ceilDiv, movementTarget, sizeDirection, sqrtAtTick, swapStep
from tradePreview import corePosition, tradePreview


# Check exact examples, word splitting, extreme grid edges and the discrete marginal-price inequalities.
def checkMath():
    for down, target in ((True, Q96 // 2), (False, Q96 * 2)):
        assert swapStep(Q96, target, 100, 3000, down, None) == (target, 100, 1, 50)
    for down in (True, False):
        for sqrt in (sqrtAtTick(-887220), Q96 + 13, sqrtAtTick(887220)):
            limit = movementTarget(sqrt, 137, down)
            squared = sqrt**2 * (10000 - 137 if down else 10000 + 137)
            if down:
                assert (limit - 1)**2 * 10000 < squared <= limit**2 * 10000
            else:
                assert limit**2 * 10000 <= squared < (limit + 1)**2 * 10000
        for tick in (-887160, 887160):
            result = sizeDirection(sqrtAtTick(tick), tick, tick-60, tick+60, 10**11, 3000, 1000, 10000, down, MAX_INPUT)
            assert result["bindingLimit"] == "range" and result["grossInput"] + result["unfilledInput"] == MAX_INPUT
    for bps, offer in ((-1, 1), (10001, None), (0.5, 1), (100, -1), (100, MAX_INPUT + 1)):
        try:
            sizeDirection(Q96, 0, -120, 120, 10**11, 3000, 0, bps, True, offer)
        except ValueError:
            continue
        raise AssertionError("malformed input accepted")
    assert sizeDirection(Q96, 0, -120, 120, 10**11, 3000, 0, 0, True)["zeroReason"] == "zero-representable-movement"
    assert sizeDirection(Q96, -1, 0, 120, 10**11, 3000, 0, 100, False)["zeroReason"] == "stored-tick-out-of-range"
    assert sizeDirection(Q96, 0, 0, 120, 10**11, 3000, 0, 100, True)["zeroReason"] == "at-range-edge"
    assert sizeDirection(Q96, 0, -120, 0, 10**11, 3000, 0, 100, True)["grossInput"] == 0
    assert sizeDirection(Q96, -1, -120, 0, 10**11, 3000, 0, 100, False)["zeroReason"] == "at-range-edge"
    assert sizeDirection(Q96, 0, -120, 120, 10**11, 3000, 0, 100, True, 1)["fee"] == 1
    assert sizeDirection(Q96, 0, -120, 120, 10**11, 3000, 0, 100, True, 0)["zeroReason"] == "zero-input"
    for down in (True, False):
        example = sizeDirection(Q96, 0, -120, 120, 10**11, 3000, 0, 100, down, 100_000_000)
        assert (example["netInput"], example["fee"], example["output"]) == (99_700_000, 300_000, 99_600_698)
        assert example["feeInclusiveShortfallBps"] == {"numerator": "199651", "denominator": "5000"}
    print("Integer examples, both edge conventions, extreme ticks, dust and invalid inputs passed.", flush=True)


# Measure the trader's independent balance deltas and core's directional protocol and LP fee counters.
def compareSwap(w, core, tokens, key, trader, fn, caller, quote, positionL, pool):
    down = int(quote["inputToken"]) == 0
    side = 0 if down else 1
    base = int.from_bytes(Web3.keccak(pool + (6).to_bytes(32, "big")), "big")

    # Read the actual pool storage and trader balances on this snapshot branch.
    def amounts():
        balances = [t.functions.balanceOf(trader).call() for t in tokens]
        protocol = core.functions.protocolFeesAccrued(key[side]).call()
        growth = int.from_bytes(w.eth.get_storage_at(core.address, base + 1 + side), "big")
        return balances, protocol, growth

    before, protocol, growth = amounts()
    receipt = w.eth.wait_for_transaction_receipt(fn.transact({"from": caller}))
    assert receipt.status == 1
    after, newProtocol, newGrowth = amounts()
    gross = before[side] - after[side]
    output = after[1-side] - before[1-side]
    # At fixture L the cumulative Q128 fee-growth truncation is strictly below one base unit.
    fee = newProtocol - protocol + ceilDiv((newGrowth - growth) * positionL, 1 << 128)
    actual = (gross, fee, gross-fee, output)
    predicted = tuple(int(quote[k]) for k in ("grossInput", "fee", "netInput", "output"))
    assert actual == predicted, (actual, predicted)
    sqrt = int.from_bytes(w.eth.get_storage_at(core.address, base)[-20:], "big")
    assert sqrt == int(quote["endSqrtPriceX96"])
    return actual


# Exercise the real Make reader and pinned-core settlement with snapshots restoring the same block hash.
def checkCore(w, directory):
    c = dict(loadConfig("local", None), rpc=signingEndpoint(w))
    path = directory / "manifest.json"
    w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
    m = deployAgreement(w, c, path, "local")
    a = m["addresses"]
    owner, manager, trader = w.eth.accounts[:3]
    tokens = [contract(w, "CustodyToken", a[k]) for k in ("token0", "token1")]
    core = contract(w, "PoolManager", a["core"])
    vault = contract(w, "AgreementVault", a["vault"]).functions
    key = (a["token0"], a["token1"], 3000, 60, a["hook"])
    terms = vault.termsHash().call()

    # All writes in this test go to the owned IPC node.
    def mine(fn, actor=owner):
        receipt = w.eth.wait_for_transaction_receipt(fn.transact({"from": actor}))
        assert receipt.status == 1
        return receipt

    # Check the public command's full JSON and prove the head stays unchanged.
    def readCli(block, bps, *args):
        env = dict(os.environ, NETWORK="local", CONFIG="config/local.json", MANIFEST=str(path),
                   IPC=c["rpc"], BLOCK=str(block), MOVEMENT_BPS=str(bps), INPUT0="", INPUT1="")
        head = w.eth.get_block("latest").hash
        result = subprocess.check_output(["make", "-s", "trade-preview", *args], cwd=ROOT, env=env, text=True)
        assert head == w.eth.get_block("latest").hash
        return json.loads(result)

    draft = readCli("latest", 100)
    assert draft["directions"]["zeroForOne"]["zeroReason"] == "not-activated"
    wrong = dict(m, anchor=dict(m["anchor"], hash="00" * 32))
    try:
        tradePreview(w.provider, c, wrong, "latest", 100)
    except ValueError as error:
        assert str(error) == "manifest anchor mismatch"
    else:
        raise AssertionError("wrong deployment anchor produced a quote")
    mine(vault.accept(terms))
    mine(vault.accept(terms), manager)
    for token, amount in zip(tokens, (2_000_000_000, 2_100_000_000)):
        mine(token.functions.approve(a["vault"], amount))
    mine(vault.fund(terms))
    obs = (a["adapter"], *key[:2], 6, 6, 8, 10**8, w.eth.get_block("latest").timestamp, True)
    mine(contract(w, "MockOpeningReferenceAdapter", a["adapter"]).functions.publish(obs))
    mine(vault.activate(terms))
    pool = vault.positionPoolId().call()
    liquidity = vault.positionLiquidity().call()
    SOURCES["CoreSeedHarness"] = "CoreSeedHarness"
    payer = contract(w, "CoreSeedHarness", mine(contract(w, "CoreSeedHarness").constructor(core.address, key)).contractAddress)
    router = contract(w, "ComparisonRouter", mine(contract(w, "ComparisonRouter").constructor(core.address)).contractAddress)
    for token in tokens:
        mine(token.functions.mint(payer.address, 10**15))
        mine(token.functions.mint(trader, 10**15))
        mine(token.functions.approve(router.address, 10**15), trader)

    # Each branch restarts at the identical slot0, fee accumulators, token balances and position identity.
    def paired(label, bps, offer=None):
        head = w.eth.get_block("latest")
        result = tradePreview(w.provider, c, m, head.number, bps, offer, offer)
        rows = []
        for down, name in ((True, "zeroForOne"), (False, "oneForZero")):
            quote = result["directions"][name]
            snapshot = w.manager.request_blocking("evm_snapshot", [])
            if offer is None:
                limit = int(quote["targetSqrtPriceX96"])
                swap = payer.functions.swapDownTo(limit) if down else payer.functions.swapUpTo(limit)
                account, caller = payer.address, owner
            else:
                swap = router.functions.order(key, down, offer, -120 if down else 120)
                account = caller = trader
            rows.append(compareSwap(w, core, tokens, key, account, swap, caller, quote, liquidity, pool))
            assert w.manager.request_blocking("evm_revert", [snapshot])
            assert w.eth.get_block("latest").hash == head.hash
        print(label, rows, flush=True)
        return result

    active = readCli("latest", 100, "INPUT0=100000000", "INPUT1=100000000")
    assert active["qualification"]["qualified"] and active["position"]["liquidity"] == str(10**11)
    assert paired("100-token input", 100, 100_000_000) == active
    paired("one-base-unit input", 100, 1)
    paired("100-bps capacity", 100)
    paired("range-limited partial input", 10000, 2_000_000_000)
    mine(core.functions.setProtocolFeeController(owner))
    mine(core.functions.setProtocolFee(key, 1000 | (125 << 12)))
    mine(payer.functions.swapUpTo(sqrtAtTick(23)))
    paired("interior price, asymmetric fee and empty word step", 100)
    mine(payer.functions.swapUpTo(sqrtAtTick(120)))
    outside = tradePreview(w.provider, c, m, "latest", 100)
    assert all(q["zeroReason"] == "stored-tick-out-of-range" for q in outside["directions"].values())
    assert "tick-outside" in outside["qualification"]["reasons"]
    mine(payer.functions.swapDownTo(Q96))
    mine(vault.terminate())
    stopped = tradePreview(w.provider, c, m, "latest", 100)
    assert stopped["state"] == "terminated" and "stopped" in stopped["qualification"]["reasons"]
    assert all(int(q["output"]) > 0 for q in stopped["directions"].values())
    mine(vault.exitLiquidity())
    assert readCli("latest", 100)["directions"]["oneForZero"]["zeroReason"] == "position-retired"
    assert readCli(active["blockHash"], 100, "INPUT0=100000000", "INPUT1=100000000") == active

    # The real C1 hook admits only vault adds. A separate hookless core pool permits two genuine LP owners.
    plain = (*key[:4], Web3.to_checksum_address(bytes(20)))
    mine(core.functions.initialize(plain, Q96))
    plainId = Web3.keccak(w.codec.encode(["address", "address", "uint24", "int24", "address"], plain))
    accounts = []
    for _ in range(2):
        lp = contract(w, "CoreSeedHarness", mine(contract(w, "CoreSeedHarness").constructor(core.address, plain)).contractAddress)
        for token in tokens:
            mine(token.functions.mint(lp.address, 2_000_000_000))
        accounts.append(lp)
    for i, lp in enumerate(accounts):
        mine(lp.functions.add(-120, 120, liquidity))
        sqrt, tick, protocol, fee, _, owned = corePosition(w, core.address, plainId, accounts[0].address,
                                                          -120, 120, bytes(32), w.eth.block_number)
        preview = [sizeDirection(sqrt, tick, -120, 120, owned, fee, protocol, 100, down) for down in (True, False)]
        measured = router.functions.position(plain, accounts[0].address, -120, 120, bytes(32)).call()
        assert owned == liquidity and list(measured[2:4]) == [liquidity * (i+1), liquidity]
        if i == 0:
            original = preview
        else:
            assert preview == original
    print("Historical CLI replay, activation/retirement, upper edge and second LP isolation passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--math-only", action="store_true")
    args = parser.parse_args()
    checkMath()
    if not args.math_only:
        with ownedChain({"network": "local", "chainId": 31337}) as w, tempfile.TemporaryDirectory() as directory:
            checkCore(w, Path(directory))
