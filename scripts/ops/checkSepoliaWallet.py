"""Exercise the public coordinator against the actual pinned core inside a disposable fork."""
import argparse
import json
import os
import secrets
import tempfile
from pathlib import Path
from unittest.mock import patch

from web3 import IPCProvider, Web3

from checkHostedBrowser import localPort, runHostedBrowser
from deployment import signingEndpoint, verifyConstruction
from environment import ROOT, contract, loadConfig, ownedChain, require
from forgeSuite import deploy
from safeDraft import createLocalSafe
from safeTransaction import localInstance, localSignature, safeContract
from verifyInvoice import InvoiceRPC, verifyFile
from walletOperator import RestrictedReads, SepoliaOperator, SepoliaReads, hostedSession


class ForkReader(RestrictedReads, IPCProvider):
    """Test-only socket with exactly the restricted public adapter's read vocabulary."""
    methods = SepoliaReads.methods


# Exercise wallet-reviewed envelopes on a disposable fork. Only the external fixture wallet can submit.
def checkFork(useSafe, browser):
    c = loadConfig("sepolia", None)
    with tempfile.TemporaryDirectory(dir=ROOT/".local/ops") as temp, ownedChain(c) as w:
        localInstance(w)
        folder = Path(temp)
        accounts = w.eth.accounts
        config = folder/"config.json"
        config.write_text(json.dumps({k: v for k, v in c.items() if k != "rpc"}))
        seed = deploy(w, c, folder/"fixture.json", dict(os.environ, CONFIG=str(config), CONFIRM_CHAIN="1301", UNISON_TREASURY=accounts[0],
                      UNISON_MANAGER=accounts[1], RUN_ID=Web3.to_hex(secrets.token_bytes(32))), True)
        treasury = accounts[6]
        profile = None
        if useSafe:
            # Provision a plain existing Safe only on the owned fork, using the actual released infrastructure.
            def createProxy(label, fn):
                require(label == "initialize Safe", "Unexpected fork setup operation.")
                return w.eth.wait_for_transaction_receipt(fn.transact({"from": accounts[5]}))
            profile = createLocalSafe(w, createProxy, accounts[5], accounts[1], fork=True)
            treasury = profile["proxy"]
        for role, amount in (("token0", 2_000_000_000), ("token1", 2_100_000_000)):
            token = contract(w, "DemoToken", seed["addresses"][role])
            w.eth.wait_for_transaction_receipt(token.functions.transfer(treasury, amount).transact({"from": accounts[0]}))
        allowed = ForkReader(signingEndpoint(w), timeout=30)
        anchor = "0x" + seed["anchor"]["hash"]
        port = localPort() if browser else None
        hosted = hostedSession(f"https://127.0.0.1:{port}", treasury, accounts[1]) if browser else None
        with patch("walletOperator.SepoliaReads", return_value=allowed):
            try:
                SepoliaOperator(c, seed, folder/"refused.json", seed["addresses"]["vault"], anchor)
            except ValueError as error:
                require("Expected a mined Sepolia" in str(error), "Unexpected evidence gate.")
            else:
                raise AssertionError("Fork manifest accepted as public evidence.")
            # Exercise the mined-record protocol inside this fork only. Never export this synthetic label.
            operator = SepoliaOperator(c, dict(seed, mode="broadcast"), folder/"journal.json", seed["addresses"]["vault"], anchor,
                                       profile and treasury, profile and profile["executor"], hosted)

        # Drive the production journal from separate roles while retaining the public RPC restriction.
        def command(actor, name, **fields):
            return operator.handle(dict(command=name, actor=actor, context=operator.context(), **fields))

        if browser:
            runHostedBrowser(operator, folder, signingEndpoint(w), dict(seed, treasury=treasury, safeLocal=profile), port)
            state = operator.state
        else:
            owner = profile["owners"][0] if profile else treasury
            executor = profile["executor"] if profile else treasury
            command(owner, "start", treasury=treasury, manager=accounts[1])
            for kind in ("create vault", "create escrow", "install hook", "bind actual custody", "initialize mock pair",
                         "accept", "manager consent", "approveA", "approveB", "fund", "publishOpening", "activate",
                         "terminate", "exitLiquidity", "withdrawIdle", "refund", "claim"):
                actor = owner
                if kind in ("create escrow", "install hook", "initialize mock pair"):
                    actor = executor
                if kind in ("manager consent", "claim"):
                    actor = accounts[1]
                if kind == "publishOpening":
                    actor = accounts[0]
                review = command(actor, "review", kind="accept" if kind == "manager consent" else kind, inputs={})["review"]
                fields = review["fields"]
                if "safeTxHash" in fields:
                    for signer in profile["owners"][:2]:
                        signature = localSignature(w, safeContract(w, profile), fields["transaction"], signer)
                        command(signer, "signature", id=review["id"], record=dict(owner=signer, signature=signature, safeTxHash=fields["safeTxHash"]))
                sender = fields["sender"]
                intent = command(sender, "intent", id=review["id"])
                require(int(intent["tx"]["chainId"], 16) == 1301, "Wrong signing chain.")
                tx = w.eth.send_transaction(intent["tx"])
                w.eth.wait_for_transaction_receipt(tx)
                state = command(sender, "submitted", ticket=intent["ticket"], hash=Web3.to_hex(tx))
                require(state["history"][-1]["result"] == "confirmed", "Missing effect verification.")
                print("Disposable fork:", kind, flush=True)
        m = command(accounts[0], "manifest")
        verifyConstruction(w, m)
        path = folder/"statement.json"
        if browser:
            require(json.loads((folder/"manifest.json").read_text()) == m, "Shared manifest differs from creation evidence.")
            statement = json.loads(path.read_text())
        else:
            statement = command(accounts[0], "statement")
            path.write_text(json.dumps(statement))
        receipt = w.eth.get_transaction_receipt(m["receipts"][0]["receipt"]["transactionHash"])
        reader = InvoiceRPC(signingEndpoint(w), public=True)
        try:
            report = verifyFile(reader, path, 1301, m["addresses"]["vault"], receipt.blockNumber,
                                Web3.to_hex(receipt.blockHash), statement["coverage"]["asOf"]["hash"])
            require(report["status"] == "verified", str(report.get("finding", report["differences"][:2])))
        finally:
            reader.http.close()
        print("Fork creation replay and independent v2 invoice verified.", flush=True)
        require(not state["pending"] and contract(w, "CompensationEscrow", m["addresses"]["escrow"]).functions.accounted().call() == 0,
                "Fork escrow remains unsettled.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--safe", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    checkFork(args.safe, args.browser)
