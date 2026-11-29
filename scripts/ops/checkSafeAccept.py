"""Exercise the actual Safe operator commands on one disposable local chain; retain receipts in an ignored run."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from web3 import Web3
from deployment import signingEndpoint, wire
from environment import ROOT, OperatorRpc, checkNetwork, contract, loadConfig, ownedChain, require
from safeAccept import newRecord, readRecord, recoverReceipt, verifyReceipt
from safeTransaction import INFRASTRUCTURE, localInstance, releaseContract, executionCall, localSignature, safeContract, safeOutcome, transaction, verifiedDigest


# Start a private process-owned IPC chain, exercise the CLI and retain the evidence after shutdown.
def main():
    directory = ROOT / ".local/ops"
    directory.mkdir(parents=True, exist_ok=True)
    args = sys.argv[1:]
    if args[:1] == ["--sepolia-fork"]:
        exerciseSepolia(directory, args[1] if len(args) > 1 else "")
        return
    scenarios = [None]
    if args[:1] == ["--closeout"]:
        from checkSafeCloseout import SCENARIOS
        scenarios = [args[1]] if len(args) > 1 and args[1] else SCENARIOS
        require(all(s in SCENARIOS for s in scenarios), "unknown closeout scenario")
    for scenario in scenarios:
        run = Path(tempfile.mkdtemp(prefix="safe-" + (scenario or "accept") + "-", dir=directory))
        print("Owned local receipt directory:", run)
        with ownedChain({"network": "local", "chainId": 31337}) as w:
            exercise(w, run, args == ["--funding-only"], scenario)


# Verify upstream reads first, then checkpoint the common draft, funding and opening in one private fork.
def exerciseSepolia(directory, selected):
    supported = ("cutoff", "early", "expiry", "manager-failure", "refund-failure")
    require(not selected or selected in supported, "unsupported fork scenario")
    scenarios = [selected] if selected else supported
    config = loadConfig("sepolia", None)
    root = Path(tempfile.mkdtemp(prefix="safe-sepolia-", dir=directory))
    print("Owned Sepolia fork receipt directory:", root)
    upstream = Web3(OperatorRpc(config["rpc"], request_kwargs={"timeout": 15}, exception_retry_configuration=None))
    checkNetwork(upstream, config)
    identities = {}
    for role, name, addr in INFRASTRUCTURE:
        releaseContract(upstream, name, addr, config["block"])
        identities[role] = {"address": addr, "codeHash": Web3.to_hex(Web3.keccak(upstream.eth.get_code(addr, config["block"])))}
    require(Web3.to_hex(upstream.eth.get_block(config["block"]).hash) == config["blockHash"], "upstream header changed")
    newRecord(root / "upstream.json", {**{k: config[k] for k in ("chainId", "block", "blockHash", "core", "coreHash")},
                                      "safe": identities})
    print("Upstream pin, core and Safe v1.4.1 verified", flush=True)
    with ownedChain(config) as w:
        instance = localInstance(w)
        info = w.manager.request_blocking("anvil_nodeInfo", [])
        require("karst" in str(info["hardFork"]).lower(), "unexpected fork runtime " + str(info["hardFork"]))
        checkNetwork(w, config)
        for _, name, addr in INFRASTRUCTURE:
            releaseContract(w, name, addr, config["block"])
        newRecord(root / "fork.json", {"instance": instance, "hardFork": info["hardFork"], "pin": config["blockHash"]})
        common = root / "funding-stage"
        common.mkdir()
        exercise(w, common, False, "funding-stage")
        manifest = common / "manifest.json"

        # Restore the exact head after each alternative; other branches keep their own offchain journals.
        def branch(scenario, startAt, restore):
            run = root / scenario
            run.mkdir()
            shutil.copyfile(manifest, run / "manifest.json")
            head = w.eth.get_block("latest").hash
            snapshot = w.manager.request_blocking("evm_snapshot", []) if restore else None
            newRecord(run / "branch-start.json", {"scenario": scenario, "state": startAt, "instance": instance,
                                                  "anchor": Web3.to_hex(head), "snapshot": snapshot})
            exercise(w, run, False, scenario, startAt)
            terminal = Web3.to_hex(w.eth.get_block("latest").hash)
            if restore:
                require(w.manager.request_blocking("evm_revert", [snapshot]) and w.eth.get_block("latest").hash == head,
                        "fork checkpoint restoration failed")
            newRecord(run / "branch-end.json", {"terminal": terminal, "restored": restore,
                                                "current": Web3.to_hex(w.eth.get_block("latest").hash)})

        if "cutoff" in scenarios:
            branch("cutoff", "funded", True)
        active = [name for name in scenarios if name != "cutoff"]
        if active:
            branch("opening-stage", "funded", False)
        for name in active:
            branch(name, "active", name != active[-1])


# Reopen files on every CLI invocation so signer, executor and receipt verifier share only wire data.
def exercise(w, run, fundingOnly, scenario=None, startAt="draft"):
    manifest = run / "manifest.json"
    checks, controls = [], []
    base = [sys.executable, "-B", str(ROOT / "scripts/ops/safeAccept.py")]

    # Require the intended success or specific preflight rejection and retain per-command exit status.
    def command(label, verb, *args, error=None):
        call = [*base, verb, "--ipc", signingEndpoint(w), "--manifest", str(manifest), *map(str, args)]
        proc = subprocess.run(call, text=True, capture_output=True)
        if error:
            require(proc.returncode == 1 and error in proc.stderr, f"{label}: {proc.stderr[-1000:]}")
        else:
            require(proc.returncode == 0, f"{label}: {proc.stderr[-1600:]}")
        checks.append({"case": label, "exit": proc.returncode})
        return proc.stdout

    # Exercise the documented Make entry points for the draft and final acceptance, with clean local routing.
    def make(target, **settings):
        env = dict(os.environ, IPC=signingEndpoint(w), MANIFEST=str(manifest), ACCOUNT="", ACTION="")
        env.pop("MAKEFLAGS", None)
        env.pop("MAKEOVERRIDES", None)
        env.update({k: str(v) for k, v in settings.items()})
        proc = subprocess.run(["make", "-s", target], env=env, cwd=ROOT, text=True, capture_output=True)
        require(proc.returncode == 0, f"{target}: {proc.stderr[-1600:]}")
        checks.append({"case": target, "exit": proc.returncode})
        return proc.stdout

    # Advance this owned chain one second per block. Signature-process startup time varies by host.
    if startAt == "draft":
        w.manager.request_blocking("anvil_setBlockTimestampInterval", [1])
        make("safe-draft-local")
    m = readRecord(manifest, 2_000_000)
    safe = safeContract(w, m["safeLocal"])
    vault = contract(w, "AgreementVault", m["addresses"]["vault"])
    owners = m["safeLocal"]["owners"]
    sender = m["safeLocal"]["executor"]

    # Prepare, independently inspect, and sign in separate processes with distinct wallet selections.
    def prepareSigned(label):
        path = run / (label + ".json")
        opts = ["--package", path]
        command(label + " preparation", "prepare", *opts)
        reviewed = json.loads(command(label + " inspection", "inspect", *opts))
        files = []
        for index in (0, 2):
            out = run / (label + f"-owner-{index}.json")
            command(label + f" signature {index}", "sign", *opts, "--owner", owners[index],
                    "--reviewed-digest", reviewed["safeTxHash"], "--output", out)
            files.append(out)
        return opts, reviewed, files

    # Mine a narrowly specified fixture control and retain its real receipt, including a status-zero result.
    def mineControl(label, fn):
        txHash = fn.transact({"from": sender, "gas": 3_000_000})
        receipt = w.eth.wait_for_transaction_receipt(txHash)
        newRecord(run / (label + "-receipt.json"), wire(receipt))
        controls.append({"case": label, "hash": Web3.to_hex(txHash), "status": receipt.status})
        return receipt

    # Two fixture owners authorize onchain competition/revision controls independently of the acceptance preparer.
    def controlCall(label, target, data):
        tx = transaction(target, data, safe.functions.nonce().call())
        sigs = [localSignature(w, safe, tx, owner) for owner in owners[:2]]
        digest = verifiedDigest(w, safe, tx, "latest")
        receipt = mineControl(label, executionCall(w, safe, tx, sigs, owners))
        require(safeOutcome(safe, receipt, digest) == "success", label)

    if scenario:
        from checkSafeCloseout import exerciseCloseout
        proofs = exerciseCloseout(w, m, run, command, make, controlCall, scenario, startAt)
        newRecord(run / "closeout-summary.json", {"scenario": scenario, "checks": checks, "receipts": proofs})
        print(scenario, "verified CLI results:", len(checks), "expected rejections:", sum(c["exit"] for c in checks))
        return

    if not fundingOnly:
        opts, old, files = prepareSigned("initial")
        command("one signature", "execute", *opts, "--signature", files[0], error="two signatures required")
        command("duplicate", "execute", *opts, "--signature", files[0], files[0], error="duplicate owner")
        outsider = w.eth.accounts[6]
        bad = readRecord(files[0], 1024)
        bad.update(owner=outsider, signature=localSignature(w, safe, old["transaction"], outsider))
        foreign = run / "outsider.json"
        newRecord(foreign, bad)
        command("unauthorized", "execute", *opts, "--signature", files[0], foreign, error="unauthorized owner")
        bad["signature"] = "0x1234"
        malformed = run / "malformed-signature.json"
        newRecord(malformed, bad)
        command("malformed signature", "execute", *opts, "--signature", files[0], malformed, error="malformed signature")
        command("unreviewed digest", "sign", *opts, "--owner", owners[1], "--reviewed-digest", "0x00",
                "--output", run / "unreviewed.json", error="pass the digest from independent inspection")
        for field, value in (("to", sender), ("value", "1"), ("data", "0x1234"), ("nonce", "0"),
                             ("chainId", "1301"), ("safeTxHash", "0x" + "00" * 32), ("operation", "1")):
            altered = copy.deepcopy(old)
            target = altered if field in ("chainId", "safeTxHash") else altered["transaction"]
            target[field] = value
            path = run / ("altered-" + field + ".json")
            newRecord(path, altered)
            command("altered " + field, "execute", "--package", path, "--signature", *files,
                    error="package differs from verified observation")
        badPath = run / "oversize.json"
        badPath.write_bytes(b" " * 8193)
        command("oversized", "inspect", "--package", badPath, error="input exceeds size limit")
        badPath = run / "malformed.json"
        badPath.write_text('{"schema":1,"schema":2}')
        command("ambiguous JSON", "inspect", "--package", badPath, error="duplicate JSON key")
        # A second genuine endpoint has its own Anvil instance id, even with the same local chain id.
        with ownedChain({"network": "local", "chainId": 31337}) as other:
            command("wrong endpoint", "inspect", *opts, "--ipc", signingEndpoint(other), error="wrong endpoint")
        wrong = copy.deepcopy(m)
        wrong["addresses"]["vault"] = m["addresses"]["hook"]
        wrongPath = run / "wrong-deployment.json"
        newRecord(wrongPath, wrong)
        command("wrong deployment", "inspect", *opts, "--manifest", wrongPath, error="runtime size mismatch")
        hook = contract(w, "ServiceHook", m["addresses"]["hook"])
        controlCall("competing-checkpoint", hook.address, hook.functions.checkpoint()._encode_transaction_data())
        command("consumed nonce", "execute", *opts, "--signature", *files, error="Safe nonce consumed")
        opts, old, files = prepareSigned("before-revision")
        bindings = vault.functions.currentTerms().call().bindings
        controlCall("changed-terms", vault.address, vault.functions.revise(bindings)._encode_transaction_data())
        command("stale terms", "execute", *opts, "--signature", *files, error="terms changed")
        sigs = [readRecord(path, 1024)["signature"] for path in files]
        reverted = mineControl("outer-revert", executionCall(w, safe, old["transaction"], sigs, owners))
        outer = verifyReceipt(w, m, old, reverted)
        require(outer["outcome"] == "outer-revert", "expected mined outer revert")
        # Use the release's permissive gas mode and current nonce with stale acceptance bytes for a mined inner failure.
        control = copy.deepcopy(old)
        tx = control["transaction"]
        tx.update(safeTxGas="1000000", nonce=str(safe.functions.nonce().call()))
        control["safeTxHash"] = verifiedDigest(w, safe, tx, "latest")
        sigs = [localSignature(w, safe, tx, owner) for owner in owners[:2]]
        failed = mineControl("inner-failure", executionCall(w, safe, tx, sigs, owners))
        inner = verifyReceipt(w, m, control, failed)
        require(inner["outcome"] == "inner-failure", "expected mined inner failure")
    path = run / "current.json"
    make("safe-prepare", PACKAGE=path)
    files = []
    for index in (0, 2):
        package = json.loads(make("safe-inspect", PACKAGE=path))
        out = run / f"current-owner-{index}.json"
        make("safe-sign", PACKAGE=path, OWNER=owners[index], REVIEWED_DIGEST=package["safeTxHash"], SIGNATURE=out)
        files.append(out)
    opts = ["--package", path]
    result = json.loads(make("safe-execute-local", PACKAGE=path, SIGNATURE_A=files[1], SIGNATURE_B=files[0]))
    require(json.loads(make("safe-verify", PACKAGE=path)) == result, "verification mismatch")
    command("replay", "execute", *opts, "--signature", *files, error="treasury acceptance unavailable")
    journal = run / ("safe-" + package["safeTxHash"] + ".submission.json")
    # Model an interrupted sender using a copy of the intent that predates the submission hash.
    intent = readRecord(journal, 32768)
    intent.pop("receipt")
    del intent["outerHash"]
    interrupted = run / "pre-submission-intent.json"
    newRecord(interrupted, intent)
    require(verifyReceipt(w, m, package, recoverReceipt(w, m, package, interrupted)) == result, "intent recovery failed")
    require(w.eth.get_transaction_count(sender) == len(m["receipts"]) + len(controls) + 1,
            "unexpected executor transaction")
    summary = {"network": "owned disposable Anvil 31337", "deployment": [
        {"step": r["step"], "hash": r["receipt"]["transactionHash"]} for r in m["receipts"]],
        "safe": safe.address, "vault": vault.address, "termsHash": package["termsHash"],
        "controls": controls, "acceptance": result, "checks": checks}
    if not fundingOnly:
        summary.update(outer=outer, inner=inner)
    from checkSafeFunding import exerciseFunding
    exerciseFunding(w, m, run, command, make, controlCall)
    newRecord(run / "summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
