"""Safe v1.4.1 wire encoding and signature verification shared by the local fixture and typed operator."""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import IPCProvider, Web3
from web3.logs import DISCARD

from environment import ROOT, checkNetwork, require
from deployment import signingEndpoint

sys.path.insert(0, str(ROOT / "scripts"))
from prepareSafeRelease import ARTIFACTS

ZERO = "0x" + "00" * 20
FIELDS = [("to", "address"), ("value", "uint256"), ("data", "bytes"), ("operation", "uint8"),
          ("safeTxGas", "uint256"), ("baseGas", "uint256"), ("gasPrice", "uint256"),
          ("gasToken", "address"), ("refundReceiver", "address"), ("nonce", "uint256")]


# Canonical chain-1301 entries at safe-global/safe-deployments commit 7dcfd957ff44e627d7355b398ecde82b73b10a3f.
INFRASTRUCTURE = (("singleton", "SafeL2", "0x29fcB43b46531BcA003ddC8FCB67FFE91900C762"),
                  ("proxyFactory", "SafeProxyFactory", "0x4e1DCf7AD4e460CfD30791CCC4F9c8a4f820ec67"),
                  ("helper", "CreateCall", "0x9b35Af71d77eaf8d7e40252370304687390A1A52"))


# Read the repository pin without inheriting an upstream transport into an operator command.
def sepoliaPin():
    return json.loads((ROOT / "config/sepolia.json").read_text())


# Restrict disposable signer access to a private socket, the local pinned client and either the unforked demo or the exact supported OP fork.
def localInstance(w):
    require(isinstance(w.provider, IPCProvider), "expected owned Anvil IPC")
    path = Path(signingEndpoint(w)).resolve(strict=True)
    require(stat.S_ISSOCK(path.stat().st_mode) and path.stat().st_uid == os.getuid()
            and path.parent.stat().st_uid == os.getuid() and path.parent.stat().st_mode & 0o077 == 0,
            "IPC must be in an owner-private directory")
    info = w.manager.request_blocking("anvil_metadata", [])
    require(info["clientVersion"] == "anvil/v1.8.7" and info["instanceId"], "expected pinned owned Anvil")
    fork = info.get("forkedNetwork")
    if fork is None:
        checkNetwork(w, {"network": "local", "chainId": 31337})
    else:
        pin = sepoliaPin()
        require(w.manager.request_blocking("anvil_nodeInfo", [])["hardFork"] == "Karst", "wrong Sepolia fork EVM")
        require(w.eth.chain_id == pin["chainId"] and fork["chainId"] == pin["chainId"]
                and fork["forkBlockNumber"] == pin["block"] and fork["forkBlockHash"] == pin["blockHash"]
                and w.eth.get_block(pin["block"]).hash == Web3.to_bytes(hexstr=pin["blockHash"]),
                "wrong Sepolia fork anchor")
    return info["instanceId"]


# Load only the four release artifacts validated by the pinned setup script.
def releaseContract(w, name, address=None, block="latest"):
    raw = (ROOT / ".local/safe-release" / (name + ".json")).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == ARTIFACTS[name][1], "Safe release artifact mismatch")
    data = json.loads(raw)
    if address:
        require(w.eth.get_code(address, block) == Web3.to_bytes(hexstr=data["deployedBytecode"]), name + " runtime mismatch")
    return w.eth.contract(address=address, abi=data["abi"], bytecode=data["bytecode"])


# Bind the singleton ABI to a proxy after checking both release code identities and slot zero.
def safeContract(w, profile):
    proxy = profile["proxy"]
    releaseContract(w, "SafeProxy", proxy)
    singleton = releaseContract(w, "SafeL2", profile["singleton"])
    require(int.from_bytes(w.eth.get_storage_at(proxy, 0), "big") == int(singleton.address, 16), "wrong singleton")
    return w.eth.contract(address=proxy, abi=singleton.abi)


# Use decimal strings for EIP-712 integers so a browser can represent the entire Solidity range losslessly.
def transaction(to, data, nonce, operation=0):
    return dict(to=to, value="0", data=data, operation=str(operation), safeTxGas="0", baseGas="0", gasPrice="0",
                gasToken=ZERO, refundReceiver=ZERO, nonce=str(nonce))


# Construct the exact typed message understood by v1.4.1, including all zero reimbursement fields.
def typedMessage(chain, proxy, tx):
    return {"types": {"EIP712Domain": [{"name": "chainId", "type": "uint256"},
                                       {"name": "verifyingContract", "type": "address"}],
                      "SafeTx": [{"name": k, "type": t} for k, t in FIELDS]},
            "primaryType": "SafeTx", "domain": {"chainId": str(chain), "verifyingContract": proxy}, "message": tx}


# Convert only the signed integer fields when crossing the Web3 Solidity ABI boundary.
def abiFields(tx):
    return [int(tx[k]) if t.startswith("uint") else tx[k] for k, t in FIELDS]


# Independently hash the typed data, then compare with the actual release implementation at the observation block.
def verifiedDigest(w, safe, tx, block):
    message = encode_typed_data(full_message=typedMessage(w.eth.chain_id, safe.address, tx))
    digest = Web3.keccak(b"\x19" + message.version + message.header + message.body)
    chainDigest = safe.functions.getTransactionHash(*abiFields(tx)).call(block_identifier=block)
    require(digest == chainDigest, "local digest differs from Safe")
    return Web3.to_hex(digest)


# Accept only standard low-s EOA typed-data signatures with v=27/28 and recover against recomputed bytes.
def recoverOwner(chain, proxy, tx, signature):
    require(isinstance(signature, str) and re.fullmatch(r"0x[0-9a-fA-F]{130}", signature), "malformed signature")
    raw = bytes.fromhex(signature[2:])
    require(raw[-1] in (27, 28) and 0 < int.from_bytes(raw[32:64], "big") <=
            0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0, "unsupported ECDSA signature")
    return Account.recover_message(encode_typed_data(full_message=typedMessage(chain, proxy, tx)), signature=raw)


# Ask the owned Anvil wallet for exactly one EIP-712 signature without exporting a private key.
def localSignature(w, safe, tx, owner):
    localInstance(w)
    require(owner in w.eth.accounts, "unknown disposable local account")
    sig = w.manager.request_blocking("eth_signTypedData_v4", [owner, typedMessage(w.eth.chain_id, safe.address, tx)])
    require(recoverOwner(w.eth.chain_id, safe.address, tx, sig) == owner, "wrong local signer")
    return sig


# Verify exactly two distinct current owners and pack their signatures in the order required by Safe.
def executionCall(w, safe, tx, signatures, owners):
    require(len(signatures) == 2, "two signatures required")
    recovered = [(recoverOwner(w.eth.chain_id, safe.address, tx, sig), sig) for sig in signatures]
    require(len({addr for addr, _ in recovered}) == 2, "duplicate owner")
    require(all(addr in owners for addr, _ in recovered), "unauthorized owner")
    packed = b"".join(bytes.fromhex(sig[2:]) for _, sig in sorted(recovered, key=lambda pair: int(pair[0], 16)))
    return safe.functions.execTransaction(*abiFields(tx)[:-1], packed)


# Filter by the actual emitter as well as the event signature when decoding a receipt.
def events(event, receipt, emitter):
    return [entry["args"] for entry in event().process_receipt(receipt, errors=DISCARD) if entry.address == emitter]


# Separate an outer revert, a consumed-nonce inner failure and a zero-reimbursement success.
def safeOutcome(safe, receipt, digest):
    if receipt.status == 0:
        return "outer-revert"
    success = events(safe.events.ExecutionSuccess, receipt, safe.address)
    failure = events(safe.events.ExecutionFailure, receipt, safe.address)
    require(receipt.status == 1 and len(success) + len(failure) == 1, "missing or ambiguous Safe outcome")
    result = (success or failure)[0]
    require(Web3.to_hex(result["txHash"]) == digest and result["payment"] == 0, "unexpected Safe execution result")
    return "success" if success else "inner-failure"
