"""Run the production HTTPS proxy configuration with private disposable participant logins on loopback."""
import json
import os
import secrets
import socket
import subprocess
import threading
import time

import requests

from environment import ROOT, require
from walletOperator import serveWallet


# Reserve an ephemeral loopback port for the test TLS listener.
def localPort():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# Verify Basic authentication and the origin/actor boundary before running the independent-wallet browser flow.
def runHostedBrowser(operator, folder, ipc, seed, port):
    host = operator.hosted["origin"]
    proxy = os.environ.get("NGINX", "nginx")
    socketPath = folder/"coordinator.sock"
    passwords = {a: secrets.token_urlsafe(32) for a in operator.members}
    (folder/"browser-access.json").write_text(json.dumps(passwords))
    records = []
    for actor, password in passwords.items():
        hashed = subprocess.check_output(["openssl", "passwd", "-6", "-stdin"], input=password+"\n", text=True).strip()
        records.append(actor + ":" + hashed)
    (folder/"participants.htpasswd").write_text("\n".join(records)+"\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(folder/"tls.key"), "-out", str(folder/"tls.crt")],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    template = (ROOT/"config/hosting/sepolia.nginx.conf").read_text()
    site = template.replace("listen 443 ssl", f"listen 127.0.0.1:{port} ssl").replace("session.example.org", "127.0.0.1")
    site = site.replace("/run/unison/session/", str(folder)+"/").replace("/etc/unison/session/", str(folder)+"/")
    temps = "\n".join(f"{kind}_temp_path {folder}/{kind};" for kind in
                      ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    config = folder/"nginx.conf"
    config.write_text(f"error_log {folder}/proxy.log; pid {folder}/proxy.pid; events {{}} http {{ {temps}\n{site}\n}}")
    (folder/"seed.json").write_text(json.dumps(seed))
    with serveWallet(operator, None, socketPath) as server:
        require(server.socket.family == socket.AF_UNIX and socketPath.stat().st_mode & 0o777 == 0o660,
                "Hosted backend must accept only the OS-protected proxy socket.")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        proc = subprocess.Popen([proxy, "-p", str(folder), "-c", str(config), "-g", "daemon off;"], stderr=subprocess.DEVNULL)
        try:
            ca = str(folder/"tls.crt")
            for _ in range(100):
                require(proc.poll() is None, "Test TLS proxy stopped before readiness.")
                try:
                    require(requests.get(host, verify=ca, timeout=2).status_code == 401, "Missing TLS login challenge.")
                    break
                except requests.ConnectionError:
                    time.sleep(.05)
            actor = operator.hosted["manager"]
            other = operator.publisher
            spoof = requests.get(host, headers={"X-Unison-Actor": actor}, verify=ca, timeout=3)
            require(spoof.status_code == 401, "Forged identity bypassed TLS login.")
            for origin, claimed in (("https://other.invalid", actor), (host, other)):
                r = requests.post(host+"/api/wallet", auth=(actor, passwords[actor]), verify=ca, timeout=3,
                                  headers={"Origin": origin, "X-Unison-Actor": claimed},
                                  json={"actor": claimed, "command": "status"})
                require(r.status_code == 403, "Origin or actor mismatch reached the journal.")
            print("Authenticated HTTPS, forged identity, origin rejection and private socket checks passed.", flush=True)
            browser = os.environ.get("CHROMIUM_PATH") or str(ROOT/".local/verification/browsers/chromium_headless_shell-1193/chrome-linux/headless_shell")
            subprocess.run(["node", "check-wallet-lifecycle.mjs", str(folder), ipc, host], cwd=ROOT/"viewer",
                           env=dict(os.environ, CHROMIUM_PATH=browser), timeout=900, check=True)
        finally:
            proc.terminate()
            proc.wait(timeout=15)
            server.shutdown()
            thread.join(timeout=5)
