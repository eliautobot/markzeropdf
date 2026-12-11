"""New versions of MarkZeroPDF: whether one is out, and getting it.

The service asks GitHub for the latest release of MARKZERO_UPDATE_REPO (default eliautobot/markzeropdf) when the
dashboard opens, at most every 12 hours (after a failed try, an hour). It is a plain request with nothing about this
computer or its records in it. Drafts and prereleases are never offered. MARKZERO_UPDATE_CHECK=0 turns the check off
for the whole computer, and the switch under Workspace, Updates turns it off for this workspace: then nothing is asked.

What "Update now" does depends on the copy (kind()):
  setup     The Windows app installed with Setup. The new Setup is downloaded and run with /update: it closes
            MarkZeroPDF, installs over it, and starts the new version. The records are not touched.
  source    A copy run from its source folder (Start MarkZeroPDF, or python qc.py serve). The release's program zip is
            downloaded, the program files are replaced (the records, instance.json and every other file stay), a backup
            of the old program is kept in the records folder, and the service starts again by itself.
  portable  The portable Windows zip, a Git checkout, or a folder this user cannot change: the notice links to the
            release, to download it by hand (or git pull).
  android   The Android app, which says so itself (MARKZERO_PLATFORM=android). The release's APK is downloaded and handed
            to Android's installer through the app (host_installer), which asks the person to confirm. Android then
            replaces the app and keeps its records; the new version starts again from Android's "App installed" screen.
Nothing downloads or installs without a click in the dashboard, and every file is checked against the size and the
SHA-256 that the release publishes before it is used. A file that does not match is deleted and never run.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import store
from store import Problem

PRIVATE = {"update_status", "update_settings", "update_download", "update_install"}   # browser-only operations
DEFAULT_REPO = "eliautobot/markzeropdf"
DEFAULT_API = "https://api.github.com"
OK_TTL, FAIL_TTL, CHECK_GAP = 12 * 3600, 3600, 60
TIMEOUT = 8
MAX_JSON = 2 * 1024 * 1024
MAX_DOWNLOAD = 400 * 1024 * 1024
RESTART_CODE_ENV = "MARKZERO_RESTART_EXIT"         # set by Start MarkZeroPDF.cmd: exit with it and the script starts again
_OFF = {"0", "false", "no", "off", "disabled"}
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_VERSION_RE = re.compile(r"^\s*[vV]?(\d{1,6})\.(\d{1,6})\.(\d{1,6})\s*$")
_VERSION_LINE = re.compile(r'^VERSION="(\d{1,6}\.\d{1,6}\.\d{1,6})"\s*$', re.M)
# Setup's exit codes (packaging/setup/SetupOptions.cs) and the flags that let Setup outlive the app it replaces.
DETACHED, NEW_GROUP, BREAKAWAY = 0x00000008, 0x00000200, 0x01000000

_lock = threading.RLock()
_answer = {"at": 0.0, "value": None, "forced": 0.0}
_job = {"state": "idle"}
restart = None        # set by the running service: called once the reply that announces a restart has been sent
# Set by an app that installs updates through its platform's own installer (the Android app): an object with
# allowed() -> bool, whether this app may install apps yet, and install(path, version), which hands a checked file over.
host_installer = None


def current_version():
    import qc
    return qc.VERSION


def parse_version(text):
    m = _VERSION_RE.match(str(text or ""))
    return tuple(int(n) for n in m.groups()) if m else None


def newer(a, b):
    """Whether version a is newer than version b (False when either is not x.y.z)."""
    pa, pb = parse_version(a), parse_version(b)
    return bool(pa and pb and pa > pb)


def repo():
    value = os.environ.get("MARKZERO_UPDATE_REPO", DEFAULT_REPO).strip()
    return value if _REPO_RE.match(value) else DEFAULT_REPO


def api_base():
    """GitHub's API, or for tests a server on this computer."""
    value = os.environ.get("MARKZERO_UPDATE_API", DEFAULT_API).rstrip("/")
    return value if _allowed_url(value) else DEFAULT_API


def _allowed_url(url):
    """Downloads come over https; plain http only from this computer (tests)."""
    m = re.match(r"^(https?)://([^/:@]+)(:\d+)?(/|$)", str(url or ""))
    if not m or "@" in str(url).split("/")[2]:
        return False
    return m.group(1) == "https" or m.group(2) in ("127.0.0.1", "localhost")


def kind(home=None):
    """How this copy updates itself: setup, source or portable (see the module notes)."""
    if store.android():
        return "android"
    home = Path(home or store.HOME)
    if store.packaged():
        return "setup" if (home.parent / "Uninstall.exe").is_file() and (home.parent / "MarkZeroPDF.exe").is_file() else "portable"
    if (home / ".git").exists():
        return "git"
    return "source" if os.access(home, os.W_OK) and (home / "qc.py").is_file() else "portable"


# ---- the setting ----------------------------------------------------------------------------------------------------

def env_off():
    return os.environ.get("MARKZERO_UPDATE_CHECK", "").strip().lower() in _OFF


def setting():
    with store.connection() as db:
        row = db.execute("SELECT body FROM settings WHERE key='updates'").fetchone()
    try:
        return {"check": bool(json.loads(row[0]).get("check", True))} if row else {"check": True}
    except (ValueError, AttributeError):
        return {"check": True}


def save_setting(check):
    body = json.dumps({"check": bool(check)})
    with store.connection(write=True) as db:
        db.execute("INSERT INTO settings(key,revision,body) VALUES('updates',1,?) ON CONFLICT(key) DO UPDATE SET revision=revision+1,body=excluded.body", (body,))
    with _lock:
        _answer.update(at=0.0, value=None)
    return setting()


# ---- asking GitHub ---------------------------------------------------------------------------------------------------

class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_url(newurl):
            raise Problem("The download was sent to an address that is not secure.", 502)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, accept="application/octet-stream"):
    if not _allowed_url(url):
        raise Problem("The address of the update is not secure.", 502)
    req = urllib.request.Request(url, headers={"User-Agent": "MarkZeroPDF/" + current_version(), "Accept": accept})
    return urllib.request.build_opener(_HttpsOnly).open(req, timeout=TIMEOUT)


def _get_json(url):
    with _open(url, "application/vnd.github+json") as reply:
        raw = reply.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise Problem("GitHub's answer was too large.", 502)
    return json.loads(raw)


def release_from(data):
    """The parts of GitHub's release JSON that matter, or None when it is not a release to offer."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    version = parse_version(data.get("tag_name"))
    if not version:
        return None
    version = ".".join(map(str, version))
    url = data.get("html_url") if isinstance(data.get("html_url"), str) and data["html_url"].startswith("https://") else f"https://github.com/{repo()}/releases"
    assets = []
    for a in data.get("assets") or []:
        if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not _allowed_url(a.get("browser_download_url")):
            continue
        digest = a.get("digest") if isinstance(a.get("digest"), str) else ""
        sha = digest[7:].lower() if digest.lower().startswith("sha256:") and re.fullmatch(r"[0-9a-fA-F]{64}", digest[7:]) else ""
        assets.append({"name": a["name"], "size": int(a.get("size") or 0), "url": a["browser_download_url"], "sha256": sha})
    return {"version": version, "name": str(data.get("name") or data.get("tag_name"))[:200], "url": url,
            "notes": str(data.get("body") or "").strip()[:20000], "published": str(data.get("published_at") or ""), "assets": assets}


def asset_names(version):
    return {"setup": f"MarkZeroPDF-Setup-{version}.exe", "source": f"MarkZeroPDF-{version}-source.zip",
            "portable": f"MarkZeroPDF-{version}-portable.zip", "android": f"MarkZeroPDF-{version}-android.apk"}


def _fill_checksums(release):
    """Assets without a digest from GitHub take theirs from a SHA256SUMS file in the release, when it has one."""
    sums = next((a for a in release["assets"] if a["name"].upper() in ("SHA256SUMS", "SHA256SUMS.TXT")), None)
    if not sums or all(a["sha256"] for a in release["assets"]):
        return release
    try:
        with _open(sums["url"]) as reply:
            text = reply.read(256 * 1024).decode("utf-8", "replace")
    except (OSError, Problem, urllib.error.URLError):
        return release
    known = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            known[m.group(2)] = m.group(1).lower()
    for a in release["assets"]:
        a["sha256"] = a["sha256"] or known.get(a["name"], "")
    return release


def _check():
    data = _get_json(f"{api_base()}/repos/{repo()}/releases/latest")
    release = release_from(data)
    if not release:
        raise Problem("GitHub has no release to offer.", 502)
    return _fill_checksums(release)


def status(refresh=False):
    """What the dashboard shows: this version, the latest release, and whether and how this copy can update."""
    now = time.time()
    current, how = current_version(), kind()
    base = {"current": current, "kind": how, "repo": repo(), "releases": f"https://github.com/{repo()}/releases",
            "job": dict(_job)}
    if env_off() or not setting()["check"]:
        return dict(base, enabled=False, disabledBy="env" if env_off() else "setting", newer=False)
    with _lock:
        cached = _answer["value"]
        fresh = cached is not None and now - _answer["at"] < (FAIL_TTL if cached.get("error") else OK_TTL)
        if refresh and now - _answer["forced"] < CHECK_GAP:
            refresh, limited = False, True
        else:
            limited = False
        if refresh or not fresh:
            if refresh:
                _answer["forced"] = now
            try:
                cached = {"release": _check(), "error": ""}
            except (Problem, OSError, ValueError, urllib.error.URLError) as e:
                reason = getattr(e, "reason", None) or str(e) or "no answer"
                cached = {"release": None, "error": "GitHub did not answer (" + str(reason)[:120] + ")"}
            cached["checked"] = now
            _answer.update(at=now, value=cached)
    release = cached.get("release")
    answer = dict(base, enabled=True, checked=cached.get("checked"), limited=limited, error=cached.get("error", ""))
    if not release:
        return dict(answer, newer=False)
    names = asset_names(release["version"])
    mine = next((a for a in release["assets"] if how in names and a["name"] == names[how]), None)
    can = how in ("setup", "source", "android") and bool(mine and mine["sha256"] and 0 < mine["size"] <= MAX_DOWNLOAD)
    if how == "android" and host_installer is None:
        can = False
    reason = "" if can else {
        "git": "This copy is a Git checkout. Update it with git pull.",
        "portable": "This copy is updated by hand: download the new version from the release page.",
    }.get(how, "This release has no file that this copy can install by itself. Download it from the release page.")
    extra = {}
    if how == "android" and host_installer is not None:
        # Android lets an app install updates only once the person allows it ("Install unknown apps"). Say so up front.
        try:
            extra["installAllowed"] = bool(host_installer.allowed())
        except Exception:
            extra["installAllowed"] = False
    return dict(answer, newer=newer(release["version"], current), latest=release["version"], name=release["name"],
                url=release["url"], notes=release["notes"], published=release["published"], canUpdate=can,
                manual=reason, file={"name": mine["name"], "size": mine["size"]} if mine else None, **extra)


# ---- downloading -----------------------------------------------------------------------------------------------------

def _folder(version):
    return store.DATA / "updates" / version


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified(path, asset):
    return path.is_file() and path.stat().st_size == asset["size"] and sha256_file(path) == asset["sha256"]


def _set(**state):
    with _lock:
        _job.clear(); _job.update(state)


def download():
    """Start downloading the update for this copy in the background. The dashboard follows it with update_status."""
    with _lock:
        if _job.get("state") in ("downloading", "installing", "restarting"):
            return dict(_job)
        info = status()
        if not info.get("enabled") or not info.get("newer"):
            raise Problem("There is no newer version to download.", 409)
        if not info.get("canUpdate"):
            raise Problem(info.get("manual") or "This copy cannot update itself.", 409)
        release = _answer["value"]["release"]
        asset = next(a for a in release["assets"] if a["name"] == info["file"]["name"])
        _set(state="downloading", version=release["version"], received=0, total=asset["size"], file=asset["name"])
    threading.Thread(target=_download, args=(release["version"], asset), daemon=True).start()
    return dict(_job)


def _download(version, asset):
    folder = _folder(version); target = folder / asset["name"]; part = target.with_name(target.name + ".part")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if _verified(target, asset):
            _set(state="ready", version=version, received=asset["size"], total=asset["size"], file=asset["name"]); return
        received = 0
        with _open(asset["url"]) as reply, open(part, "wb") as out:
            while True:
                chunk = reply.read(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > asset["size"] or received > MAX_DOWNLOAD:
                    raise Problem("The download is larger than this release says it is.")
                out.write(chunk)
                with _lock:
                    _job["received"] = received
        _set(state="verifying", version=version, received=received, total=asset["size"], file=asset["name"])
        if received != asset["size"]:
            raise Problem("The download stopped before the end. Check the connection and try again.")
        if sha256_file(part) != asset["sha256"]:
            raise Problem("The downloaded file is not the one this release published (its checksum differs), so it was deleted.")
        os.replace(part, target)
        _set(state="ready", version=version, received=received, total=asset["size"], file=asset["name"])
    except Exception as e:   # every failure ends as a plain message in the dashboard; a partial file never stays
        part.unlink(missing_ok=True)
        message = str(e) if isinstance(e, Problem) else "The download failed: " + str(getattr(e, "reason", e))[:160]
        _set(state="error", version=version, error=message)


# ---- installing ------------------------------------------------------------------------------------------------------

def install():
    """Install the downloaded update. The setup kind hands over to Setup; the source kind replaces its files and restarts."""
    with _lock:
        if _job.get("state") != "ready":
            raise Problem("Download the update first.", 409)
        version, name = _job["version"], _job["file"]
        cached = _answer["value"] or {}
        release = cached.get("release") or {}
        asset = next((a for a in release.get("assets", []) if a["name"] == name), None)
        path = _folder(version) / name
        if not asset or not _verified(path, asset):          # checked once more right before it is used
            _set(state="error", version=version, error="The downloaded file changed since it was checked. Download it again.")
            raise Problem(_job["error"], 409)
        _set(state="installing", version=version, file=name)
    how = kind()
    try:
        if how == "setup":
            _run_setup(path)
        elif how == "android":
            if host_installer is None:
                raise Problem("This copy of the Android app cannot install updates. Download the new version from the release page.", 409)
            host_installer.install(str(path), version)
        elif how == "source":
            done = apply_source(path, version)
            if not done["restart"]:
                _set(state="restart_needed", version=version, error=done["message"])
                return dict(_job)
        else:
            raise Problem("This copy is updated by hand.", 409)
    except Exception as e:
        _set(state="error", version=version, error=str(e) if isinstance(e, Problem) else "The update could not be installed: " + str(e)[:160])
        raise
    _set(state="restarting", version=version, kind=how, file=name)
    if how == "source" and restart:
        restart()
    return dict(_job)


def installer_returned(installed=False, message=""):
    """The platform's installer closed without replacing this app (the person cancelled, or Android refused the file).

    Called by the Android app when it comes back to the front after handing an update over. The download stays, so the
    next Update now goes straight to the installer again."""
    with _lock:
        if _job.get("state") != "restarting" or _job.get("kind") != "android":
            return dict(_job)
        version, name = _job.get("version"), _job.get("file")
        if installed:
            return dict(_job)
        _set(state="ready", version=version, file=name, kind="android", returned=True,
             note=message or "The update was not installed. Tap Update now to try again.")
        return dict(_job)


def _run_setup(setup):
    """Start the new Setup on its own: it closes this app, installs over it and starts the new version."""
    if os.name != "nt":
        raise Problem("Setup runs on Windows only.", 409)
    folder = store.HOME.parent
    command = [str(setup), "/update", "/dir", str(folder)]
    try:
        # Outside the launcher's job: the launcher ends every process of its job when it quits, and Setup must not end.
        # The launcher's settings for this service (records folder, port) are not handed on: the new app finds its own.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MARKZERO_")}
        subprocess.Popen(command, cwd=str(setup.parent), env=env, creationflags=DETACHED | NEW_GROUP | BREAKAWAY, close_fds=True)
    except OSError as e:
        raise Problem("Setup could not be started (" + str(e)[:120] + "). Download the new version from the release page.", 500) from None


def _program_members(names):
    """The files of a program zip that may replace program files: MarkZeroPDF/<program file> and MarkZeroPDF/web/..."""
    import distribution
    out = {}
    for name in names:
        if name.endswith("/") or not name.startswith("MarkZeroPDF/"):
            continue
        rel = name[len("MarkZeroPDF/"):]
        parts = rel.split("/")
        if any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
            raise Problem("The update's zip contains a file name that is not allowed: " + name[:120])
        if len(parts) == 1:
            if parts[0].startswith("test_") or not any(Path(parts[0]).match(pattern) for pattern in distribution.PROGRAM):
                continue
        elif parts[0] != "web":
            continue
        out[name] = rel
    return out


def apply_source(archive, version, home=None):
    """Replace the program files of a source copy with those of the release's program zip.

    The zip is unpacked into a scratch folder first and must be a complete MarkZeroPDF of the expected version. The old
    program goes into a backup zip in the records folder. Files are then replaced one by one; any failure puts the old
    ones back. Records, instance.json and every file that is not part of the program stay as they are. Start
    MarkZeroPDF.cmd is not changed while it runs: the new one waits beside it and the script puts it in place.
    """
    home = Path(home or store.HOME)
    with zipfile.ZipFile(archive) as z:
        members = _program_members(z.namelist())
        if "qc.py" not in members.values() or "web/index.html" not in members.values():
            raise Problem("The update's zip is not a complete MarkZeroPDF.")
        stage = Path(tempfile.mkdtemp(prefix="markzeropdf-update-", dir=store.DATA))
        try:
            for name, rel in members.items():
                dest = stage / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
            found = _VERSION_LINE.search((stage / "qc.py").read_text(encoding="utf-8"))
            if not found or found.group(1) != version:
                raise Problem("The update's zip does not hold version " + version + ".")
            backup = _backup(home)
            replaced, waiting = [], None
            try:
                for rel in members.values():
                    src, dest = stage / rel, home / rel
                    if dest.is_file() and dest.read_bytes() == src.read_bytes():
                        continue
                    if rel == "Start MarkZeroPDF.cmd" and os.environ.get(RESTART_CODE_ENV):
                        waiting = home / (rel + ".next")          # the running script picks it up when it starts again
                        shutil.copyfile(src, waiting)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    temp = dest.with_name(dest.name + ".updating")
                    shutil.copyfile(src, temp)
                    os.replace(temp, dest)
                    replaced.append(rel)
            except Exception:
                _restore(backup, home)
                raise
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    # The new version may need a package the old one did not: say so instead of restarting into an error.
    check = subprocess.run([sys.executable, "-B", str(home / "qc.py"), "check"], cwd=str(home), capture_output=True, text=True, timeout=180)
    if check.returncode == 4:
        _restore(backup, home)
        raise Problem("The new version cannot start on this computer, so the old one was put back: " + (check.stdout or check.stderr).strip()[:300])
    if check.returncode == 3:
        return {"replaced": len(replaced), "backup": str(backup), "restart": False,
                "message": "Version " + version + " is in place, and it needs Python packages that are not installed yet. "
                           "Close MarkZeroPDF's window and start it again with Start MarkZeroPDF: it offers to install them."}
    return {"replaced": len(replaced), "backup": str(backup), "restart": True}


def _backup(home):
    """A zip of the program as it is now, in the records folder, so that an update can be undone by hand."""
    import distribution
    folder = store.DATA / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"program-before-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    files = sorted({p for pattern in distribution.PROGRAM for p in home.glob(pattern) if p.is_file() and not p.name.startswith("test_")})
    web = sorted(p for p in (home / "web").rglob("*") if p.is_file())
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files + web:
            z.write(p, p.relative_to(home).as_posix())
    return target


def _restore(backup, home):
    with zipfile.ZipFile(backup) as z:
        for name in z.namelist():
            dest = home / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(name) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)


def tidy(current=None):
    """Once a version runs, its download and those of older versions are no longer needed. Of the backups of the program
    that source updates leave, the three newest stay."""
    folder = store.DATA / "updates"
    if not folder.is_dir():
        return
    current = current or current_version()
    for child in folder.iterdir():
        if child.is_dir() and parse_version(child.name) and not newer(child.name, current):
            shutil.rmtree(child, ignore_errors=True)
    for old in sorted(folder.glob("program-before-*.zip"))[:-3]:
        old.unlink(missing_ok=True)


def relaunch(port):
    """Start the new version in place of this process, once the service has stopped (source copies)."""
    code = os.environ.get(RESTART_CODE_ENV, "")
    if code.isdigit():
        sys.exit(int(code))                 # Start MarkZeroPDF.cmd starts the new version
    argv = [sys.executable, "-B", str(store.HOME / "qc.py"), "serve", "--port", str(port)]
    if os.name != "nt":
        os.execv(sys.executable, argv)
    subprocess.Popen(argv, cwd=str(store.HOME))
    sys.exit(0)


def operation(op, p):
    if op == "update_status":
        return status(refresh=bool(p.get("refresh")))
    if op == "update_settings":
        if not isinstance(p.get("check"), bool):
            raise Problem("Say whether to check for new versions (check: true or false).")
        save_setting(p["check"])
        return status()
    if op == "update_download":
        return download()
    if op == "update_install":
        return install()
    raise Problem("Unknown update operation.", 404)
