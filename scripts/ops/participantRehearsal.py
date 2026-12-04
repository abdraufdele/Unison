"""Prepare external disposable wallets and operate named local rehearsal controls over private Anvil IPC."""
import argparse
import fcntl
import os
from pathlib import Path

from web3 import IPCProvider, Web3

from deployment import sendOperation, validateDeploymentBindings, verifyConstruction
from environment import contract, require
from participantRoles import participantProfile, participantProxyCall, participantRoles
from safeAccept import readRecord
from safeTransaction import localInstance, releaseContract
from walletOperator import persistJournal


# Reuse the confirmed proxy after a setup interruption, deriving its expected initializer from public roles.
def setupProxy(w, c, seed, roles):
    fn = participantProxyCall(w, seed, roles)
    source = seed["safeLocal"]["executor"]
    factory = releaseContract(w, "SafeProxyFactory", fn.address)
    matches = []
    for event in factory.events.ProxyCreation().get_logs(from_block=seed["anchor"]["number"], to_block=w.eth.block_number):
        tx = w.eth.get_transaction(event.transactionHash)
        if tx["from"] == source and Web3.to_hex(tx.input) == fn._encode_transaction_data():
            matches.append(tx.hash)
    require(len(matches) <= 1, "Ambiguous participant proxy setup.")
    if matches:
        return Web3.to_hex(matches[0])
    return Web3.to_hex(sendOperation(w, c, fn, source).transactionHash)


# Top up only during setup. A completed record never replenishes assets that participants later spend.
def prepareParticipants(w, c, seed, session, instance):
    roles = participantRoles(w, readRecord(session/"roles.json", 2048))
    actors = [roles[k] for k in ("treasury", "manager", "executor")] + roles["owners"]
    require(not set(actors).intersection(w.eth.accounts), "Use fresh extension-controlled accounts outside the unlocked fixture.")
    source = seed["safeLocal"]["executor"]
    require(source in w.eth.accounts, "Fixture sponsor is unavailable.")
    path = session/"participants.json"
    record = dict(schema="unison.participants.v1", instance=instance, seed=seed["runId"], endpoint=seed["endpointId"], roles=roles)
    if path.exists():
        saved = readRecord(path, 8192)
        require(all(saved.get(k) == v for k, v in record.items()), "Setup exists for different roles, endpoint or seed.")
        if saved["status"] == "ready":
            _, profile = participantProfile(w, seed, saved, instance)
            return profile["proxy"]
        require(saved["status"] == "preparing", "Unrecognized setup status.")
    require(w.eth.get_transaction_count(source, "pending") == w.eth.get_transaction_count(source),
            "Wait for the sponsor's pending setup transaction before retrying.")
    persistJournal(path, dict(record, status="preparing"))
    w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
    record["setupHash"] = setupProxy(w, c, seed, roles)
    _, profile = participantProfile(w, seed, record, instance)
    for actor in actors:
        shortfall = Web3.to_wei(1, "ether") - w.eth.get_balance(actor)
        if shortfall > 0:
            tx = w.eth.send_transaction({"from": source, "to": actor, "value": shortfall, "gas": 21000})
            r = w.eth.wait_for_transaction_receipt(tx, timeout=30)
            require(r.status and w.eth.get_balance(actor, r.blockNumber) >= Web3.to_wei(1, "ether"), "Gas setup failed.")
    for key, target in (("token0", 2_000_000_000), ("token1", 2_100_000_000)):
        token = contract(w, "CustodyToken", seed["addresses"][key]).functions
        for holder in (roles["treasury"], profile["proxy"]):
            needed = target - token.balanceOf(holder).call()
            if needed > 0:
                sendOperation(w, c, token.mint(holder, needed), source)
            require(token.balanceOf(holder).call() >= target, "Mock treasury inventory is insufficient.")
    persistJournal(path, dict(record, status="ready"))
    return profile["proxy"]


# Bind the explicit facilitator control to a completed browser creation in this participant journal and instance.
def agreementControl(w, c, seed, session, journal, runId, action, instance):
    record = readRecord(session/"participants.json", 8192)
    require(record["status"] == "ready", "Prepare participants first.")
    roles, profile = participantProfile(w, seed, record, instance)
    state = readRecord(journal, 4_000_000)
    require(state["identity"] == dict(instance=instance, seed=seed["runId"], endpoint=seed["endpointId"],
            participantSetup=record["setupHash"]) and not state["pending"], "Wrong participant journal or pending submission.")
    m = state["m"]
    require(m and m["runId"] == runId and m["status"] == "complete" and m["creationWorkflow"] == "browser-local"
            and m["infrastructureAnchor"] == seed["anchor"] and m["manager"] == roles["manager"]
            and m["treasury"] == (profile["proxy"] if "safeLocal" in m else roles["treasury"]), "Wrong agreement or roles.")
    validateDeploymentBindings(w, c, m)
    verifyConstruction(w, m)
    a = m["addresses"]
    v = contract(w, "AgreementVault", a["vault"]).functions
    if action == "advance":
        now = w.eth.get_block("latest").timestamp
        target = max(v.start().call(), v.lastAdjustment().call()) + 31
        require(v.state().call() == 4 and target < v.scheduledEnd().call(), "No active adjustment window.")
        if now < target:
            w.manager.request_blocking("evm_setNextBlockTimestamp", [target])
            w.manager.request_blocking("evm_mine", [])
            require(w.eth.get_block("latest").timestamp == target, "Unexpected rehearsal clock.")
        return f"Manager cooldown elapsed at block {w.eth.block_number}."
    escrow = contract(w, "CompensationEscrow", a["escrow"]).functions
    require(action in ("block-payment", "restore-payment") and v.state().call() in (5, 6)
            and escrow.reserved().call() > 0, "Use this control with earned unpaid compensation after close.")
    token = contract(w, "CustodyToken", a["token1"]).functions
    fn = token.setFault(a["escrow"], roles["manager"], int(action == "block-payment"))
    receipt = sendOperation(w, c, fn, seed["safeLocal"]["executor"])
    return f"{action} at block {receipt.blockNumber}, transaction {Web3.to_hex(receipt.transactionHash)}."


# Open only the pinned local node and isolate privileged setup from the HTTP wallet operator.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "advance", "block-payment", "restore-payment"))
    parser.add_argument("session", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    os.umask(0o077)
    session = args.session.resolve(strict=True)
    ipc = str((session/"node.ipc").resolve(strict=True))
    w = Web3(IPCProvider(ipc, timeout=10))
    instance = localInstance(w)
    require(w.eth.chain_id == 31337, "A local unforked Anvil is required.")
    c = dict(chainId=31337, network="local", rpc=ipc, fixtureAssets=True)
    seed = readRecord(session/"seed.json", 2_000_000)
    require(seed.get("safeLocal", {}).get("instance") == instance and seed["mode"] == seed["network"] == "local"
            and seed["status"] == "complete", "Use the completed local Safe fixture seed.")
    validateDeploymentBindings(w, c, seed)
    verifyConstruction(w, seed, True)
    with (session/"facilitator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "prepare":
            require(not args.journal and not args.run_id, "Preparation takes only the session directory.")
            print("Participant Safe", prepareParticipants(w, c, seed, session, instance))
        else:
            require(args.journal and args.run_id, "Supply the active --journal and reviewed --run-id.")
            print(agreementControl(w, c, seed, session, args.journal, args.run_id, args.action, instance))


if __name__ == "__main__":
    main()
