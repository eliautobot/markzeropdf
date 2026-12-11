"""Smoke test of the MarkZeroPDF Android app on an emulator or a phone, with real Android input.

    python packaging/android/smoke_test.py --serial <device> --apk <debug APK> --pdf <multi-page PDF> --out <folder>
                                           [--adb-port 5037] [--only step,step] [--keep]

Android's own screens (the file picker, "Save to", the permission prompt, the print dialog) are found with uiautomator
and tapped with `adb shell input`; the page inside the app is read and, where a finger is not the point of the step,
driven through Chrome DevTools. That needs a debug build (WebView debugging is on only there). Every step saves a
screenshot into --out, and report.json says what passed. The app's data is cleared first unless --keep is given.

Steps: launch, token, picker, pages, markup, comment, pages_order, extract, save, excel, print, ai, mic, signin,
background, openwith.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

PACKAGE = "com.markzeropdf.app"
ACTIVITY = PACKAGE + "/.MainActivity"


class Device:
    def __init__(self, serial, port, out):
        self.serial, self.port, self.out = serial, port, Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.cdp = None
        self.shots = 0

    def adb(self, *args, check=True, text=True, timeout=90):
        cmd = ["adb", "-P", str(self.port), "-s", self.serial, *args]
        done = subprocess.run(cmd, capture_output=True, text=text, timeout=timeout)
        if check and done.returncode:
            raise RuntimeError(f"{' '.join(args)}: {done.stderr or done.stdout}")
        return done.stdout

    def sh(self, command, check=True):
        return self.adb("shell", command, check=check)

    def shot(self, name):
        self.shots += 1
        path = self.out / f"{self.shots:02d}-{name}.png"
        data = subprocess.run(["adb", "-P", str(self.port), "-s", self.serial, "exec-out", "screencap", "-p"], capture_output=True).stdout
        path.write_bytes(data)
        return path.name

    # ---- Android's screens ---------------------------------------------------------------------------------------
    def ui(self):
        for _ in range(3):
            out = self.sh("rm -f /data/local/tmp/mz-ui.xml; timeout 15 uiautomator dump /data/local/tmp/mz-ui.xml >/dev/null 2>&1; cat /data/local/tmp/mz-ui.xml", check=False)
            if "<hierarchy" in out:
                return ET.fromstring(out[out.index("<hierarchy"):])
            time.sleep(1)
        raise RuntimeError("uiautomator gave no screen")

    def find(self, pattern, attrs=("text", "content-desc", "resource-id"), package=None):
        rx = re.compile(pattern, re.I)
        for node in self.ui().iter("node"):
            if package and node.get("package") != package:
                continue
            if any(rx.search(node.get(a) or "") for a in attrs):
                x0, y0, x1, y1 = map(int, re.findall(r"\d+", node.get("bounds")))
                if x1 > x0 and y1 > y0:
                    return (x0 + x1) // 2, (y0 + y1) // 2, node
        return None

    def wait_for(self, pattern, timeout=20, **kw):
        end = time.time() + timeout
        while time.time() < end:
            hit = self.find(pattern, **kw)
            if hit:
                return hit
            time.sleep(1)
        raise RuntimeError("not on screen: " + pattern)

    def tap_text(self, pattern, timeout=20, **kw):
        x, y, _ = self.wait_for(pattern, timeout, **kw)
        self.sh(f"input tap {x} {y}")
        return x, y

    def focused(self):
        out = self.sh("timeout 10 dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'", check=False)
        return out.strip()

    # ---- the page in the app ---------------------------------------------------------------------------------------
    def connect(self, wait=30):
        """Chrome DevTools of the app's WebView (debug builds), forwarded to this computer."""
        import websockets.sync.client as ws
        end = time.time() + wait
        while time.time() < end:
            pid = self.sh(f"pidof {PACKAGE}", check=False).strip()
            if pid:
                self.adb("forward", "--remove", "tcp:9337", check=False)
                self.adb("forward", "tcp:9337", f"localabstract:webview_devtools_remote_{pid}", check=False)
                try:
                    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9337/json", timeout=3))
                    page = next(p for p in pages if p.get("type") == "page" and p["url"].startswith("http://127.0.0.1:"))
                    if self.cdp:
                        try:
                            self.cdp.close()
                        except Exception:
                            pass
                    self.cdp = ws.connect(page["webSocketDebuggerUrl"], max_size=None, open_timeout=10)
                    self.cid = 0
                    if self.js("document.readyState") in ("interactive", "complete"):
                        return page["url"]
                except Exception as e:
                    self.last_error = e
            time.sleep(1)
        raise RuntimeError("no WebView to inspect (a debug build is needed)")

    def js(self, expression, timeout=60, again=True):
        try:
            return self._js(expression, timeout)
        except Exception as e:
            if not again or "ConnectionClosed" not in type(e).__name__:
                raise
            self.connect(30)                  # the page was reloaded under DevTools: once more on the new one
            return self._js(expression, timeout)

    def _js(self, expression, timeout=60):
        self.cid += 1
        self.cdp.send(json.dumps({"id": self.cid, "method": "Runtime.evaluate",
                                  "params": {"expression": expression, "awaitPromise": True, "returnByValue": True}}))
        end = time.time() + timeout
        while time.time() < end:
            msg = json.loads(self.cdp.recv(timeout=timeout))
            if msg.get("id") == self.cid:
                result = msg.get("result", {})
                if "exceptionDetails" in result:
                    raise RuntimeError("page: " + json.dumps(result["exceptionDetails"])[:500])
                return result.get("result", {}).get("value")
        raise RuntimeError("no answer from the page")

    def until(self, expression, timeout=30, what=""):
        end, problem = time.time() + timeout, None
        while time.time() < end:
            try:
                value = self.js("(()=>{const v=(" + expression + ");return v instanceof Node?true:v})()")
                if value:
                    return value
            except Exception as e:
                problem = e
                if "ConnectionClosed" in type(e).__name__ or "closed" in str(e).lower():
                    try:
                        self.connect(10)        # the page was reloaded or the app started again
                    except Exception:
                        pass
            time.sleep(.5)
        raise RuntimeError("timed out: " + (what or expression[:120]) + (f" ({problem})" if problem else ""))

    def api(self, op, body):
        """An operation of the service, from inside the page (the WebView has the access token)."""
        return self.js("fetch('/api/" + op + "',{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard','X-Actor':'Smoke%20test'},"
                       "body:JSON.stringify(" + json.dumps(body) + ")}).then(r=>r.json())")

    def to_screen(self, selector, fx=.5, fy=.5):
        """Device pixels of a point of an element of the page."""
        box = self.js("(()=>{const r=document.querySelector(" + json.dumps(selector) + ")?.getBoundingClientRect();return r&&[r.left,r.top,r.width,r.height,devicePixelRatio,innerHeight]})()")
        if not box:
            raise RuntimeError("not in the page: " + selector)
        web = self.find(r"android.webkit.WebView", attrs=("class",))
        left, top = (0, 0)
        if web:
            x0, y0, x1, y1 = map(int, re.findall(r"\d+", web[2].get("bounds")))
            left, top = x0, y0
        dpr = box[4]
        return round(left + (box[0] + fx * box[2]) * dpr), round(top + (box[1] + fy * box[3]) * dpr)

    def tap_page(self, selector, fx=.5, fy=.5):
        x, y = self.to_screen(selector, fx, fy)
        self.sh(f"input tap {x} {y}")


def step(name):
    def wrap(fn):
        fn.step = name
        return fn
    return wrap


class Smoke:
    def __init__(self, d, a):
        self.d, self.a = d, a
        self.report = {"device": d.serial, "steps": {}, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.review = None

    def record(self, name, ok, detail, shots=()):
        self.report["steps"][name] = {"ok": ok, "detail": detail, "screenshots": list(shots)}
        print(("PASS " if ok else "FAIL ") + name + ": " + (detail if isinstance(detail, str) else json.dumps(detail))[:400], flush=True)

    def run(self, only):
        for name in ["launch", "token", "picker", "pages", "markup", "comment", "pages_order", "extract", "save", "excel",
                     "print", "ai", "mic", "signin", "background", "openwith"]:
            if only and name not in only:
                continue
            shots_before = self.d.shots
            try:
                detail = getattr(self, name)()
                self.record(name, True, detail, [p.name for p in sorted(self.d.out.glob("*.png"))][shots_before:])
            except Exception as e:
                try:
                    self.d.shot(name + "-failed")
                except Exception:
                    pass
                self.record(name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}",
                            [p.name for p in sorted(self.d.out.glob("*.png"))][shots_before:])
                self.recover()
        self.report["passed"] = sum(1 for s in self.report["steps"].values() if s["ok"])
        self.report["failed"] = [n for n, s in self.report["steps"].items() if not s["ok"]]
        (self.d.out / "report.json").write_text(json.dumps(self.report, indent=2), encoding="utf-8")
        return not self.report["failed"]

    def recover(self):
        """After a failed step: the app in front again, with no dialog of its own or of Android's open."""
        d = self.d
        if PACKAGE not in d.focused().split("mCurrentFocus")[-1].split("\n")[0]:
            d.sh("input keyevent KEYCODE_BACK", check=False)
            time.sleep(1)
        if PACKAGE not in d.focused().split("mCurrentFocus")[-1].split("\n")[0]:
            d.sh(f"am start -n {ACTIVITY}", check=False)
            time.sleep(2)
        try:
            d.connect(20)
            d.js("document.querySelectorAll('dialog[open]').forEach(x=>x.close());document.dispatchEvent(new CustomEvent('markzero-drawer-closed'))")
        except Exception:
            pass

    # ---- the steps ------------------------------------------------------------------------------------------------
    def launch(self):
        d = self.d
        if self.a.apk:
            d.adb("install", "-r", self.a.apk, timeout=300)
        if not self.a.keep and "Success" not in d.sh(f"pm clear {PACKAGE}", check=False):
            # Some phones (OnePlus) refuse pm clear from adb without CLEAR_APP_USER_DATA. A debug build can empty its
            # own folders instead.
            d.sh(f"am force-stop {PACKAGE}", check=False)
            d.sh(f"run-as {PACKAGE} sh -c 'rm -rf files cache code_cache databases shared_prefs app_webview no_backup'",
                 check=False)
            d.sh(f"pm revoke {PACKAGE} android.permission.RECORD_AUDIO", check=False)    # so the mic step sees the prompt
        d.sh(f"am force-stop {PACKAGE}", check=False)          # a cold start, so the service logs its start-up time
        d.sh("logcat -c", check=False)
        started = d.sh(f"am start -W -n {ACTIVITY}")
        total = re.search(r"TotalTime: (\d+)", started)
        end, ready = time.time() + 90, None
        while time.time() < end and not ready:
            ready = re.search(r"STARTUP_MS (\d+) \(service (\d+)\)", d.sh("logcat -d -s MarkZeroPDF:I", check=False))
            time.sleep(1)
        if not ready:
            raise RuntimeError("the service did not start: " + d.sh("logcat -d -s MarkZeroPDF:* python.stderr:*", check=False)[-1500:])
        url = d.connect(240)                              # a first start unpacks Python; a freshly booted device is slow
        self.port = int(re.search(r":(\d+)", url).group(1))
        d.until("document.querySelector('[data-open-pdf]')", 60, what="the start screen")
        size = d.sh(f"ls -l /data/app/*/{PACKAGE}*/base.apk 2>/dev/null || pm path {PACKAGE}", check=False).strip()
        d.shot("launch")
        return {"activity_start_ms": int(total.group(1)) if total else None, "ready_ms": int(ready.group(1)), "service_ms": int(ready.group(2)),
                "url": url, "apk": size[-200:]}

    def token(self):
        """Another app on the device (here the shell) cannot use the service: no token, 401."""
        d = self.d
        raw = d.sh(f"printf 'GET /health HTTP/1.0\\r\\nHost: 127.0.0.1:{self.port}\\r\\n\\r\\n' | toybox nc 127.0.0.1 {self.port} | head -1", check=False).strip()
        api = d.sh(f"printf 'POST /api/catalog HTTP/1.0\\r\\nHost: 127.0.0.1:{self.port}\\r\\nContent-Type: application/json\\r\\nContent-Length: 2\\r\\n\\r\\n{{}}' | toybox nc 127.0.0.1 {self.port} | head -1", check=False).strip()
        inside = d.js("fetch('/health').then(r=>r.status)")
        if "401" not in raw or "401" not in api or inside != 200:
            raise RuntimeError(f"outside: {raw!r} / {api!r}; inside: {inside}")
        return {"outside_health": raw, "outside_api": api, "inside_health": inside}

    def picker(self):
        """Open PDF -> Android's file picker -> the PDF opens with its pages."""
        d = self.d
        d.adb("push", self.a.pdf, "/sdcard/Download/" + Path(self.a.pdf).name)
        d.sh("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/" + Path(self.a.pdf).name, check=False)
        d.js("location.href='/'")
        d.until("document.querySelector('[data-open-pdf]')")
        d.tap_page("[data-open-pdf]")
        time.sleep(2)
        picker = d.shot("picker")
        name = Path(self.a.pdf).name
        if not d.find(re.escape(name), attrs=("text",)):
            # Show the Downloads folder in the picker.
            if d.find("Show roots|More options", attrs=("content-desc",)):
                d.tap_text("Show roots", attrs=("content-desc",), timeout=5)
                time.sleep(1)
                d.tap_text("^Downloads?$", attrs=("text",), timeout=10)      # "Download" on some phones (OnePlus)
                time.sleep(1.5)
        d.tap_text(re.escape(name), attrs=("text",), timeout=15)
        d.until("document.querySelector('#paper canvas, #paper img')", 60, "the sheet")
        time.sleep(2)
        state = d.js("(async()=>{const c=await (await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();"
                     "return {reviews:c.reviews.filter(r=>!r.project).map(r=>[r.id,r.name]),url:location.search}})()")
        self.review = state["url"].split("pdf=")[1] if "pdf=" in state["url"] else state["reviews"][-1][0]
        sources = d.api("sources_list", {"review": self.review})
        self.doc, pages = sources[0]["id"], len(sources[0]["pages"])
        d.shot("opened")
        return {"picker": picker, "review": self.review, "pages": pages}

    def pages(self):
        """The pages and their thumbnails (in the Comments drawer on a phone)."""
        d = self.d
        phone = d.js("matchMedia('(max-width:760px) and (pointer:coarse), (max-height:500px) and (pointer:coarse)').matches")
        if phone:
            d.tap_page(".phone-bar [data-drawer=menu-open]")
            time.sleep(1)
        d.until("document.querySelectorAll('.page-thumb canvas').length>=2", 40, "thumbnails")
        count = d.js("document.querySelectorAll('.page-thumb').length")
        drawn = d.js("document.querySelectorAll('.page-thumb canvas').length")
        d.shot("thumbnails")
        if phone:
            d.js("document.dispatchEvent(new CustomEvent('markzero-drawer-closed'))")
        # The next page, by the sheet's own button.
        d.js("document.querySelector('[data-page=\"1\"]')?.click()")
        time.sleep(1.5)
        d.shot("page-2")
        d.js("document.querySelector('[data-page=\"-1\"]')?.click()")
        return {"thumbnails": count, "drawn": drawn}

    def markup(self):
        """Draw a rectangle with a finger, change its colour, then delete it."""
        d = self.d
        listed = lambda: d.api("markups_list", {"review": self.review, "doc": self.doc, "page": 1})
        before = len(listed())
        phone = d.js("!!document.querySelector('.phone-bar')&&getComputedStyle(document.querySelector('.phone-bar')).display!=='none'")
        if phone:
            d.tap_page(".phone-bar [data-drawer=tools-open]")
            time.sleep(1)
        d.tap_page(".dock-top [data-tool=rectangle], [data-tool=rectangle]")
        time.sleep(1)
        x0, y0 = d.to_screen("#paper", .2, .25)
        x1, y1 = d.to_screen("#paper", .45, .5)
        d.sh(f"input swipe {x0} {y0} {x1} {y1} 600")
        d.until(f"fetch('/api/markups_list',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{review:'{self.review}',doc:'{self.doc}',page:1}})}}).then(r=>r.json()).then(l=>l.length>{before})", 20, "the new markup")
        made = [m for m in listed()][-1]
        d.shot("drawn")
        # Select it with a tap on its edge, then change its colour from the settings.
        ex, ey = d.to_screen("#paper", .2, .375)
        d.sh(f"input tap {ex} {ey}")
        d.until("document.querySelectorAll('#paper g.markup.selected').length===1", 10, "the selection")
        if phone:
            d.tap_page(".phone-bar [data-drawer=tools-open]")
            time.sleep(1)
        x, y = d.to_screen(f".markup-props button[data-set=color]:not([data-value='{made.get('color')}'])")
        d.sh(f"input tap {x} {y}")                      # a finger on another colour
        time.sleep(1.5)
        changed = next(m for m in listed() if m["id"] == made["id"])
        d.shot("edited")
        if phone:
            d.js("document.dispatchEvent(new CustomEvent('markzero-drawer-closed'))")
        d.tap_page("[data-general=delete]")
        d.until(f"fetch('/api/markups_list',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{review:'{self.review}',doc:'{self.doc}',page:1}})}}).then(r=>r.json()).then(l=>l.length=={before})", 15, "the deletion")
        d.shot("deleted")
        return {"drawn": made["type"], "color_before": made.get("color"), "color_after": changed.get("color"), "deleted": True}

    def comment(self):
        """A pinned comment, placed with a tap."""
        d = self.d
        before = len(d.api("comments_list", {"review": self.review}))
        d.js("(()=>{const b=document.querySelector('[data-addpin]');b.click();return b.textContent})()")
        time.sleep(1)
        x, y = d.to_screen("#paper", .6, .3)
        d.sh(f"input tap {x} {y}")
        d.until("document.getElementById('newtext')", 10, "the comment form")
        d.js("document.getElementById('newtext').value='Check the curb ramp detail (Android smoke test)';document.getElementById('newtext').dispatchEvent(new Event('input',{bubbles:true}))")
        d.shot("comment-form")
        d.js("document.querySelector('#newform button.primary').click()")
        rows = []
        for _ in range(20):
            rows = d.api("comments_list", {"review": self.review})
            if len(rows) > before:
                break
            time.sleep(.5)
        if len(rows) <= before:
            raise RuntimeError("no comment was made")
        time.sleep(1)
        d.shot("comment-pinned")
        return {"comment": rows[-1]["id"], "page": rows[-1].get("page"), "x": rows[-1].get("x")}

    def pages_order(self):
        """Move page 2 earlier through the thumbnails' long-press menu (touch)."""
        d = self.d
        order0 = [p.get("label") or i for i, p in enumerate(d.api("sources_list", {"review": self.review})[0]["pages"], 1)]
        phone = d.js("getComputedStyle(document.querySelector('.phone-bar')).display!=='none'")
        if phone:
            d.tap_page(".phone-bar [data-drawer=menu-open]")
            time.sleep(1)
        d.until("document.querySelectorAll('.page-thumb').length>=2")
        x, y = d.to_screen(".page-thumb[data-page='2']")
        d.sh(f"input swipe {x} {y} {x} {y} 900")          # a long press
        time.sleep(1)
        d.shot("page-menu")
        d.js("[...document.querySelectorAll('.markup-menu button, [role=menu] button, [role=menuitem]')].find(b=>/earlier/i.test(b.textContent)).click()")
        time.sleep(2.5)
        order1 = [p.get("label") or i for i, p in enumerate(d.api("sources_list", {"review": self.review})[0]["pages"], 1)]
        events = d.api("events_list", {"review": self.review, "latest": True, "limit": 5})
        moved = [e for e in events if e["action"] == "source.pages" and (e.get("changes") or {}).get("moved")]
        d.shot("pages-reordered")
        if phone:
            d.js("document.dispatchEvent(new CustomEvent('markzero-drawer-closed'))")
        if not moved:
            raise RuntimeError(f"no reorder in the history: {[e['action'] for e in events]}")
        return {"event": moved[0]["action"], "moved": moved[0]["changes"].get("moved")}

    def downloads(self):
        out = self.d.sh("cd /sdcard/Download && for f in *; do echo \"$(stat -c %s \"$f\") $f\"; done", check=False)
        return {line.split(" ", 1)[1]: int(line.split(" ", 1)[0]) for line in out.splitlines() if " " in line and line.split(" ", 1)[0].isdigit()}

    def _save_dialog(self, expect_name, before=None):
        """The app's Save/Share choice, then Android's Save screen; returns the new file in Downloads and its size."""
        d = self.d
        before = self.downloads() if before is None else before
        d.tap_text("Save to this device", timeout=30)
        time.sleep(2)
        d.shot("save-screen")
        # Android's Save screen offers the file name; save it into the folder it shows (Downloads by default).
        if not d.find("^SAVE$|^Save$", attrs=("text",)):
            if d.find("Show roots", attrs=("content-desc",)):
                d.tap_text("Show roots", attrs=("content-desc",))
                time.sleep(1)
                d.tap_text("^Downloads$", attrs=("text",))
                time.sleep(1)
        d.tap_text("^SAVE$|^Save$", attrs=("text",), timeout=15)
        for _ in range(20):
            time.sleep(1)
            after = self.downloads()
            new = {n: size for n, size in after.items() if n not in before and size > 0}
            if new:
                name = sorted(new)[-1]
                return name, new[name]
        raise RuntimeError("nothing new arrived in Downloads: " + json.dumps(self.downloads())[:600])

    def extract(self):
        d = self.d
        d.js("location.reload()")
        d.until("document.querySelector('#paper canvas, #paper img')", 40)
        before = self.downloads()
        d.js(f"(()=>{{const a=document.createElement('a');a.href='/pages-pdf/{self.review}/{self.doc}?pages=2-3';a.download='';document.body.append(a);a.click();a.remove()}})()")
        name, size = self._save_dialog("pages", before)
        d.shot("extracted")
        return {"file": name, "bytes": size}

    def save(self):
        """Save PDF: the PDF with its markups, out through Android's Save screen."""
        d = self.d
        before = self.downloads()
        d.js("(document.getElementById('toast')||{}).textContent=''")
        d.tap_page("[data-general=save]")
        time.sleep(2)
        d.shot("save-choice")
        in_place = None
        if (d.js("document.getElementById('toast')?.textContent||''") or "").startswith("Saved"):
            # A PDF the picker opened with write access is saved back into the same file, as on a computer.
            # Save as then makes the new file through Android's Save screen.
            in_place = Path(self.a.pdf).name
            before = self.downloads()
            d.tap_page("[data-general=save-menu]")
            time.sleep(1)
            d.js("[...document.querySelectorAll('button')].find(b=>/^Save as/.test(b.textContent.trim()))?.click()")
            time.sleep(2)
            d.shot("save-as-choice")
            if d.find("^SAVE$|^Save$", attrs=("text",)) and not d.find("Save to this device"):
                d.tap_text("^SAVE$|^Save$", attrs=("text",), timeout=15)
                for _ in range(20):
                    time.sleep(1)
                    new = {n: s for n, s in self.downloads().items() if n not in before and s > 0}
                    if new:
                        break
                else:
                    raise RuntimeError("Save as made no new file in Downloads")
                name = sorted(new)[-1]; size = new[name]
                return {"saved_in_place": in_place, "save_as_file": name, "bytes": size}
        name, size = self._save_dialog(Path(self.a.pdf).name, before)
        annots = d.js(f"fetch('/markup-pdf/{self.review}/{self.doc}').then(r=>r.arrayBuffer()).then(b=>b.byteLength)")
        flash = d.js("document.getElementById('toast')?.textContent||''")
        d.shot("saved")
        return {"file": name, "bytes": size, "same_as_service_pdf": size == annots, "original_bytes": Path(self.a.pdf).stat().st_size, "message": flash,
                "saved_in_place": in_place}

    def excel(self):
        """The comment register as an Excel file, out through Android's Save screen."""
        d = self.d
        d.js("[...document.querySelectorAll('#tabs button')].find(b=>/Register/.test(b.textContent)).click()")
        d.until("document.getElementById('view-export')", 20, "the register")
        d.shot("register")
        before = self.downloads()
        d.js("document.getElementById('view-export').click()")
        name, size = self._save_dialog("-view", before)
        d.js("[...document.querySelectorAll('#tabs button')].find(b=>/Sheet/.test(b.textContent)).click()")
        return {"file": name, "bytes": size}

    def print(self):
        """Print: MarkZeroPDF's preview, then Android's print dialog."""
        d = self.d
        d.until("document.querySelector('#paper canvas, #paper img')", 30)
        d.tap_page("[data-general=print]")
        d.until("document.querySelector('#print-dialog .print-frame img:not([hidden])')", 40, "the print preview")
        printer = d.js("document.querySelector('#print-dialog select[name=printer]').value")
        d.shot("print-preview")
        d.js("document.querySelector('#print-dialog [data-act=print]').click()")
        hit = d.wait_for("printspooler|Save as PDF|Select a printer|All printers|Print", timeout=30, attrs=("text", "resource-id", "package"))
        time.sleep(2)
        focus = d.focused()
        d.shot("android-print-dialog")
        d.sh("input keyevent KEYCODE_BACK")
        time.sleep(1)
        if "printspooler" not in focus and "print" not in focus.lower():
            raise RuntimeError("Android's print dialog is not in front: " + focus)
        return {"printer": printer, "focus": focus[-160:]}

    def ai(self):
        """An AI connection reaches the provider: an OpenAI-compatible server (api.openai.com) with a made-up key."""
        d = self.d
        d.api("inference_status", {})                    # this WebView's own set of connections
        status = d.api("inference_save", {"label": "Smoke test", "url": "https://api.openai.com/v1", "api_key": "sk-smoke-test-invalid", "model": "gpt-4o-mini"})
        conn = next((c for c in status.get("connections", []) if c.get("label") == "Smoke test"), None)
        provider = self.provider = conn["id"] if conn else None
        try:
            tested = d.api("inference_test", {"provider": provider, "model": "gpt-4o-mini"})
        except Exception as e:
            tested = {"error": str(e)}
        answer = json.dumps(tested)
        d.js("document.getElementById('account').click()")
        time.sleep(2)
        d.shot("connections")
        d.js("document.getElementById('modal').close()")
        if not re.search(r"401|key|Unauthorized|not accept|invalid|denied", answer, re.I):
            raise RuntimeError("no answer from the provider: " + answer[:300])
        return {"answer": answer[:300]}

    def mic(self):
        """The microphone: Android asks once, for the WebView's request."""
        d = self.d
        # Speech through a service (OpenAI, with a made-up key): the Android app has no speech engine of its own.
        provider = getattr(self, "provider", None) or next(c["id"] for c in d.api("inference_status", {})["connections"] if c["kind"] == "endpoint")
        voice = d.api("voice_settings", {"provider": provider})
        d.api("voice_settings_save", {"provider": provider, "stamp": voice["selection"]["stamp"], "system_voice": "",
                                      "stt": {"kind": "openai", "key": "sk-smoke-test-invalid"}, "tts": {"kind": "default"}})
        d.js("location.reload()")
        time.sleep(3)
        d.connect(30)
        d.until("document.getElementById('assistant-toggle')", 30)
        d.js("document.getElementById('assistant-toggle').click()")
        d.until("document.getElementById('dictate')&&document.getElementById('dictate').getBoundingClientRect().width>0", 20, "the microphone button")
        time.sleep(2)                                    # the panel has finished sliding in
        d.tap_page("#dictate")
        hit = d.wait_for("^While using the app$|^Only this time$|permission_allow_foreground_only_button", timeout=20, attrs=("text", "resource-id"))
        d.shot("mic-permission")
        d.tap_text("^While using the app$|permission_allow_foreground_only_button|^Allow$", attrs=("text", "resource-id"), timeout=10)
        time.sleep(3)
        granted = bool(re.search(r"RECORD_AUDIO: granted=true", d.sh(f"dumpsys package {PACKAGE}", check=False)))
        d.shot("mic-after")
        d.js("document.getElementById('dictate')?.click()")
        d.js("document.getElementById('assistant-toggle')?.click()")
        return {"prompt": True, "granted": granted}

    def signin(self):
        """Continue with ChatGPT reaches OpenAI's sign-in page (browser, or inside the app without one) and comes back."""
        d = self.d
        d.api("inference_status", {})
        d.api("inference_select", {"id": "chatgpt"})          # an earlier step may have chosen another connection
        d.js("document.querySelectorAll('dialog[open]').forEach(x=>x.close())")
        d.js("document.getElementById('account').click()")
        time.sleep(1.5)
        d.js("(()=>{const b=[...document.querySelectorAll('#mb button,#mb [role=tab]')].find(b=>/ChatGPT/.test(b.textContent));b&&b.click()})()")
        d.until("[...document.querySelectorAll('#mb button')].some(b=>/Continue with ChatGPT/.test(b.textContent))", 20, "Continue with ChatGPT")
        d.js("[...document.querySelectorAll('#mb button')].find(b=>/Continue with ChatGPT/.test(b.textContent)).click()")
        time.sleep(6)
        focus = d.focused()
        page = ""
        try:
            page = d.js("location.href")
        except Exception:
            pass
        d.shot("openai-sign-in")
        outside = PACKAGE not in focus.split("mCurrentFocus")[-1]
        reached = "auth.openai.com" in page or "openai" in focus.lower() or outside
        # Back to the app, as the browser's "Return to MarkZeroPDF" link does.
        d.sh(f"am start -a android.intent.action.VIEW -d markzeropdf://signed-in {PACKAGE}", check=False)
        time.sleep(3)
        d.connect()
        back = d.js("location.href")
        d.shot("signin-returned")
        if not reached:
            raise RuntimeError(f"OpenAI's page was not reached: focus {focus!r}, page {page!r}")
        return {"opened_in": "browser" if outside else "app", "page": page[:120], "returned_to": back}

    def background(self):
        """Android ends the app in the background; coming back starts the service again and shows the same page."""
        d = self.d
        review = self.review or d.js("(async()=>{const c=await (await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();return c.reviews.filter(r=>!r.project).at(-1)?.id})()")
        d.js(f"location.href='/?pdf={review}'")
        time.sleep(2)
        d.connect(20)
        d.until("document.querySelector('#paper canvas, #paper img')", 40)
        before = d.js("location.pathname+location.search")
        d.sh("input keyevent KEYCODE_HOME")
        time.sleep(2)
        d.sh(f"am kill {PACKAGE}")
        time.sleep(2)
        alive = d.sh(f"pidof {PACKAGE}", check=False).strip()
        d.sh("logcat -c", check=False)
        d.sh(f"am start -W -n {ACTIVITY}")
        d.connect(60)
        d.until("document.querySelector('#paper canvas, #paper img, [data-open-pdf]')", 60)
        after = d.js("location.pathname+location.search")
        d.shot("after-process-death")
        return {"killed": not alive, "before": before, "after": after}

    def openwith(self):
        """Open with: a PDF tapped in Android's Files app opens in MarkZeroPDF (a content:// URI with a read grant)."""
        d = self.d
        name = "Shared.pdf"                               # short, so the Files app shows the whole name
        d.adb("push", self.a.pdf, "/sdcard/Download/" + name)
        d.sh("touch /sdcard/Download/" + name, check=False)          # the newest file: first in the Files app
        d.sh("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/" + name, check=False)
        d.sh("am start -f 0x10008000 -a android.intent.action.VIEW -d content://com.android.externalstorage.documents/document/primary%3ADownload "
             "-t vnd.android.document/directory", check=False)
        time.sleep(3)
        for _ in range(8):                                # the Files app may open at the top of the storage, or scrolled
            if d.find("^" + re.escape(name) + "$", attrs=("text",)):
                break
            if d.find("^Download$", attrs=("text",)) and not d.find("Files in Download", attrs=("text",)):
                d.tap_text("^Download$", attrs=("text",))
            else:
                d.sh("input swipe 540 1900 540 900 400")
            time.sleep(1.5)
        d.shot("files-app")
        d.tap_text("^" + re.escape(name) + "$", attrs=("text",), timeout=15)
        time.sleep(3)
        chooser = d.find("MarkZeroPDF", attrs=("text",))
        if chooser and PACKAGE not in d.focused().split("mCurrentFocus")[-1].split("\n")[0]:
            d.shot("open-with-chooser")
            d.tap_text("MarkZeroPDF", attrs=("text",))
            time.sleep(1)
            if d.find("^Just once$|^JUST ONCE$", attrs=("text",)):
                d.tap_text("^Just once$|^JUST ONCE$", attrs=("text",))
        time.sleep(4)
        d.connect()
        d.until("document.querySelector('#paper canvas, #paper img')", 40, "the sheet of the PDF that was handed over")
        # The same bytes as a PDF opened before: MarkZeroPDF shows that review again, named after the file it came as.
        named = d.until("(async()=>{const c=await (await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();"
                        "return c.reviews.filter(r=>!r.project).map(r=>r.name).find(n=>/Shared/.test(n))})()", 20, "the review of Shared.pdf")
        events = [e["action"] for e in d.api("events_list", {"review": d.js("(async()=>{const c=await (await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();return c.reviews.find(r=>/Shared/.test(r.name)).id})()"), "latest": True, "limit": 3})]
        d.shot("opened-with")
        return {"review": named, "events": events, "focus": d.focused().split("\n")[0][-90:]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--serial", required=True)
    ap.add_argument("--adb-port", type=int, default=int(os.environ.get("ANDROID_ADB_SERVER_PORT", 5037)))
    ap.add_argument("--apk", help="install this (debug) APK first")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--keep", action="store_true", help="keep the app's data")
    a = ap.parse_args()
    d = Device(a.serial, a.adb_port, a.out)
    smoke = Smoke(d, a)
    only = [s for s in a.only.split(",") if s]
    if only and "launch" not in only:
        d.connect()
        smoke.port = int(re.search(r":(\d+)", d.js("location.origin")).group(1))
        if any(s not in ("token", "mic", "ai", "signin") for s in only):
            smoke.review = d.js("new URLSearchParams(location.search).get('pdf')") or d.js("(async()=>{const c=await (await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();return c.reviews.filter(r=>!r.project).at(-1)?.id})()")
            if smoke.review:
                smoke.doc = d.api("sources_list", {"review": smoke.review})[0]["id"]
    ok = smoke.run(only)
    print(json.dumps({"passed": smoke.report["passed"], "failed": smoke.report["failed"]}))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
