"""Serve one keyless agreement journal on loopback over private fixture IPC or read-only Sepolia HTTPS."""
import argparse
import copy
import fcntl
import json
import os
import re
import secrets
import threading
import tempfile
from socketserver import ThreadingMixIn, UnixStreamServer
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from web3 import IPCProvider, Web3
from web3.exceptions import TransactionNotFound, Web3Exception

from deployment import validateDeploymentBindings, verifyConstruction, wire
from environment import ROOT, OperatorRpc, checkNetwork, contract, loadConfig, require
from lifecycle import exportStatement
from participantRoles import participantProfile
from safeAccept import newRecord, readRecord, uniqueFields
from safeTransaction import INFRASTRUCTURE, releaseContract, safeContract, executionCall, localInstance, recoverOwner
from tradePreview import tradePreview
from walletActions import ADJUST, actionChoices, checkedSafe, confirmEffects, proposalAt, reviewFields
from walletCreation import newAgreement


READ_METHODS = frozenset(("anvil_metadata", "web3_clientVersion", "eth_chainId", "eth_blockNumber",
    "eth_getBlockByNumber", "eth_getBlockByHash", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_call", "eth_estimateGas", "eth_getTransactionByHash", "eth_getTransactionReceipt",
    "eth_getTransactionCount", "eth_getLogs", "trace_transaction", "debug_traceTransaction"))
COMMAND_FIELDS = {
    "status": (), "open": ("vault",), "start": ("treasury", "manager"), "review": ("kind", "inputs"),
    "validate": ("id",), "signature": ("id", "record"), "intent": ("id",), "rejected": ("ticket",),
    "submitted": ("ticket", "hash"), "statement": (), "preview": (), "manifest": ()
}


class RestrictedReads:
    methods = READ_METHODS

    # Enforce the local adapter's read and simulation vocabulary at the Web3 transport boundary.
    def make_request(self, method, params):
        require(method in self.methods, "Unsupported operator RPC method.")
        return super().make_request(method, params)

    # Apply the same restriction before sending any part of a batch.
    def make_batch_request(self, requests):
        require(all(method in self.methods for method, _ in requests), "Unsupported operator RPC batch.")
        return super().make_batch_request(requests)


class WalletReads(RestrictedReads, IPCProvider):
    """Private socket for the existing disposable fixture."""


class SepoliaReads(RestrictedReads, OperatorRpc):
    """Fixed upstream, no signing, RPC passthrough, unlocked accounts or node administration."""
    batchWalletReads = True
    methods = READ_METHODS - {"anvil_metadata", "web3_clientVersion"}


# Reject unrecognized fields and commands before chain reads or journal reconciliation.
def checkRequest(request, context):
    require(type(request) is dict and type(request.get("command")) is str, "Expected a wallet command.")
    command = request["command"]
    require(command in COMMAND_FIELDS, "Unknown wallet command.")
    keys = {"command", "actor", *COMMAND_FIELDS[command]}
    if command != "status":
        keys.add("context")
        require(request.get("context") == context, "Journal or deployment changed. Refresh before continuing.")
    require(set(request) == keys, "Unexpected or missing request fields.")
    for key in keys.intersection(("actor", "vault", "manager", "treasury")):
        require(type(request[key]) is str and Web3.is_address(request[key]), "Expected an Ethereum address.")
    for key, pattern in (("id", "[a-f0-9]{32}"), ("ticket", "[a-f0-9]{48}"), ("hash", "0x[0-9a-fA-F]{64}")):
        if key in keys:
            require(type(request[key]) is str and re.fullmatch(pattern, request[key]), "Malformed transaction identifier.")
    if command == "review":
        kind, inputs = request["kind"], request["inputs"]
        require(type(kind) is str and type(inputs) is dict, "Expected an action and its named inputs.")
        require(kind in (*ADJUST, "revise") or not inputs, "Unexpected action inputs.")
    if command == "signature":
        record = request["record"]
        require(type(record) is dict and set(record) in ({"owner", "safeTxHash", "signature"},
                {"owner", "safeTxHash", "signature", "schema"}) and Web3.is_address(record["owner"]),
                "Expected a detached owner signature.")
    return command


# Only validated deployment evidence and canonical chain receipts may cross into the browser.
def browserSeed(w, seed):
    public = seed["network"] == "sepolia"
    require((public or not seed.get("workflow")) and seed.get("creationWorkflow") in (None, "browser-local", "browser-sepolia"),
            "Use the supported local operator deployment record.")
    roles = ("core", "factory", "adapter", "token0", "token1", "vault", "quote", "hook", "escrow")
    result = {k: seed[k] for k in ("schema", "mode", "network", "chainId", "endpointId", "runId", "status",
                                    "treasury", "manager", "coreHash", "termsHash")}
    result["addresses"] = {k: seed["addresses"][k] for k in roles}
    result["runtime"] = {k: {"keccak256": seed["runtime"][k]["keccak256"], "bytes": len(w.eth.get_code(result["addresses"][k]))}
                         for k in roles}
    if public:
        result.update(fixtureAssets=True, referenceSource=seed["addresses"]["adapter"])
        if seed.get("workflow"):
            result["workflow"] = "forge-script"
    for field, keys in (("anchor", ("number", "hash")), ("create2", ("factory", "address", "initHash", "salt", "flags")),
                        ("safeLocal", (("instance",) if not public else ()) + ("executor", "owners", "proxy", "proxyFactory", "singleton", "helper")),
                        ("infrastructureAnchor", ("number", "hash")),
                        ("infrastructureReceipts", (("core",) if not public else ()) + ("factory", "adapter", "token0", "token1"))):
        if field in seed:
            result[field] = {k: seed[field][k] for k in keys}
    if seed.get("creationWorkflow"):
        result["creationWorkflow"] = seed["creationWorkflow"]
    if "constructors" in seed:
        result["constructors"] = {role: {k: seed["constructors"][role][k] for k in ("name", "source", "arguments", "creationKeccak")}
                                  for role in seed["constructors"]}
    steps = {"create " + k for k in ("core", "first", "second", "adapter", "factory", "vault", "escrow",
                                      "SafeL2", "SafeProxyFactory", "CreateCall")}
    steps.update(("initialize Safe", "install hook", "bind actual custody", "initialize mock pair",
                  "mint fixture token0", "mint fixture token1"))
    result["receipts"] = []
    for row in seed["receipts"]:
        label = row["step"]
        if public and seed.get("workflow") == "forge-script" and label not in steps:
            label = "deployment call"
        require(label in steps or public and label == "deployment call", "Unexpected deployment receipt label.")
        receipt = w.eth.get_transaction_receipt(row["receipt"]["transactionHash"])
        require(receipt.status and w.eth.get_block(receipt.blockNumber).hash == receipt.blockHash,
                "Unconfirmed deployment receipt.")
        result["receipts"].append(dict(step=label, receipt=wire(receipt)))
    return result


# Keep each intent durable across process interruption without reusing a possibly incomplete temporary file.
def persistJournal(path, state):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        json.dump(state, temp, separators=(",", ":"))
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class WalletOperator:
    # Bind the private journal to a single verified infrastructure deployment and live Anvil instance.
    def __init__(self, ipc, seed, path, participants=None):
        w = Web3(WalletReads(ipc, timeout=10))
        c = dict(rpc=ipc, chainId=31337, network="local", fixtureAssets=True)
        self.w, self.c, self.path = w, c, path
        require(c["network"] == seed["network"] == seed["mode"] == "local" and w.eth.chain_id == 31337
                and seed["status"] == "complete", "Only completed local mock infrastructure is supported.")
        instance = localInstance(w)
        validateDeploymentBindings(w, c, seed)
        verifyConstruction(w, seed, bool(seed.get("safeLocal")))
        vault = contract(w, "AgreementVault", seed["addresses"]["vault"])
        require(seed["termsHash"] == Web3.to_hex(vault.functions.termsHash().call(block_identifier=seed["anchor"]["number"])),
                "Wrong terms at the deployment anchor.")
        if "safeLocal" in seed:
            require(seed["safeLocal"]["instance"] == instance, "Safe evidence belongs to another local instance.")
            checkedSafe(w, seed["safeLocal"])
        self.seed = browserSeed(w, seed)
        identity = dict(instance=instance, seed=seed["runId"], endpoint=seed["endpointId"])
        self.roles, self.profile = None, self.seed.get("safeLocal", {})
        if participants is not None:
            require(participants.get("status") == "ready" and self.profile, "Prepare participant infrastructure first.")
            self.roles, self.profile = participantProfile(w, self.seed, participants, instance)
            identity["participantSetup"] = participants["setupHash"]
        self.openJournal(identity)

    # Take one process lock for every browser using this agreement and recover the last durable intent.
    def openJournal(self, identity):
        path = self.path
        self.lock = threading.Lock()
        self.fileLock = path.with_suffix(path.suffix + ".lock").open("a")
        fcntl.flock(self.fileLock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not path.exists():
            newRecord(path, dict(identity=identity, m=None, review=None, pending=None, history=[]))
        self.state = json.loads(path.read_text())
        require(self.state["identity"] == identity, "Journal belongs to another deployment or node.")

    # Read canonical receipts by sender and reviewed nonce even if the page vanished before receiving a hash.
    def reconcile(self):
        w, state = self.w, self.state
        item = state["pending"]
        if not item:
            return
        tx = item["tx"]
        nonce = int(tx["nonce"], 16)
        if w.eth.get_transaction_count(tx["from"]) <= nonce:
            return
        head = w.eth.block_number
        require(head - item["after"] <= 256 or item.get("hash"), "Manual reconciliation needed beyond 256 blocks.")
        mined = None
        if item.get("hash"):
            try:
                receipt = w.eth.get_transaction_receipt(item["hash"])
                mined = w.eth.get_transaction(receipt.transactionHash)
            except TransactionNotFound:
                pass
        if mined is None:
            require(head - item["after"] <= 256, "Replacement search exceeds the local history window.")
            for n in range(item["after"], head + 1):
                mined = next((t for t in w.eth.get_block(n, full_transactions=True).transactions
                              if t["from"] == tx["from"] and t.nonce == nonce), None)
                if mined:
                    break
        require(mined and mined["from"] == tx["from"] and mined.nonce == nonce, "Unable to attribute the wallet nonce.")
        receipt = w.eth.get_transaction_receipt(mined.hash)
        require(w.eth.get_block(receipt.blockNumber).hash == receipt.blockHash, "Receipt was reorganized.")
        outcome = "replaced"
        if mined.to == tx.get("to") and mined.value == 0 and Web3.to_hex(mined.input) == tx["data"]:
            # Apply creation progress only after every receipt and effect check succeeds.
            updated = copy.deepcopy(state["m"])
            outcome = confirmEffects(w, self.c, updated, state["review"]["fields"], receipt)
            state["m"] = updated
        fields = state["review"]["fields"]
        proof = dict(safeTxHash=fields["safeTxHash"], safeNonce=fields["transaction"]["nonce"]) if "transaction" in fields else {}
        state["history"].append(dict(kind=fields["kind"], result=outcome, sender=tx["from"], nonce=nonce, **proof,
                                     outer="mined" if receipt.status else "reverted", hash=Web3.to_hex(mined.hash),
                                     block=receipt.blockNumber, blockHash=Web3.to_hex(receipt.blockHash)))
        state.update(pending=None, review=None)
        persistJournal(self.path, state)

    # Identify the configured node, seed and agreement across restarts or a journal change at the same URL.
    def context(self):
        m = self.state["m"]
        return Web3.to_hex(Web3.keccak(text=json.dumps([self.state["identity"], m and m["runId"]], sort_keys=True)))

    # Block stale reviews after account, role, chain, terms, nonce, reference or custody changes.
    def fresh(self, key):
        state, w = self.state, self.w
        proposal = state["review"]
        require(proposal and key == proposal["id"], "This proposal changed. Open the current review.")
        latest = proposalAt(w, self.c, self.seed, state["m"], proposal["fields"]["kind"],
                            proposal["author"], proposal["inputs"], proposal["fields"].get("validFrom"))
        require(reviewFields(latest) == reviewFields(proposal["fields"]), "Stale review. Prepare a new proposal.")
        return proposal

    # Reconcile before presenting actions and serialize each change across browser tabs.
    def handle(self, request):
        w, c, state = self.w, self.c, self.state
        command = checkRequest(request, self.context())
        actor = Web3.to_checksum_address(request["actor"])
        if c["network"] == "local":
            require(localInstance(w) == state["identity"]["instance"], "Local node was reset.")
        else:
            require(w.eth.chain_id == c["chainId"], "The configured network changed.")
        anchor = self.seed["anchor"]
        require(w.eth.get_block(anchor["number"]).hash.hex() == anchor["hash"], "Infrastructure anchor changed.")
        # A canonical latest receipt commits to its ancestors, including the previous creation steps.
        last = next((h for h in reversed(state["history"]) if "block" in h), None)
        if last:
            require(Web3.to_hex(w.eth.get_block(last["block"]).hash) == last["blockHash"], "Recorded receipt was reorganized.")
        if command in ("rejected", "submitted") and state["pending"]:
            pending = state["pending"]
            require(request["ticket"] == pending["ticket"] and actor == pending["tx"]["from"], "Wrong pending submission.")
            require(not pending.get("hash") or (command == "submitted" and pending["hash"] == request["hash"]),
                    "A submitted transaction already has a hash. Reconcile its receipt.")
        if command == "submitted" and state["pending"]:
            state["pending"]["hash"] = request["hash"]
            persistJournal(self.path, state)
        try:
            self.reconcile()
        except (ValueError, Web3Exception, OSError):
            if command != "status" or not state["pending"]:
                raise
            # Keep the durable intent and all locks when historical inclusion or product effects remain uncertain.
            result = self.summary(actor)
            result.update(actions=[], incomplete=True, pendingHash=state["pending"].get("hash"))
            return result
        m = state["m"]
        if command == "open":
            require(not self.roles and not m and Web3.to_checksum_address(request["vault"]) == self.seed["addresses"]["vault"],
                    "Enter the vault address of the configured deployment.")
            state["m"] = copy.deepcopy(self.seed)
        elif command == "start":
            require(not m, "A session already exists in this journal.")
            treasury = request["treasury"]
            allowed = [actor]
            profile = self.profile
            if actor in profile.get("owners", []):
                allowed.append(profile["proxy"])
            require(treasury in allowed, "Connect the treasury or an owner of the configured Safe.")
            manager = Web3.to_checksum_address(request["manager"])
            if self.roles:
                require(treasury in (self.roles["treasury"], profile["proxy"]) and manager == self.roles["manager"],
                        "Select the configured participant treasury and independent manager.")
            state["m"] = newAgreement(w, self.seed, treasury, manager, profile)
        elif command == "rejected" and state["pending"]:
            require(request["ticket"] == state["pending"]["ticket"], "Wrong pending submission.")
            require(w.eth.get_transaction_count(actor, "pending") == int(state["pending"]["tx"]["nonce"], 16)
                    and state["pending"]["tx"]["from"] == actor, "Wallet nonce changed. Reconcile the pending submission.")
            state["history"].append(dict(kind=state["review"]["fields"]["kind"], result="rejected"))
            state["pending"] = None
        elif command not in ("status", "submitted", "rejected"):
            require(m and not state["pending"], "Reconcile the pending request before starting another.")
            if m["status"] == "complete":
                validateDeploymentBindings(w, c, m)
            if command == "review":
                kind, inputs = request["kind"], request.get("inputs", {})
                fields = proposalAt(w, c, self.seed, m, kind, actor, inputs)
                state["review"] = dict(id=secrets.token_hex(16), fields=fields, author=actor, inputs=inputs, signatures={})
            elif command in ("validate", "signature", "intent"):
                proposal = self.fresh(request["id"])
                fields = proposal["fields"]
                if command == "signature":
                    record = request["record"]
                    require(record["safeTxHash"] == fields["safeTxHash"] and record["owner"] in fields["owners"],
                            "Signature belongs to another proposal or owner.")
                    owner = recoverOwner(c["chainId"], m["treasury"], fields["transaction"], record["signature"])
                    require(owner == record["owner"], "Signature did not recover the declared owner.")
                    require(owner in proposal["signatures"] or len(proposal["signatures"]) < 2, "Threshold already reached.")
                    proposal["signatures"][owner] = record["signature"]
                if command == "intent":
                    require(actor == fields["sender"], "Connect the reviewed executor or direct wallet.")
                    require(w.eth.get_transaction_count(actor) == fields["nonce"], "An earlier wallet transaction is pending.")
                    if "transaction" in fields:
                        safe = checkedSafe(w, m["safeLocal"])
                        fn = executionCall(w, safe, fields["transaction"], proposal["signatures"].values(), fields["owners"])
                        require(fn.call({"from": actor}) is True, "Safe simulation reported an inner failure.")
                        tx = dict(to=safe.address, data=fn._encode_transaction_data(), value="0x0")
                    else:
                        tx = dict(fields["direct"])
                    tx.update({"from": actor, "nonce": hex(fields["nonce"]), "chainId": hex(c["chainId"])})
                    gas = w.eth.estimate_gas(tx)
                    tx["gas"] = hex(min(w.eth.get_block("latest").gasLimit, gas + gas // 4))
                    state["pending"] = dict(ticket=secrets.token_hex(24), tx=tx, after=w.eth.block_number)
                    persistJournal(self.path, state)
                    return state["pending"]
            elif command in ("statement", "preview", "manifest"):
                require(m["status"] == "complete", "Finish agreement creation before exporting.")
                if command == "statement":
                    return exportStatement(w, c, m, version=2)
                if command == "preview":
                    return tradePreview(w.provider, c, m, "latest", 100)
                return m
            else:
                raise ValueError("Unknown wallet action.")
        if command != "status":
            persistJournal(self.path, state)
        return self.summary(actor)

    # Give each connected participant a current view and a portable signed proposal, without exposing IPC access.
    def summary(self, actor):
        state, w, seed = self.state, self.w, self.seed
        m = state["m"]
        block = w.eth.get_block("latest")
        actions, nextActor = actionChoices(w, m, actor, block) if m else ([], "Choose the treasury and independent manager.")
        p = self.profile
        return dict(chainId=self.c["chainId"], seedVault=seed["addresses"]["vault"], publisher=getattr(self, "publisher", None), context=self.context(), instance=state["identity"]["instance"], anchor=seed["anchor"], profile=p, actions=actions, canOpenSeed=self.roles is None,
                    nextActor=nextActor, m=m, block=block.number, review=state["review"],
                    pending=bool(state["pending"]), history=state["history"])


class SepoliaOperator(WalletOperator):
    # Validate the official chain pin and one reviewed mock deployment before opening the shared journal.
    def __init__(self, config, seed, path, vault, anchorHash, proxy=None, executor=None, hosted=None):
        from safeTransaction import sepoliaPin
        pin = sepoliaPin()
        require(all(config[k] == pin[k] for k in ("network", "chainId", "core", "coreHash", "block", "blockHash"))
                and config["fixtureAssets"] is True and config["rpc"].startswith("https://"), "Unexpected Sepolia configuration.")
        self.c = dict(config, portableEvidence=True)
        self.w = w = Web3(SepoliaReads(config["rpc"], request_kwargs={"timeout": 15, "allow_redirects": False}))
        checkNetwork(w, self.c)
        require(seed["status"] == "complete" and seed["mode"] == "broadcast" and seed.get("fixtureAssets") is True
                and not seed.get("localFaultDemo") and seed["network"] == "sepolia" and
                ((seed.get("workflow") == "forge-script" and not seed.get("creationWorkflow")) or
                 (not seed.get("workflow") and seed.get("creationWorkflow") == "browser-sepolia")),
                "Expected a mined Sepolia deployment of the fixed demo assets.")
        require(seed["addresses"]["vault"] == Web3.to_checksum_address(vault)
                and Web3.to_hex(w.eth.get_block(seed["anchor"]["number"]).hash) == anchorHash, "Wrong selected deployment.")
        validateDeploymentBindings(w, self.c, seed)
        verifyConstruction(w, seed)
        v = contract(w, "AgreementVault", vault)
        require(seed["termsHash"] == Web3.to_hex(v.functions.termsHash().call(block_identifier=seed["anchor"]["number"])),
                "Wrong terms at the selected deployment anchor.")
        require(re.fullmatch("[a-f0-9]{64}", seed["endpointId"]), "Invalid deployment endpoint fingerprint.")
        self.seed = browserSeed(w, seed)
        ref = contract(w, "DemoReference", self.seed["addresses"]["adapter"])
        self.publisher = ref.functions.publisher().call()
        require(list(ref.functions.observation().call())[:7] == [ref.address, seed["addresses"]["token0"],
                seed["addresses"]["token1"], 6, 6, 8, 100_000_000], "Wrong manual observation pair or scale.")
        self.archiveSlot = threading.Semaphore(1)
        self.profile, self.roles, self.path = {}, None, path
        existing = seed.get("safeLocal", {})
        if existing or proxy or executor:
            proxy = Web3.to_checksum_address(proxy or existing["proxy"])
            executor = Web3.to_checksum_address(executor or existing["executor"])
            profile = dict(proxy=proxy, executor=executor)
            for role, name, canonical in INFRASTRUCTURE:
                releaseContract(w, name, canonical)
                profile[role] = canonical
            profile["owners"] = safeContract(w, profile).functions.getOwners().call()
            require(len(profile["owners"]) == 3 and len(set([proxy, executor, *profile["owners"]])) == 5
                    and all(int(a, 16) and not w.eth.get_code(a) for a in [executor, *profile["owners"]]),
                    "Expected three distinct owner wallets and a separate executor.")
            checkedSafe(w, profile)
            require(not existing or existing == profile, "Safe profile differs from creation evidence.")
            self.profile = profile
        identity = dict(instance=pin["blockHash"], seed=seed["runId"], anchor=anchorHash, profile=self.profile)
        self.hosted = hosted
        if hosted:
            self.members = {hosted["manager"], self.publisher}
            if hosted["treasury"] == self.profile.get("proxy"):
                self.members.update([self.profile["executor"], *self.profile["owners"]])
            else:
                require(not self.profile and not w.eth.get_code(hosted["treasury"]), "Wrong configured treasury type.")
                self.members.add(hosted["treasury"])
            require(not w.eth.get_code(hosted["manager"]) and hosted["manager"] not in
                    (hosted["treasury"], self.profile.get("executor"), *self.profile.get("owners", [])),
                    "Choose an independent manager.")
            identity["hosted"] = hosted
        self.openJournal(identity)

    # Bind the admitted HTTPS origin to its configured parties, including when opening a completed seed.
    def handle(self, request):
        if self.hosted and request.get("command") in ("start", "open"):
            source = request if request["command"] == "start" else self.seed
            require(all(Web3.to_checksum_address(source[k]) == self.hosted[k] for k in ("treasury", "manager")),
                    "Use the treasury and manager configured for this session.")
        return super().handle(request)


# Require an explicit HTTPS authority and independently configured roles for one private backend socket.
def hostedSession(origin, treasury, manager):
    parsed = urlsplit(origin)
    require(parsed.scheme == "https" and parsed.hostname and origin == "https://" + parsed.netloc and
            re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", parsed.netloc) and 0 < (parsed.port or 443) <= 65535,
            "Set the exact participant HTTPS origin.")
    roles = {k: Web3.to_checksum_address(v) for k, v in (("treasury", treasury), ("manager", manager))}
    require(all(int(v, 16) for v in roles.values()) and len(set(roles.values())) == 2, "Invalid session parties.")
    return dict(origin=origin, **roles)


class ProxySocket(ThreadingMixIn, UnixStreamServer):
    """Only the trusted TLS proxy and the coordinator OS user may reach this private backend."""
    daemon_threads = True

    # Remove only the socket bound by this instance during an orderly shutdown.
    def server_close(self):
        super().server_close()
        path = Path(self.server_address)
        if hasattr(self, "inode") and path.exists() and path.stat().st_ino == self.inode:
            path.unlink()


# Only serve the built wallet assets and same-origin requests. No filesystem browsing or RPC proxy.
def serveWallet(operator, port, proxySocket=None):
    dist = ROOT / "viewer/dist"
    hosted = getattr(operator, "hosted", None)
    require(bool(hosted) == bool(proxySocket), "Hosted transport requires its isolated participant session.")
    if hosted:
        directory = proxySocket.parent.stat()
        require(isinstance(operator, SepoliaOperator) and operator.c["network"] == "sepolia"
                and proxySocket.is_absolute() and directory.st_uid == os.geteuid() and not directory.st_mode & 0o027
                and (not directory.st_mode & 0o050 or directory.st_mode & 0o2000),
                "Expected a protected Unix socket directory for the Sepolia coordinator.")
    class Handler(BaseHTTPRequestHandler):
        # Keep request bodies, wallet data and transport diagnostics out of server logs.
        def log_message(self, *args):
            pass

        # Bind the virtual host to the actual listener and disable cross-origin embedding.
        def reply(self, status, body, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        # Only the TLS proxy may assert an authenticated member through the mode-0660 Unix socket.
        def principal(self):
            values = self.headers.get_all("X-Unison-Actor", [])
            if len(values) == 1 and Web3.is_address(values[0]):
                return Web3.to_checksum_address(values[0])
            return None

        # Serve only reviewed frontend filenames at the exact loopback host.
        def do_GET(self):
            path = self.path.split("?")[0]
            if self.headers.get_all("Host") != [self.server.authority] or hosted and self.principal() not in operator.members:
                return self.reply(403, b"", "text/plain")
            if operator.c["network"] == "sepolia" and path == "/":
                self.send_response(302)
                self.send_header("Location", self.server.entry)
                self.end_headers()
                return
            if path in ("/", "/wallet"):
                path = "/index.html"
            elif not re.fullmatch(r"/assets/[A-Za-z0-9_.-]+\.(js|css)", path):
                return self.reply(404, b"", "text/plain")
            file = dist / path[1:]
            if not file.is_file():
                return self.reply(404, b"", "text/plain")
            body = file.read_bytes()
            if path == "/index.html" and operator.c["network"] == "sepolia":
                body = body.replace(b"<head>", b'<head><meta name="unison-environment" content="sepolia">', 1)
            self.reply(200, body, {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}[file.suffix])

        # Serialize journal transitions and expose only short sanitized diagnostics to the page.
        def do_POST(self):
            if (self.path != "/api/wallet" or self.headers.get_all("Host") != [self.server.authority]
                    or self.headers.get_all("Origin") != [self.server.origin]
                    or self.headers.get_all("Content-Type") != ["application/json"]
                    or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1):
                return self.reply(403, b"{}", "application/json")
            try:
                size = int(self.headers["Content-Length"])
                require(0 < size <= 16384, "Request too large.")
                data = json.loads(self.rfile.read(size), object_pairs_hook=uniqueFields)
                if hosted and (self.principal() not in operator.members or not isinstance(data, dict) or
                               not Web3.is_address(data.get("actor")) or
                               Web3.to_checksum_address(data["actor"]) != self.principal()):
                    return self.reply(403, b"{}", "application/json")
                archive = None
                with operator.lock:
                    if operator.c["network"] == "sepolia" and isinstance(data, dict) and data.get("command") == "statement":
                        checkRequest(data, operator.context())
                        operator.reconcile()
                        m = operator.state["m"]
                        require(m and m["status"] == "complete" and not operator.state["pending"], "Reconcile before exporting.")
                        archive = copy.deepcopy(m)
                    else:
                        result = operator.handle(data)
                if archive:
                    require(operator.archiveSlot.acquire(blocking=False), "A statement scan is already running.")
                    try:
                        result = exportStatement(Web3(operator.w.provider), operator.c, archive, version=2)
                    finally:
                        operator.archiveSlot.release()
                body = json.dumps(dict(value=result)).encode()
            except (ValueError, KeyError, TypeError, IndexError, RecursionError, Web3Exception, OSError) as error:
                detail = str(error)
                safe = isinstance(error, ValueError) and "://" not in detail and re.fullmatch(r"[\w .,:;()/-]{1,180}", detail)
                body = json.dumps(dict(error=detail if safe else "Contract or evidence check failed. Refresh the chain state and review the prerequisites.")).encode()
            self.reply(200, body, "application/json")

    if hosted:
        server = ProxySocket(str(proxySocket), Handler)
        server.inode = proxySocket.stat().st_ino
        proxySocket.chmod(0o660)
        server.origin = hosted["origin"]
        server.authority = urlsplit(server.origin).netloc
    else:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.authority = f"127.0.0.1:{server.server_port}"
        server.origin = "http://" + server.authority
    server.entry = "/wallet?lifecycle"
    if operator.c["network"] == "sepolia":
        server.entry += f"&network=sepolia&seed={operator.seed['addresses']['vault']}&anchor=0x{operator.seed['anchor']['hash']}"
    return server


# Resume one private agreement journal on the same verified disposable chain.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--ipc", type=Path)
    source.add_argument("--sepolia", action="store_true")
    for field in ("vault", "anchor-hash", "safe", "executor"):
        parser.add_argument("--" + field)
    for field in ("manifest", "journal"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--participants", type=Path)
    parser.add_argument("--proxy-socket", type=Path)
    for field in ("origin", "treasury", "manager"):
        parser.add_argument("--" + field)
    parser.add_argument("--port", type=int, default=4174)
    args = parser.parse_args()
    os.umask(0o077)
    seed = readRecord(args.manifest, 2_000_000)
    hosted = None
    if any((args.proxy_socket, args.origin, args.treasury, args.manager)):
        require(all((args.sepolia, args.proxy_socket, args.origin, args.treasury, args.manager)),
                "Hosted access requires Sepolia, proxy socket, origin, treasury and manager.")
        hosted = hostedSession(args.origin, args.treasury, args.manager)
    if args.sepolia:
        require(args.vault and args.anchor_hash and not args.participants and bool(args.safe) == bool(args.executor),
                "Supply the verified vault and anchor hash, plus both Safe and executor if needed.")
        operator = SepoliaOperator(loadConfig("sepolia", None), seed, args.journal, args.vault, args.anchor_hash,
                                   args.safe, args.executor, hosted)
    else:
        require(not any((args.vault, args.anchor_hash, args.safe, args.executor)), "Unexpected local configuration.")
        ipc = str(args.ipc.resolve(strict=True))
        operator = WalletOperator(ipc, seed, args.journal, readRecord(args.participants, 8192) if args.participants else None)
    with serveWallet(operator, args.port, args.proxy_socket) as server:
        print(server.origin + server.entry, flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
