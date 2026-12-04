"""Serve the fixed seed and its read-only admission service on loopback. No RPC forwarding."""
import fcntl
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from web3 import Web3
from environment import OperatorRpc, ROOT, loadConfig
from seedSession import DIRECTORY, SeedSession, TREASURY

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Unison mock seed</title>
<main><h1>Unison mock seed</h1><p>Unichain Sepolia · chain 1301 · nine reviewed transactions</p>
<p>Use the treasury account in MetaMask. Each approval submits one transaction.
Leave the reviewed gas, fees and nonce unchanged.</p>
<button id="connect">Connect MetaMask</button> <button id="review">Review or reconcile</button>
<pre id="details"></pre><button id="approve" disabled>Request MetaMask approval</button>
<button id="recover" hidden>Review abandoned request</button>
<p id="status" role="status">Connect to review the next transaction.</p></main>
<script src="/seed.js" defer></script></html>"""


# Bundle only the seed entry with the existing pinned viewer dependencies.
def buildScript():
    viewer = ROOT / "viewer"
    return subprocess.check_output([str(viewer/"node_modules/.bin/esbuild"), "seed/browser.js",
                                    "--bundle", "--target=es2022", "--log-level=error"], cwd=viewer)


# Serve fixed assets and four same-origin commands, serializing admission and journal changes.
def seedServer(session, bundle, port):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        # Do not log wallet data, request paths or upstream exceptions.
        def log_message(self, *args):
            pass

        # Emit only fixed public assets or serialized results under a strict origin policy.
        def reply(self, status, content, mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(content)

        # Check the numeric loopback Host on reads as well as mutations to exclude rebinding.
        def localHost(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        # Python HTTP dispatch uses these framework-defined method names.
        def do_GET(self):
            if self.localHost() and self.path == "/":
                return self.reply(200, PAGE.encode(), "text/html; charset=utf-8")
            if self.localHost() and self.path == "/seed.js":
                return self.reply(200, bundle, "text/javascript")
            self.reply(404, b"{}")

        # Reject cross-origin, arbitrary fields, account substitutions and general RPC requests.
        def do_POST(self):
            if (not self.localHost() or self.headers.get("Origin") != "http://" + self.headers["Host"]
                    or self.headers.get("Content-Type") != "application/json"):
                return self.reply(403, b"{}")
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 512:
                    return self.reply(400, b"{}")
                body = json.loads(self.rfile.read(size))
                with lock:
                    if self.path == "/review" and body == {}:
                        result = session.review()
                    elif (self.path == "/reserve" and set(body) == {"account","chain","nonce"}
                          and body["account"] == TREASURY and body["chain"] == "0x515" and type(body["nonce"]) is int):
                        result = session.review(body["nonce"])
                    elif self.path == "/report" and set(body) == {"id","outcome"}:
                        result = session.report(body["id"], body["outcome"])
                    elif self.path == "/recovery-review" and set(body) == {"ref"}:
                        result = session.recover(body["ref"])
                    elif (self.path == "/retire" and set(body) == {"ref", "confirmation"}
                          and isinstance(body["confirmation"], str)):
                        result = session.recover(body["ref"], body["confirmation"])
                    else:
                        return self.reply(400, b"{}")
            except Exception as exc:
                # Only locally authored admission failures are safe to display. RPC errors may contain URLs.
                tb = exc.__traceback__
                while tb.tb_next:
                    tb = tb.tb_next
                local = type(exc) is ValueError and tb.tb_frame.f_code.co_name in ("require","findInclusion")
                message = str(exc) if local else "Verification unavailable (" + type(exc).__name__ + "). Reconcile before proceeding."
                return self.reply(409, json.dumps({"error": message}).encode())
            self.reply(200, json.dumps(result).encode())

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


# Hold the one retained run's lock for the lifetime of its loopback server.
def main():
    os.umask(0o077)
    c = loadConfig("sepolia", None)
    w = Web3(OperatorRpc(c["rpc"], request_kwargs={"timeout": 15, "allow_redirects": False},
                         exception_retry_configuration=None))
    with (DIRECTORY/"metamask.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with seedServer(SeedSession(DIRECTORY, w, c), buildScript(), 8769) as server:
            print("Unison seed · http://127.0.0.1:8769/ · manual MetaMask approval", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
