"""Drive the review-only browser against disposable EOA and threshold-Safe deployments."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from deployment import deployAgreement, sendOperation, signingEndpoint
from environment import ROOT, contract
from lifecycle import prepareAction
from artifacts import fixture
from safeTransaction import executionCall, localSignature, safeContract, transaction
from safeAccept import executeAction, inspectPackage, packageAt, signPackage


# Keep browser requests read-only while the fixture independently advances the product.
def exercise(w, folder, safe, browser):
    ipc = signingEndpoint(w)
    c = dict(network="local", chainId=31337, fixtureAssets=True, rpc=ipc)
    path = folder / "manifest.json"
    w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
    m = deployAgreement(w, c, path, "local", localSafe=safe)
    v = contract(w,"AgreementVault",m["addresses"]["vault"]).functions
    bindings = list(v.currentTerms().call().bindings)
    (folder/"revision.json").write_text(json.dumps({"data":v.revise(bindings)._encode_transaction_data()}))
    profile = m.get("safeLocal")
    if profile:
        proxy = safeContract(w,profile)
        call = proxy.functions.getThreshold()
        tx = transaction(proxy.address,call._encode_transaction_data(),proxy.functions.nonce().call())
        sigs = [localSignature(w,proxy,tx,owner) for owner in profile["owners"][:2]]
        call = executionCall(w,proxy,tx,sigs,profile["owners"])
        (folder/"nonce.json").write_text(json.dumps({"data":call._encode_transaction_data()}))
    sequence = 0

    # Run a fresh real Chromium page at the requested stage and inspect its downloaded packages.
    def checkStage(stage):
        subprocess.run(["node","check-wallet.mjs",str(path),ipc,stage],cwd=ROOT/"viewer",check=True,timeout=180,
                       env=dict(os.environ, CHROMIUM_PATH=browser))

    # Submit setup transactions outside the page using the existing actor-specific operator route.
    def advance(kind, role="treasury"):
        nonlocal sequence
        sequence += 1
        if safe and role=="treasury" and kind!="publishOpening":
            pkg = packageAt(w,m,w.eth.get_block("latest"),kind)
            sigs = [signPackage(w,m,pkg,o,pkg["safeTxHash"],None) for o in profile["owners"][:2]]
            assert executeAction(w,m,pkg,sigs,folder/f"submission-{sequence}.json")["outcome"] == "success"
        else:
            digest = "0x"+v.termsHash().call().hex()
            fn, actor = prepareAction(w,c,m,kind,role,digest,None,{})
            sendOperation(w,c,fn,profile["executor"] if safe and kind=="publishOpening" else actor)

    # Compare every exported Safe field, or the EOA sender, target and calldata against the operator.
    def compare(kind, role="treasury"):
        package = json.loads((folder/(kind+"-"+role+".json")).read_text())
        if safe and role=="treasury":
            assert inspectPackage(w,m,package) == package
        else:
            fn, sender = prepareAction(w,c,m,kind,role,package["termsHash"],None,{})
            assert package["from"] == sender and package["to"] == fn.address
            assert package["data"] == fn._encode_transaction_data() and package["value"] == "0x0"

    checkStage("draft")
    compare("accept")
    compare("accept","manager")
    advance("accept"); advance("accept","manager")
    checkStage("accepted")
    for kind in ("approveA","approveB"):
        compare(kind)
    for kind in ("approveA","approveB"):
        advance(kind)
    token = contract(w,"CustodyToken",m["addresses"]["token1"])
    for fault in (1,0):
        sendOperation(w,c,token.functions.setFault(m["treasury"],m["addresses"]["escrow"],fault),w.eth.accounts[8])
        if fault:
            checkStage("blocked")
    checkStage("approved")
    compare("fund")
    advance("fund"); advance("publishOpening"); advance("activate")
    observedAt = v.start().call() + 60
    w.manager.request_blocking("evm_setNextBlockTimestamp",[observedAt])
    w.manager.request_blocking("evm_mine",[])
    assert w.eth.get_block("latest").timestamp == observedAt
    checkStage("active")
    advance("terminate")
    checkStage("closed")


if __name__ == "__main__":
    browser = os.environ.get("CHROMIUM_PATH") or str(ROOT/".local/verification/browsers/chromium_headless_shell-1193/chrome-linux/headless_shell")
    if not os.access(browser,os.X_OK):
        raise SystemExit("Set CHROMIUM_PATH to the installed Chromium executable.")
    for safe in (False,True):
        with tempfile.TemporaryDirectory() as directory, fixture.chain(viewer=True) as chain:
            exercise(chain,Path(directory),safe,browser)
