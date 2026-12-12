"""Launcher: python run.py [--host IP] [--port 8443]

* HTTPS app on https://<host>:8443  (needed for microphone access on the second device)
* Plain HTTP helper on http://<host>:8080 that ONLY serves the local CA certificate + setup help.
Nothing is exposed to the internet; no tunnels are used.
"""
import argparse
import http.server
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app import certs  # noqa: E402


def cert_helper(host: str, port: int, https_port: int, ips: list[str]):
    links = "".join(f'<li><a href="https://{ip}:{https_port}/">https://{ip}:{https_port}/</a></li>' for ip in ips)
    page = f"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:system-ui;max-width:640px;margin:20px auto;padding:0 12px">
<h2>Kavach - device setup</h2>
<p>1. Download and trust the local demo certificate: <a href="/ca.crt"><b>ca.crt</b></a></p>
<ul><li><b>Android (Chrome):</b> Settings - Security - Encryption &amp; credentials - Install a certificate - CA certificate - choose ca.crt.</li>
<li><b>iPhone (Safari):</b> open the link, Allow - Settings - Profile Downloaded - Install; then Settings - General - About - Certificate Trust Settings - enable full trust.</li>
<li><b>Windows laptop:</b> double-click ca.crt - Install Certificate - Current User - Place in "Trusted Root Certification Authorities". Restart the browser.</li></ul>
<p>Alternative: skip this, open the HTTPS link and accept the browser warning ("Advanced - Proceed"). The mic still works on most browsers, but the warning appears.</p>
<p>2. Open the app:</p><ul>{links}</ul>
<p style="color:#666">This helper page only serves the public certificate. The private key never leaves the laptop.</p></body>"""
    ca = certs.CA_CRT.read_bytes()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/ca.crt"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-x509-ca-cert")
                self.send_header("Content-Disposition", 'attachment; filename="kavach-demo-ca.crt"')
                self.end_headers(); self.wfile.write(ca)
            else:
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers(); self.wfile.write(page.encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer((host, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0", help="bind address; use your LAN/hotspot IP to bind narrowly")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--helper-port", type=int, default=8080)
    a = ap.parse_args()
    extra = [a.host] if a.host not in ("0.0.0.0", "") else []
    sans = certs.ensure_server_cert(extra)
    ips = [h for h in sans if h[0].isdigit() and not h.startswith("127.")]
    cert_helper(a.host, a.helper_port, a.port, ips)
    print("\n=== Kavach (local prototype) ===")
    print(f"This laptop:     https://localhost:{a.port}/")
    for ip in ips:
        print(f"Other device:    https://{ip}:{a.port}/   (certificate help: http://{ip}:{a.helper_port}/)")
    print("Certificate valid for:", ", ".join(sans))
    print("Press Ctrl+C to stop.\n")
    import uvicorn
    uvicorn.run("app.server:app", host=a.host, port=a.port, ssl_keyfile=str(certs.SRV_KEY),
                ssl_certfile=str(certs.SRV_CRT), log_level="warning", ws_max_size=2 ** 20)


if __name__ == "__main__":
    main()
