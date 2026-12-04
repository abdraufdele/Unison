"""Public role configuration and canonical Safe initialization for the co-located participant rehearsal."""
from web3 import Web3

from environment import require
from safeDraft import initializer
from safeTransaction import events, releaseContract
from walletActions import checkedSafe


# Normalize only the six disposable public addresses used by the two rehearsal journeys.
def participantRoles(w, raw):
    require(isinstance(raw, dict) and set(raw) == {"treasury", "manager", "executor", "owners"}
            and isinstance(raw["owners"], list) and len(raw["owners"]) == 3, "Supply treasury, manager, executor and three owners.")
    values = [raw["treasury"], raw["manager"], raw["executor"], *raw["owners"]]
    require(all(isinstance(v, str) and Web3.is_address(v) for v in values), "Expected public Ethereum addresses.")
    addresses = [Web3.to_checksum_address(v) for v in values]
    require(len(set(addresses)) == 6 and all(int(v, 16) > 1 and not w.eth.get_code(v) for v in addresses),
            "Each participant role needs its own ordinary wallet address.")
    return dict(treasury=addresses[0], manager=addresses[1], executor=addresses[2], owners=addresses[3:])


# Commit the offchain role assignment and seed run to the actual factory calldata used to initialize the Safe.
def participantProxyCall(w, seed, roles):
    original = seed["safeLocal"]
    singleton = releaseContract(w, "SafeL2", original["singleton"])
    factory = releaseContract(w, "SafeProxyFactory", original["proxyFactory"])
    salt = Web3.solidity_keccak(["bytes32", "address", "address", "address"],
                                [seed["runId"], roles["treasury"], roles["manager"], roles["executor"]])
    return factory.functions.createProxyWithNonce(singleton.address, initializer(singleton, roles["owners"]), int.from_bytes(salt, "big"))


# Recover the proxy from the seed factory's exact mined initializer and verify its current 2-of-3 authorities.
def participantProfile(w, seed, record, instance):
    require(record["schema"] == "unison.participants.v1" and record["instance"] == instance == seed["safeLocal"]["instance"]
            and record["seed"] == seed["runId"] and record["endpoint"] == seed["endpointId"], "Participant record belongs to another run.")
    roles = participantRoles(w, record["roles"])
    call = participantProxyCall(w, seed, roles)
    r = w.eth.get_transaction_receipt(record["setupHash"])
    tx = w.eth.get_transaction(r.transactionHash)
    require(r.status == 1 and r.blockNumber > seed["anchor"]["number"] and w.eth.get_block(r.blockNumber).hash == r.blockHash == tx.blockHash
            and tx.to == call.address and tx["from"] == seed["safeLocal"]["executor"] and tx.value == 0
            and Web3.to_hex(tx.input) == call._encode_transaction_data(), "Participant Safe setup differs from the canonical receipt.")
    factory = releaseContract(w, "SafeProxyFactory", call.address)
    created, = events(factory.events.ProxyCreation, r, factory.address)
    profile = dict(seed["safeLocal"], owners=roles["owners"], executor=roles["executor"], proxy=created["proxy"])
    require(created["singleton"] == profile["singleton"] and profile["proxy"] != seed["treasury"], "Unexpected participant proxy.")
    checkedSafe(w, profile)
    return roles, profile
