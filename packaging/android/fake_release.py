"""A stand-in for GitHub's release API, to test Update now of the Android app end to end without publishing anything.

    python packaging/android/fake_release.py --port 18765 --version 0.0.3 --apk <the B build> [--sums]

It answers /repos/<owner>/<repo>/releases/latest with one release, version --version, whose asset
MarkZeroPDF-<version>-android.apk is the --apk file (with its size and SHA-256, as GitHub gives them; with --sums the
checksum comes from a SHA256SUMS asset instead), and serves that file at /files/<name>. A test build made with
build_android.py --test-update-api http://127.0.0.1:<port> asks it; `adb reverse tcp:<port> tcp:<port>` lets the device
reach it. Every request is printed.
"""
import argparse
import hashlib
import http.server
import json
import re
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--apk", type=Path, required=True)
    ap.add_argument("--sums", action="store_true", help="publish the checksum in SHA256SUMS instead of the asset's digest")
    a = ap.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", a.version):
        raise SystemExit("--version takes x.y.z")
    name = f"MarkZeroPDF-{a.version}-android.apk"
    data = a.apk.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    base = f"http://127.0.0.1:{a.port}"
    files = {name: data}
    asset = {"name": name, "size": len(data), "browser_download_url": f"{base}/files/{name}"}
    assets = [asset]
    if a.sums:
        files["SHA256SUMS"] = f"{digest}  {name}\n".encode()
        assets.append({"name": "SHA256SUMS", "size": len(files["SHA256SUMS"]), "browser_download_url": f"{base}/files/SHA256SUMS"})
    else:
        asset["digest"] = "sha256:" + digest
    release = {"tag_name": "v" + a.version, "name": "MarkZeroPDF " + a.version, "draft": False, "prerelease": False,
               "html_url": f"https://github.com/eliautobot/markzeropdf/releases/tag/v{a.version}",
               "body": "## Test release\n- Served by packaging/android/fake_release.py for the update test.",
               "published_at": "2026-12-11T00:00:00Z", "assets": assets}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            print("GET", self.path, flush=True)
            if re.fullmatch(r"/repos/[^/]+/[^/]+/releases/latest", self.path):
                body, kind = json.dumps(release).encode(), "application/json"
            elif self.path.startswith("/files/") and self.path[7:] in files:
                body, kind = files[self.path[7:]], "application/octet-stream"
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    print(f"release {a.version}: {name}, {len(data)} bytes, sha256 {digest} at {base}", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
