"""Owned local Safe fixture steps in the existing deployment journal and verification of its creation evidence."""

from web3 import Web3
from deployment import wire
from environment import artifact, contract, require
from safeTransaction import (INFRASTRUCTURE, ZERO, events, executionCall, localInstance, localSignature,
                             releaseContract, safeContract, safeOutcome, transaction, verifiedDigest)


# Build the atomic, plain 2-of-3 initializer with no fallback handler, setup delegatecall or reimbursement.
def initializer(singleton, owners):
    return singleton.functions.setup(owners, 2, ZERO, b"", ZERO, ZERO, 0, ZERO)._encode_transaction_data()


# Resolve the release contracts for this chain and identify the newly initialized proxy from its factory event.
def createLocalSafe(w, submit, executor, manager, fork=False):
    profile = {"executor": executor, "owners": w.eth.accounts[2:5], "instance": localInstance(w)}
    require(len(set([executor, manager, *profile["owners"]])) == 5, "overlapping roles")
    for role, name, canonical in INFRASTRUCTURE:
        if fork:
            releaseContract(w, name, canonical)
            profile[role] = canonical
        else:
            profile[role] = submit("create " + name, releaseContract(w, name).constructor()).contractAddress
    singleton = releaseContract(w, "SafeL2", profile["singleton"])
    factory = releaseContract(w, "SafeProxyFactory", profile["proxyFactory"])
    fn = factory.functions.createProxyWithNonce(singleton.address, initializer(singleton, profile["owners"]), 1)
    receipt = submit("initialize Safe", fn)
    created, = events(factory.events.ProxyCreation, receipt, factory.address)
    require(created["singleton"] == singleton.address, "wrong singleton in proxy receipt")
    profile["proxy"] = created["proxy"]
    return profile


# Sign fixture-only creation or binding using two owned wallets and check the mined Safe result.
def submitFixtureCall(w, profile, submit, label, fn, operation):
    safe = safeContract(w, profile)
    tx = transaction(fn.address, fn._encode_transaction_data(), safe.functions.nonce().call(), operation)
    digest = verifiedDigest(w, safe, tx, "latest")
    signatures = [localSignature(w, safe, tx, owner) for owner in profile["owners"][:2]]
    receipt = submit(label, executionCall(w, safe, tx, signatures, profile["owners"]))
    require(safeOutcome(safe, receipt, digest) == "success", "fixture Safe execution failed")
    return receipt


# The proxy delegates the exact constructor bytes to the official CreateCall and emits ContractCreation itself.
def createSafeVault(w, profile, submit, init):
    helper = releaseContract(w, "CreateCall", profile["helper"])
    receipt = submitFixtureCall(w, profile, submit, "create vault", helper.functions.performCreate(0, init), 1)
    created, = events(helper.events.ContractCreation, receipt, profile["proxy"])
    return created["newContract"]


# Finalize actual custody with an ordinary threshold-authorized CALL on the still-unaccepted vault.
def reviseSafeDraft(w, profile, submit, revision):
    submitFixtureCall(w, profile, submit, "bind actual custody", revision, 0)


# Reconcile setup, nested creation and final binding against exact mined transaction inputs and nonce domains.
def verifySafeCreation(w, m):
    p, a = m["safeLocal"], m["addresses"]
    fork = m["mode"] == "fork-rehearsal" and m["network"] == "sepolia"
    require(m["status"] in ("building", "complete") and (fork or m["mode"] == m["network"] == "local")
            and m["treasury"] == p["proxy"] and p["instance"] == localInstance(w), "wrong Safe deployment instance")
    safe = safeContract(w, p)
    factory = releaseContract(w, "SafeProxyFactory", p["proxyFactory"])
    helper = releaseContract(w, "CreateCall", p["helper"])
    owners = p["owners"]
    require(len(owners) == 3 and len(set([*owners, p["executor"], m["manager"]])) == 5
            and safe.functions.getOwners().call() == owners and safe.functions.getThreshold().call() == 2,
            "Safe owner profile mismatch")
    receipts = {}
    for row in m["receipts"]:
        label, record = row["step"], row["receipt"]
        r = w.eth.get_transaction_receipt(record["transactionHash"])
        require(wire(r) == record and r.status == 1 and w.eth.get_block(r.blockNumber).hash == r.blockHash
                and r["from"] == p["executor"] and label not in receipts, "unconfirmed fixture receipt")
        receipts[label] = r
    infrastructure = ("initialize Safe",) if fork else ("create SafeL2", "create SafeProxyFactory", "create CreateCall",
                                                       "initialize Safe", "create core")
    expectedSteps = (*infrastructure, "create first", "create second", "create adapter", "create factory", "create vault", "create escrow",
                     "install hook", "bind actual custody", "initialize mock pair", "mint fixture token0", "mint fixture token1")
    require(tuple(receipts) == expectedSteps and m["anchor"]["number"] == receipts[expectedSteps[-1]].blockNumber,
            "incomplete or unordered Safe draft journal")
    key = (a["token0"], a["token1"], 3000, 60, a["hook"])
    fixtureCalls = [("initialize mock pair", contract(w, "PoolManager", a["core"]).functions.initialize(key, 1 << 96))]
    for token, amount in (("token0", 2_000_000_000), ("token1", 2_100_000_000)):
        fn = contract(w, "CustodyToken", a[token]).functions.mint(safe.address, amount)
        fixtureCalls.append(("mint fixture " + token, fn))
    for label, fn in fixtureCalls:
        tx = w.eth.get_transaction(receipts[label].transactionHash)
        require(tx.to == fn.address and tx.value == 0 and Web3.to_hex(tx.input) == fn._encode_transaction_data(),
                "fixture transaction mismatch")
    singleton = releaseContract(w, "SafeL2", p["singleton"])
    for role, name, canonical in INFRASTRUCTURE:
        if fork:
            require(p[role] == canonical, "wrong official Safe address")
            releaseContract(w, name, canonical, m["forkPin"]["block"])
            continue
        r = receipts["create " + name]
        require(r.contractAddress == p[role] and w.eth.get_transaction(r.transactionHash).input ==
                releaseContract(w, name).bytecode, "wrong Safe infrastructure CREATE")
    r = receipts["initialize Safe"]
    fn = factory.functions.createProxyWithNonce(singleton.address, initializer(singleton, owners), 1)
    created, = events(factory.events.ProxyCreation, r, factory.address)
    require(created["proxy"] == safe.address and created["singleton"] == singleton.address and r.to == factory.address
            and w.eth.get_transaction(r.transactionHash).input == Web3.to_bytes(hexstr=fn._encode_transaction_data()),
            "proxy creation or initializer mismatch")
    marker = Web3.to_bytes(hexstr=m["runId"])
    temporary = [Web3.to_checksum_address(Web3.keccak(marker + bytes([i]))[-20:]) for i in (0, 1)]
    prefix = [a[k] for k in ("core", "token0", "token1")]
    refs = [a["adapter"]] * 2
    vault = contract(w, "AgreementVault", a["vault"])
    init = contract(w, "AgreementVault").constructor(marker, m["manager"], prefix + temporary + refs).data_in_transaction
    record = m["constructors"]["vault"]
    require(init == artifact("AgreementVault")["bytecode"]["object"] + record["arguments"][2:], "wrong vault init")
    for nonce, label, inner, operation in (
        (0, "create vault", helper.functions.performCreate(0, init), 1),
        (1, "bind actual custody", vault.functions.revise(prefix + [a["hook"], a["escrow"]] + refs), 0),
    ):
        r = receipts[label]
        outer = w.eth.get_transaction(r.transactionHash)
        fn, args = safe.decode_function_input(outer.input)
        tx = transaction(inner.address, inner._encode_transaction_data(), nonce, operation)
        digest = verifiedDigest(w, safe, tx, r.blockNumber - 1)
        require(fn.fn_name == "execTransaction" and len(args["signatures"]) == 130, "invalid fixture signatures")
        sigs = [Web3.to_hex(args["signatures"][i:i+65]) for i in (0, 65)]
        expected = executionCall(w, safe, tx, sigs, owners)
        require(outer.to == safe.address and outer.value == 0 and Web3.to_hex(outer.input) == expected._encode_transaction_data()
                and safeOutcome(safe, r, digest) == "success"
                and safe.functions.nonce().call(block_identifier=r.blockNumber) == nonce + 1, "wrong nested execution")
    created, = events(helper.events.ContractCreation, receipts["create vault"], safe.address)
    require(created["newContract"] == vault.address, "wrong nested vault")
    bound = receipts["bind actual custody"].blockNumber
    require(vault.functions.revision().call(block_identifier=bound) == 2
            and vault.functions.termsHash().call(block_identifier=bound) == Web3.to_bytes(hexstr=m["termsHash"]),
            "final deployment terms mismatch")
