"""First-run, sharing and local-network regression tests. Nothing here needs an internet connection."""
import contextlib
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import chatgpt_account
import dictation
import distribution
import inference
import install_speech
import openai_voice
import qc
import store
import workspace_lock
from store import Problem


class Quiet(http.server.BaseHTTPRequestHandler):
    """A tiny local server that answers every GET with the bytes it was given."""
    body = b"{}"
    kind = "application/json"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", self.kind)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)


@contextlib.contextmanager
def serving(body, kind="application/json"):
    handler = type("Handler", (Quiet,), dict(body=body, kind=kind))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown(); server.server_close(); thread.join(5)


class SetupCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(store, "DATA", self.root / "data"); data.start(); self.addCleanup(data.stop)

    def run_check(self):
        lines = []
        return distribution.check(lines.append), "\n".join(lines)

    def test_the_windows_app_is_told_apart_and_gets_hints_its_reader_can_follow(self):
        self.assertFalse(distribution.packaged())
        self.assertEqual(distribution.how_to_get("example-addon"), "Run python -m pip install example-addon and try again.")
        self.assertEqual(distribution.how_to_get("example-addon", newer=True), "Run python -m pip install --upgrade example-addon and try again.")
        # The Windows app: the program in "app", and the Python that runs it in "runtime" beside that folder.
        app = (self.root / "MarkZeroPDF" / "app").resolve()
        with patch.object(store, "HOME", app), patch.object(distribution.sys, "executable", str(app.parent / "runtime" / "pythonw.exe")):
            self.assertTrue(distribution.packaged())
            self.assertEqual(distribution.how_to_get("example-addon"),
                             "This build of the MarkZeroPDF app does not include it. Install a version of the app that does.")
            self.assertEqual(distribution.how_to_get("example-addon", newer=True), "Install a newer version of the MarkZeroPDF app.")
            with patch.object(distribution, "ADDONS", [("no_such_module_here", "example-addon", "Example features")]):
                self.assertEqual(self.run_check(),(0, "Optional: Example features need the example-addon package. "
                                                       "This build of the MarkZeroPDF app does not include it."))
        # A Python in a folder that happens to be called "runtime" somewhere else is not the app.
        with patch.object(distribution.sys, "executable", str(self.root / "runtime" / "python.exe")):
            self.assertFalse(distribution.packaged())

    def test_a_command_run_with_the_windows_apps_python_reads_the_records_the_app_shows(self):
        # A source folder keeps its records inside itself, or where its settings file says.
        with patch.object(store, "SETTINGS", {}):
            self.assertEqual(store.records_folder(), store.HOME / "data")
        elsewhere = Path("C:/Elsewhere") if os.name == "nt" else Path("/elsewhere")      # a full path on this system
        with patch.object(store, "SETTINGS", {"data_directory": str(elsewhere)}):
            self.assertEqual(store.records_folder(), elsewhere)
        # The Windows app never keeps them in its program folder. It follows its launcher: this person's own folder,
        # unless a "data" folder beside MarkZeroPDF.exe makes the copy a portable one.
        home = (self.root / "MarkZeroPDF").resolve()
        own = self.root / "own"
        with patch.object(store, "HOME", home / "app"), patch.object(store.sys, "executable", str(home / "runtime" / "python.exe")), \
                patch.object(store, "SETTINGS", {"data_directory": "ignored"}), patch.dict(os.environ, {"LOCALAPPDATA": str(own)}):
            self.assertEqual(store.records_folder(), own / "MarkZeroPDF" / "workspace")
            (home / "data").mkdir(parents=True)
            self.assertEqual(store.records_folder(), home / "data")
            (home / "data").rmdir()
            (home / "data").write_text("a file with that name is not a folder of records")
            self.assertEqual(store.records_folder(), own / "MarkZeroPDF" / "workspace")

    def test_check_passes_here_and_names_what_is_missing(self):
        with patch.object(distribution, "ADDONS", []):
            self.assertEqual(self.run_check(), (0, ""))
        self.assertTrue((self.root / "data").is_dir())
        # An add-on that is not installed is mentioned with the command that adds it, and nothing is held up.
        with patch.object(distribution, "ADDONS", [("no_such_module_here", "example-addon", "Example features")]):
            code, text = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(text, "Optional: Example features need the example-addon package. "
                               "To add it, run:  python -m pip install example-addon")
        self.assertEqual(distribution.OPTIONAL, {"anthropic", "websockets"})
        self.assertFalse(distribution.OPTIONAL & {package.lower() for _, package, _ in distribution.PACKAGES})
        real = distribution.importlib.import_module
        def without(*names):
            def load(name):
                if name in names: raise ImportError(name)
                return real(name)
            return patch.object(distribution.importlib, "import_module", side_effect=load)
        with without("openpyxl", "jwt"):
            code, text = self.run_check()
        self.assertEqual(code, 3); self.assertIn("openpyxl", text); self.assertIn("PyJWT", text); self.assertNotIn("PyMuPDF", text)
        with patch.object(distribution, "MIN_PDF", (99, 0)):
            code, text = self.run_check()
        self.assertEqual(code, 3); self.assertIn("PyMuPDF 99.0 or newer", text)
        with patch.object(distribution, "MIN_PYTHON", (99, 0)):
            code, text = self.run_check()
        self.assertEqual(code, 4); self.assertIn("needs Python 99.0", text)
        blocked = self.root / "file-not-folder"; blocked.write_text("x")
        with patch.object(store, "DATA", blocked / "data"):
            code, text = self.run_check()
        self.assertEqual(code, 4); self.assertIn("cannot save files", text)

    def test_shareable_copy_holds_the_program_and_no_review_data(self):
        store.initialize()
        store.execute("project_create", dict(id="SECRET", name="Private project"), "dashboard", "Reviewer")
        made = distribution.package("9.9", self.root / "copy.zip")
        self.assertEqual(made["package"], str((self.root / "copy.zip").resolve()))
        with zipfile.ZipFile(self.root / "copy.zip") as archive:
            names = archive.namelist()
            self.assertIsNone(archive.testzip())
            everything = b"".join(archive.read(n) for n in names if n.endswith((".py", ".md", ".txt", ".cmd", ".json")))
        for needed in ("qc.py", "store.py", "markups.py", "markup_draw.py", "markup_pdf.py", "distribution.py", "requirements.txt", "README.md", "GUIDE.md",
                       "LICENSE", "THIRD_PARTY_NOTICES.md", "claude_models.py", "elevenlabs_voice.py", "decisions.py", "Start MarkZeroPDF.cmd", "web/index.html", "web/markups.js", "web/markups.css", "web/vendor/pdf.min.mjs"):
            self.assertIn("MarkZeroPDF/" + needed, names)
        starters = (".cmd", ".bat", ".exe", ".ps1", ".vbs", ".lnk")
        self.assertEqual([n for n in names if n.lower().endswith(starters)], ["MarkZeroPDF/Start MarkZeroPDF.cmd"],
                         "a teammate finds exactly one thing to double-click")
        self.assertEqual(sorted(p.name for p in store.HOME.iterdir() if p.suffix.lower() in starters), ["Start MarkZeroPDF.cmd"],
                         "and so does the person who works in this folder")
        self.assertTrue(all(n.startswith("MarkZeroPDF/") for n in names))
        self.assertFalse([n for n in names if "/data/" in n or n.endswith((".sqlite3", ".pyc", "instance.json")) or "/tests/" in n or "/test_" in n])
        self.assertNotIn(b"Private project", everything)
        self.assertEqual(made["files"], len(names))
        with self.assertRaises(Problem) as again: distribution.package("9.9", self.root / "copy.zip")
        self.assertIn("already exists", str(again.exception))
        with self.assertRaises(Problem): distribution.package("9.9", self.root / "copy.tar")
        with self.assertRaises(Problem): distribution.package("9.9", self.root / "missing" / "copy.zip")
        self.assertEqual([p.name for p in self.root.glob("*.part")], [], "no half-written archive is left behind")
        # The copy starts by itself: its launcher uses Windows line endings and plain characters.
        raw = (store.HOME / "Start MarkZeroPDF.cmd").read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n")); self.assertTrue(raw.isascii())
        # Inside the Windows app it hands over to the app before it looks for a Python or touches the folder.
        lines = raw.decode("ascii").splitlines()
        handover = lines.index('if exist "..\\MarkZeroPDF.exe" if exist "..\\runtime\\pythonw.exe" (')
        self.assertEqual(lines[handover + 1:handover + 4], ['  start "" "..\\MarkZeroPDF.exe"', "  exit /b 0", ")"])
        self.assertLess(lines.index('cd /d "%~dp0"'), handover)
        before = [line for line in lines[:handover] if not line.startswith("rem ")]
        self.assertFalse([line for line in before if "python" in line.lower() or "qc.py" in line or line.startswith("call ")])

    def test_a_copy_saved_without_a_name_never_fails_or_replaces_an_earlier_one(self):
        home = self.root / "somewhere" / "MarkZeroPDF"; (home / "web").mkdir(parents=True)
        (home / "qc.py").write_text("# the program"); (home / "web" / "index.html").write_text("<!doctype html>")
        with patch.object(store, "HOME", home), patch.object(store, "ASSETS", home / "web"):
            made = [Path(distribution.package("9.9")["package"]) for _ in range(3)]
            self.assertEqual([p.name for p in made], ["MarkZeroPDF 9.9.zip", "MarkZeroPDF 9.9 (2).zip", "MarkZeroPDF 9.9 (3).zip"])
            self.assertEqual({p.parent for p in made}, {home.parent.resolve()}, "saved beside the program folder")
            first = made[0].read_bytes()
            made[1].unlink()
            self.assertEqual(Path(distribution.package("9.9")["package"]).name, "MarkZeroPDF 9.9 (2).zip", "the first free name is used")
            self.assertEqual(made[0].read_bytes(), first, "an earlier copy is left alone")
            (home / "qc.py").unlink()
            with self.assertRaises(Problem) as incomplete: distribution.package("9.9")
            self.assertIn("incomplete", str(incomplete.exception))
        self.assertEqual([p.name for p in home.parent.glob("*.part")], [])

    def test_the_running_app_hands_out_its_own_shareable_copy(self):
        store.initialize()
        store.execute("project_create", dict(id="SECRET", name="Private project"), "dashboard", "Reviewer")
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        before = sorted(p.name for p in store.HOME.parent.iterdir())
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/program-copy", timeout=60) as reply:
            kind, named, raw = reply.headers["Content-Type"], reply.headers["Content-Disposition"], reply.read()
        self.assertEqual(kind, "application/zip")
        self.assertEqual(named, "attachment; filename*=UTF-8''" + urllib.parse.quote(f"MarkZeroPDF {qc.VERSION}.zip"))
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            self.assertIsNone(archive.testzip())
            everything = b"".join(archive.read(n) for n in names if n.endswith((".py", ".md", ".txt", ".cmd", ".json")))
        self.assertIn("MarkZeroPDF/qc.py", names); self.assertIn("MarkZeroPDF/Start MarkZeroPDF.cmd", names); self.assertIn("MarkZeroPDF/web/index.html", names)
        self.assertFalse([n for n in names if "/data/" in n or n.endswith((".sqlite3", "instance.json")) or "/test_" in n])
        self.assertNotIn(b"Private project", everything)
        self.assertEqual(sorted(p.name for p in store.HOME.parent.iterdir()), before, "a download writes nothing on this computer")
        # The Workspace dialog offers it, so nobody needs a second command file.
        self.assertIn('href="/program-copy" download', (store.ASSETS / "app.js").read_text(encoding="utf-8"))

    def test_services_on_this_computer_bypass_an_office_proxy(self):
        for url in ("http://127.0.0.1:11434/v1", "http://localhost:1234/v1", "http://[::1]:8744", "http://127.8.8.8/", "http://app.localhost:3000"):
            self.assertTrue(inference.on_this_computer(url), url)
        for url in ("https://api.openai.com/v1", "http://10.0.0.5:11434/v1", "http://localhost.example.com/", "http://192.168.1.20:1234"):
            self.assertFalse(inference.on_this_computer(url), url)
        with serving(b'{"ok":true}') as port:
            url = f"http://127.0.0.1:{port}/health"
            with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}):
                # A fresh default opener shows what the proxy setting does, without touching the shared one.
                with self.assertRaises(OSError): urllib.request.build_opener().open(url, timeout=5)
                with inference.opener(url).open(url, timeout=5) as reply:
                    self.assertEqual(json.load(reply), {"ok": True})
        self.assertFalse(any(isinstance(h, urllib.request.ProxyHandler) and not getattr(h, "proxies", True)
                             for h in inference.opener("https://api.openai.com/v1").handlers), "remote services keep the office proxy")

    def start(self, port, *extra):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["qc.py", "serve", "--port", str(port), *extra]), patch("sys.stdout", out), patch("sys.stderr", err), \
                patch.object(qc.webbrowser, "open") as browser:
            try: qc.main(); failure = ""
            except Problem as exc: failure = str(exc)
        return failure, out.getvalue(), browser

    def test_starting_twice_reuses_the_running_copy_and_explains_a_taken_port(self):
        store.initialize()
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/health", timeout=5) as reply:
            health = json.load(reply)
        self.assertEqual((health["service"], health["version"], health["instance"]), ("markzeropdf", qc.VERSION, qc.instance_id()))
        failure, said, browser = self.start(server.server_port, "--open")
        self.assertEqual(failure, ""); self.assertIn("already running", said); browser.assert_called_once()
        failure, said, browser = self.start(server.server_port)
        self.assertEqual(failure, ""); browser.assert_not_called()
        other = json.dumps(dict(service="markzeropdf", version="1.15")).encode()
        with serving(other) as port:
            failure, _, browser = self.start(port, "--open")
            self.assertIn("Another copy of MarkZeroPDF (version 1.15)", failure); self.assertIn(f"such as {port + 1}", failure); browser.assert_not_called()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0)); blocker.listen(1)
            failure, _, _ = self.start(blocker.getsockname()[1])
            self.assertIn("used by another program", failure)

    def test_missing_optional_pieces_give_instructions_instead_of_crashes(self):
        with patch.object(dictation, "location", return_value=self.root / "no-speech"):
            self.assertFalse(dictation.installed())
            with self.assertRaises(Problem) as missing: dictation.transcribe({"audio": "", "partial": True})
            self.assertEqual(missing.exception.status, 424); self.assertIn("install_speech.py", str(missing.exception))
        with patch.object(openai_voice, "connect", None):
            with self.assertRaises(Problem) as playback: openai_voice.synthesize("key", "Read this.")
            self.assertEqual(playback.exception.status, 422); self.assertIn("websockets", str(playback.exception))
        with patch.dict(sys.modules, {"win32crypt": None}):
            with self.assertRaises(Problem) as protect: chatgpt_account.data_protection()
            self.assertIn("pywin32", str(protect.exception))
            if os.name == "nt":
                account = chatgpt_account.Account(self.root / "profile.bin")
                with self.assertRaises(Problem): account.save({"profiles": {}, "selected": "", "host": "urn:uuid:x"})
                self.assertFalse((self.root / "profile.bin").exists())

    def test_a_second_computer_cannot_open_a_workspace_that_is_in_use(self):
        data = self.root / "shared"; data.mkdir()
        now = [1_000_000.0]
        clock = lambda: now[0]
        release = workspace_lock.claim(data, computer="DESK-A", clock=clock)
        marker = workspace_lock.holder(data)
        self.assertEqual((marker["computer"], marker["seen"]), ("DESK-A", now[0]))
        with self.assertRaises(Problem) as busy: workspace_lock.claim(data, computer="LAPTOP-B", clock=clock)
        self.assertIn("open on DESK-A", str(busy.exception)); self.assertIn("three minutes", str(busy.exception))
        self.assertEqual(workspace_lock.holder(data)["computer"], "DESK-A", "a refused start leaves the marker alone")
        workspace_lock.claim(data, computer="DESK-A", clock=clock)()        # the same computer may restart at once
        self.assertIsNone(workspace_lock.holder(data))
        release()                                                           # releasing twice, or after another claim, is harmless
        # A computer that stopped without cleaning up is ignored once its marker is stale.
        workspace_lock.claim(data, computer="DESK-A", clock=clock)
        now[0] += workspace_lock.FRESH + 1
        workspace_lock.claim(data, computer="LAPTOP-B", clock=clock)()
        (data / workspace_lock.MARKER).write_text("{not json")
        workspace_lock.claim(data, computer="LAPTOP-B", clock=clock)()
        self.assertEqual([p.name for p in data.iterdir()], [], "markers and their temporary files are cleaned up")
        with patch.object(workspace_lock, "BEAT", .05):
            release = workspace_lock.claim(data, computer="DESK-A")
            first = workspace_lock.holder(data)["seen"]
            for _ in range(100):
                if workspace_lock.holder(data) and workspace_lock.holder(data)["seen"] > first: break
                threading.Event().wait(.02)
            self.assertGreater(workspace_lock.holder(data)["seen"], first, "the marker stays fresh while the service runs")
            release()
        self.assertIsNone(workspace_lock.holder(data))

    def test_speech_installer_verifies_each_download(self):
        payload = os.urandom(300_000)
        with serving(payload, "application/octet-stream") as port, patch("sys.stdout", io.StringIO()) as shown:
            good = self.root / "model.bin"
            install_speech.download(f"http://127.0.0.1:{port}/model.bin", good, hashlib.sha256(payload).hexdigest())
            self.assertEqual(good.read_bytes(), payload); self.assertIn("model.bin", shown.getvalue())
            with self.assertRaises(ValueError): install_speech.download(f"http://127.0.0.1:{port}/model.bin", self.root / "bad.bin", "0" * 64)

    def test_the_app_can_run_the_speech_installation_itself(self):
        started, release = threading.Event(), threading.Event()
        def slow(report):
            report("  model.bin: 10 MB of 200 MB")
            started.set(); release.wait(5)
        def reset():
            with install_speech.JOB_LOCK: install_speech.JOB.update(state="idle", message="")
        self.addCleanup(reset); self.addCleanup(release.set)
        self.assertEqual(install_speech.operation("voice_install_status"), {"state": "idle", "message": ""})
        with patch.object(install_speech, "install", side_effect=slow) as ran:
            self.assertEqual(install_speech.operation("voice_install")["state"], "running")
            self.assertTrue(started.wait(5))
            # A second click joins the download that is already running, and progress is there to read.
            self.assertEqual(install_speech.operation("voice_install"), {"state": "running", "message": "model.bin: 10 MB of 200 MB"})
            release.set()
            for _ in range(200):
                if install_speech.status()["state"] != "running": break
                time.sleep(.02)
            self.assertEqual(ran.call_count, 1)
        self.assertEqual(install_speech.status(), {"state": "done", "message": "Speech recognition is installed on this computer."})
        with patch.object(install_speech, "install", side_effect=OSError("no route to host")):
            install_speech.operation("voice_install")
            for _ in range(200):
                if install_speech.status()["state"] != "running": break
                time.sleep(.02)
        failed = install_speech.status()
        self.assertEqual(failed["state"], "failed"); self.assertIn("no route to host", failed["message"]); self.assertIn("try again", failed["message"])
        self.assertTrue(install_speech.PRIVATE <= {"voice_install", "voice_install_status"}); self.assertFalse(install_speech.PRIVATE & set(qc.OPS))

    def test_the_android_app_offers_speech_services_instead_of_speech_on_the_device(self):
        engine = self.root / "speech"; engine.mkdir()
        for name in ("whisper-cli.exe", install_speech.MODEL, install_speech.VAD): (engine / name).write_bytes(b"")
        with patch.object(dictation, "location", return_value=engine):
            self.assertTrue(dictation.supported()); self.assertTrue(dictation.installed())
            with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(install_speech, "install", side_effect=AssertionError("no download")):
                self.assertFalse(dictation.supported()); self.assertFalse(dictation.installed(), "a Windows engine is no engine here")
                with self.assertRaises(Problem) as refused:
                    dictation.transcribe({"audio": ""})
                self.assertEqual(refused.exception.status, 424); self.assertIn("not available in the Android app", str(refused.exception))
                self.assertIn("OpenAI, ElevenLabs", str(refused.exception))
                job = install_speech.operation("voice_install")
                self.assertEqual(job["state"], "failed"); self.assertIn("Android app", job["message"])
                info = openai_voice.with_readiness({"selection": {}})
                self.assertEqual((info["local_supported"], info["selection"]["local_ready"], info["selection"]["local_supported"]), (False, False, False))
                self.assertIn("Connections, Voice", info["local_note"])
                self.assertIn("Install a version of the app", distribution.how_to_get("anthropic"), "no pip advice on a phone")
            info = openai_voice.with_readiness({"selection": {}})
            self.assertNotIn("local_supported", info); self.assertTrue(info["selection"]["local_ready"])


if __name__ == "__main__":
    unittest.main()
