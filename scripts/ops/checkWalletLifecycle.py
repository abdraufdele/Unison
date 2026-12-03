"""Drive real browser-signed agreement creation and settlement on disposable Anvil instances."""
import argparse
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection

from deployment import deployAgreement, signingEndpoint, verifyConstruction, validateDeploymentBindings
from environment import ROOT, contract, require
from safeTransaction import executionCall, localSignature, safeContract, transaction
from walletOperator import WalletOperator, serveWallet
from verifyInvoice import InvoiceRPC, verifyFile
from artifacts import fixture


# Exercise the server boundary before the browser journey and verify denied requests leave the journal untouched.
def checkBoundary(server, operator, actor):
    body = dict(command="start", context=operator.context(), actor=actor, treasury=actor, manager=operator.seed["manager"])
    original = operator.path.read_bytes()
    for change, fields, expected in (
        ({"Origin": "http://untrusted.invalid"}, {}, 403), ({"Origin": "null"}, {}, 403),
        ({"Host": "untrusted.invalid"}, {}, 403), ({"Content-Type": "text/plain"}, {}, 403),
        ({}, {"context": "another journal"}, 200), ({}, {"command": "eth_sendTransaction"}, 200),
        ({}, {"calldata": "0x"}, 200), ({}, {"actor": "wrong"}, 200),
    ):
        headers = {"Origin": "http://" + server.authority, "Content-Type": "application/json", **change}
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request("POST", "/api/wallet", json.dumps(dict(body, **fields)), headers)
            result = conn.getresponse()
            reply = json.loads(result.read())
            require(result.status == expected and (expected == 403 or "error" in reply), "Unexpected API admission.")
        finally:
            conn.close()
    require(operator.path.read_bytes() == original, "Denied request mutated the journal.")
    for method in ("eth_signTypedData_v4", "eth_sendTransaction", "eth_sendRawTransaction", "anvil_setCode"):
        for batch in (False, True):
            try:
                if batch:
                    operator.w.provider.make_batch_request([(method, [])])
                else:
                    operator.w.provider.make_request(method, [])
            except ValueError as error:
                require("Unsupported operator RPC" in str(error), "Unexpected transport validation failure.")
            else:
                raise AssertionError("Signing or mutation reached the adapter transport.")
    print("Origin, host, format, command, context and read-only IPC checks passed.", flush=True)


# Keep a canonically mined but unattributable effect pending, including after reopening the private journal.
def checkAmbiguousReceipt(w, folder):
    ipc = signingEndpoint(w)
    c = dict(network="local", chainId=31337, fixtureAssets=True, rpc=ipc)
    seed = deployAgreement(w, c, folder/"seed.json", "local")
    path = folder/"journal.json"
    operator = WalletOperator(ipc, seed, path)
    actor = seed["treasury"]

    # Use the same context-bound named commands as the browser before sending from the external test wallet.
    def command(name, **args):
        return operator.handle(dict(command=name, actor=actor, context=operator.context(), **args))

    command("open", vault=seed["addresses"]["vault"])
    # Mine one reviewed call beside a transfer touching the watched treasury in the same disposable block.
    def mineWithSibling(kind):
        review = command("review", kind=kind, inputs={})["review"]
        intent = command("intent", id=review["id"])
        w.manager.request_blocking("evm_setAutomine", [False])
        try:
            txHash = w.eth.send_transaction(intent["tx"])
            sibling = w.eth.send_transaction({"from": w.eth.accounts[8], "to": actor, "value": 0, "gas": 21000})
            w.manager.request_blocking("evm_mine", [])
        finally:
            w.manager.request_blocking("evm_setAutomine", [True])
        receipt = w.eth.get_transaction_receipt(txHash)
        require(receipt.status and receipt.blockHash == w.eth.get_transaction_receipt(sibling).blockHash,
                "Expected both transactions in the same canonical block.")
        return review, intent, txHash

    originalRpc = operator.w.manager.request_blocking

    # A provider can serve a successful receipt but deny the one sibling trace required to assign its effects.
    def missingTrace(method, *args, **kwargs):
        if method == "trace_transaction":
            raise ConnectionError("Historical trace unavailable.")
        return originalRpc(method, *args, **kwargs)

    _, consent, accepted = mineWithSibling("accept")
    with patch("walletActions.events", return_value=[]):
        try:
            command("submitted", ticket=consent["ticket"], hash="0x" + accepted.hex())
        except ValueError as error:
            require("Consent evidence differs" in str(error), "Wrong missing consent event outcome.")
        else:
            raise AssertionError("Consent verified without its receipt event.")
        saved = json.loads(path.read_text())
        require(saved["pending"]["hash"] == "0x" + accepted.hex() and not saved["history"],
                "Missing consent evidence lost its lock.")
    with patch.object(operator.w.manager, "request_blocking", side_effect=missingTrace):
        operator.handle(dict(command="status", actor=actor))
    saved = json.loads(path.read_text())
    history = saved["history"]
    require(saved["pending"] is None and len(history) == 1 and history[0]["result"] == "confirmed"
            and history[0]["hash"] == "0x" + accepted.hex(), "Receipt-local direct consent was not attributed.")

    review, intent, txHash = mineWithSibling("cancel")
    with patch.object(operator.w.manager, "request_blocking", side_effect=missingTrace):
        try:
            command("submitted", ticket=intent["ticket"], hash="0x" + txHash.hex())
        except ValueError as error:
            require("sibling trace unavailable" in str(error), "Wrong missing-history outcome.")
        else:
            raise AssertionError("Receipt verified without required sibling history.")
        summary = operator.handle(dict(command="status", actor=actor))
        require(summary["incomplete"] and summary["pending"] and not summary["actions"]
                and summary["pendingHash"] == "0x" + txHash.hex(), "Missing trace did not produce a locked incomplete status.")
    saved = json.loads(path.read_text())
    require(saved["pending"]["hash"] == "0x" + txHash.hex() and saved["history"] == history, "Unknown effect was marked complete.")
    for name, args in (("submitted", dict(ticket=intent["ticket"], hash="0x" + txHash.hex())), ("intent", dict(id=review["id"]))):
        try:
            command(name, **args)
        except ValueError as error:
            require("inconclusive" in str(error) and "sibling" in str(error), "Wrong attribution failure.")
        else:
            raise AssertionError("Ambiguous transaction attributed.")
        saved = json.loads(path.read_text())
        require(saved["pending"]["hash"] == "0x" + txHash.hex() and saved["history"] == history
                and saved["review"]["id"] == review["id"], "Ambiguous receipt lost its pending evidence.")
        operator.fileLock.close()
        operator = WalletOperator(ipc, seed, path)
    operator.fileLock.close()
    print("Canonical ambiguous sibling receipt retained. Restart and retry preserved the pending lock.", flush=True)


# Prepare only the infrastructure, mock treasury balances and external negative controls outside Chromium.
def exercise(w, folder, useSafe, browser):
    ipc = signingEndpoint(w)
    c = dict(network="local", chainId=31337, fixtureAssets=True, rpc=ipc)
    w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
    seed = deployAgreement(w, c, folder/"seed.json", "local", localSafe=useSafe)
    profile = seed.get("safeLocal", {})
    if useSafe:
        safe = safeContract(w, profile)
        inner = transaction(safe.address, safe.functions.getThreshold()._encode_transaction_data(),
                            safe.functions.nonce().call() + 3)
        # Creation, binding and acceptance consume Safe nonces before this deliberately independent transaction.
        signatures = [localSignature(w, safe, inner, o) for o in profile["owners"][:2]]
        control = executionCall(w, safe, inner, signatures, profile["owners"])
        (folder/"nonce.json").write_text(json.dumps(control._encode_transaction_data()))
    canary = "unison-local-private-metadata-canary"
    seed["privateOperatorNote"] = canary
    if profile:
        profile["privateOperatorNote"] = canary
    operator = WalletOperator(ipc, seed, folder/"journal.json")
    require(canary not in json.dumps(operator.seed), "Operator-only metadata reached the browser manifest.")
    with serveWallet(operator, 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            checkBoundary(server, operator, profile["owners"][0] if profile else seed["treasury"])
            subprocess.run(["node", "check-wallet-lifecycle.mjs", str(folder), ipc, f"http://{server.authority}"],
                           cwd=ROOT/"viewer", timeout=600, check=True, env=dict(os.environ, CHROMIUM_PATH=browser))
        finally:
            server.shutdown()
            thread.join(timeout=5)
    m = operator.state["m"]
    require(m["status"] == "complete" and not operator.state["pending"], "Unfinished browser journal.")
    exported = json.loads((folder/"manifest.json").read_text())
    require(exported == m, "Exported manifest differs from the confirmed journal.")
    validateDeploymentBindings(w, c, exported)
    verifyConstruction(w, exported)
    created = w.eth.get_transaction_receipt(m["receipts"][0]["receipt"]["transactionHash"])
    inspector = InvoiceRPC(ipc)
    try:
        result = verifyFile(inspector, folder/"statement.json", 31337, m["addresses"]["vault"], created.blockNumber,
                            "0x" + created.blockHash.hex(), "0x" + w.eth.get_block("latest").hash.hex())
        require(result["status"] == "verified", str(result.get("finding", result["differences"][:2])))
    finally:
        inspector.http.close()
    print("Browser manifest and v2 statement verified on the fixture archive.", flush=True)
    escrow = contract(w, "CompensationEscrow", m["addresses"]["escrow"]).functions
    require(escrow.claimed().call() > 0 and escrow.refunded().call() > 0 and escrow.accounted().call() == 0,
            "Unsettled compensation.")
    for token in ("token0", "token1"):
        require(contract(w, "CustodyToken", m["addresses"][token]).functions.balanceOf(m["addresses"]["vault"]).call() == 0,
                "Outstanding vault principal.")


if __name__ == "__main__":
    browser = os.environ.get("CHROMIUM_PATH") or str(ROOT/".local/verification/browsers/chromium_headless_shell-1193/chrome-linux/headless_shell")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--treasury", choices=("ordinary", "safe"))
    parser.add_argument("--attribution-only", action="store_true")
    options = parser.parse_args()
    if options.attribution_only:
        with tempfile.TemporaryDirectory() as directory, fixture.chain(viewer=True) as chain:
            checkAmbiguousReceipt(chain, Path(directory))
        raise SystemExit(0)
    choice = options.treasury
    for useSafe in ((False, True) if not choice else (choice == "safe",)):
        with tempfile.TemporaryDirectory() as directory, fixture.chain(viewer=True) as chain:
            exercise(chain, Path(directory), useSafe, browser)
