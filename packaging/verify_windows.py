"""Starts what build_windows.py made and checks that it really works.

    python packaging\\build_windows.py --out <folder> --verify        build, then check
    python packaging\\verify_windows.py --out <folder>                check an earlier build again

Everything it starts runs on scratch folders under <folder>\\verify: the review records, the per-user folder
(LOCALAPPDATA) and the Temp folder all point there, so nothing that belongs to the person running the build is
read or changed. Only processes this script started are ever stopped. Ports are taken from the free ones
Windows hands out, except in the one check of the app's own port choice, which starts at the app's default.
Every launcher is started with --no-window and Setup with /quiet, so nothing appears on the screen, and the
checks make sure of that: no launcher may have started a browser.

One thing cannot be pointed elsewhere: what Setup writes into this person's part of the Windows registry. That is
the entry in Windows' list of installed apps, and the entries that make Windows offer MarkZeroPDF for PDF files.
They are written, checked and removed again; the program that opens this person's PDFs is never changed, and the
checks make sure of that too. Setup tells Windows when it has changed those entries, as every installer does, and
Windows may then draw its icons afresh. If MarkZeroPDF is already installed for this person, or Windows already
offers a MarkZeroPDF.exe for their PDF files because they picked one by hand, the test installation is made with
/noregister: nothing is written to the registry, and the checks make sure it stayed as it was.

What this script cannot check is listed at the end of its output, every time.
"""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import winreg

sys.dont_write_bytecode = True
PACKAGING = Path(__file__).resolve().parent
sys.path.insert(0, str(PACKAGING))
import build_windows
from bundle_packages import BuildProblem, normalize
import make_icons

APP = build_windows.APP
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP
CLASSES = "Software\\Classes\\"
PDF_KIND = f"{APP}.pdf"                  # the name Setup gives "a PDF, as MarkZeroPDF opens it" (packaging\setup\OpenWith.cs)
WEB = urllib.request.build_opener(urllib.request.ProxyHandler({}))       # this computer only, never through a proxy


class Results:
    """Collects what passed, failed and was not checked, and prints each as it happens."""

    def __init__(self):
        self.passed, self.failed, self.skipped = [], [], []

    def section(self, title):
        print(f"\n{title}", flush=True)

    def ok(self, name, evidence=""):
        self.passed.append(name)
        print(f"  PASS  {name}" + (f": {evidence}" if evidence else ""), flush=True)

    def fail(self, name, evidence=""):
        self.failed.append(name)
        print(f"  FAIL  {name}" + (f": {evidence}" if evidence else ""), flush=True)

    def check(self, condition, name, evidence=""):
        (self.ok if condition else self.fail)(name, evidence)
        return bool(condition)

    def skip(self, name, reason):
        self.skipped.append((name, reason))


# ---------------------------------------------------------------------------------------------------------------
# Small tools
# ---------------------------------------------------------------------------------------------------------------

def free_port():
    """A port nobody is using, chosen by Windows from its range for temporary ports."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def port_answers(port):
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def ask(url, payload=None, timeout=10):
    """GET, or POST JSON the way an agent does. Returns (status, body text)."""
    headers = {"Content-Type": "application/json", "X-Actor": "Packaging test"} if payload is not None else {}
    request = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(), headers=headers)
    try:
        with WEB.open(request, timeout=timeout) as reply:
            return reply.status, reply.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as problem:
        return problem.code, problem.read().decode("utf-8", "replace")


def health(port, seconds=0):
    """What /health answers on a port, or None. Waits up to the given time for an answer."""
    deadline = time.time() + seconds
    while True:
        try:
            status, body = ask(f"http://127.0.0.1:{port}/health", timeout=3)
            answer = json.loads(body)
            if status == 200 and isinstance(answer, dict):
                return answer
        except (OSError, ValueError):
            pass
        if time.time() >= deadline:
            return None
        time.sleep(0.25)


def wait_until(condition, seconds):
    deadline = time.time() + seconds
    while not condition():
        if time.time() >= deadline:
            return False
        time.sleep(0.2)
    return True


def contains_item(value, key, wanted):
    """Whether a JSON answer holds, at any depth, an object whose key has the wanted value."""
    if isinstance(value, dict):
        return value.get(key) == wanted or any(contains_item(inner, key, wanted) for inner in value.values())
    if isinstance(value, list):
        return any(contains_item(inner, key, wanted) for inner in value)
    return False


KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL.OpenProcess.restype = wintypes.HANDLE
KERNEL.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
KERNEL.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
KERNEL.CloseHandle.argtypes = [wintypes.HANDLE]
KERNEL.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
KERNEL.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]


class ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


KERNEL.Process32FirstW.argtypes = KERNEL.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]


def children_of(process_id):
    """The processes a process started and that still exist, as (id, program name)."""
    snapshot = KERNEL.CreateToolhelp32Snapshot(2, 0)
    found = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        more = KERNEL.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32ParentProcessID == process_id and is_running(entry.th32ProcessID):
                found.append((entry.th32ProcessID, entry.szExeFile))
            more = KERNEL.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        KERNEL.CloseHandle(snapshot)
    return found


def is_running(process_id):
    handle = KERNEL.OpenProcess(0x00100000 | 0x1000, False, process_id)      # may wait for it, may ask about it
    if not handle:
        return False
    try:
        return KERNEL.WaitForSingleObject(handle, 0) == 258                 # 258: still running
    finally:
        KERNEL.CloseHandle(handle)


def files_of(folder):
    """Every file below a folder with its size and time of last change."""
    return {path.relative_to(folder).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in sorted(Path(folder).rglob("*")) if path.is_file()}


def fingerprint(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def icons_inside(program):
    """The icon pictures built into a Windows program file, as {size in pixels: the picture's own bytes}.

    The file is opened as data only: nothing in it is run.
    """
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    listed = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    for name, result, arguments in (("LoadLibraryExW", wintypes.HMODULE, (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)),
                                    ("EnumResourceNamesW", wintypes.BOOL, (wintypes.HMODULE, ctypes.c_void_p, listed, ctypes.c_void_p)),
                                    ("FindResourceW", wintypes.HRSRC, (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)),
                                    ("SizeofResource", wintypes.DWORD, (wintypes.HMODULE, wintypes.HRSRC)),
                                    ("LoadResource", wintypes.HGLOBAL, (wintypes.HMODULE, wintypes.HRSRC)),
                                    ("LockResource", ctypes.c_void_p, (wintypes.HGLOBAL,)),
                                    ("FreeLibrary", wintypes.BOOL, (wintypes.HMODULE,))):
        getattr(kernel, name).restype, getattr(kernel, name).argtypes = result, arguments
    icon_group, icon_picture = 14, 3                        # the two kinds of icon data in a program file
    module = kernel.LoadLibraryExW(str(program), None, 0x22)
    if not module:
        raise OSError(f"{program} could not be read as a program file (Windows error {ctypes.get_last_error()})")
    try:
        def stored(kind, name):
            found = kernel.FindResourceW(module, name, kind)
            if not found:
                raise OSError(f"{program} has no icon data numbered {name}")
            return ctypes.string_at(kernel.LockResource(kernel.LoadResource(module, found)), kernel.SizeofResource(module, found))

        groups = []
        # A name below 65536 is a number, which is how compilers name the app icon; a named one would be a string.
        kernel.EnumResourceNamesW(module, icon_group, listed(lambda module, kind, name, extra: groups.append(name) or True), None)
        numbered = [name for name in groups if name and name < 0x10000]
        if not numbered:
            return {}
        group = stored(icon_group, numbered[0])
        pictures = {}
        for place in range(struct.unpack_from("<HHH", group, 0)[2]):
            wide, _, _, _, _, _, _, number = struct.unpack_from("<BBBBHHIH", group, 6 + 14 * place)
            pictures[wide or 256] = stored(icon_picture, number)
        return pictures
    finally:
        kernel.FreeLibrary(module)


def check_icon(results, program, name):
    """A program file must carry the app icon exactly as packaging\\app.ico holds it, every size of it."""
    wanted = make_icons.icon_pictures(build_windows.ICON.read_bytes())
    try:
        inside = icons_inside(program)
    except (OSError, struct.error) as problem:
        return results.fail(name, str(problem))
    wrong = sorted(size for size in set(wanted) | set(inside) if wanted.get(size) != inside.get(size))
    results.check(not wrong, name, f"{len(inside)} pictures of {', '.join(str(size) for size in sorted(inside))} pixels, each the same as in packaging\\app.ico"
                  if not wrong else f"missing or different at {', '.join(str(size) for size in wrong)} pixels")


def check_browser_icon(results, stage):
    """The icon that a browser tab and the title bar of the app window show: app\\web\\favicon.ico.

    It must show the same pictures as the programs do, hold the sizes a tab takes, and be short enough for a
    browser to read all of it (make_icons.py says why: BROWSER).
    """
    name = "the icon of the browser tab and of the app window's title bar has the programs' own pictures, few enough for a browser to read them all"
    wanted = make_icons.icon_pictures(build_windows.ICON.read_bytes())
    try:
        shown = make_icons.icon_pictures((stage / "app" / "web" / "favicon.ico").read_bytes())
    except (OSError, ValueError) as problem:
        return results.fail(name, f"app\\web\\favicon.ico cannot be used: {problem}")
    sizes = ", ".join(str(size) for size in sorted(shown))
    different = sorted(size for size, picture in shown.items() if wanted.get(size) != picture)
    if different:
        return results.fail(name, f"not the programs' picture at {', '.join(str(size) for size in different)} pixels")
    results.check({16, 32} <= set(shown) and len(shown) <= make_icons.BROWSER_READS, name,
                  f"{len(shown)} pictures of {sizes} pixels; a tab takes 16 or 32, and a browser reads the largest {make_icons.BROWSER_READS}")


def run(command, environment, cwd=None, seconds=300):
    """Run a program to its end. Returns (exit code, what it printed)."""
    done = subprocess.run([str(part) for part in command], env=environment, cwd=cwd, capture_output=True, timeout=seconds)
    text = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    return done.returncode, text


def run_apart(command, environment, seconds=300):
    """Run a program to its end. Returns (exit code, the lines it wrote to its output, what it wrote as errors)."""
    done = subprocess.run([str(part) for part in command], env=environment, capture_output=True, stdin=subprocess.DEVNULL, timeout=seconds)
    lines = [line.strip() for line in done.stdout.decode("utf-8", "replace").splitlines()]
    return done.returncode, lines, done.stderr.decode("utf-8", "replace").strip()


def first_line(text):
    return text.splitlines()[0] if text else ""


def plain(text):
    """A text with every letter outside plain English written as its number, so that it reads the same in any console."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def small_pdf(path, words):
    """Write a PDF of one page with a few words on it. Written out by hand, so that making it needs no package."""
    drawing = f"BT /F1 24 Tf 72 700 Td ({words}) Tj ET".encode("ascii")
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>",
             b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"\nendstream",
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    content, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(content))                  # a PDF ends with a table of where each part begins
        content += b"%d 0 obj\n" % number + part + b"\nendobj\n"
    table = len(content)
    content += b"xref\n0 %d\n0000000000 65535 f \n" % (len(parts) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    content += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(parts) + 1, table)
    Path(path).write_bytes(content)


class Started:
    """A launcher this script started with --no-window, with the address it printed."""

    def __init__(self, program, arguments, environment):
        self.process = subprocess.Popen([str(program), "--no-window", *[str(part) for part in arguments]], env=environment,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        self.lines = []
        self.reader = threading.Thread(target=lambda: self.lines.extend(line.decode("utf-8", "replace").strip() for line in self.process.stdout), daemon=True)
        self.reader.start()

    def address(self, seconds=120):
        """The address the launcher wrote to its output, or None when it wrote none in time."""
        wait_until(lambda: self.lines or self.process.poll() is not None, seconds)
        time.sleep(0.2)
        return self.lines[0] if self.lines else None

    def output(self, count, seconds=120):
        """The first lines the launcher wrote to its output, once it has written that many or has ended."""
        wait_until(lambda: len(self.lines) >= count or self.process.poll() is not None, seconds)
        time.sleep(0.2)
        return self.lines[:count]

    def errors(self):
        return self.process.stderr.read().decode("utf-8", "replace").strip() if self.process.poll() is not None else ""

    def service(self):
        """The service process the launcher started: its only pythonw.exe child."""
        found = [process_id for process_id, name in children_of(self.process.pid) if name.lower() == "pythonw.exe"]
        return found[0] if len(found) == 1 else None

    def ended(self, seconds):
        try:
            self.process.wait(seconds)
            return True
        except subprocess.TimeoutExpired:
            return False

    def stop_for_cleanup(self):
        """End this launcher if a check left it running. Ending the launcher ends its service."""
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(30)


# ---------------------------------------------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------------------------------------------

def check_python(results, stage, scratch, report, base_environment):
    results.section("A. The private Python")
    python = stage / "runtime" / "python.exe"
    program = stage / "app" / "qc.py"
    records = scratch / "records-check"
    environment = dict(base_environment, MARKZERO_DATA=str(records))

    code, text = run([python, "-B", program, "check"], environment, cwd=stage)
    results.check(code == 0, "runtime\\python.exe -B app\\qc.py check", f"exit code {code}" + (f"; it printed: {text}" if text else "; it printed nothing"))

    # The same from another folder, with settings that would lead a normal Python to other modules.
    trap = scratch / "trap"
    trap.mkdir(parents=True, exist_ok=True)
    for name in ("sitecustomize.py", "usercustomize.py", "store.py", "distribution.py", "json.py", "fitz.py", "pymupdf.py"):
        (trap / name).write_text("raise SystemExit('a file outside the packaged Python was imported: ' + __file__)\n", encoding="utf-8")
    misled = dict(environment, PYTHONPATH=str(trap), PYTHONHOME=str(trap / "no-such-python"), PYTHONSTARTUP=str(trap / "sitecustomize.py"))
    code, text = run([python, "-B", program, "check"], misled, cwd=trap)
    results.check(code == 0, "the same from another folder, with PYTHONPATH and PYTHONHOME pointing at a trap",
                  f"exit code {code}" + (f"; it printed: {text}" if text else ""))

    # A command that nothing tells where the records are (a backup, say) must look where the launcher keeps them,
    # and never in the program folder.
    code, text = run([python, "-I", "-B", "-c", "import distribution, store; print(distribution.packaged()); print(store.DATA)"],
                     base_environment, cwd=trap)
    lines = text.splitlines()
    expected = (Path(base_environment["LOCALAPPDATA"]) / APP / "workspace").resolve()
    results.check(code == 0 and len(lines) == 2 and lines[0] == "True" and Path(lines[1]) == expected,
                  "a command run with the private Python, told nothing, looks for the records in the person's own folder",
                  f"exit code {code}; it knows it is the Windows app: {lines[0] if lines else '?'}; records: {lines[1] if len(lines) > 1 else text}")

    # The exit code of "check" does not cover the optional packages, so every needed module is imported by name,
    # and each package does a small piece of real work.
    distribution = build_windows.load_program_description()
    bundled = {normalize(entry["name"]) for entry in report["packages"]}
    for isolated, how in ((True, "started as the launcher starts it (-I -B)"), (False, "started plainly (-B), with the trap settings")):
        work = scratch / ("probe-isolated" if isolated else "probe-plain")
        work.mkdir(parents=True, exist_ok=True)
        try:
            probe = build_windows.probe_runtime(stage, work, distribution, bundled, isolated=isolated)
        except BuildProblem as problem:
            results.fail(f"self-check of the private Python, {how}", str(problem))
            continue
        loaded = ", ".join(f"{entry['module']} ({entry['result'].split(',')[0]})" for entry in probe["modules"])
        results.check(not probe["problems"], f"self-check of the private Python, {how}",
                      "; ".join(probe["problems"]) if probe["problems"] else
                      f"imported {loaded}; all {probe['program_modules']} program modules load; "
                      f"{len(probe['module_files'])} module files and {len(probe['libraries'])} libraries came from the package, "
                      f"{probe['windows_libraries']} libraries from Windows, none from this computer's own Python; "
                      f"the \"site\" step did not run; search path: {probe['path']}")
        if isolated:
            for title, outcome in probe["checks"].items():
                results.check(not outcome.startswith("FAILED"), f"real work, {title}", outcome)
            for entry in probe["not_bundled"]:
                print(f"  NOTE  not in this package, so not imported: {entry['module']} ({entry['package']}, {entry['purpose']})")
            for path in probe["other_libraries"]:
                print(f"  NOTE  a library that other software on this computer adds to every program: {path}")


def check_service(results, stage, scratch, report, base_environment):
    results.section("B. The service, started straight from the package")
    port = free_port()
    records = scratch / "records-service"
    environment = dict(base_environment, MARKZERO_DATA=str(records), MARKZERO_PORT=str(port))
    output = open(scratch / "service-output.txt", "wb")
    service = subprocess.Popen([str(stage / "runtime" / "pythonw.exe"), "-I", "-B", str(stage / "app" / "qc.py"), "serve", "--port", str(port)],
                               env=environment, cwd=stage / "app", stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        answer = health(port, 90)
        results.check(answer is not None and answer.get("service") == "markzeropdf" and answer.get("version") == report["version"],
                      f"GET {url}/health", json.dumps(answer))
        status, body = ask(url + "/api/project_create", {"id": "T", "name": "Test"})
        results.check(status == 200, "POST /api/project_create {\"id\": \"T\", \"name\": \"Test\"}", f"HTTP {status}: {body[:160]}")
        status, body = ask(url + "/api/catalog", {})
        try:
            listed = contains_item(json.loads(body), "id", "T")
        except ValueError:
            listed = False
        results.check(status == 200 and listed, "POST /api/catalog {} lists project T", f"HTTP {status}: {body[:200]}")
        status, body = ask(url + "/")
        results.check(status == 200 and "<html" in body.lower(), "GET / serves the app's page", f"HTTP {status}, {len(body)} characters")
        results.check((records / "reviews.sqlite3").is_file(), "the records went to the scratch folder", str(records / "reviews.sqlite3"))
    finally:
        service.terminate()                      # exactly the process started above
        ended = True
        try:
            service.wait(30)
        except subprocess.TimeoutExpired:
            ended = False
        output.close()
    results.check(ended and wait_until(lambda: not port_answers(port), 10), "the service this script started was stopped",
                  f"process {service.pid} ended; port {port} no longer answers")


def check_launcher(results, stage, scratch, report, base_environment):
    results.section(f"C. The launcher, {APP}.exe --no-window")
    launcher = stage / f"{APP}.exe"
    user = Path(base_environment["LOCALAPPDATA"]) / APP
    records = scratch / "records-launcher"
    port = free_port()
    address_file = scratch / "address.txt"
    address_file.unlink(missing_ok=True)

    # 1. Named port and records folder.
    first = Started(launcher, ["--port", port, "--data", records, "--url-file", address_file], base_environment)
    try:
        address = first.address()
        results.check(address == f"http://127.0.0.1:{port}", "it writes the address to its output", repr(address) + (f"; errors: {first.errors()}" if not address else ""))
        results.check(address_file.is_file() and address_file.read_text(encoding="utf-8").strip() == address, "it writes the address to the --url-file", str(address_file))
        answer = health(port, 10)
        results.check(answer is not None and answer.get("service") == "markzeropdf", f"GET http://127.0.0.1:{port}/health", json.dumps(answer))
        service = first.service()
        results.check(service is not None, "the service is a pythonw.exe process started by the launcher", f"launcher {first.process.pid}, service {service}")
        logs = sorted(user.glob("instances/*/logs/service.log"))
        results.check(len(logs) == 1 and logs[0].stat().st_size > 0, "it keeps a log in the per-user folder", str(logs[0]) if logs else "no log found")
        results.check((records / "reviews.sqlite3").is_file(), "the records are in the --data folder", str(records / "reviews.sqlite3"))

        # 2. A second start for the same records must not start a second service.
        second = Started(launcher, ["--port", port, "--data", records], base_environment)
        try:
            again = second.address(90)
            results.check(second.ended(30) and second.process.returncode == 0 and again == address,
                          "a second start reports the running copy and ends", f"exit code {second.process.returncode}, address {again!r}")
            results.check(first.service() == service and not children_of(second.process.pid), "no second service was started",
                          f"still one service, process {service}")
            # A start with --no-window must not make the running copy open its window either.
            time.sleep(2)                        # a browser, had one been asked for, would be running by now
            others = sorted(name for _, name in children_of(first.process.pid) if name.lower() != "pythonw.exe")
            results.check(not others and not windows_opened(user), "the second start made no window appear",
                          "the running launcher started nothing but the service" if not others else f"the running launcher also started: {others}")
        finally:
            second.stop_for_cleanup()

        # 3. --quit stops it, and the service with it.
        code, text = run([launcher, "--quit", "--data", records], base_environment, seconds=60)
        results.check(code == 0 and first.ended(30) and first.process.returncode == 0, "--quit ends the running launcher",
                      f"--quit exit code {code}; launcher exit code {first.process.returncode}" + (f"; {text}" if text else ""))
        results.check(service is not None and wait_until(lambda: not is_running(service), 15) and wait_until(lambda: not port_answers(port), 10),
                      "the service ended with it", f"process {service} is gone; port {port} no longer answers")
    finally:
        first.stop_for_cleanup()

    # 4. The port is remembered, and moved only when another program has it.
    settings = user / "app.json"
    user.mkdir(parents=True, exist_ok=True)
    moved = None
    remembered = free_port()
    settings.write_text(json.dumps({"port": remembered}), encoding="utf-8")

    def start_default():
        started = Started(launcher, [], base_environment)
        return started, started.address()

    def stop(started):
        run([launcher, "--quit"], base_environment, seconds=60)
        if not started.ended(30):
            started.stop_for_cleanup()

    started, address = start_default()
    try:
        results.check(address == f"http://127.0.0.1:{remembered}", "with no switches it uses the port saved in app.json", f"saved {remembered}, address {address!r}")
        results.check((user / "workspace" / "reviews.sqlite3").is_file(), "with no switches the records are in the per-user folder",
                      str(user / "workspace" / "reviews.sqlite3"))
    finally:
        stop(started)
    with socket.socket() as squatter:                         # another program takes the remembered port
        squatter.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        squatter.bind(("127.0.0.1", remembered))
        squatter.listen(1)
        started, address = start_default()
        try:
            moved = json.loads(settings.read_text(encoding="utf-8")).get("port") if address else None
            results.check(address is not None and address != f"http://127.0.0.1:{remembered}" and address == f"http://127.0.0.1:{moved}"
                          and health(moved or 0) is not None,
                          "when another program has the saved port, it moves to a free one and saves that", f"address {address!r}, app.json now says {moved}")
        finally:
            stop(started)
    started, address = start_default()
    try:
        results.check(address == f"http://127.0.0.1:{moved}", "the next start uses the new port again", f"address {address!r}")
    finally:
        stop(started)

    # 5. If the launcher is ended by force, Windows ends the service too.
    port = free_port()
    forced = Started(launcher, ["--port", port, "--data", records], base_environment)
    try:
        forced.address()
        service = forced.service()
        alive = service is not None and health(port, 10) is not None
        forced.process.kill()                    # the launcher this script started
        forced.process.wait(30)
        results.check(alive and wait_until(lambda: not is_running(service), 15) and wait_until(lambda: not port_answers(port), 10),
                      "when the launcher is ended by force, the service ends too", f"service process {service} is gone; port {port} no longer answers")
    finally:
        forced.stop_for_cleanup()


def check_pdf_argument(results, stage, scratch, report, base_environment):
    """What Windows does when a person opens a PDF with MarkZeroPDF: it starts the launcher with the file's name.

    Checked here without a window: the launcher then opens the PDF in the service and writes out where it is shown.
    """
    results.section(f"D. The launcher with a PDF file, {APP}.exe --no-window <PDF file>")
    launcher = stage / f"{APP}.exe"
    records = scratch / "records-pdf"
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    where = ["--port", port, "--data", records]
    # Both names have letters from other languages (n with a tilde, a Greek omega): a file's name has to arrive
    # as it is, in the service and in what the launcher writes, whatever the language of the computer.
    pdf = scratch / "opened on its own, señal Ω.pdf"
    small_pdf(pdf, "Packaging test")
    not_a_pdf = scratch / "notes, señal Ω.txt"
    not_a_pdf.write_text("These are notes, not a PDF.\n", encoding="utf-8")

    code, lines, errors = run_apart([launcher, "--no-window", "--quit", pdf, "--data", records], base_environment, seconds=60)
    results.check(code == 2 and not lines and "--quit" in first_line(errors), "--quit together with a file is refused with exit code 2 and a message",
                  f"exit code {code}; {first_line(errors)}")

    # 1. Nothing is running: the launcher starts the service, opens the PDF in it, and stays.
    first = Started(launcher, [pdf, *where], base_environment)
    try:
        lines = first.output(2)
        shown = lines[1] if len(lines) == 2 else ""
        review = shown[len(url + "/?pdf="):] if shown.startswith(url + "/?pdf=") else ""
        results.check(lines[:1] == [url] and review != "", "it writes the service's address and, on the next line, the address that shows the PDF",
                      repr(lines) + (f"; errors: {first.errors()}" if not review else ""))
        status, body = ask(url + "/api/catalog", {})
        try:
            listed = [entry for entry in json.loads(body).get("reviews", []) if entry.get("id") == review]
        except (ValueError, AttributeError):
            listed = []
        results.check(status == 200 and len(listed) == 1 and listed[0].get("project") is None and listed[0].get("name") == pdf.name,
                      "the service has the PDF on its own: under its file name, in no project", f"HTTP {status}: {plain(body[:200])}")
        status, body = ask(shown) if review else (0, "")
        results.check(status == 200 and "<html" in body.lower(), "the address that shows the PDF serves the app's page", f"HTTP {status}, {len(body)} characters")
        service = first.service()

        # 2. A later start with a file, which is how every further PDF arrives while MarkZeroPDF is open.
        code, again, errors = run_apart([launcher, "--no-window", pdf, *where], base_environment)
        results.check(code == 0 and again == lines and review != "", "a later start with the same PDF ends with exit code 0 and writes the same two addresses",
                      f"exit code {code}, {again!r}" + (f"; errors: {errors}" if errors else ""))
        code, mixed, errors = run_apart([launcher, "--no-window", not_a_pdf, pdf, *where], base_environment)
        results.check(code == 1 and mixed == [url, "", shown] and review != "" and str(not_a_pdf) in errors,
                      "a file that is not a PDF: exit code 1, an empty line in its place, the reason with the file's exact name as an error, and the PDF beside it is opened all the same",
                      f"exit code {code}, {mixed!r}; the reason: {plain((errors.splitlines() or [''])[-1])[:200]}")
        time.sleep(2)                            # a browser, had one been asked for, would be running by now
        others = sorted(name for _, name in children_of(first.process.pid) if name.lower() != "pythonw.exe")
        results.check(first.service() == service and service is not None and first.process.poll() is None and not others,
                      "the later starts left the running copy as it was: one service, and nothing else started",
                      f"still one service, process {service}" if not others else f"the running launcher also started: {others}")
    finally:
        run([launcher, "--quit", "--data", records], base_environment, seconds=60)
        if not first.ended(30):
            first.stop_for_cleanup()
    results.check(first.process.returncode == 0 and wait_until(lambda: not port_answers(port), 10), "--quit ends it, and the service with it",
                  f"launcher exit code {first.process.returncode}; port {port} no longer answers")


def windows_opened(user):
    """What shows that a launcher opened an app window: lines in its logs, and browser profiles it had made.

    Every launcher in these checks is started with --no-window, so this must find nothing.
    """
    found = []
    signs = ("[launcher] Window:", "[launcher] Started ", "[launcher] No ", "[launcher] Opening a window", "[launcher] One more window")
    for log in sorted(user.glob("**/service.log")) + sorted(user.glob("**/service.old.log")):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if any(sign in line for sign in signs):
                found.append(f"{log.parent.parent.name}: {line.strip()[:200]}")
    found += [str(profile) for profile in [user / "window", *sorted(user.glob("instances/*/window"))] if profile.is_dir()]
    edge = user.parent / "Microsoft" / "Edge"
    if edge.exists():
        found.append(str(edge))
    return found


def registered_installation():
    """The folder of the MarkZeroPDF that Windows lists as installed for this person, or None."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return winreg.QueryValueEx(key, "InstallLocation")[0]
    except OSError:
        return None


def registry_values(path):
    """The values of a key in this person's part of the registry, as {name: value}. Empty when the key is not there."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return {name: value for name, value, _ in (winreg.EnumValue(key, index) for index in range(winreg.QueryInfoKey(key)[1]))}
    except OSError:
        return {}


def pdf_registration():
    """What Setup writes so that Windows offers MarkZeroPDF for PDF files; a part that is not there is left out."""
    program = CLASSES + f"Applications\\{APP}.exe"
    capabilities = f"Software\\{APP}\\Capabilities"
    found = {"kind of file": registry_values(CLASSES + PDF_KIND).get(""),
             "its icon": registry_values(CLASSES + PDF_KIND + "\\DefaultIcon").get(""),
             "its command": registry_values(CLASSES + PDF_KIND + "\\shell\\open\\command").get(""),
             "offered for .pdf": registry_values(CLASSES + ".pdf\\OpenWithProgids").get(PDF_KIND),
             "program name": registry_values(program).get("FriendlyAppName"),
             "program opens": sorted(registry_values(program + "\\SupportedTypes")) or None,
             "program command": registry_values(program + "\\shell\\open\\command").get(""),
             "default apps name": registry_values(capabilities).get("ApplicationName"),
             "default apps opens .pdf as": registry_values(capabilities + "\\FileAssociations").get(".pdf"),
             "registered application": registry_values("Software\\RegisteredApplications").get(APP)}
    return {name: value for name, value in found.items() if value is not None}


def expected_pdf_registration(installed):
    program = str(installed / f"{APP}.exe")
    command = f'"{program}" "%1"'
    return {"kind of file": "PDF Document", "its icon": program + ",0", "its command": command, "offered for .pdf": "",
            "program name": APP, "program opens": [".pdf"], "program command": command,
            "default apps name": APP, "default apps opens .pdf as": PDF_KIND, "registered application": f"Software\\{APP}\\Capabilities"}


def pdf_entries_of_others():
    """Everything about PDF files in this person's part of the registry that is not MarkZeroPDF's: the program that
    opens them, the other programs Windows offers for them, and the person's own choice. Setup must not change it."""
    offered = registry_values(CLASSES + ".pdf\\OpenWithProgids")
    offered.pop(PDF_KIND, None)
    registered = registry_values("Software\\RegisteredApplications")
    registered.pop(APP, None)
    return {".pdf": registry_values(CLASSES + ".pdf"), "offered for .pdf": offered, "registered applications": registered,
            "the person's choice": registry_values(r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\UserChoice")}


def check_setup(results, out, stage, scratch, report, base_environment):
    setup = out / f"{APP}-Setup-{report['version']}.exe"
    results.section(f"E. Setup, {setup.name}")
    installed = scratch / "installed"
    records = scratch / "records-installed"
    user = Path(base_environment["LOCALAPPDATA"]) / APP
    earlier = registered_installation()
    pdf_before, others_before = pdf_registration(), pdf_entries_of_others()
    # Windows can know a MarkZeroPDF.exe for PDF files without any installation: a person who picked the portable
    # copy by hand under "Open with" has such entries. Those are theirs as much as an installation is.
    listed = earlier is None and not pdf_before
    extra = [] if listed else ["/noregister"]
    if not listed:
        there = (f"MarkZeroPDF is installed for this person in {earlier}." if earlier is not None
                 else "Windows already offers a MarkZeroPDF.exe for this person's PDF files.")
        print(f"  NOTE  {there} The test installation is made with /noregister,")
        print("        so that is left alone, and what Setup writes into the registry is not checked.")
        results.skip("Setup's entry in Windows' list of installed apps, and its entries that offer MarkZeroPDF for PDF files",
                     "this person's registry already has entries for MarkZeroPDF; the test must not replace them")

    code, text = run([setup, "/quiet", "/noshortcuts", "/dir", installed, *extra], base_environment)
    results.check(code == 0, f"Setup /quiet /noshortcuts /dir {installed}", f"exit code {code}" + (f"; {text}" if text else ""))
    expected = files_of(stage)
    found = files_of(installed) if installed.is_dir() else {}
    added = sorted(set(found) - set(expected))
    different = [name for name in expected if name not in found or found[name][0] != expected[name][0]
                 or fingerprint(installed / name) != fingerprint(stage / name)]
    results.check(found and not different and added == ["Uninstall.exe", "installed-files.txt"],
                  "the installed files are the app folder, plus the uninstaller and the list of files",
                  f"{len(found)} files; all {len(expected)} files of the app folder are there with the same content; added: {', '.join(added)}"
                  if not different else f"{len(different)} files missing or different, for example {different[0]}")
    check_icon(results, installed / "Uninstall.exe", "the uninstaller carries MarkZeroPDF's icon in every size")
    if listed:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
                values = {winreg.EnumValue(key, index)[0]: winreg.EnumValue(key, index)[1] for index in range(winreg.QueryInfoKey(key)[1])}
        except OSError:
            values = {}
        wanted = dict(DisplayName=APP, DisplayVersion=report["version"], Publisher=build_windows.PUBLISHER, InstallLocation=str(installed),
                      DisplayIcon=str(installed / f"{APP}.exe"), UninstallString=f'"{installed / "Uninstall.exe"}" /uninstall',
                      QuietUninstallString=f'"{installed / "Uninstall.exe"}" /uninstall /quiet', NoModify=1, NoRepair=1)
        wrong = {name: values.get(name) for name, value in wanted.items() if values.get(name) != value}
        results.check(not wrong and isinstance(values.get("EstimatedSize"), int) and values["EstimatedSize"] > 1000,
                      "the entry in Windows' list of installed apps", json.dumps(values) if not wrong else f"wrong or missing: {wrong}")
        # Windows offers MarkZeroPDF for PDF files, under "Open with" and in Settings > Default apps.
        offer, wanted = pdf_registration(), expected_pdf_registration(installed)
        wrong = {name: offer.get(name) for name in wanted if offer.get(name) != wanted[name]}
        results.check(not wrong, "Setup tells Windows that MarkZeroPDF opens PDF files, with the installed MarkZeroPDF.exe as the command",
                      "; ".join(f"{name}: {value!r}" for name, value in offer.items()) if not wrong else f"wrong or missing: {wrong}")
        results.check(pdf_entries_of_others() == others_before,
                      "it does not make MarkZeroPDF the program that opens PDFs, and leaves the entries of other programs as they were",
                      f"the same before and after: the .pdf entry, {len(others_before['offered for .pdf'])} other programs offered for .pdf, "
                      f"{len(others_before['registered applications'])} other registered applications, the person's own choice")

    # The installed app runs.
    port = free_port()
    running = Started(installed / f"{APP}.exe", ["--port", port, "--data", records], base_environment)
    try:
        address = running.address()
        answer = health(port, 10)
        results.check(address == f"http://127.0.0.1:{port}" and answer is not None and answer.get("service") == "markzeropdf",
                      "the installed launcher starts the service", f"{address!r}, /health says {json.dumps(answer)}")
        status, body = ask(f"http://127.0.0.1:{port}/api/project_create", {"id": "T", "name": "Test"})
        results.check(status == 200, "a project can be made in the installed app", f"HTTP {status}")

        # While it runs, Setup must refuse and must not stop it.
        code, text = run([setup, "/quiet", "/noshortcuts", "/dir", installed, *extra], base_environment)
        results.check(code == 3 and health(port) is not None, "updating while MarkZeroPDF runs is refused, and it keeps running", f"exit code {code}; {first_line(text)}")
        code, text = run([installed / "Uninstall.exe", "/uninstall", "/quiet"], base_environment)
        results.check(code == 3 and health(port) is not None and (installed / "app" / "qc.py").is_file(),
                      "removing while MarkZeroPDF runs is refused, and it keeps running", f"exit code {code}; {first_line(text)}")
    finally:
        run([installed / f"{APP}.exe", "--quit", "--data", records], base_environment, seconds=60)
        if not running.ended(30):
            running.stop_for_cleanup()

    # Update in place. A file the person put into the folder is not Setup's to touch.
    own_file = installed / "my own notes.txt"
    own_file.write_text("not part of MarkZeroPDF\n", encoding="utf-8")
    (installed / "app" / "qc.py").write_text("damaged on purpose by the packaging test\n", encoding="utf-8")
    code, text = run([setup, "/quiet", "/noshortcuts", "/dir", installed, *extra], base_environment)
    results.check(code == 0 and own_file.is_file() and fingerprint(installed / "app" / "qc.py") == fingerprint(stage / "app" / "qc.py"),
                  "running Setup again updates in place and keeps a file that is not its own", f"exit code {code}" + (f"; {text}" if text else ""))
    if listed:
        results.check(pdf_registration() == expected_pdf_registration(installed) and pdf_entries_of_others() == others_before,
                      "after the update, what Windows was told about PDF files is the same")

    # Remove with the installation's own uninstaller, the way Windows starts it. A file that is not Setup's stays.
    logs_before = (user / "logs").is_dir()
    code, text = run([installed / "Uninstall.exe", "/uninstall", "/quiet"], base_environment)
    wait_until(lambda: not (installed / "Uninstall.exe").exists(), 30)
    left = sorted(files_of(installed)) if installed.is_dir() else []
    results.check(code == 0 and left == ["my own notes.txt"], "Uninstall.exe /uninstall /quiet removes the program and leaves the file that is not its own",
                  f"exit code {code}; left in the folder: {left}" + (f"; {text}" if text else ""))
    results.check((records / "reviews.sqlite3").is_file() and (user / "workspace" / "reviews.sqlite3").is_file(),
                  "the review records are still there", f"{records / 'reviews.sqlite3'} and {user / 'workspace' / 'reviews.sqlite3'}")
    if listed:
        results.check(registered_installation() is None, "the entry in Windows' list of installed apps is gone")
        left = pdf_registration()
        results.check(not left and pdf_entries_of_others() == others_before,
                      "Windows no longer offers MarkZeroPDF for PDF files, and the entries of other programs are as they were",
                      "nothing of what Setup wrote is left" if not left else f"left: {left}")
        results.check(logs_before and not (user / "logs").exists() and (user / "app.json").is_file(),
                      "the logs of the listed installation were removed, its settings and records kept", str(user))
    else:
        results.check(registered_installation() == earlier and (user / "logs").is_dir(),
                      "what Windows listed as installed before, and the per-user files, were left alone",
                      str(earlier) if earlier is not None else "no installation was listed, and none is now")
    copies = sorted(Path(base_environment["TEMP"]).glob(f"{APP}-Uninstall-*.exe"))
    print(f"  NOTE  the copy of the uninstaller that did the work stays in the Temp folder until Setup runs again: {[copy.name for copy in copies]}")

    # Install once more and remove with the Setup program itself. With nothing else in the folder, the folder goes too.
    own_file.unlink()
    code, text = run([setup, "/quiet", "/noshortcuts", "/dir", installed, *extra], base_environment)
    reinstalled = code == 0 and (installed / f"{APP}.exe").is_file()
    results.check(reinstalled and not any(copy.exists() for copy in copies), "Setup installs again, and clears the leftover copy from the Temp folder", f"exit code {code}")
    code, text = run([installed / "Uninstall.exe", "/uninstall", "/quiet"], base_environment)
    results.check(code == 0 and wait_until(lambda: not installed.exists(), 30), "after removing, the program folder is gone",
                  f"exit code {code}; {installed} exists: {installed.exists()}" + (f"; {text}" if text else ""))
    code, text = run([setup, "/quiet", "/noshortcuts", "/dir", installed, *extra], base_environment)
    code_removed, text = run([setup, "/uninstall", "/quiet", "/dir", installed], base_environment)
    results.check(code == 0 and code_removed == 0 and not installed.exists(), "Setup /uninstall /quiet /dir removes an installation as well",
                  f"install exit code {code}, remove exit code {code_removed}; {installed} exists: {installed.exists()}" + (f"; {text}" if text else ""))
    results.check((records / "reviews.sqlite3").is_file(), "the scratch records folder is still there after all of it", str(records))
    if listed:
        results.check(registered_installation() is None, "nothing is left in Windows' list of installed apps")
        results.check(not pdf_registration() and pdf_entries_of_others() == others_before,
                      "nothing is left of what Setup told Windows about PDF files, and the entries of other programs are as they were")
    else:
        results.check(pdf_registration() == pdf_before and pdf_entries_of_others() == others_before,
                      "the test installation, made with /noregister, changed nothing about which programs open PDF files")


def run_checks(out):
    out = Path(out).resolve()
    stage = out / APP
    try:
        report = json.loads((out / build_windows.REPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    if not report.get("finished"):
        print(f"There is no finished build in {out}. Run build_windows.py first.")
        return 1
    scratch = out / "verify"
    if scratch.exists():
        try:
            build_windows.remove_tree(scratch)
        except OSError as problem:
            print(f"The scratch folder of an earlier check could not be emptied:\n  {scratch}\n  {problem}\n"
                  "A program is still using a file in it. Close that program, or build into another output folder.")
            return 1
    for name in ("localappdata", "temp"):
        (scratch / name).mkdir(parents=True)
    # Every program started below sees these instead of the real per-user and Temp folders.
    base_environment = {name: value for name, value in os.environ.items() if not name.upper().startswith(("PYTHON", "MARKZERO_"))}
    base_environment.update(LOCALAPPDATA=str(scratch / "localappdata"), TEMP=str(scratch / "temp"), TMP=str(scratch / "temp"))

    print(f"\nChecking the build in {out}")
    print(f"Scratch folders for records, per-user files and Temp: {scratch}")
    results = Results()
    before = files_of(stage)
    steps = [("the private Python", lambda: check_python(results, stage, scratch, report, base_environment)),
             ("the service", lambda: check_service(results, stage, scratch, report, base_environment)),
             ("the launcher", lambda: check_launcher(results, stage, scratch, report, base_environment)),
             ("the launcher with a PDF file", lambda: check_pdf_argument(results, stage, scratch, report, base_environment)),
             ("Setup", lambda: check_setup(results, out, stage, scratch, report, base_environment))]
    for name, step in steps:
        try:
            step()
        except Exception as problem:             # one broken check must not hide the results of the others
            results.fail(f"the checks of {name} could not be completed", f"{type(problem).__name__}: {problem}")
    results.section("F. The app folder")
    check_icon(results, stage / f"{APP}.exe", f"{APP}.exe carries MarkZeroPDF's icon in every size")
    check_icon(results, out / f"{APP}-Setup-{report['version']}.exe", "Setup carries MarkZeroPDF's icon in every size")
    check_browser_icon(results, stage)
    after = files_of(stage)
    changed = sorted(set(before) ^ set(after)) + [name for name in before if name in after and before[name] != after[name]]
    results.check(not changed, "none of the runs above wrote into the app folder", f"{len(after)} files, all unchanged" if not changed else f"changed: {changed[:5]}")
    opened = windows_opened(Path(base_environment["LOCALAPPDATA"]) / APP)
    results.check(not opened, "none of the runs above opened a window: no browser was started and no browser profile was made",
                  "the launchers' logs name no window, and the scratch per-user folder holds no browser profile" if not opened else "; ".join(opened[:4]))

    window = report.get("window", {})
    results.skip("the app window on screen (Microsoft Edge app mode, Chrome app mode, the default-browser status window)",
                 "it would open windows on this person's screen; start MarkZeroPDF.exe by hand to see it")
    results.skip("the WebView2 window", "it is built only when the WebView2 SDK files are in packaging\\vendor\\webview2" if window.get("variant") != "webview2"
                 else "it would open a window on this person's screen")
    results.skip("the window for a PDF that is opened with MarkZeroPDF, one more window for each further PDF, and stopping when the last window is closed",
                 "they would open windows on this person's screen; open a PDF with MarkZeroPDF.exe by hand to see them")
    results.skip("MarkZeroPDF in the \"Open with\" menu of a PDF and in Settings > Default apps",
                 "only what Setup writes for Windows is checked; the menus themselves are on this person's screen")
    results.skip("the windows of Setup, and its Start Menu and Desktop shortcuts", "they would appear on this person's screen and in this person's Start Menu")
    results.skip("how Windows shows the icon on the taskbar, in the Start menu, on shortcuts and in File Explorer",
                 "Windows draws those on this person's screen; what is checked is that each program carries every size of the icon")
    results.skip("an installation in the real per-user folders", "the checks keep to scratch folders on purpose")

    print("\nResult")
    print(f"  {len(results.passed)} checks passed, {len(results.failed)} failed.")
    for name in results.failed:
        print(f"  FAILED: {name}")
    print("  Not checked by this script:")
    for name, reason in results.skipped:
        print(f"    - {name}: {reason}")
    return 1 if results.failed else 0


def main():
    parser = argparse.ArgumentParser(description="Check a build made by build_windows.py.")
    parser.add_argument("--out", required=True, type=Path, help="the output folder of the build")
    arguments = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    return run_checks(arguments.out)


if __name__ == "__main__":
    sys.exit(main())
