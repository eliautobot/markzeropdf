"""End-to-end test of Update now in the Android app: build A runs, a newer build B is offered by a stand-in for GitHub
(fake_release.py), and a person's taps take A to B with the records kept. Works on release builds: only Android's
input and uiautomator are used, no DevTools.

    python packaging/android/update_test.py --serial <device> --out <folder> --from 0.0.2 --to 0.0.3 [--adb-port 5037]

Before: build A and B with build_android.py --test-update-api http://127.0.0.1:<port> (A with --version <from>, B with
--version <to>), install A, start fake_release.py with B, and `adb reverse tcp:<port> tcp:<port>`.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_test import ACTIVITY, PACKAGE, Device  # noqa: E402


def version_installed(d):
    out = d.sh(f"dumpsys package {PACKAGE} | grep -E 'versionName|versionCode|lastUpdateTime'", check=False)
    name = re.search(r"versionName=(\S+)", out)
    return name.group(1) if name else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--serial", required=True)
    ap.add_argument("--adb-port", type=int, default=5037)
    ap.add_argument("--out", required=True)
    ap.add_argument("--from", dest="old", required=True)
    ap.add_argument("--to", dest="new", required=True)
    ap.add_argument("--pdf", help="a PDF to open in A first, to see that it is still there in B")
    a = ap.parse_args()
    d = Device(a.serial, a.adb_port, a.out)
    report = {"steps": []}

    def note(what, **more):
        report["steps"].append(dict(step=what, at=time.strftime("%H:%M:%S"), **more))
        print(what, json.dumps(more)[:300], flush=True)

    assert version_installed(d) == a.old, f"A ({a.old}) is not installed: {version_installed(d)}"
    note("A installed", version=a.old, install_permission=d.sh(f"appops get {PACKAGE} REQUEST_INSTALL_PACKAGES", check=False).strip())

    # Records in A: a PDF opened from the Files app.
    if a.pdf:
        d.adb("push", a.pdf, "/sdcard/Download/Before-update.pdf")
        d.sh("touch /sdcard/Download/Before-update.pdf")
        d.sh("am start -f 0x10008000 -a android.intent.action.VIEW -d content://com.android.externalstorage.documents/document/primary%3ADownload "
             "-t vnd.android.document/directory", check=False)
        time.sleep(3)
        for _ in range(8):
            if d.find("^Before-update.pdf$", attrs=("text",)):
                break
            if d.find("^Download$", attrs=("text",)) and not d.find("Files in Download", attrs=("text",)):
                d.tap_text("^Download$", attrs=("text",))
            else:
                d.sh("input swipe 540 1900 540 900 400")
            time.sleep(1.5)
        d.tap_text("^Before-update.pdf$", attrs=("text",))
        time.sleep(6)
        d.shot("A-opened-pdf")
        note("A has a PDF", focus=d.focused().split("\n")[0][-80:])

    # The notice, Update now, Download and install.
    d.sh(f"am start -n {ACTIVITY}")
    d.sh("input keyevent KEYCODE_BACK")             # from the sheet to the start screen, where the notice shows
    time.sleep(1)
    d.sh(f"am start -n {ACTIVITY}")
    x, y, _ = d.wait_for(r"is available|Update now", timeout=60)
    d.shot("A-notice")
    note("notice shown")
    d.tap_text("^Update now$", timeout=20)
    d.wait_for("Download and install", timeout=20)
    d.shot("A-update-dialog")
    d.tap_text("^Download and install$")
    note("download started")
    # Android asks once whether MarkZeroPDF may install apps: the app explains, then opens the setting.
    hit = d.wait_for(r"Allow updates|Do you want to (update|install)|Update|Install", timeout=180)
    if d.find("^Allow updates$"):
        d.shot("A-allow-updates-explained")
        d.tap_text("^Open settings$|^OPEN SETTINGS$")
        time.sleep(2)
        d.shot("settings-install-unknown-apps")
        d.tap_text("Allow from this source", attrs=("text",))
        time.sleep(1)
        d.shot("settings-allowed")
        note("allowed from this source", appops=d.sh(f"appops get {PACKAGE} REQUEST_INSTALL_PACKAGES", check=False).strip())
        d.sh("input keyevent KEYCODE_BACK")
    # Android's own installer: confirm.
    d.wait_for(r"Do you want to (update|install)|update to this|^Update$|^UPDATE$", timeout=60)
    time.sleep(1)
    d.shot("android-installer-confirm")
    note("Android asks to confirm")
    d.tap_text("^Update$|^UPDATE$|^Install$|^INSTALL$")
    end = time.time() + 180
    while time.time() < end and version_installed(d) != a.new:
        time.sleep(2)
    installed = version_installed(d)
    note("installed", version=installed)
    hit = None
    for _ in range(15):
        hit = d.find("^Open$|^OPEN$", attrs=("text",))
        if hit:
            break
        time.sleep(1)
    d.shot("android-app-installed")
    if hit:
        d.tap_text("^Open$|^OPEN$")
    else:
        d.sh(f"am start -n {ACTIVITY}")
    note("opened B", by="Open button" if hit else "launcher")
    d.wait_for(r"Updated to MarkZeroPDF|Updated to", timeout=90)
    d.shot("B-updated-notice")
    note("updated notice shown")
    kept = bool(d.find("Before-update|PDFs without a project", attrs=("text",))) if a.pdf else None
    left = d.sh(f"run-as {PACKAGE} ls files/workspace/updates 2>&1", check=False).strip()
    report.update(passed=installed == a.new, from_version=a.old, to_version=installed, records_kept=kept, downloads_left=left)
    (d.out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "steps"}))
    sys.exit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
