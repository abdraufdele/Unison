"""Read a verified C1 position at one canonical block and size its isolated marginal depth."""

import argparse
import json
import sys
from pathlib import Path

from web3 import IPCProvider, Web3
from web3.exceptions import Web3Exception

from deployment import validateDeploymentBindings
from environment import OperatorRpc, checkNetwork, contract, loadConfig, require
from lifecycle import wire
from safeTransaction import localInstance
from tradeMath import MAX_INPUT, Q96, ratio, sizeDirection

SCHEMA = "unison.trade-preview.v1"
FAILURES = ("not-activated", "stopped", "period-ended", "no-matching-position", "below-minimum",
            "band-not-covered", "range-not-permitted", "tick-outside")


# Use pinned v4 StateLibrary layout and Position.calculatePositionKey, including signed int24 packing.
def corePosition(w, core, pool, owner, lower, upper, salt, block):
    base = Web3.keccak(pool + (6).to_bytes(32, "big"))
    slot0 = int.from_bytes(w.eth.get_storage_at(core, int.from_bytes(base, "big"), block), "big")
    tick = (slot0 >> 160) & 0xffffff
    if tick >= 1 << 23:
        tick -= 1 << 24
    key = Web3.solidity_keccak(["address", "int24", "int24", "bytes32"], [owner, lower, upper, salt])
    positions = (int.from_bytes(base, "big") + 6) % (1 << 256)
    slot = Web3.keccak(key + positions.to_bytes(32, "big"))
    owned = int.from_bytes(w.eth.get_storage_at(core, int.from_bytes(slot, "big"), block), "big") % (1 << 128)
    return slot0 % (1 << 160), tick, (slot0 >> 184) & 0xffffff, (slot0 >> 208) & 0xffffff, key, owned


# Bind even the existing manifest verifier's implicit reads to the selected block on a dedicated Web3 instance.
def tradePreview(provider, config, manifest, blockId, bps, input0=None, input1=None):
    require(type(bps) is int and 0 <= bps <= 10000, "movement bps must be an integer from 0 to 10000")
    require(all(x is None or type(x) is int and 0 <= x <= MAX_INPUT for x in (input0, input1)), "invalid gross input")
    require(manifest["status"] == "complete" and manifest["mode"] in ("local", "broadcast", "fork-rehearsal"),
            "completed mined deployment required")
    w = Web3(provider)
    block = w.eth.get_block(blockId)
    if isinstance(blockId, int):
        require(block.number == blockId, "unexpected observation height")
    elif blockId != "latest":
        require(Web3.to_hex(block.hash) == Web3.to_hex(Web3.to_bytes(hexstr=blockId)), "unexpected observation hash")
    require(block.number >= manifest["anchor"]["number"], "block predates verified deployment")
    w.eth.default_block = block.number
    checkNetwork(w, config)
    if manifest["mode"] == "fork-rehearsal":
        pin = manifest["forkPin"]
        require(isinstance(provider, IPCProvider) and pin == {k: config[k] for k in ("block", "blockHash", "coreHash")}
                and w.eth.get_block(pin["block"]).hash == Web3.to_bytes(hexstr=pin["blockHash"]), "fork pin mismatch")
    if "safeLocal" in manifest:
        profile = manifest["safeLocal"]
        if config["network"] == "sepolia" and manifest["mode"] == "broadcast":
            from safeTransaction import INFRASTRUCTURE
            from walletActions import checkedSafe
            from walletCreation import verifyBrowserConstruction
            require(manifest.get("creationWorkflow") == "browser-sepolia" and profile["proxy"] == manifest["treasury"]
                    and all(profile[role] == canonical for role, _, canonical in INFRASTRUCTURE),
                    "unexpected public Safe deployment")
            verifyBrowserConstruction(provider, manifest)
            checkedSafe(w, profile)
        else:
            require(localInstance(w) == profile["instance"], "wrong Safe rehearsal instance")
    validateDeploymentBindings(w, config, manifest)
    a = manifest["addresses"]
    vault = contract(w, "AgreementVault", a["vault"]).functions
    hook = contract(w, "ServiceHook", a["hook"]).functions
    pool = hook.poolId().call()
    lower, upper, salt = vault.positionLower().call(), vault.positionUpper().call(), vault.positionSalt().call()
    sqrt, tick, protocol, fee, key, liquidity = corePosition(w, a["core"], pool, a["vault"], lower, upper, salt, block.number)
    position = vault.positionId().call()
    expected = Web3.keccak(w.codec.encode(["bytes32", "address", "int24", "int24", "bytes32"],
                                          [pool, a["vault"], lower, upper, salt])) if liquidity else bytes(32)
    require(liquidity == vault.positionLiquidity().call() and position == expected == hook.positionId().call()
            and (not liquidity or pool == vault.positionPoolId().call()), "core/vault/hook position mismatch")
    terms = vault.currentTerms().call()
    decimals = [terms.parameters.token0Decimals, terms.parameters.token1Decimals]
    require(decimals == [6, 6] and terms.parameters.fee == 3000 and terms.parameters.tickSpacing == 60,
            "unsupported C1 pool terms")
    qualified, mask = hook.qualification().call()
    start = vault.start().call()
    state = vault.state().call()
    directions = {}
    if sqrt:
        for down, name, directionalFee, offer in ((True, "zeroForOne", protocol & 4095, input0),
                                                 (False, "oneForZero", protocol >> 12, input1)):
            result = sizeDirection(sqrt, tick, lower, upper, liquidity, fee, directionalFee, bps, down, offer)
            if not liquidity:
                result["zeroReason"] = "position-retired" if start else "not-activated"
            directions[name] = result
    require(block.hash == w.eth.get_block(block.number).hash, "observation block replaced")
    return wire(dict(schema=SCHEMA, model="isolated-managed-position", status="available" if sqrt else "unavailable",
                     reason=None if sqrt else "uninitialized-pool", chainId=w.eth.chain_id, vault=a["vault"],
                     runId=manifest["runId"], blockNumber=block.number, blockHash=block.hash, poolId=pool,
                     poolManager=a["core"], hook=a["hook"], token0=a["token0"], token1=a["token1"],
                     decimals0=decimals[0], decimals1=decimals[1], tickSpacing=60, lpFeePips=fee if sqrt else None,
                     sqrtPriceX96=sqrt or None, storedTick=tick if sqrt else None,
                     price1Per0=ratio(sqrt * sqrt * 10**decimals[0], Q96**2 * 10**decimals[1]) if sqrt else None,
                     state=("draft", "accepted", "funded", "cancelled", "active", "terminated", "expired")[state],
                     position=dict(id=position, coreKey=key if liquidity else None, owner=a["vault"], salt=salt,
                                   lower=lower, upper=upper, liquidity=liquidity),
                     qualification=dict(qualified=qualified, failureMask=mask,
                                        reasons=[reason for bit, reason in enumerate(FAILURES) if mask & (1 << bit)]),
                     movementBps=bps, amountUnits="token base units", rounding="v4 exact input per bitmap step",
                     directions=directions))


# Accept a height, an expected hash, or one latest header subsequently pinned by height and hash.
def blockArgument(value):
    if value == "latest" or value.startswith("0x") and len(value) == 66 and len(bytes.fromhex(value[2:])) == 32:
        return value
    if value.isascii() and value.isdecimal():
        return int(value)
    raise argparse.ArgumentTypeError("use latest, a decimal height or a 32-byte block hash")


# Read over the recorded transport. Failed identity or archive checks return no numeric estimate.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", required=True, choices=("local", "sepolia", "mainnet"))
    parser.add_argument("--config")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--ipc", type=Path)
    parser.add_argument("--block", type=blockArgument, default="latest")
    parser.add_argument("--movement-bps", type=int, required=True)
    parser.add_argument("--input0", type=int)
    parser.add_argument("--input1", type=int)
    args = parser.parse_args()
    config = loadConfig(args.network, args.config)
    provider = (IPCProvider(str(args.ipc.resolve(strict=True)), timeout=30) if args.ipc else
                OperatorRpc(config["rpc"], request_kwargs={"timeout": 30}, exception_retry_configuration=None))
    if args.ipc:
        config["rpc"] = str(provider.ipc_path)
    result = tradePreview(provider, config, json.loads(args.manifest.read_text()), args.block, args.movement_bps,
                          args.input0, args.input1)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, Web3Exception) as error:
        message = str(error) if type(error) is ValueError else type(error).__name__
        sys.exit(json.dumps(dict(schema=SCHEMA, status="unavailable", reason=message)))
