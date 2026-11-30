# SPDX-License-Identifier: MIT
# Portions copyright 2023 Universal Navigation Inc.
"""Integer position-only exact-input math. Adapted from Uniswap v4-core TickMath,
TickBitmap, SqrtPriceMath, ProtocolFeeLibrary and SwapMath at e50237c.
Upstream MIT license: lib/v4-core/licenses/MIT_LICENSE.
"""

from fractions import Fraction
from math import isqrt

Q96 = 1 << 96
MAX_UINT = (1 << 256) - 1
MAX_INPUT = 1 << 255  # Magnitude of core's most negative signed exact-input amount.
PIPS = 1_000_000
SPACING = 60
# TickMath.getSqrtPriceAtTick Q128.128 reciprocal factors, least-significant bit first.
FACTORS = (
    0xfffcb933bd6fad37aa2d162d1a594001, 0xfff97272373d413259a46990580e213a,
    0xfff2e50f5f656932ef12357cf3c7fdcc, 0xffe5caca7e10e4e61c3624eaa0941cd0,
    0xffcb9843d60f6159c9db58835c926644, 0xff973b41fa98c081472e6896dfb254c0,
    0xff2ea16466c96a3843ec78b326b52861, 0xfe5dee046a99a2a811c461f1969c3053,
    0xfcbe86c7900a88aedcffc83b479aa3a4, 0xf987a7253ac413176f2b074cf7815e54,
    0xf3392b0822b70005940c7a398e4b70f3, 0xe7159475a2c29b7443b29c7fa6e889d9,
    0xd097f3bdfd2022b8845ad8f792aa5825, 0xa9f746462d870fdf8a65dc1f90e061e5,
    0x70d869a156d2a1b890bb3df62baf32f7, 0x31be135f97d08fd981231505542fcfa6,
    0x9aa508b5b7a84e1c677de54f3e99bc9, 0x5d6af8dedb81196699c329225ee604,
    0x2216e584f5fa1ea926041bedfe98, 0x48a170391f7dc42444e8fa2,
)


# Preserve exact rational prices and signed changes in a browser-safe wire format.
def ratio(numerator, denominator):
    value = Fraction(numerator, denominator)
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


# Round a nonnegative rational up to the nearest input base unit or Q96 increment.
def ceilDiv(numerator, denominator):
    return (numerator + denominator - 1) // denominator


# Match pinned TickMath's staged truncation, reciprocal and final Q96 round-up.
def sqrtAtTick(tick):
    if not -887272 <= tick <= 887272:
        raise ValueError("tick outside TickMath bounds")
    price = 1 << 128
    for bit, factor in enumerate(FACTORS):
        if abs(tick) & (1 << bit):
            price = price * factor >> 128
    if tick > 0:
        price = MAX_UINT // price
    return ceilDiv(price, 1 << 32)


# Round the marginal price limit inward so quantization cannot exceed the requested move.
def movementTarget(sqrt, bps, down):
    if type(bps) is not int or not 0 <= bps <= 10_000:
        raise ValueError("movement bps must be an integer from 0 to 10000")
    square = sqrt * sqrt * (10000 - bps if down else 10000 + bps)
    floor = isqrt(square // 10000)
    return floor + int(down and floor * floor * 10000 < square)


# Price one v4 exact-input step. Charge fees and round token deltas at each bitmap word boundary.
def swapStep(start, target, liquidity, fee, down, remaining):
    scaled = liquidity * Q96
    distance = abs(target - start)
    net = ceilDiv(scaled * distance, start * target) if down else ceilDiv(liquidity * distance, Q96)
    charged = ceilDiv(net * fee, PIPS - fee)
    end = target
    if remaining is not None and remaining < net + charged:
        net = remaining * (PIPS - fee) // PIPS
        charged = remaining - net
        if down:
            denominator = scaled + net * start
            end = (ceilDiv(scaled * start, denominator) if denominator <= MAX_UINT
                   else ceilDiv(scaled, scaled // start + net))
        else:
            end = start + net * Q96 // liquidity
    distance = abs(end - start)
    output = liquidity * distance // Q96 if down else scaled * distance // (start * end)
    return end, net, charged, output


# Size either direction with only this position installed, stopping at its first edge or input limit.
def sizeDirection(sqrt, tick, lower, upper, liquidity, lpFee, protocolFee, bps, down, offered=None):
    target = movementTarget(sqrt, bps, down)
    if offered is not None and (type(offered) is not int or not 0 <= offered <= MAX_INPUT):
        raise ValueError("gross input exceeds the signed exact-input domain")
    if not 0 <= protocolFee <= 1000 or lpFee != 3000:
        raise ValueError("unsupported C1 pool fee")
    if not (-887272 <= tick < 887272 and sqrtAtTick(tick) <= sqrt <= sqrtAtTick(tick + 1)
            and sqrt < sqrtAtTick(887272)):
        raise ValueError("inconsistent stored tick and sqrt price")
    if not 0 <= liquidity < 1 << 128 or liquidity and not (
        -887272 <= lower < upper <= 887272 and lower % SPACING == upper % SPACING == 0
    ):
        raise ValueError("invalid position liquidity or C1 range")
    fee = protocolFee + lpFee - protocolFee * lpFee // PIPS
    active = liquidity > 0 and lower <= tick < upper
    edge = sqrtAtTick(lower if down else upper)
    limit = max(target, edge) if down else min(target, edge)
    bound = "movement-and-range" if target == edge else ("range" if limit == edge else "movement")
    net = charged = output = 0
    end = sqrt
    reason = None
    if not liquidity:
        reason = "no-position-liquidity"
    elif not lower <= tick < upper:
        reason = "stored-tick-out-of-range"
    elif sqrt == limit:
        reason = "at-range-edge" if edge == sqrt else "zero-representable-movement"
    else:
        remaining = offered
        while end != limit and remaining != 0:
            # With no other initialized ticks, core still stops at an empty bitmap word's edge.
            compressed = tick // SPACING
            wordTick = ((compressed // 256) * 256 if down else ((compressed + 1) // 256) * 256 + 255) * SPACING
            nextTick = max(lower, wordTick) if down else min(upper, wordTick)
            stepLimit = max(limit, sqrtAtTick(nextTick)) if down else min(limit, sqrtAtTick(nextTick))
            end, used, cost, received = swapStep(end, stepLimit, liquidity, fee, down, remaining)
            net += used
            charged += cost
            output += received
            if remaining is not None:
                remaining -= used + cost
            tick = nextTick - 1 if down else nextTick
        if end != limit:
            bound = "input"
        if output == 0:
            reason = "zero-input" if offered == 0 else "output-rounds-to-zero"
    gross = net + charged
    # C1 currencies have equal decimals. Express average execution in the same B/A orientation as slot0.
    base, quote = (gross, output) if down else (output, gross)
    spotNumerator, spotDenominator = (sqrt**2, Q96**2) if down else (Q96**2, sqrt**2)
    shortfall = ratio((gross * spotNumerator - output * spotDenominator) * 10000,
                      gross * spotNumerator) if gross else None
    return dict(inputToken=0 if down else 1, outputToken=1 if down else 0,
                requestedInput=offered, grossInput=gross, unfilledInput=None if offered is None else offered - gross,
                fee=charged, feePips=fee, protocolFeePips=protocolFee, netInput=net, output=output,
                bindingLimit=bound if active else None, targetSqrtPriceX96=limit if active else None, endSqrtPriceX96=end,
                averagePrice1Per0=ratio(quote, base) if base else None, feeInclusiveShortfallBps=shortfall,
                marginalPriceChangeBps=ratio((end * end - sqrt * sqrt) * 10000, sqrt * sqrt),
                zeroReason=reason)
