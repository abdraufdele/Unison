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
from safeTransaction import events, localInstance, localSignature, safeContract
from verifyInvoice import InvoiceRPC, verifyFile
from safeFunding import custodyAt
from walletOperator import RestrictedReads, SepoliaOperator, SepoliaReads, hostedSession


class ForkReader(RestrictedReads, IPCProvider):
    """Test-only socket with exactly the restricted public adapter's read vocabulary."""
    methods = SepoliaReads.methods
    batchWalletReads = SepoliaReads.batchWalletReads


# Exercise direct receipt attribution on the fork and preserve the lock for incomplete evidence.
def checkDirectAllowances(w, command, seed, throughActivation=False):
    owner = seed["treasury"]
    actor = seed["manager"]
    command(owner, "open", vault=seed["addresses"]["vault"])
    actions = [("accept", owner), ("accept", actor), ("approveA", owner), ("approveB", owner)]
    if throughActivation:
        actions.extend((kind, owner) for kind in ("fund", "publishOpening", "activate"))
    for kind, sender in actions:
        review = command(sender, "review", kind=kind, inputs={})["review"]
        intent = command(sender, "intent", id=review["id"])
        w.manager.request_blocking("evm_setAutomine", [False])
        try:
            tx = w.eth.send_transaction(intent["tx"])
            sibling = w.eth.send_transaction(dict(to=owner, value=0, gas=21000, **{"from": w.eth.accounts[8]}))
            w.manager.request_blocking("evm_mine", [])
        finally:
            w.manager.request_blocking("evm_setAutomine", [True])
        receipt = w.eth.get_transaction_receipt(tx)
        require(receipt.blockHash == w.eth.get_transaction_receipt(sibling).blockHash, "Missing sibling control.")
        args = dict(ticket=intent["ticket"], hash=Web3.to_hex(tx))
        with patch("walletActions.checkSiblings", side_effect=AssertionError("Unexpected sibling trace gate.")):
            if kind in ("approveA", "approveB"):
                with patch("walletActions.events", return_value=[]):
                    try:
                        command(sender, "submitted", **args)
                    except ValueError as error:
                        require("Approval event" in str(error), "Unexpected attribution failure.")
                    else:
                        raise AssertionError("Missing approval event was accepted.")
                    summary = command(sender, "status")
                    require(summary["incomplete"] and summary["pendingHash"] == args["hash"]
                            and not summary["actions"], "Unproven approval lost its journal lock.")
                # Preserve the durable lock if the event matches but the closing allowance does not.
                def inconsistentAllowance(reader, manifest, number):
                    custody = custodyAt(reader, manifest, number)
                    if number == receipt.blockNumber:
                        custody["allowances"][0 if kind == "approveA" else 1] = 0
                    return custody

                with patch("walletActions.custodyAt", side_effect=inconsistentAllowance):
                    summary = command(sender, "status")
                    require(summary["incomplete"] and summary["pendingHash"] == args["hash"]
                            and not summary["actions"], "Wrong allowance lost its journal lock.")
            if kind == "publishOpening":
                with patch("walletActions.verifyRuntime", side_effect=ValueError("Unverified reference runtime.")):
                    try:
                        command(sender, "submitted", **args)
                    except ValueError as error:
                        require(str(error) == "Unverified reference runtime.", "Unexpected reference diagnostic.")
                    else:
                        raise AssertionError("Unverified reference publication was accepted.")
                    summary = command(sender, "status")
                    require(summary["incomplete"] and summary["pendingHash"] == args["hash"]
                            and not summary["actions"], "Unverified publication lost its lock.")
            if kind in ("fund", "activate"):
                # Withhold one genuine nested effect and require the journal to retain the submitted hash.
                def incompleteEvents(event, mined, emitter):
                    decoded = events(event, mined, emitter)
                    missing = "Transfer" if kind == "fund" else "ModifyLiquidity"
                    return decoded[:-1] if event.event_name == missing else decoded

                with patch("walletActions.events", side_effect=incompleteEvents):
                    try:
                        command(sender, "submitted", **args)
                    except ValueError as error:
                        require("evidence differs" in str(error) or "position event differs" in str(error),
                                "Unexpected nested effect diagnostic.")
                    else:
                        raise AssertionError("Missing nested effect was accepted.")
                    summary = command(sender, "status")
                    require(summary["incomplete"] and summary["pendingHash"] == args["hash"]
                            and not summary["actions"], "Incomplete nested effect lost its lock.")
            state = command(sender, "submitted", **args)
            require(not state["pending"] and state["history"][-1]["result"] == "confirmed"
                    and state["history"][-1]["hash"] == args["hash"], "Exact receipt did not resolve its lock.")
    expectedAction = "terminate" if throughActivation else "fund"
    require(expectedAction in state["actions"], "Expected lifecycle action unavailable after reconciliation.")


# Exercise wallet-reviewed envelopes on a disposable fork. Only the external fixture wallet can submit.
def checkFork(useSafe, browser, allowancesOnly=False, openingOnly=False):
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
            if name != "status":
                fields["context"] = operator.context()
            return operator.handle(dict(command=name, actor=actor, **fields))

        if allowancesOnly or openingOnly:
            checkDirectAllowances(w, command, seed, openingOnly)
            print("Direct receipt checks passed through", "activation" if openingOnly else "both allowances", flush=True)
            return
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
    parser.add_argument("--allowances-only", action="store_true")
    parser.add_argument("--opening-only", action="store_true")
    args = parser.parse_args()
    if (args.allowances_only or args.opening_only) and (args.safe or args.browser):
        parser.error("Focused attribution checks require the direct operator route")
    checkFork(args.safe, args.browser, args.allowances_only, args.opening_only)
