"""Browser-created agreements using verified mock infrastructure from an existing local deployment."""
from functools import lru_cache
import secrets

import rlp
from web3 import Web3

from deployment import mineHook, signingEndpoint, validateDeploymentBindings, wire
from environment import checkNetwork, PRODUCT, contract, require, verifyRuntime
from safeTransaction import sepoliaPin, events, executionCall, releaseContract, safeContract, safeOutcome, transaction, verifiedDigest

STEPS = ("create vault", "create escrow", "install hook", "bind actual custody", "initialize mock pair")
cachedHook = lru_cache(maxsize=16)(mineHook)


# Reuse only authenticated infrastructure. Each agreement receives its own vault, escrow, hook and pool.
def newAgreement(w, seed, treasury, manager, profile=None):
    treasury, manager = map(Web3.to_checksum_address, (treasury, manager))
    profile = profile if profile is not None else seed.get("safeLocal")
    require(int(treasury, 16) and int(manager, 16) and manager != treasury and not w.eth.get_code(manager),
            "Choose a distinct manager wallet.")
    useSafe = profile and treasury == profile["proxy"]
    require(useSafe or not w.eth.get_code(treasury), "Choose an ordinary wallet or the configured Safe.")
    if useSafe:
        require(manager not in [profile["executor"], *profile["owners"]], "Choose an independent manager.")
    manifest = {key: seed[key] for key in ("schema", "network", "chainId", "endpointId", "mode", "coreHash")}
    manifest.update(treasury=treasury, manager=manager, runId=Web3.to_hex(secrets.token_bytes(32)),
                    status="building", receipts=[], creationWorkflow="browser-local", infrastructureAnchor=seed["anchor"],
                    addresses={k: seed["addresses"][k] for k in ("core", "factory", "adapter", "token0", "token1")})
    public = seed["network"] == "sepolia"
    if public:
        manifest.update(creationWorkflow="browser-sepolia", fixtureAssets=True, referenceSource=manifest["addresses"]["adapter"])
    original = seed.get("infrastructureReceipts")
    if original:
        require(seed["addresses"]["adapter"] == w.eth.get_transaction_receipt(original["adapter"]).contractAddress,
                "Supply the original shared infrastructure record after changing the reference adapter.")
        manifest["infrastructureReceipts"] = dict(original)
    else:
        manifest["infrastructureReceipts"] = {
            role: next(row["receipt"]["transactionHash"] for row in seed["receipts"] if row["receipt"]["contractAddress"] == address)
            for role, address in manifest["addresses"].items() if role != "core" or not public
        }
    if useSafe:
        manifest["safeLocal"] = profile
    return manifest


# Reconstruct the exact next constructor or call from canonical receipts and the verified seed addresses.
def creationCall(w, m, kind):
    a = m["addresses"]
    require(kind == STEPS[len(m["receipts"])], "Creation has advanced. Refresh the agreement.")
    prefix = [a[k] for k in ("core", "token0", "token1")]
    refs = [a["adapter"]] * 2
    if kind == "create vault":
        marker = Web3.to_bytes(hexstr=m["runId"])
        placeholders = [Web3.to_checksum_address(Web3.keccak(marker + bytes([i]))[-20:]) for i in (0, 1)]
        require(all(not w.eth.get_code(addr) for addr in placeholders), "Occupied draft placeholder.")
        return contract(w, "AgreementVault").constructor(marker, m["manager"], prefix + placeholders + refs)
    if kind == "create escrow":
        return contract(w, "CompensationEscrow").constructor(a["vault"], a["token1"], m["treasury"], m["manager"])
    if kind == "install hook":
        args = [a["vault"], *prefix]
        init = contract(w, "ServiceHook").constructor(*args).data_in_transaction
        salt, hook, digest = cachedHook(a["factory"], init)
        require(not w.eth.get_code(hook), "Hook address already in use.")
        m["create2"] = dict(factory=a["factory"], address=hook, initHash=digest, salt=Web3.to_hex(salt), flags="0x840")
        return contract(w, "HookInstaller", a["factory"]).functions.install(salt, *args)
    if kind == "bind actual custody":
        return contract(w, "AgreementVault", a["vault"]).functions.revise(prefix + [a["hook"], a["escrow"]] + refs)
    key = (a["token0"], a["token1"], 3000, 60, a["hook"])
    return contract(w, "PoolManager", a["core"]).functions.initialize(key, 1 << 96)


# Advance a single creation step only after the reviewed transaction and actual product identity are proved.
def finishCreation(w, c, m, kind, receipt):
    a = m["addresses"]
    require(kind == STEPS[len(m["receipts"])], "Unexpected creation receipt.")
    if kind == "create vault":
        address = receipt.contractAddress
        if "safeLocal" in m:
            helper = releaseContract(w, "CreateCall", m["safeLocal"]["helper"])
            created, = events(helper.events.ContractCreation, receipt, m["treasury"])
            address = created["newContract"]
        verifyRuntime(w, "AgreementVault", address)
        terms = contract(w, "AgreementVault", address).functions.currentTerms().call(block_identifier=receipt.blockNumber)
        require(terms.treasury == m["treasury"] and terms.manager == m["manager"]
                and Web3.to_hex(terms.agreementId) == m["runId"] and terms.revision == 1, "Wrong vault creator or terms.")
        a["vault"] = address
        a["quote"] = Web3.to_checksum_address(Web3.keccak(rlp.encode([bytes.fromhex(address[2:]), 1]))[-20:])
    elif kind == "create escrow":
        addr = receipt.contractAddress
        verifyRuntime(w, "CompensationEscrow", addr)
        escrow = contract(w, "CompensationEscrow", addr).functions
        require([fn().call() for fn in (escrow.vault, escrow.paymentToken, escrow.treasuryRecipient, escrow.managerRecipient)]
                == [a["vault"], a["token1"], m["treasury"], m["manager"]], "Wrong escrow recipients.")
        a["escrow"] = addr
    elif kind == "install hook":
        a["hook"] = m["create2"]["address"]
        verifyRuntime(w, "ServiceHook", a["hook"])
    elif kind == "bind actual custody":
        terms = contract(w, "AgreementVault", a["vault"]).functions.currentTerms().call(block_identifier=receipt.blockNumber)
        require(terms.revision == 2 and list(terms.bindings[3:5]) == [a["hook"], a["escrow"]], "Binding failed.")
    else:
        core = contract(w, "PoolManager", a["core"])
        initialized, = events(core.events.Initialize, receipt, core.address)
        require(initialized["hooks"] == a["hook"] and initialized["sqrtPriceX96"] == 1 << 96, "Wrong pool opening.")
        m["anchor"] = dict(number=receipt.blockNumber, hash=receipt.blockHash.hex())
        m["runtime"] = {k: {"keccak256": Web3.to_hex(Web3.keccak(w.eth.get_code(v))), "bytes": len(w.eth.get_code(v))}
                        for k, v in a.items()}
        m["termsHash"] = Web3.to_hex(contract(w, "AgreementVault", a["vault"]).functions.termsHash().call())
        validateDeploymentBindings(w, c, m)
        m["status"] = "complete"
    m["receipts"].append(dict(step=kind, receipt=wire(receipt)))


# Independently reconstruct the five browser creation transactions against their canonical parent blocks.
def verifyBrowserConstruction(provider, m):
    w = Web3(provider)
    public = m.get("creationWorkflow") == "browser-sepolia"
    if public:
        c = dict(sepoliaPin(), portableEvidence=True)
        checkNetwork(w, c)
        require(m["network"] == "sepolia" and m["mode"] == "broadcast" and m["fixtureAssets"] is True, "Wrong public evidence.")
    else:
        c = dict(network="local", chainId=31337, rpc=signingEndpoint(w))
        require(m["network"] == m["mode"] == "local", "Wrong local evidence.")
    require(w.eth.chain_id == m["chainId"] == c["chainId"]
            and m["status"] == "complete" and [row["step"] for row in m["receipts"]] == list(STEPS),
            "Incomplete local browser creation evidence.")
    seed = m["infrastructureAnchor"]
    require(w.eth.get_block(seed["number"]).hash.hex() == seed["hash"], "Infrastructure anchor mismatch.")
    roles = ("core", "factory", "adapter", "token0", "token1")
    # Derive shared infrastructure from original CREATE receipts, including the original reference at binding.
    a = {}
    for role in roles:
        if public and role == "core":
            a[role] = Web3.to_checksum_address(c["core"])
            continue
        r = w.eth.get_transaction_receipt(m["infrastructureReceipts"][role])
        require(r.status and w.eth.get_block(r.blockNumber).hash == r.blockHash and r.blockNumber <= seed["number"],
                "Shared infrastructure creation was not confirmed.")
        address = r.contractAddress
        name = {"adapter": "DemoReference", "token0": "DemoToken", "token1": "DemoToken"}.get(role) if public else None
        verifyRuntime(w, name or ("PoolManager" if role == "core" else PRODUCT[role]), address)
        require(role == "adapter" or address == m["addresses"][role], "Shared infrastructure address differs.")
        a[role] = address
    built = dict(m, receipts=[], status="building", addresses=a)
    profile = m.get("safeLocal")
    executor = profile["executor"] if profile else m["treasury"]
    last = seed["number"]
    for row in m["receipts"]:
        kind = row["step"]
        receipt = w.eth.get_transaction_receipt(row["receipt"]["transactionHash"])
        n = receipt.blockNumber
        tx = w.eth.get_transaction(receipt.transactionHash)
        require(receipt.status and wire(receipt) == row["receipt"] and w.eth.get_block(n).hash == receipt.blockHash
                and last < n and tx["from"] == executor and not tx.value, "Creation inclusion or sender mismatch.")
        w.eth.default_block = n - 1
        fn = creationCall(w, built, kind)
        create = hasattr(fn, "data_in_transaction")
        data = fn.data_in_transaction if create else fn._encode_transaction_data()
        target = None if create else fn.address
        if profile and kind in ("create vault", "bind actual custody"):
            safe = safeContract(w, profile)
            require(safe.address == m["treasury"] and safe.functions.getOwners().call() == profile["owners"]
                    and safe.functions.getThreshold().call() == 2, "Unexpected treasury authorities at creation.")
            if create:
                helper = releaseContract(w, "CreateCall", profile["helper"], n - 1)
                target, data = helper.address, helper.functions.performCreate(0, data)._encode_transaction_data()
            inner = transaction(target, data, safe.functions.nonce().call(), int(create))
            digest = verifiedDigest(w, safe, inner, n - 1)
            _, args = safe.decode_function_input(tx.input)
            signatures = args["signatures"]
            require(len(signatures) == 130 and safeOutcome(safe, receipt, digest) == "success", "Missing Safe execution.")
            call = executionCall(w, safe, inner, [Web3.to_hex(signatures[:65]), Web3.to_hex(signatures[65:])], profile["owners"])
            target, data = safe.address, call._encode_transaction_data()
        require(tx.to == target and Web3.to_hex(tx.input) == data, "Creation input differs from the compiled route.")
        w.eth.default_block = n
        finishCreation(w, c, built, kind, receipt)
        last = n
    require(all(built["addresses"][k] == v for k, v in m["addresses"].items() if k != "adapter")
            and built["anchor"] == m["anchor"] and built["create2"] == m["create2"] and built["termsHash"] == m["termsHash"],
            "Reconstructed deployment differs from the exported manifest.")
