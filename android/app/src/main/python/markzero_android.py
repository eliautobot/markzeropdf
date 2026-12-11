"""The Android app's side of MarkZeroPDF: starts the service in this process and connects it to Android.

MainActivity (Java) calls start() once per process, on a background thread, with the program folder it unpacked from
assets/markzero.zip, and an object (com.markzeropdf.app.Host) whose methods this module calls back for what only
Android can do: printing, and installing an update. Everything else is MarkZeroPDF itself, unchanged.
"""
import os
import sys
import threading
import time
import traceback

_state = {"server": None, "url": None, "thread": None, "error": None}
_lock = threading.Lock()


def _system_certificates(cache_dir):
    """One PEM file of the certificates Android trusts, for Python's TLS (anthropic's HTTP stack reads only files).

    Android keeps them as single files named by OpenSSL's old subject hash, which SSL_CERT_DIR cannot use."""
    for folder in ("/apex/com.android.conscrypt/cacerts", "/system/etc/security/cacerts"):
        if os.path.isdir(folder):
            names = sorted(os.listdir(folder))
            bundle = os.path.join(cache_dir, "system-certificates.pem")
            with open(bundle + ".part", "w", encoding="ascii", errors="ignore") as out:
                for name in names:
                    try:
                        with open(os.path.join(folder, name), encoding="ascii", errors="ignore") as f:
                            text = f.read()
                    except OSError:
                        continue
                    start = text.find("-----BEGIN CERTIFICATE-----")
                    end = text.find("-----END CERTIFICATE-----")
                    if start >= 0 and end > start:
                        out.write(text[start:end + 25] + "\n")
            os.replace(bundle + ".part", bundle)
            return bundle
    return None


class _Printer:
    """printing.host_printer: hands a finished PDF of the sheets to Android's print dialog."""
    name = "Android printing"

    def __init__(self, host, paper):
        self.host, self.paper = host, paper

    def print(self, path, title, paper, landscape):
        self.host.print(path, title, paper, bool(landscape))


class _Installer:
    """updates.host_installer: hands a checked APK to Android's installer, which asks the person to confirm."""
    def __init__(self, host):
        self.host = host

    def allowed(self):
        return bool(self.host.canInstallPackages())

    def install(self, path, version):
        problem = self.host.installUpdate(path, version)
        if problem:
            import store
            raise store.Problem(str(problem), 409)


def start(app_dir, data_dir, cache_dir, port, token, user, paper, host, signin_return, test_update_api=""):
    """Start MarkZeroPDF's service on 127.0.0.1 and return its port. Port 0, or a taken port, gets a free one."""
    with _lock:
        if _state["server"] is not None:
            return _state["server"].server_port
        os.makedirs(data_dir, exist_ok=True)
        os.makedirs(cache_dir, exist_ok=True)
        os.environ.update({
            "MARKZERO_PLATFORM": "android",           # updates.kind() == "android", no on-device speech
            "MARKZERO_DATA": data_dir,                 # the records, in the app's private storage
            "MARKZERO_ACCESS_TOKEN": token,            # other apps on the phone can reach 127.0.0.1: not without this
            "MARKZERO_SIGNIN_RETURN": signin_return,   # a ChatGPT sign-in finished in the browser links back here
            "USER": user, "LOGNAME": user,             # the name the activity log uses until the person sets one
            "TMPDIR": cache_dir,
        })
        if test_update_api:                            # a test build: releases come from a stand-in for GitHub
            os.environ["MARKZERO_UPDATE_API"] = test_update_api
        bundle = _system_certificates(cache_dir)
        if bundle:
            os.environ["SSL_CERT_FILE"] = bundle
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)
        os.chdir(app_dir)
        t0 = time.perf_counter()
        import qc
        import printing
        import updates
        printing.host_printer = _Printer(host, paper)
        updates.host_installer = _Installer(host)
        print(f"MarkZeroPDF {qc.VERSION}: program imported in {time.perf_counter() - t0:.2f} s", flush=True)

        for attempt in (int(port or 0), 0):
            ready, failed = threading.Event(), []

            def run(chosen=attempt):
                try:
                    qc.serve(chosen, token=token, ready=lambda server: (_state.update(server=server), ready.set()))
                except BaseException as e:      # noqa: BLE001 - reported to the app, which shows it
                    failed.append(e)
                    if not ready.is_set():
                        traceback.print_exc()
                    ready.set()
                finally:
                    _state["server"] = None
                    ready.set()          # also when serve() found the port taken by an earlier copy and returned

            thread = threading.Thread(target=run, name="markzeropdf-service", daemon=True)
            thread.start()
            ready.wait(60)
            if _state["server"] is not None:
                _state["thread"] = thread
                _state["url"] = f"http://127.0.0.1:{_state['server'].server_port}"
                print(f"MarkZeroPDF serves {_state['url']} ({time.perf_counter() - t0:.2f} s)", flush=True)
                return _state["server"].server_port
            if attempt == 0:
                break
        raise RuntimeError("The service did not start: " + (str(failed[0]) if failed else "no answer"))


def running():
    """Whether the service of this process still answers."""
    server, thread = _state["server"], _state["thread"]
    return bool(server is not None and thread is not None and thread.is_alive())


def stop():
    server = _state["server"]
    if server is not None:
        server.shutdown()
        if _state["thread"] is not None:
            _state["thread"].join(10)
    _state.update(server=None, thread=None)


def open_pdf(path, name):
    """Open a PDF that Android handed over (Open with, Share), the way the desktop's Open with does; return its review."""
    import qc
    from pathlib import Path
    size = os.path.getsize(path)
    if size > qc.FILE_LIMIT:
        raise RuntimeError(f"{name} is {size / 1048576:.0f} MB. MarkZeroPDF opens PDFs of up to {qc.FILE_LIMIT // 1048576} MB.")
    import base64
    content = base64.b64encode(Path(path).read_bytes()).decode()
    # No path: Android's file is a copy; Save asks where to save, as for a PDF opened from the picker.
    result = qc.call(_state["url"], "pdf_open", {"name": name, "content": content}, os.environ.get("USER", "Reviewer"), qc.OPENED_BY_HAND)
    return result["review"]


def installer_returned(installed, message):
    """Android's installer closed and this app still runs: the update did not happen (see updates.installer_returned)."""
    import updates
    updates.installer_returned(bool(installed), message or "")
