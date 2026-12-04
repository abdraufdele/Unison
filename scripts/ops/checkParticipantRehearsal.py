"""Focused rehearsal provisioning and facilitator checks using ephemeral test signers outside Anvil's account list."""
import json
import select
import subprocess
import sys
import tempfile
from pathlib import Path

import requests
from eth_account import Account
from web3 import Web3
from web3.exceptions import ContractCustomError

from deployment import deployAgreement, signingEndpoint
from environment import ROOT, contract, require
from participantRoles import participantProfile
from walletCreation import STEPS
from walletOperator import WalletOperator
from participantRehearsal import agreementControl, prepareParticipants
from artifacts import fixture


# Run the documented CLI against the test session and fail with its own validation diagnostics.
def facilitator(session, action, *args):
    return subprocess.check_output([sys.executable, "-B", str(ROOT/"scripts/ops/participantRehearsal.py"),
                                    action, str(session), *map(str, args)], text=True, timeout=90)


# Require a named validation failure without marking rejected evidence as a successful action.
def rejected(check, message):
    try:
        check()
    except ValueError as error:
        require(message in str(error), "Unexpected validation error.")
    else:
        raise AssertionError("Expected rejection: " + message)


# Use the same fixed reviews as the page. Test-only signers exercise public-address wiring without any human wallet data.
def reviewedCall(w, op, actor, kind, owners=(), executor=None):
    proposal = op.handle(dict(command="review", actor=actor.address, kind=kind, inputs={}, context=op.context()))["review"]
    key = dict(id=proposal["id"], context=op.context())
    for owner in owners:
        fields = proposal["fields"]
        sig = owner.sign_typed_data(full_message=fields["typed"])
        op.handle(dict(command="signature", actor=owner.address, record=dict(owner=owner.address,
                       safeTxHash=fields["safeTxHash"], signature=Web3.to_hex(sig.signature)), **key))
    sender = executor or actor
    intent = op.handle(dict(command="intent", actor=sender.address, **key))
    # Populate only the network fee. All product fields and the outer sender nonce come from the operator.
    tip = Web3.to_wei(1, "gwei")
    feeCap = 2 * w.eth.get_block("latest").baseFeePerGas + tip
    require(w.eth.get_balance(sender.address) >= feeCap * int(intent["tx"]["gas"], 16), "Insufficient rehearsal gas for " + kind)
    signed = sender.sign_transaction(dict(intent["tx"], maxPriorityFeePerGas=tip, maxFeePerGas=feeCap))
    tx = w.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w.eth.wait_for_transaction_receipt(tx, timeout=30)
    result = op.handle(dict(command="submitted", context=op.context(), actor=sender.address,
                            ticket=intent["ticket"], hash=Web3.to_hex(tx)))
    require(receipt.status and result["history"][-1]["result"] == "confirmed", "Unverified rehearsal transaction.")


# Start the documented CLI and check the participant workspace through the same-origin loopback HTTP entry.
def checkLauncher(ipc, session, actor, proxy):
    args = [sys.executable, "-B", "-u", str(ROOT/"scripts/ops/walletOperator.py"), "--ipc", ipc,
            "--manifest", str(session/"seed.json"), "--journal", str(session/"launch.json"),
            "--participants", str(session/"participants.json"), "--port", "0"]
    with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as server:
        try:
            require(select.select([server.stdout], [], [], 45)[0], "Operator startup timed out.")
            url = server.stdout.readline().strip()
            require(url.startswith("http://127.0.0.1:") and url.endswith("/wallet?lifecycle"), "Wrong rehearsal URL.")
            origin = url.split("/wallet")[0]
            page = requests.get(url, timeout=5)
            require(page.ok and 'id="root"' in page.text, "Built viewer entry unavailable.")
            status = requests.post(origin + "/api/wallet", headers={"Origin": origin},
                                   json=dict(command="status", actor=actor), timeout=10).json()["value"]
            require(status["profile"]["proxy"] == proxy and not status["canOpenSeed"], "Participant setup was not loaded.")
        finally:
            server.terminate()
            server.wait(timeout=5)


# Check two independently controlled treasury routes, setup retry, receipt bindings and the three named controls.
def checkParticipants(w, session):
    ipc = signingEndpoint(w)
    (session/"node.ipc").symlink_to(ipc)
    c = dict(network="local", rpc=ipc, fixtureAssets=True, chainId=31337)
    seed = deployAgreement(w, c, session/"seed.json", "local", localSafe=True)
    treasury, manager, executor, *owners = [Account.create() for _ in range(6)]
    roles = dict(treasury=treasury.address, manager=manager.address, executor=executor.address, owners=[o.address for o in owners])
    rolesPath = session/"roles.json"
    rolesPath.write_text(json.dumps(dict(roles, treasury=seed["safeLocal"]["executor"])))
    instance = seed["safeLocal"]["instance"]
    rejected(lambda: prepareParticipants(w, c, seed, session, instance), "unlocked fixture")
    rolesPath.write_text(json.dumps(roles))
    facilitator(session, "prepare")
    record = json.loads((session/"participants.json").read_text())
    head = w.eth.block_number
    facilitator(session, "prepare")
    require(w.eth.block_number == head, "Setup retry sent transactions.")
    _, profile = participantProfile(w, seed, record, instance)
    rejected(lambda: participantProfile(w, seed, dict(record, roles=dict(roles, executor=roles["manager"])), instance),
             "own ordinary wallet")
    rejected(lambda: participantProfile(w, seed, dict(record, roles=dict(roles, executor=treasury.address, treasury=executor.address)), instance),
             "canonical receipt")
    rejected(lambda: participantProfile(w, seed, dict(record, instance="another run"), instance), "another run")
    checkLauncher(ipc, session, roles["owners"][0], profile["proxy"])
    for safe in (True, False):
        journal = session/("safe.json" if safe else "ordinary.json")
        op = WalletOperator(ipc, seed, journal, record)
        actor = owners[0] if safe else treasury
        recipient = profile["proxy"] if safe else treasury.address
        op.handle(dict(command="start", context=op.context(), actor=actor.address, manager=manager.address, treasury=recipient))
        reviewedCall(w, op, actor, STEPS[0], owners[:2] if safe else (), executor if safe else None)
        v = contract(w, "AgreementVault", op.state["m"]["addresses"]["vault"]).functions
        terms = v.currentTerms().call()
        require(terms.treasury == recipient and terms.manager == manager.address, "Participant-created vault has wrong parties.")
        if safe:
            op.fileLock.close()
            continue
        for kind in STEPS[1:]:
            reviewedCall(w, op, treasury, kind)
        for party, kind in ((manager, "accept"), (treasury, "accept"), (treasury, "approveA"), (treasury, "approveB"),
                            (treasury, "fund"), (treasury, "publishOpening"), (treasury, "activate")):
            reviewedCall(w, op, party, kind)
        args = ("--journal", journal, "--run-id", op.state["m"]["runId"])
        rejected(lambda: agreementControl(w, c, seed, session, journal, "0x" + "00"*32, "advance", instance), "Wrong agreement")
        facilitator(session, "advance", *args)
        require(w.eth.get_block("latest").timestamp == v.start().call() + 31, "Wrong bounded cooldown step.")
        reviewedCall(w, op, treasury, "terminate")
        facilitator(session, "block-payment", *args)
        try:
            op.handle(dict(command="review", context=op.context(), actor=manager.address, kind="claim", inputs={}))
        except ContractCustomError as error:
            token = op.state["m"]["addresses"]["token1"]
            expected = Web3.keccak(text="TransferFailed(address)")[:4] + w.codec.encode(["address"], [token])
            require(error.data.lower() == Web3.to_hex(expected), "Unexpected payment simulation error.")
        else:
            raise AssertionError("Blocked payment simulated successfully.")
        escrow = contract(w, "CompensationEscrow", op.state["m"]["addresses"]["escrow"]).functions
        reserve = escrow.reserved().call()
        for action in ("exitLiquidity", "withdrawIdle", "refund"):
            reviewedCall(w, op, treasury, action)
        require(escrow.reserved().call() == reserve > 0, "Settlement spent the protected reserve.")
        facilitator(session, "restore-payment", *args)
        reviewedCall(w, op, manager, "claim")
        require(escrow.claimed().call() == reserve and escrow.accounted().call() == 0, "Restored claim failed.")
        op.fileLock.close()
    print("Participant setup, loopback CLI, external EOA/Safe creation, cooldown and independent recovery passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory, fixture.chain(viewer=True) as chain:
        checkParticipants(chain, Path(directory))
