"""New versions: the check, the download, and the update of a copy run from source. A local server stands in for
GitHub, so nothing here needs an internet connection."""
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import zipfile

import distribution
import qc
import store
import updates
from store import Problem


class GitHub(http.server.BaseHTTPRequestHandler):
    """Answers /repos/<repo>/releases/latest with the release it was given, and /files/<name> with that file."""
    release, files, asked = {}, {}, []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).asked.append(self.path)
        if self.path == "/repos/eliautobot/markzeropdf/releases/latest":
            body, kind = json.dumps(type(self).release).encode(), "application/json"
        elif self.path.startswith("/files/") and self.path[7:] in type(self).files:
            body, kind = type(self).files[self.path[7:]], "application/octet-stream"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)


def new_version_zip(version, change=b"", extra_web=None):
    """A program zip like a release's MarkZeroPDF-<version>-source.zip, made from this copy with another version line."""
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as z:
        for path, name in distribution._members():
            data = path.read_bytes()
            if name == "MarkZeroPDF/qc.py":
                data = re.sub(rb'(?m)^VERSION="[0-9.]+"', ('VERSION="' + version + '"').encode(), data)
            if name == "MarkZeroPDF/README.md":
                data += change
            z.writestr(name, data)
        for name, data in (extra_web or {}).items():
            z.writestr("MarkZeroPDF/web/" + name, data)
    return held.getvalue()


class UpdatesCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(store, "DATA", self.root / "data"); data.start(); self.addCleanup(data.stop)
        store.initialize()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        env = patch.dict(os.environ, {"MARKZERO_UPDATE_API": self.base, "MARKZERO_UPDATE_REPO": "eliautobot/markzeropdf"})
        env.start(); self.addCleanup(env.stop)
        os.environ.pop("MARKZERO_UPDATE_CHECK", None); os.environ.pop(updates.RESTART_CODE_ENV, None)
        version = patch.object(qc, "VERSION", "0.0.1"); version.start(); self.addCleanup(version.stop)
        updates._answer.update(at=0.0, value=None, forced=0.0); updates._job.clear(); updates._job["state"] = "idle"
        GitHub.files, GitHub.asked = {}, []
        self.publish("0.0.2")

    def asset(self, name, data, digest=True):
        GitHub.files[name] = data
        return {"name": name, "size": len(data), "browser_download_url": self.base + "/files/" + name,
                **({"digest": "sha256:" + hashlib.sha256(data).hexdigest()} if digest else {})}

    def publish(self, version, assets=None, **more):
        assets = assets if assets is not None else [self.asset(f"MarkZeroPDF-Setup-{version}.exe", b"MZ setup " + version.encode()),
                                                    self.asset(f"MarkZeroPDF-{version}-source.zip", new_version_zip(version)),
                                                    self.asset(f"MarkZeroPDF-{version}-portable.zip", b"portable")]
        GitHub.release = {"tag_name": "v" + version, "name": "MarkZeroPDF " + version, "draft": False, "prerelease": False,
                          "html_url": f"https://github.com/eliautobot/markzeropdf/releases/tag/v{version}", "body": "## New\n- Updates in the app",
                          "published_at": "2026-12-11T00:00:00Z", "assets": assets, **more}
        updates._answer.update(at=0.0, value=None, forced=0.0)

    def wait(self, *states):
        for _ in range(200):
            if updates._job.get("state") in states: return dict(updates._job)
            time.sleep(.05)
        self.fail("still " + str(updates._job))

    # ---- the check --------------------------------------------------------------------------------------------------
    def test_versions_compare_as_numbers(self):
        self.assertTrue(updates.newer("0.0.10", "0.0.9")); self.assertTrue(updates.newer("v1.0.0", "0.9.9"))
        self.assertFalse(updates.newer("0.0.1", "0.0.1")); self.assertFalse(updates.newer("0.1", "0.0.1")); self.assertFalse(updates.newer("x", "0.0.1"))

    def test_only_published_releases_with_a_version_are_offered(self):
        self.assertIsNone(updates.release_from({"tag_name": "v0.0.2", "draft": True}))
        self.assertIsNone(updates.release_from({"tag_name": "v0.0.2", "prerelease": True}))
        self.assertIsNone(updates.release_from({"tag_name": "nightly"}))
        found = updates.release_from({"tag_name": "v0.0.2", "assets": [
            {"name": "a.exe", "size": 3, "browser_download_url": "https://example.com/a.exe", "digest": "sha256:" + "A" * 64},
            {"name": "b.exe", "size": 3, "browser_download_url": "http://example.com/b.exe"}]})
        self.assertEqual(found["version"], "0.0.2")
        self.assertEqual([a["name"] for a in found["assets"]], ["a.exe"])        # never a file over plain http
        self.assertEqual(found["assets"][0]["sha256"], "a" * 64)

    def test_a_newer_release_is_offered_and_github_is_asked_rarely(self):
        with patch.object(updates, "kind", return_value="source"):
            first = updates.status()
            self.assertTrue(first["enabled"]); self.assertTrue(first["newer"]); self.assertEqual(first["latest"], "0.0.2")
            self.assertTrue(first["canUpdate"]); self.assertEqual(first["file"]["name"], "MarkZeroPDF-0.0.2-source.zip")
            self.assertIn("Updates in the app", first["notes"])
            updates.status()
            self.assertEqual(sum(p.endswith("/latest") for p in GitHub.asked), 1)          # kept for 12 hours
            updates.status(refresh=True)
            self.assertEqual(sum(p.endswith("/latest") for p in GitHub.asked), 2)          # Check now
            self.assertTrue(updates.status(refresh=True)["limited"])                        # but not more than once a minute
            self.assertEqual(sum(p.endswith("/latest") for p in GitHub.asked), 2)

    def test_the_same_version_is_not_an_update(self):
        self.publish("0.0.1")
        self.assertFalse(updates.status()["newer"])

    def test_the_check_can_be_turned_off_for_the_computer_or_the_workspace(self):
        with patch.dict(os.environ, {"MARKZERO_UPDATE_CHECK": "0"}):
            answer = updates.status()
            self.assertEqual((answer["enabled"], answer["disabledBy"], answer["newer"]), (False, "env", False))
        updates.operation("update_settings", {"check": False})
        self.assertEqual(updates.status()["disabledBy"], "setting")
        self.assertEqual(GitHub.asked, [])
        self.assertTrue(updates.operation("update_settings", {"check": True})["newer"])
        with self.assertRaises(Problem): updates.operation("update_settings", {"check": "yes"})

    def test_a_failed_check_is_reported_and_not_repeated_at_once(self):
        with patch.dict(os.environ, {"MARKZERO_UPDATE_REPO": "eliautobot/missing"}):
            answer = updates.status()
            self.assertIn("GitHub did not answer", answer["error"]); self.assertFalse(answer["newer"])
            updates.status()
            self.assertEqual(len(GitHub.asked), 1)

    def test_what_each_kind_of_copy_can_do(self):
        for how, can, text in (("setup", True, ""), ("source", True, ""), ("portable", False, "by hand"), ("git", False, "git pull")):
            with patch.object(updates, "kind", return_value=how):
                answer = updates.status()
                self.assertEqual(answer["canUpdate"], can, how); self.assertIn(text, answer["manual"])
        # A release without a checksum for the file is never installed.
        self.publish("0.0.3", [self.asset("MarkZeroPDF-Setup-0.0.3.exe", b"setup", digest=False)])
        with patch.object(updates, "kind", return_value="setup"):
            self.assertFalse(updates.status()["canUpdate"])

    def test_checksums_can_come_from_a_sha256sums_file(self):
        setup = b"the setup"
        sums = (hashlib.sha256(setup).hexdigest() + "  MarkZeroPDF-Setup-0.0.3.exe\n").encode()
        self.publish("0.0.3", [self.asset("MarkZeroPDF-Setup-0.0.3.exe", setup, digest=False), self.asset("SHA256SUMS", sums, digest=False)])
        with patch.object(updates, "kind", return_value="setup"):
            self.assertTrue(updates.status()["canUpdate"])

    def test_the_kind_of_this_copy(self):
        home = self.root / "MarkZeroPDF"; (home / "app").mkdir(parents=True); (home / "app" / "qc.py").write_text("")
        with patch.object(store, "packaged", return_value=True):
            self.assertEqual(updates.kind(home / "app"), "portable")
            (home / "MarkZeroPDF.exe").write_text(""); (home / "Uninstall.exe").write_text("")
            self.assertEqual(updates.kind(home / "app"), "setup")
        with patch.object(store, "packaged", return_value=False):
            self.assertEqual(updates.kind(home / "app"), "source")
            (home / "app" / ".git").mkdir()
            self.assertEqual(updates.kind(home / "app"), "git")

    # ---- the Android app -------------------------------------------------------------------------------------------------
    class Installer:
        """Stands in for the Android app's bridge to Android's installer."""
        def __init__(self, allowed=True):
            self.may, self.handed = allowed, []
        def allowed(self): return self.may
        def install(self, path, version): self.handed.append((path, version, Path(path).read_bytes()))

    def publish_android(self, version, apk=b"PK android app", digest=True, sums=False):
        files = [self.asset(f"MarkZeroPDF-Setup-{version}.exe", b"MZ setup"), self.asset(f"MarkZeroPDF-{version}-source.zip", new_version_zip(version)),
                 self.asset(f"MarkZeroPDF-{version}-android.apk", apk, digest=digest)]
        if sums:
            files.append(self.asset("SHA256SUMS", (hashlib.sha256(apk).hexdigest() + f" *MarkZeroPDF-{version}-android.apk\n").encode(), digest=False))
        self.publish(version, files)

    def test_the_android_app_says_what_it_is_and_nothing_is_guessed(self):
        home = self.root / "MarkZeroPDF"; home.mkdir(); (home / "qc.py").write_text("")
        for value, expected in (("android", "android"), (" Android ", "android"), ("", "source"), ("linux", "source")):
            with patch.dict(os.environ, {store.PLATFORM_ENV: value}), patch.object(store, "packaged", return_value=False):
                self.assertEqual(updates.kind(home), expected, value)
                self.assertEqual(store.android(), expected == "android")
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(store, "packaged", return_value=True):
            self.assertEqual(updates.kind(home), "android", "the app's own word wins over every other sign")
        self.assertEqual(updates.asset_names("1.2.3")["android"], "MarkZeroPDF-1.2.3-android.apk")

    def test_the_android_app_is_offered_the_apk_of_the_release(self):
        self.publish_android("0.0.2")
        installer = self.Installer(allowed=False)
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(updates, "host_installer", installer):
            answer = updates.status()
            self.assertEqual((answer["kind"], answer["canUpdate"], answer["file"]["name"]), ("android", True, "MarkZeroPDF-0.0.2-android.apk"))
            self.assertFalse(answer["installAllowed"], "the dashboard explains Android's permission before the download")
            installer.may = True
            self.assertTrue(updates.status()["installAllowed"])
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(updates, "host_installer", None):
            answer = updates.status()
            self.assertFalse(answer["canUpdate"], "without the app's installer there is no Update now"); self.assertTrue(answer["manual"])
            self.assertNotIn("installAllowed", answer)
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(updates, "host_installer", installer):
            self.publish("0.0.3")                         # a release without an APK
            answer = updates.status()
            self.assertTrue(answer["newer"]); self.assertFalse(answer["canUpdate"]); self.assertIsNone(answer["file"])
            self.assertIn("release page", answer["manual"])
            self.publish_android("0.0.3", digest=False)    # an APK without a checksum is never installed
            self.assertFalse(updates.status()["canUpdate"])
            self.publish_android("0.0.3", digest=False, sums=True)
            self.assertTrue(updates.status()["canUpdate"], "the checksum may come from SHA256SUMS")

    def test_update_now_on_android_hands_the_checked_apk_to_androids_installer(self):
        apk = b"PK\x03\x04 the new app" * 100
        self.publish_android("0.0.2", apk)
        installer, restarted = self.Installer(), []
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(updates, "host_installer", installer), \
                patch.object(updates, "restart", lambda: restarted.append(1)), patch.object(updates, "relaunch", side_effect=AssertionError("never on Android")):
            updates.download(); self.assertEqual(self.wait("ready", "error")["state"], "ready")
            job = updates.install()
            self.assertEqual((job["state"], job["version"], job["kind"], job["file"]), ("restarting", "0.0.2", "android", "MarkZeroPDF-0.0.2-android.apk"))
            [(path, version, handed)] = installer.handed
            self.assertEqual((Path(path), version, handed), (store.DATA / "updates" / "0.0.2" / "MarkZeroPDF-0.0.2-android.apk", "0.0.2", apk))
            self.assertEqual(restarted, [], "Android replaces the app; the service does not restart itself")
            # The person closed Android's installer without updating: Update now goes straight back to it.
            job = updates.installer_returned(False)
            self.assertEqual((job["state"], job["version"]), ("ready", "0.0.2")); self.assertIn("not installed", job["note"])
            self.assertEqual(updates.installer_returned(False)["state"], "ready", "said twice, nothing changes")
            updates.install()
            self.assertEqual(len(installer.handed), 2)
            # A file changed after the check is not handed over.
            updates.installer_returned(False)
            Path(path).write_bytes(b"tampered")
            with self.assertRaises(Problem): updates.install()
            self.assertEqual(len(installer.handed), 2)
        # Once the new version runs, its download is removed.
        updates.tidy("0.0.2")
        self.assertFalse((store.DATA / "updates" / "0.0.2").exists())

    def test_androids_installer_failing_to_start_is_a_plain_message(self):
        self.publish_android("0.0.2")
        class Broken(self.Installer):
            def install(self, path, version): raise Problem("Android's installer could not be opened.", 409)
        with patch.dict(os.environ, {store.PLATFORM_ENV: "android"}), patch.object(updates, "host_installer", Broken()):
            updates.download(); self.wait("ready")
            with self.assertRaises(Problem): updates.install()
            self.assertEqual(updates._job["state"], "error"); self.assertIn("could not be opened", updates._job["error"])

    # ---- the download ------------------------------------------------------------------------------------------------
    def test_the_download_is_checked_before_it_counts(self):
        with patch.object(updates, "kind", return_value="setup"):
            updates.download(); job = self.wait("ready", "error")
            self.assertEqual(job["state"], "ready", job)
            target = store.DATA / "updates" / "0.0.2" / "MarkZeroPDF-Setup-0.0.2.exe"
            self.assertEqual(target.read_bytes(), b"MZ setup 0.0.2")
            # A file that is not the published one is deleted and never used.
            GitHub.files["MarkZeroPDF-Setup-0.0.2.exe"] = b"MZ setup 0.0.X"; target.unlink()
            updates._job.update(state="idle"); updates.download(); job = self.wait("ready", "error")
            self.assertEqual(job["state"], "error"); self.assertIn("checksum", job["error"])
            self.assertEqual(list((store.DATA / "updates" / "0.0.2").iterdir()), [])
            with self.assertRaises(Problem): updates.install()

    def test_nothing_downloads_without_a_newer_version(self):
        self.publish("0.0.1")
        with patch.object(updates, "kind", return_value="setup"), self.assertRaises(Problem):
            updates.download()
        with patch.object(updates, "kind", return_value="portable"), self.assertRaises(Problem):
            self.publish("0.0.2"); updates.download()

    # ---- the update of a copy run from source --------------------------------------------------------------------------
    def home_copy(self):
        home = self.root / "copy"
        for path, name in distribution._members():
            dest = home / name[len("MarkZeroPDF/"):]
            dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(path.read_bytes())
        (home / "data").mkdir(); (home / "data" / "keep.txt").write_text("records")
        (home / "instance.json").write_text('{"port": 8800}')
        (home / "notes-of-mine.txt").write_text("mine")
        return home

    def test_a_source_copy_is_replaced_and_its_records_stay(self):
        home = self.home_copy()
        archive = self.root / "new.zip"; archive.write_bytes(new_version_zip("0.0.2", b"\nNew in 0.0.2.\n", {"added.css": b"/* new */"}))
        done = updates.apply_source(archive, "0.0.2", home)
        self.assertTrue(done["restart"])
        self.assertIn('VERSION="0.0.2"', (home / "qc.py").read_text())
        self.assertTrue((home / "README.md").read_text().endswith("New in 0.0.2.\n"))
        self.assertEqual((home / "web" / "added.css").read_text(), "/* new */")
        self.assertEqual((home / "data" / "keep.txt").read_text(), "records")
        self.assertEqual((home / "instance.json").read_text(), '{"port": 8800}')
        self.assertEqual((home / "notes-of-mine.txt").read_text(), "mine")
        with zipfile.ZipFile(done["backup"]) as old:
            self.assertEqual(old.read("qc.py"), (Path(qc.__file__).read_bytes()))     # the old program can be put back by hand
        self.assertFalse(any(p.name.endswith(".updating") for p in home.rglob("*")))

    def test_bad_update_zips_change_nothing(self):
        home = self.home_copy(); before = (home / "qc.py").read_bytes()
        cases = {"wrong version": new_version_zip("0.0.3"), "incomplete": b""}
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as z:
            z.writestr("MarkZeroPDF/qc.py", 'VERSION="0.0.2"\n'); z.writestr("MarkZeroPDF/web/index.html", "x"); z.writestr("MarkZeroPDF/web/../../evil.py", "x")
        cases["outside the folder"] = held.getvalue()
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as z: z.writestr("MarkZeroPDF/qc.py", 'VERSION="0.0.2"\n')
        cases["incomplete"] = held.getvalue()
        for label, data in cases.items():
            archive = self.root / "bad.zip"; archive.write_bytes(data)
            with self.assertRaises(Problem, msg=label): updates.apply_source(archive, "0.0.2", home)
            self.assertEqual((home / "qc.py").read_bytes(), before, label)
        self.assertFalse((home.parent / "evil.py").exists())

    def test_the_running_start_script_is_not_changed_under_it(self):
        home = self.home_copy()
        held = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(new_version_zip("0.0.2"))) as src, zipfile.ZipFile(held, "w") as z:
            for name in src.namelist():
                data = src.read(name)
                z.writestr(name, data + b"rem changed\r\n" if name.endswith(".cmd") else data)
        archive = self.root / "new.zip"; archive.write_bytes(held.getvalue())
        before = (home / "Start MarkZeroPDF.cmd").read_bytes()
        with patch.dict(os.environ, {updates.RESTART_CODE_ENV: "75"}):
            updates.apply_source(archive, "0.0.2", home)
        self.assertEqual((home / "Start MarkZeroPDF.cmd").read_bytes(), before)
        self.assertTrue((home / "Start MarkZeroPDF.cmd.next").read_bytes().endswith(b"rem changed\r\n"))

    def test_update_now_for_a_source_copy_from_click_to_restart(self):
        home = self.home_copy(); restarted = []
        with patch.object(updates, "kind", return_value="source"), patch.object(store, "HOME", home), patch.object(updates, "restart", lambda: restarted.append(1)):
            updates.download(); self.assertEqual(self.wait("ready", "error")["state"], "ready")
            job = updates.install()
        self.assertEqual((job["state"], job["version"], job["kind"]), ("restarting", "0.0.2", "source"))
        self.assertEqual(restarted, [1])
        self.assertIn('VERSION="0.0.2"', (home / "qc.py").read_text())

    def test_the_windows_app_hands_over_to_setup_outside_the_launchers_job(self):
        started = []
        with patch.object(updates, "kind", return_value="setup"), patch.object(updates.os, "name", "nt"), \
                patch.object(updates.subprocess, "Popen", lambda command, **kw: started.append((command, kw))), \
                patch.dict(os.environ, {"MARKZERO_DATA": "x", "MARKZERO_PORT": "1"}):
            updates.download(); self.wait("ready")
            job = updates.install()
        self.assertEqual(job["state"], "restarting")
        command, options = started[0]
        self.assertTrue(command[0].endswith("MarkZeroPDF-Setup-0.0.2.exe"))
        self.assertEqual(command[1:], ["/update", "/dir", str(store.HOME.parent)])
        self.assertTrue(options["creationflags"] & updates.BREAKAWAY)
        self.assertFalse(any(k.startswith("MARKZERO_") for k in options["env"]))

    def test_downloads_of_reached_versions_are_removed(self):
        folder = store.DATA / "updates"
        for name in ("0.0.1", "0.0.2", "0.0.3"):
            (folder / name).mkdir(parents=True); (folder / name / "setup.exe").write_bytes(b"x")
        for n in range(5):
            (folder / f"program-before-2026120{n}-000000.zip").write_bytes(b"zip")
        updates.tidy("0.0.2")
        self.assertEqual(sorted(p.name for p in folder.iterdir() if p.is_dir()), ["0.0.3"])
        self.assertEqual(sorted(p.name for p in folder.glob("*.zip")), [f"program-before-2026120{n}-000000.zip" for n in (2, 3, 4)])

    # ---- only the dashboard ------------------------------------------------------------------------------------------
    def test_updates_are_controlled_from_the_dashboard_only(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start(); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/api/update_status"
        def post(origin):
            headers = {"Content-Type": "application/json", **({"Origin": origin} if origin else {})}
            try:
                with urllib.request.urlopen(urllib.request.Request(url, b"{}", headers)) as r: return r.status, json.load(r)
            except urllib.error.HTTPError as e: return e.code, json.load(e)
        self.assertEqual(post(None)[0], 403)                                     # a script or an agent
        self.assertEqual(post("https://example.com")[0], 403)                    # another web page
        status, answer = post(f"http://127.0.0.1:{server.server_port}")         # the dashboard
        self.assertEqual(status, 200); self.assertEqual(answer["latest"], "0.0.2")


if __name__ == "__main__":
    unittest.main()
