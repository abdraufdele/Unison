"""Generate the public browser identity pins and the small ABI subset used for wallet review."""
import hashlib
import json
import sys

from artifacts import ROOT, fixture
from web3 import Web3

sys.path.insert(0, str(ROOT / "scripts"))
from prepareSafeRelease import ARTIFACTS

METHODS = {
    "AgreementVault": "accept fund fundedPrincipal0 fundedPrincipal1 positionLiquidity TermsPublished",
    "CustodyToken": "approve allowance",
    "ServiceHook": "poolManager",
    "SafeL2": "getTransactionHash getOwners getThreshold nonce getModulesPaginated execTransaction ExecutionSuccess",
    "CreateCall": "performCreate ContractCreation",
}


# Verify compiler inputs and official release files, then emit hashes without embedding creation bytecode.
def generate():
    fixture.SOURCES.update(OpeningQuote="OpeningQuote", DemoToken="DemoAssets", DemoReference="DemoAssets")
    pins, lines = {}, ["// Generated from pinned product, fixture and Safe release artifacts."]
    for name in ("AgreementVault", "ServiceHook", "CompensationEscrow", "PoolManager", "CustodyToken",
                 "DemoToken", "MockOpeningReferenceAdapter", "DemoReference", "HookInstaller", "OpeningQuote",
                 "SafeProxy", "SafeL2", "CreateCall"):
        if name in ARTIFACTS:
            raw = (ROOT / ".local/safe-release" / (name + ".json")).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == ARTIFACTS[name][1]
            data = json.loads(raw)
            runtime = dict(object=data["deployedBytecode"])
        else:
            data = fixture.artifact(name)
            runtime = data["deployedBytecode"]
        code = bytearray.fromhex(runtime["object"][2:])
        slots = [(s["start"], s["length"]) for group in runtime.get("immutableReferences", {}).values() for s in group]
        for offset, size in slots:
            code[offset:offset+size] = bytes(size)
        pins[name] = dict(hash=Web3.to_hex(Web3.keccak(bytes(code))), slots=sorted(slots))
        if name == "AgreementVault":
            init = bytes.fromhex(data["bytecode"]["object"][2:])
            lines.append(f'export const vaultInit = {{ size: {len(init)}, hash: "{Web3.to_hex(Web3.keccak(init))}" }} as const')
        if name in METHODS:
            methods = METHODS[name].split()
            abi = [e for e in data["abi"] if e.get("name") in methods or
                   (name in ("AgreementVault", "CustodyToken") and e["type"] == "error")]
            assert set(methods) <= {e["name"] for e in abi}
            lines.append(f"export const {name} = [")
            lines.extend("  " + json.dumps(e, separators=(",", ":")) + "," for e in abi)
            lines.append("] as const")
    lines.append("export const runtimes = " + json.dumps(pins, separators=(",", ":")) + " as const")
    config = json.loads((ROOT/"config/sepolia.json").read_text())
    lines.append("export const sepolia = " + json.dumps({k:config[k] for k in
                 ("chainId","block","blockHash","core","coreHash")}) + " as const")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    target = ROOT / "viewer/src/walletArtifacts.ts"
    if sys.argv[1:] == ["--check"]:
        if target.read_text() != generate():
            sys.exit("Regenerate wallet bindings with scripts/viewer/walletArtifacts.py")
    else:
        target.write_text(generate())
