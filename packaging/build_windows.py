"""Builds the Windows desktop app of MarkZeroPDF, using only what is already on this computer.

    python packaging\\build_windows.py --out <folder> [--verify]

What it makes in <folder>:

    MarkZeroPDF\\                          the app folder: MarkZeroPDF.exe, its own Python, the program, licenses
    MarkZeroPDF-<version>-portable.zip    that folder zipped, to run without installing
    MarkZeroPDF-Setup-<version>.exe       the Setup program with the same folder inside
    MarkZeroPDF-<version>-source.zip      the program alone, for copies run from source (their Update now uses it)
    SHA256SUMS                            the SHA-256 of those three files, for the release
    build-report.json                     what was built, from what, and anything left out

Nothing is downloaded. The private Python is a copy of the Python that runs this script. The packages are the
ones installed in it that requirements.txt asks for. The two programs are compiled from the C# files in this
folder with the compiler that is part of Windows. --verify then starts the results and checks that they work.
"""
import argparse
import ast
import compileall
import ctypes
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import py_compile
import re
import shutil
import stat
import struct
import subprocess
import sys
import sysconfig
import tempfile
import time
import warnings
import zipfile

PACKAGING = Path(__file__).resolve().parent
SOURCE = PACKAGING.parent                    # the MarkZeroPDF program folder this packaging folder belongs to
APP = "MarkZeroPDF"
PUBLISHER = "MarkZeroPDF contributors"
MADE_BY = "packaging/build_windows.py"
REPORT = "build-report.json"
# The optional own window needs these three files of Microsoft's WebView2 SDK. They are not in the repository; the
# launcher is built with the own window when a builder has put them into this folder (README.md says how).
WEBVIEW2 = ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll")
WEBVIEW2_FOLDER = PACKAGING / "vendor" / "webview2"
WEBVIEW2_LICENSES = ("LICENSE.txt", "LICENSE", "NOTICE.txt")      # the SDK package's own license files, when copied along
# The app icon, and the sizes of it that Windows asks for at the least.
ICON = PACKAGING / "app.ico"
ICON_SIZES = (16, 24, 32, 48, 256)

# The program's own modules are imported below to reuse its file list. Keep that from leaving caches in its folder.
sys.dont_write_bytecode = True
sys.path.insert(0, str(PACKAGING))
from bundle_packages import BuildProblem, copy_package, describe, license_files, normalize, read_requirements, resolve
from make_icons import icon_pictures

# Parts of a standard Python installation that the app has no use for.
STDLIB_FOLDERS_LEFT_OUT = {"site-packages", "__pycache__", "test", "tests", "idle_test", "idlelib", "tkinter", "turtledemo",
                           "ensurepip", "venv"}
STDLIB_FILES_LEFT_OUT = {"turtle.py"}        # draws with tkinter, which is left out
# Tcl/Tk, the test helpers and debugging files in the DLLs folder.
BINARIES_LEFT_OUT = ("_tkinter*", "tcl[0-9]*.dll", "tk[0-9]*.dll", "_test*", "_ctypes_test*", "xxlimited*", "*.pdb", "*_d.pyd", "*_d.dll")
# Microsoft's C and C++ language runtime libraries. They are not part of Windows itself, so a program that needs
# one has to bring it along. Other Visual C++ libraries, such as MFC for desktop windows, are not copied.
MICROSOFT_RUNTIME = re.compile(r"^(msvcp|msvcr|vcruntime|vccorlib|concrt|vcomp|vcamp)\d{2,3}.*\.dll$")
# PyMuPDF is the program's PDF engine and the one bundled part that is not under a permissive license. It is
# named here so the notice is written even if the wording of its package metadata changes.
COPYLEFT = {"pymupdf": "GNU Affero General Public License version 3 (AGPL-3.0), or a commercial license from Artifex Software"}


def say(text=""):
    print(text, flush=True)


def megabytes(count):
    return f"{count / 1048576:.1f} MB"


def folder_size(folder):
    files = [path for path in Path(folder).rglob("*") if path.is_file()]
    return len(files), sum(path.stat().st_size for path in files)


def remove_tree(folder):
    """Delete a folder, including files that are marked read-only."""
    def writable_then_retry(function, path, _problem):
        os.chmod(path, stat.S_IWRITE)
        function(path)
    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=writable_then_retry)
    else:
        shutil.rmtree(folder, onerror=writable_then_retry)


# ---------------------------------------------------------------------------------------------------------------
# What is being built, and where
# ---------------------------------------------------------------------------------------------------------------

def check_build_computer():
    if os.name != "nt" or sysconfig.get_platform() != "win-amd64":
        raise BuildProblem("This build needs the standard 64-bit (x64) Python for Windows. "
                           f"This Python reports: {sysconfig.get_platform()}.")
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        raise BuildProblem("This build needs the standard Python, not the free-threaded one.")


def read_version():
    """The VERSION written in qc.py, read without running the program."""
    tree = ast.parse((SOURCE / "qc.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "VERSION" for target in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    raise BuildProblem("qc.py no longer has a line of the form VERSION=\"1.2.3\", so the version cannot be read.")


def numeric_version(version):
    """The four-number form Windows wants for a program file, from a version such as 1.2.3 or 1.2.3-beta."""
    numbers = [int(part) for part in re.findall(r"\d+", version.split("-")[0].split("+")[0])[:4]]
    return ".".join(str(min(number, 65535)) for number in numbers + [0] * (4 - len(numbers)))


def find_compiler():
    """The C# compiler that is part of the .NET Framework in Windows."""
    root = Path(os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows") / "Microsoft.NET" / "Framework64"
    found = sorted(root.glob("v4*/csc.exe"), key=lambda path: [int(n) for n in re.findall(r"\d+", path.parent.name)])
    if not found:
        raise BuildProblem(f"The C# compiler of the .NET Framework 4 was not found under:\n  {root}\n"
                           "It is part of Windows 10 and 11. Turn on \".NET Framework 4.8 Advanced Services\" in Windows Features.")
    return found[-1]


def prepare_output(out):
    """Make the output folder ready, and refuse to replace anything this build did not make itself."""
    out = out.resolve()
    if out == SOURCE or SOURCE in out.parents:
        raise BuildProblem("Choose an output folder outside the program folder, so build results never mix with the program:\n"
                           f"  {SOURCE}")
    stage = out / APP
    if stage.exists():
        try:
            earlier = json.loads((out / REPORT).read_text(encoding="utf-8")).get("made_by")
        except (OSError, ValueError, AttributeError):
            earlier = None
        if earlier != MADE_BY:
            raise BuildProblem(f"This folder already exists and was not made by an earlier build:\n  {stage}\n"
                               "Choose another output folder, or remove that folder yourself.")
        remove_tree(stage)
    stage.mkdir(parents=True)
    # Marked as this build's own from the first moment, so a build that stops halfway can be replaced by the next.
    (out / REPORT).write_text(json.dumps(dict(made_by=MADE_BY, finished=False)), encoding="utf-8")
    return out, stage


# ---------------------------------------------------------------------------------------------------------------
# The program files
# ---------------------------------------------------------------------------------------------------------------

def load_program_description():
    """The program's own module that says which files are "the program" and which packages are optional."""
    sys.path.insert(0, str(SOURCE))
    try:
        import distribution
    finally:
        sys.path.remove(str(SOURCE))
    if not callable(getattr(distribution, "_members", None)):
        raise BuildProblem("distribution.py no longer has _members(), the list of program files this build copies. "
                           "Update packaging/build_windows.py to match.")
    return distribution


def copy_program(distribution, stage):
    """Copy the program into app\\, exactly the files of its own shareable copy."""
    count = 0
    for path, name in distribution._members():
        target = stage / "app" / PurePosixPath(*PurePosixPath(name).parts[1:])     # drop the leading "MarkZeroPDF/"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


# ---------------------------------------------------------------------------------------------------------------
# The private Python
# ---------------------------------------------------------------------------------------------------------------

def python_tag():
    return f"python{sys.version_info.major}{sys.version_info.minor}"


def left_out(name, patterns):
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in patterns)


def copy_interpreter(runtime):
    """Copy python.exe, pythonw.exe and the libraries beside them, and the DLLs folder."""
    base = Path(sys.base_prefix)
    needed = [base / "python.exe", base / "pythonw.exe", base / f"{python_tag()}.dll", base / "DLLs"]
    missing = [str(path) for path in needed if not path.exists()]
    if missing:
        raise BuildProblem("This Python installation does not have the usual layout. Missing:\n  " + "\n  ".join(missing) +
                           "\nUse a standard Python for Windows from python.org.")
    runtime.mkdir(parents=True)
    beside = [base / "python.exe", base / "pythonw.exe", *sorted(base.glob("python3*.dll")), *sorted(base.glob("vcruntime*.dll"))]
    for path in beside:
        if not left_out(path.name, BINARIES_LEFT_OUT):
            shutil.copy2(path, runtime / path.name)
    (runtime / "DLLs").mkdir()
    for path in sorted((base / "DLLs").iterdir()):
        if path.is_file() and not left_out(path.name, BINARIES_LEFT_OUT):
            shutil.copy2(path, runtime / "DLLs" / path.name)


def zip_standard_library(runtime, work):
    """Write the standard library as python3XX.zip, compiled, the way Python's own embeddable package does.

    Compiled files load faster and need no cache folder. Files that are not Python code are stored as they are.
    Returns (modules compiled, other files stored).
    """
    library = Path(sysconfig.get_path("stdlib"))
    target = runtime / f"{python_tag()}.zip"
    compiled = stored = 0
    scratch = work / "stdlib.pyc"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9, strict_timestamps=False) as archive:
        for folder, folders, files in os.walk(library):
            folders[:] = sorted(name for name in folders if name.lower() not in STDLIB_FOLDERS_LEFT_OUT)
            for name in sorted(files):
                path = Path(folder) / name
                inside = path.relative_to(library).as_posix()
                if name in STDLIB_FILES_LEFT_OUT or path.suffix in (".pyc", ".pyo"):
                    continue
                moment = time.localtime(path.stat().st_mtime)[:6]
                if path.suffix == ".py":
                    try:
                        # The name stored in the compiled file is the name inside the zip, not a path on this computer.
                        py_compile.compile(str(path), cfile=str(scratch), dfile=inside, doraise=True, optimize=0,
                                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                    except py_compile.PyCompileError:
                        archive.write(path, inside)          # kept as source; Python reports the fault if it is ever imported
                        stored += 1
                        continue
                    entry = zipfile.ZipInfo(inside + "c", date_time=max(moment, (1980, 1, 1, 0, 0, 0)))
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(entry, scratch.read_bytes(), compresslevel=9)
                    compiled += 1
                else:
                    archive.write(path, inside)
                    stored += 1
    scratch.unlink(missing_ok=True)
    return compiled, stored


def write_path_file(runtime):
    """Write python3XX._pth, the file that fixes where this Python looks for modules.

    With it Python ignores PYTHONPATH, PYTHONHOME and the registry, and looks only in the folders listed. The
    "site" step of a normal start is left out on purpose: it would add the packages in the user's own profile.
    Without that step the *.pth files of the bundled packages are not read, so the folders they name are listed
    here instead. Returns the lines of those files that run code, which have no effect in this Python.
    """
    site_packages = runtime / "Lib" / "site-packages"
    lines = ["..\\app", f"{python_tag()}.zip", "DLLs", "Lib\\site-packages"]
    code_lines = []
    for pth in sorted(site_packages.glob("*.pth")):
        for line in pth.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("import ", "import\t")):
                code_lines.append(f"{pth.name}: {line}")
                continue
            folder = (site_packages / line).resolve()
            if folder.is_dir() and site_packages.resolve() in folder.parents:
                entry = "Lib\\site-packages\\" + str(folder.relative_to(site_packages.resolve()))
                if entry not in lines:
                    lines.append(entry)
    (runtime / f"{python_tag()}._pth").write_text("\n".join(lines) + "\n", encoding="ascii")
    return lines, code_lines


def precompile(folder, stage):
    """Compile the Python files of a folder ahead of time, so the app does not compile them at every start.

    The app runs with -B and never writes into its own folder. Each compiled file records a fingerprint of its
    source, so a source file that is edited later is still used correctly. Returns (compiled, not compiled).
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")          # remarks about a package's coding style are not the builder's concern
        compileall.compile_dir(str(folder), quiet=2, optimize=0, stripdir=str(stage),
                               invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
    compiled = failed = 0
    for path in folder.rglob("*.py"):
        cached = path.parent / "__pycache__" / f"{path.stem}.{sys.implementation.cache_tag}.pyc"
        if cached.is_file():
            compiled += 1
        else:
            failed += 1
    return compiled, failed


# ---------------------------------------------------------------------------------------------------------------
# Libraries that program files load by name (DLLs)
# ---------------------------------------------------------------------------------------------------------------

def imported_libraries(path):
    """Names of the DLLs a Windows program file needs, read from its import tables. None if it is not such a file."""
    data = Path(path).read_bytes()
    if data[:2] != b"MZ" or len(data) < 0x40:
        return None
    header = struct.unpack_from("<I", data, 0x3C)[0]
    if data[header:header + 4] != b"PE\0\0":
        return None
    section_count = struct.unpack_from("<H", data, header + 6)[0]
    optional_size = struct.unpack_from("<H", data, header + 20)[0]
    optional = header + 24
    directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
    sections = []
    for index in range(section_count):
        size, address, raw_size, raw_start = struct.unpack_from("<IIII", data, optional + optional_size + 40 * index + 8)
        sections.append((address, max(size, raw_size), raw_start))

    def position(address):
        for start, size, raw_start in sections:
            if start <= address < start + size:
                return address - start + raw_start
        return None

    names = set()
    # Table 1 lists libraries loaded at start, table 13 those loaded when first used.
    for table, entry_size, name_field in ((1, 20, 12), (13, 32, 4)):
        address = struct.unpack_from("<I", data, directories + 8 * table)[0]
        at = position(address) if address else None
        while at is not None and at + entry_size <= len(data) and any(data[at:at + entry_size]):
            name_at = position(struct.unpack_from("<I", data, at + name_field)[0])
            if name_at is not None:
                names.add(data[name_at:data.index(b"\0", name_at)].decode("ascii", "replace").lower())
            at += entry_size
    return names


def file_version(path):
    """The version number Windows shows in a file's properties, or "" when it has none."""
    api = ctypes.WinDLL("version", use_last_error=True)
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    block, length = ctypes.c_void_p(), ctypes.c_uint()
    if not api.GetFileVersionInfoW(str(path), 0, size, data) or not api.VerQueryValueW(data, "\\", ctypes.byref(block), ctypes.byref(length)):
        return ""
    fixed = struct.unpack_from("<IIII", ctypes.string_at(block.value, 16))      # signature, layout version, file version high and low
    return f"{fixed[2] >> 16}.{fixed[2] & 0xFFFF}.{fixed[3] >> 16}.{fixed[3] & 0xFFFF}"


def place_shared_libraries(stage):
    """Make sure every DLL a bundled file needs will be found on a computer that has only Windows.

    Windows looks for a DLL in the folder of the file that asks for it, then beside python.exe, then in Windows
    itself. Two cases need help, and in both the DLL is copied beside python.exe:
      - a package keeps a DLL in a folder of its own and normally registers that folder when Python starts
        (pywin32 does); this Python skips that step, so the folder is never registered;
      - a package needs a Microsoft C or C++ runtime DLL that it does not carry (PyMuPDF does); it is taken from
        this computer's Windows folder, where the Visual C++ Redistributable puts it.
    A DLL in the Windows folder counts as part of Windows only when Windows itself protects it as a system file.

    Returns a list of dict(name, kind, users, ...) where kind is "from a package", "from Windows", "not bundled"
    (it is in the Windows folder of this computer, is not part of Windows and is not a runtime this build copies)
    or "not found".
    """
    runtime = stage / "runtime"
    system = Path(os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows") / "System32"
    protection = ctypes.WinDLL("sfc", use_last_error=True)
    protection.SfcIsFileProtected.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    bundled = {}                                 # lowercase file name -> every bundled DLL of that name
    for path in sorted(runtime.rglob("*.dll")):
        bundled.setdefault(path.name.lower(), []).append(path)
    imports = {path: imported_libraries(path) or set()
               for path in sorted(stage.rglob("*")) if path.is_file() and path.suffix.lower() in (".exe", ".dll", ".pyd")}
    decided = {}
    waiting = list(imports)
    while waiting:
        path = waiting.pop()
        for name in sorted(imports[path]):
            if name in decided or name.startswith(("api-ms-", "ext-ms-")) or (path.parent / name).is_file() or (runtime / name).is_file():
                continue
            if name.endswith(".pyd"):
                continue                         # another Python extension module: Python loads it when it is imported
            if name in bundled:
                if len({found.read_bytes() for found in bundled[name]}) > 1:
                    raise BuildProblem(f"Two different files named {name} are bundled, and {path.relative_to(stage)} needs one of them:\n  " +
                                       "\n  ".join(str(found.relative_to(stage)) for found in bundled[name]))
                decided[name] = dict(name=name, kind="from a package", source=bundled[name][0].relative_to(stage).as_posix())
                source = bundled[name][0]
            elif not (system / name).is_file():
                decided[name] = dict(name=name, kind="not found")
                continue
            elif protection.SfcIsFileProtected(None, str(system / name)):
                continue                         # part of Windows
            elif MICROSOFT_RUNTIME.match(name):
                decided[name] = dict(name=name, kind="from Windows", version=file_version(system / name))
                source = system / name
            else:
                decided[name] = dict(name=name, kind="not bundled", version=file_version(system / name))
                continue
            shutil.copy2(source, runtime / name)
            imports[runtime / name] = imported_libraries(runtime / name) or set()
            waiting.append(runtime / name)
    for name, entry in decided.items():
        entry["users"] = sorted(path.relative_to(stage).as_posix() for path, names in imports.items()
                                if name in names and path.parent != runtime and not (path.parent / name).is_file())
    return sorted(decided.values(), key=lambda entry: entry["name"])


def users_of(entry):
    """A short way to say which bundled files need a library."""
    users = entry["users"]
    if not users:
        return "another library beside python.exe"
    return users[0] if len(users) == 1 else f"{len(users)} bundled files, for example {users[0]}"


# ---------------------------------------------------------------------------------------------------------------
# Licenses
# ---------------------------------------------------------------------------------------------------------------

def table(rows):
    widths = [max(len(str(row[column])) for row in rows) for column in range(len(rows[0]))]
    lines = ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]
    lines.insert(1, "  ".join("-" * width for width in widths))
    return "\n".join(lines)


def collect_licenses(stage, version, packages, left_out_packages, addons, libraries, webview2_sdk=""):
    """Fill licenses\\ with the license texts of everything bundled, and write THIRD-PARTY-NOTICES.txt.

    webview2_sdk is the version of the WebView2 SDK files that go beside the launcher, or "" when there are none.
    """
    licenses = stage / "licenses"
    licenses.mkdir()
    base = Path(sys.base_prefix)
    python_license = next((path for path in (base / "LICENSE.txt", base / "LICENSE") if path.is_file()), None)
    if python_license is None:
        raise BuildProblem(f"Python's license file was not found in {base}. It has to travel with every copy of Python.")
    python_name = f"Python-{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    (licenses / python_name).mkdir()
    shutil.copy2(python_license, licenses / python_name / "LICENSE.txt")

    own = next((stage / "app" / name for name in ("LICENSE", "LICENSE.txt", "LICENSE.md") if (stage / "app" / name).is_file()), None)
    if own:
        (licenses / APP).mkdir()
        shutil.copy2(own, licenses / APP / own.name)

    rows = [("Package", "Version", "License, as its metadata states it", "Home page", "License texts")]
    without_text = []
    copyleft = []
    for key in sorted(packages):
        package = packages[key]
        about = describe(package)
        folder = f"{about['name']}-{about['version']}"
        texts = license_files(package)
        for name, path in texts:
            target = licenses / folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        if not texts:
            without_text.append(about["name"])
        rows.append((about["name"], about["version"], about["license"], about["home_page"],
                     f"licenses\\{folder}" if texts else "none in the package; see its home page"))
        if key in COPYLEFT or re.search(r"affero|agpl", about["license"], re.IGNORECASE):
            copyleft.append((about, folder, COPYLEFT.get(key, about["license"])))

    webview2_folder = f"Microsoft.Web.WebView2-{webview2_sdk}"
    webview2_texts = [WEBVIEW2_FOLDER / name for name in WEBVIEW2_LICENSES if (WEBVIEW2_FOLDER / name).is_file()] if webview2_sdk else []
    for path in webview2_texts:
        (licenses / webview2_folder).mkdir(exist_ok=True)
        shutil.copy2(path, licenses / webview2_folder / path.name)

    vendor_notices = sorted(path.relative_to(stage) for path in (stage / "app" / "web").rglob("*")
                            if path.is_file() and re.search(r"licen[cs]e|copying|notice", path.name, re.IGNORECASE))
    out = []
    add = out.append
    title = f"{APP} {version} for Windows: third-party notices"
    add(title)
    add("=" * len(title))
    add("")
    add(f"This package was put together by {MADE_BY}.")
    add(f"{APP} itself is released under the GNU Affero General Public License v3.0 or later" + (f" (licenses\\{APP}\\{own.name})." if own else "."))
    add("The package also holds the components listed below. Each stays under its own license. The license texts are in")
    add("the folders named here. Nothing in this file changes those licenses.")
    add("")
    for about, folder, terms in copyleft:
        heading = f"{about['name']} HAS A COPYLEFT LICENSE OF ITS OWN"
        add(heading)
        add("-" * len(heading))
        add(f"{about['name']} {about['version']}, and the MuPDF library inside it, are licensed under the" if normalize(about["name"]) == "pymupdf"
            else f"{about['name']} {about['version']} is licensed under the")
        add(f"{terms}.")
        add(f"If you pass this package on, you must pass on those terms for {about['name']} (licenses\\{folder}) and make the")
        add(f"corresponding source code available. Its source is at {about['home_page']}.")
        add(f"A closed-source product built on {APP} needs a commercial license for {about['name']} or a different component.")
        add("This is a summary, not legal advice.")
        add("")
    add("Python")
    add("------")
    add(f"Python {sys.version.split()[0]} (64-bit) with its standard library and the libraries it is built with, such as OpenSSL,")
    add("SQLite, zlib and libffi. It is a copy of the Python that ran the build.")
    add(f"License: Python Software Foundation License Version 2, with the licenses of the included libraries: licenses\\{python_name}\\LICENSE.txt")
    add("Home page: https://www.python.org/")
    add("Left out to save space: the test suite, IDLE, tkinter with Tcl/Tk, turtle, turtledemo, ensurepip, venv and pip.")
    add("")
    add("Python packages")
    add("---------------")
    add("These are the installed packages that requirements.txt asks for, with everything they need in turn.")
    add("")
    add(table(rows))
    if without_text:
        add("")
        add("No license text was found inside these packages: " + ", ".join(without_text) + ".")
    add("")
    add("Microsoft Visual C++ runtime")
    add("----------------------------")
    add("The files vcruntime*.dll beside python.exe come with Python for Windows.")
    for library in libraries:
        described = library["name"] + (f" (version {library['version']})" if library.get("version") else "")
        if library["kind"] == "from Windows":
            add(f"{described} was copied from the Windows system folder of the build computer. Needed by: {users_of(library)}.")
    add("These files are Microsoft's, are included unchanged, and are covered by Microsoft's terms for the Visual C++")
    add("Redistributable (Microsoft \"Distributable Code\"). Whoever publishes this package is responsible for meeting them.")
    for library in libraries:
        if library["kind"] == "not bundled":
            add(f"NOT included: {library['name']}, also a Visual C++ Redistributable file. Needed only by: {users_of(library)}.")
            add("  Those files load only on a computer where the Microsoft Visual C++ Redistributable (x64) is installed.")
    add("")
    if webview2_sdk:
        add("Microsoft Edge WebView2 SDK")
        add("---------------------------")
        add(f"{WEBVIEW2[0]}, {WEBVIEW2[1]} and {WEBVIEW2[2]} beside {APP}.exe")
        add(f"are Microsoft's (version {webview2_sdk}), copied unchanged from the Microsoft.Web.WebView2 SDK package. They let")
        add(f"{APP}.exe show its own window.")
        if webview2_texts:
            add(f"Copyright (C) Microsoft Corporation. License: licenses\\{webview2_folder}")
        else:
            add("Copyright (C) Microsoft Corporation. Their license is the file LICENSE.txt of the SDK package. It was NOT in")
            add("packaging\\vendor\\webview2 when this package was built, so it is missing here. That license asks for its text to")
            add("travel with the files: add it before passing this package on.")
        add("The window itself is drawn by the Microsoft Edge WebView2 Runtime, which is part of Windows 11 and is installed")
        add("separately on Windows 10. It is not in this package.")
        add("")
    add("Components in the program's web folder")
    add("--------------------------------------")
    if (stage / "app" / "THIRD_PARTY_NOTICES.md").is_file():
        add("They are described in app\\THIRD_PARTY_NOTICES.md.")
    add("License files found there:" if vendor_notices else "No separate license files were found there.")
    for path in vendor_notices:
        add(f"  {path}")
    add("")
    add("Optional features that are not in this package")
    add("----------------------------------------------")
    if left_out_packages:
        add("requirements.txt lists these optional packages. They were not installed in the Python that built this package,")
        add("so the features that need them are not available in it:")
        for requirement, why in left_out_packages:
            purpose = next((purpose for _, package, purpose in addons if normalize(package) == requirement.key), "")
            add(f"  {requirement.name}" + (f" ({purpose})" if purpose else "") + f": {why}")
    else:
        add("None. Every optional package that requirements.txt lists is included.")
    (licenses / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    return dict(packages_without_license_text=without_text, own_license=bool(own), webview2_license=bool(webview2_texts))


# ---------------------------------------------------------------------------------------------------------------
# The icon
# ---------------------------------------------------------------------------------------------------------------

def app_icon():
    """The icon the programs carry: packaging\\app.ico.

    make_icons.py writes that file from the logo, packaging\\logo.png, together with the icon the browser tab
    shows. Here it is only read, to make sure it is whole and holds the sizes Windows takes for title bars,
    lists, the taskbar, desktop shortcuts and large tiles.
    """
    try:
        pictures = icon_pictures(ICON.read_bytes())
    except (OSError, ValueError) as problem:
        raise BuildProblem(f"{ICON} cannot be used as the app icon: {problem}.\n"
                           "To write it afresh from packaging\\logo.png, run:  python packaging\\make_icons.py") from None
    missing = [size for size in ICON_SIZES if size not in pictures]
    if missing:
        raise BuildProblem(f"{ICON} has no picture of {' or '.join(str(size) for size in missing)} pixels, which Windows asks for.\n"
                           "To write it afresh from packaging\\logo.png, run:  python packaging\\make_icons.py")
    return ICON


# ---------------------------------------------------------------------------------------------------------------
# The two programs
# ---------------------------------------------------------------------------------------------------------------

def write_build_info(target, title, version):
    """Write the small C# file that gives a program its name and version in Windows, and tells its code the version."""
    def quoted(text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    target.write_text("\n".join([
        f"// Written by {MADE_BY} for each build.",
        "using System.Reflection;",
        f"[assembly: AssemblyTitle({quoted(title)})]",
        f"[assembly: AssemblyProduct({quoted(APP)})]",
        f"[assembly: AssemblyCompany({quoted(PUBLISHER)})]",
        f"[assembly: AssemblyCopyright({quoted('Open source under the GNU AGPL-3.0-or-later. ' + PUBLISHER + '.')})]",
        f"[assembly: AssemblyVersion({quoted(numeric_version(version))})]",
        f"[assembly: AssemblyFileVersion({quoted(numeric_version(version))})]",
        f"[assembly: AssemblyInformationalVersion({quoted(version)})]",
        "namespace MarkZeroPDF",
        "{",
        "    static class BuildInfo",
        "    {",
        f"        public const string Version = {quoted(version)};",
        "    }",
        "}",
        ""]), encoding="utf-8-sig")


def compile_program(compiler, work, output, sources, references, *, icon, manifest, platform, resources=()):
    """Compile C# files into one windowed program."""
    options = ["/nologo", "/utf8output", "/codepage:65001", "/target:winexe", f"/platform:{platform}", "/optimize+", "/debug-",
               "/warn:4", f'/out:"{output}"', f'/win32icon:"{icon}"', f'/win32manifest:"{manifest}"']
    options += [f'/reference:"{reference}"' for reference in references]
    # /win32icon is the icon Windows shows for the program file. The program's own windows read the same file
    # as plain data (Ui.AppIcon), because that way they can take the picture made for each size.
    options += [f'/resource:"{path}",{name}' for path, name in [(icon, "Icon"), *resources]]
    options += [f'"{source}"' for source in sources]
    answers = work / (output.stem + ".rsp")
    answers.write_text("\n".join(options) + "\n", encoding="utf-8-sig")
    done = subprocess.run([str(compiler), "/noconfig", f"@{answers}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    messages = (done.stdout + done.stderr).strip()
    if done.returncode != 0 or not output.is_file():
        raise BuildProblem(f"The C# compiler could not build {output.name}:\n{messages}")
    return [line for line in messages.splitlines() if "warning" in line]


def processor_of(path):
    """The kind of processor a Windows program file is made for, as the number in its header (0x8664 is x64)."""
    data = Path(path).read_bytes()[:4096]
    header = struct.unpack_from("<I", data, 0x3C)[0] if data[:2] == b"MZ" and len(data) >= 0x40 else None
    if header is None or data[header:header + 4] != b"PE\0\0":
        return None
    return struct.unpack_from("<H", data, header + 4)[0]


def window_variant():
    """Which app window the launcher is built with: its own WebView2 window when the SDK files are here, else Edge.

    Returns (variant, description, SDK version). The version is "" for the Edge variant.
    """
    vendor = WEBVIEW2_FOLDER
    present = [name for name in WEBVIEW2 if (vendor / name).is_file()]
    if len(present) < len(WEBVIEW2):
        reason = (f"only {', '.join(present)} of the three WebView2 SDK files are in {vendor}" if present
                  else f"the WebView2 SDK files are not in {vendor}")
        return "edge", f"Microsoft Edge app window, then Chrome, then the default browser ({reason})", ""
    processor = processor_of(vendor / WEBVIEW2[2])
    if processor != 0x8664:
        made_for = {0x014C: "32-bit (x86) Windows", 0xAA64: "ARM64 Windows"}.get(processor, "something else")
        raise BuildProblem(f"{WEBVIEW2[2]} in {vendor} is the one for {made_for}.\n"
                           "The launcher is a 64-bit (x64) program. Take the file from runtimes\\win-x64\\native of the SDK package.")
    sdk = file_version(vendor / WEBVIEW2[0])
    return ("webview2", f"own window (Microsoft Edge WebView2, SDK {sdk}), then Microsoft Edge app window, Chrome, the default browser; "
            f"the SDK files were found in {vendor}", sdk)


def build_launcher(compiler, work, stage, version, icon, variant):
    info = work / "LauncherBuildInfo.cs"
    write_build_info(info, APP, version)
    sources = [info, *sorted((PACKAGING / "common").glob("*.cs")), *sorted((PACKAGING / "launcher").glob("*.cs")),
               *sorted((PACKAGING / "launcher" / f"window-{variant}").glob("*.cs"))]
    references = ["System.dll", "System.Core.dll", "System.Drawing.dll", "System.Windows.Forms.dll", "System.Web.Extensions.dll"]
    if variant == "webview2":
        references += [str(WEBVIEW2_FOLDER / WEBVIEW2[0]), str(WEBVIEW2_FOLDER / WEBVIEW2[1])]
        for name in WEBVIEW2:                    # the launcher loads these from its own folder
            shutil.copy2(WEBVIEW2_FOLDER / name, stage / name)
    # The private Python is 64-bit, and so is the WebView2 loader, so the launcher is built for 64-bit Windows.
    try:
        return compile_program(compiler, work, stage / f"{APP}.exe", sources, references, icon=icon,
                               manifest=PACKAGING / "launcher" / "app.manifest", platform="x64")
    except BuildProblem as problem:
        if variant != "webview2":
            raise
        raise BuildProblem(f"{problem}\n\nThis build uses the WebView2 SDK files in {WEBVIEW2_FOLDER}.\n"
                           "The two Microsoft.Web.WebView2 files must be the ones for the .NET Framework: folder lib\\net462 of the SDK\n"
                           "package (lib\\net45 in older versions), not lib\\netcoreapp3.0. To build without the own window, move the\n"
                           "three files out of that folder.") from None


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_setup(compiler, work, out, version, icon, payload):
    """Compile the Setup program twice: small, as the uninstaller it leaves behind, and with the app inside."""
    sources = [*sorted((PACKAGING / "common").glob("*.cs")), *sorted((PACKAGING / "setup").glob("*.cs"))]
    references = ["System.dll", "System.Core.dll", "System.Drawing.dll", "System.Windows.Forms.dll", "System.IO.Compression.dll"]
    manifest = PACKAGING / "setup" / "setup.manifest"
    info = work / "SetupBuildInfo.cs"
    write_build_info(info, f"{APP} Setup", version)
    uninstaller = work / "Uninstall.exe"
    warnings = compile_program(compiler, work, uninstaller, [info, *sources], references, icon=icon, manifest=manifest, platform="anycpu")
    setup = out / f"{APP}-Setup-{version}.exe"
    setup.unlink(missing_ok=True)
    compile_program(compiler, work, setup, [info, *sources], references, icon=icon, manifest=manifest, platform="anycpu",
                    resources=[(payload, "Payload"), (uninstaller, "Uninstaller")])
    return setup, uninstaller.stat().st_size, warnings


def zip_app_folder(stage, target):
    """Zip the app folder under its own name, so extracting gives one MarkZeroPDF folder."""
    target.unlink(missing_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9, strict_timestamps=False) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, f"{APP}/{path.relative_to(stage).as_posix()}")


# ---------------------------------------------------------------------------------------------------------------
# Checking the packaged Python
# ---------------------------------------------------------------------------------------------------------------

def modules_to_import(distribution, bundled):
    """The modules the program names as needed, split into those that must load and those that were left out."""
    must, absent = [], []
    for module, package, purpose in getattr(distribution, "PACKAGES", []):
        must.append(dict(module=module, package=package, purpose=purpose))
    for module, package, purpose in getattr(distribution, "ADDONS", []):
        (must if normalize(package) in bundled else absent).append(dict(module=module, package=package, purpose=purpose))
    return must, absent


def probe_runtime(stage, work, distribution, bundled, isolated=True):
    """Start the packaged Python and have it prove that it is complete and uses nothing outside its own folder.

    It is started from another folder, with PYTHONPATH and PYTHONHOME pointing at a trap, and told which folders
    of the build computer's own Python it must not touch.
    """
    import site
    trap = work / "trap"
    trap.mkdir(exist_ok=True)
    for name in ("sitecustomize.py", "usercustomize.py", "store.py", "json.py", "fitz.py", "pymupdf.py"):
        (trap / name).write_text("raise SystemExit('a file outside the packaged Python was imported: ' + __file__)\n", encoding="utf-8")
    must, absent = modules_to_import(distribution, bundled)
    forbidden = {sys.base_prefix, sys.prefix, site.getusersitepackages(), *site.getsitepackages(), str(SOURCE), str(trap)}
    request = work / "probe-request.json"
    answer = work / "probe-answer.json"
    answer.unlink(missing_ok=True)
    request.write_text(json.dumps(dict(stage=str(stage), modules=must, forbidden=sorted(forbidden), records=str(work / "probe-records"))),
                       encoding="utf-8")
    environment = dict(os.environ, PYTHONPATH=str(trap), PYTHONHOME=str(trap / "no-such-python"), MARKZERO_DATA=str(work / "probe-records"))
    command = [str(stage / "runtime" / "python.exe"), *(["-I"] if isolated else []), "-B", str(PACKAGING / "runtime_probe.py"),
               str(request), str(answer)]
    done = subprocess.run(command, cwd=trap, env=environment, capture_output=True, text=True, errors="replace")
    try:
        result = json.loads(answer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BuildProblem("The packaged Python did not finish its self-check.\n"
                           f"Exit code {done.returncode}\n{done.stdout}\n{done.stderr}") from None
    result["not_bundled"] = absent
    return result


# ---------------------------------------------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------------------------------------------

def build(out_folder):
    started = time.time()
    check_build_computer()
    compiler = find_compiler()
    version = read_version()
    variant, description, webview2_sdk = window_variant()
    out, stage = prepare_output(out_folder)
    distribution = load_program_description()
    optional = {normalize(name) for name in getattr(distribution, "OPTIONAL", set())}
    addons = list(getattr(distribution, "ADDONS", []))
    say(f"Building {APP} {version} for Windows")
    say(f"  program folder : {SOURCE}")
    say(f"  Python         : {sys.version.split()[0]} from {sys.base_prefix}")
    say(f"  C# compiler    : {compiler}")
    say(f"  output folder  : {out}")
    say()
    report = dict(made_by=MADE_BY, finished=False, app=APP, version=version, python=sys.version.split()[0], warnings=[])
    warn = report["warnings"].append

    with tempfile.TemporaryDirectory(prefix="markzeropdf-build-") as scratch:
        work = Path(scratch)

        say("1. Program files")
        count = copy_program(distribution, stage)
        say(f"   {count} files copied to app\\")

        say("2. Private Python")
        runtime = stage / "runtime"
        copy_interpreter(runtime)
        compiled, stored = zip_standard_library(runtime, work)
        say(f"   python.exe, pythonw.exe, DLLs\\ and {python_tag()}.zip ({compiled} modules compiled, {stored} other files)")

        say("3. Python packages from requirements.txt")
        resolution = resolve(read_requirements(SOURCE / "requirements.txt"), optional)
        site_packages = runtime / "Lib" / "site-packages"
        site_packages.mkdir(parents=True)
        report["packages"] = []
        for key in sorted(resolution.packages):
            package = resolution.packages[key]
            copied, missing = copy_package(package, site_packages)
            about = describe(package)
            report["packages"].append(dict(about, files=len(copied)))
            say(f"   {about['name']} {about['version']}: {len(copied)} files")
            if missing:
                warn(f"{about['name']}: {len(missing)} files that pip recorded are no longer on this computer, for example {missing[0]}")
        report["left_out"] = []
        for requirement, why in resolution.left_out():
            purpose = next((purpose for _, package, purpose in addons if normalize(package) == requirement.key), "")
            report["left_out"].append(dict(package=requirement.name, feature=purpose, reason=why))
            say(f"   LEFT OUT (optional): {requirement.name}" + (f", so no {purpose}" if purpose else "") + f". {why}")
        for requirement, state, why in resolution.roots:
            if state == "not for this computer":
                say(f"   not needed on Windows: {requirement.line}")
        path_lines, code_lines = write_path_file(runtime)
        report["module_search_path"] = path_lines
        report["startup_lines_not_run"] = code_lines

        say("4. Libraries that are loaded by name")
        libraries = place_shared_libraries(stage)
        report["libraries"] = libraries
        notes_for_summary = []
        for library in libraries:
            if library["kind"] == "from a package":
                say(f"   {library['name']} copied beside python.exe from {library['source']}")
            elif library["kind"] == "from Windows":
                say(f"   {library['name']} {library['version']} copied beside python.exe from Windows "
                    f"(Microsoft Visual C++ runtime; needed by {users_of(library)})")
            elif library["kind"] == "not bundled":
                notes_for_summary.append(f"{library['name']} (Microsoft Visual C++ Redistributable, not part of Windows) is not included. "
                                         f"Only these need it: {users_of(library)}.")
            else:
                warn(f"{library['name']} was found nowhere on this computer. Needed by: {users_of(library)}.")
        if not any(library["kind"].startswith("from") for library in libraries):
            say("   nothing to add")

        say("5. Compiling Python files ahead of time")
        for folder in (site_packages, stage / "app"):
            done, failed = precompile(folder, stage)
            say(f"   {folder.relative_to(stage)}: {done} compiled" + (f", {failed} kept as source only" if failed else ""))

        say("6. Licenses")
        notes = collect_licenses(stage, version, resolution.packages, resolution.left_out(), addons, libraries, webview2_sdk)
        say(f"   licenses\\ holds {folder_size(stage / 'licenses')[0]} files, with THIRD-PARTY-NOTICES.txt")
        if not notes["own_license"]:
            warn("The program folder has no LICENSE file, so the package does not carry MarkZeroPDF's own license text.")
        if webview2_sdk and not notes["webview2_license"]:
            warn(f"The WebView2 SDK's LICENSE.txt is not in {WEBVIEW2_FOLDER}, so the package lacks the license text of the "
                 "three WebView2 files. Copy it there from the SDK package and build again before sharing this package.")
        for name in notes["packages_without_license_text"]:
            warn(f"{name} carries no license text in its package metadata.")

        say("7. Checking the private Python")
        probe = probe_runtime(stage, work, distribution, set(resolution.packages))
        report["runtime_check"] = probe
        for entry in probe["modules"]:
            say(f"   import {entry['module']} ({entry['package']}): {entry['result']}")
        for name, result in probe["checks"].items():
            say(f"   {name}: {result}")
        for entry in probe["not_bundled"]:
            say(f"   not in this package: {entry['module']} ({entry['package']}, {entry['purpose']})")
        if probe["problems"]:
            raise BuildProblem("The packaged Python failed its self-check:\n  " + "\n  ".join(probe["problems"]))
        say(f"   {len(probe['module_files'])} module files and {len(probe['libraries'])} libraries were loaded from the package, "
            f"{probe['windows_libraries']} libraries from Windows, none from this computer's own Python")
        for path in probe["other_libraries"]:
            say(f"   a library that other software on this computer adds to every program: {path}")

        say("8. Launcher")
        icon = app_icon()
        warnings = build_launcher(compiler, work, stage, version, icon, variant)
        report["window"] = dict(variant=variant, description=description, webview2_sdk=webview2_sdk)
        report["warnings"] += [f"C# compiler, launcher: {line}" for line in warnings]
        say(f"   {APP}.exe, window: {description}")

        say("9. Portable zip and Setup")
        portable = out / f"{APP}-{version}-portable.zip"
        zip_app_folder(stage, portable)
        setup, uninstaller_size, warnings = build_setup(compiler, work, out, version, icon, portable)
        report["warnings"] += [f"C# compiler, Setup: {line}" for line in warnings]
        say(f"   {portable.name} and {setup.name}")
        # The program alone: a copy run from source updates itself with this file (updates.py).
        source = out / f"{APP}-{version}-source.zip"
        distribution.package(version, source)
        sums = "".join(f"{sha256_of(path)}  {path.name}\n" for path in (setup, portable, source))
        (out / "SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")
        say(f"   {source.name} and SHA256SUMS")

    files, size = folder_size(stage)
    report["outputs"] = {
        "app_folder": dict(path=str(stage), files=files, bytes=size),
        "portable_zip": dict(path=str(portable), bytes=portable.stat().st_size),
        "setup": dict(path=str(setup), bytes=setup.stat().st_size, uninstaller_bytes=uninstaller_size),
        "source_zip": dict(path=str(source), bytes=source.stat().st_size),
    }
    report["seconds"] = round(time.time() - started)
    report["finished"] = True
    (out / REPORT).write_text(json.dumps(report, indent=2), encoding="utf-8")

    say()
    say("Built")
    say(f"  {stage}\\   {files} files, {megabytes(size)}")
    say(f"  {portable.name}   {megabytes(portable.stat().st_size)}")
    say(f"  {setup.name}   {megabytes(setup.stat().st_size)}   (the uninstaller it leaves behind is {uninstaller_size // 1024} KB)")
    say(f"  {source.name}   {megabytes(source.stat().st_size)}   (for copies run from source)")
    say(f"  App window: {description}")
    say(f"  Python packages inside: " + ", ".join(f"{entry['name']} {entry['version']}" for entry in report["packages"]))
    for entry in report["left_out"]:
        say(f"  NOT INSIDE: {entry['package']}" + (f" ({entry['feature']})" if entry["feature"] else "") + f" - {entry['reason']}")
    for line in code_lines:
        say(f"  Note: this startup line of a package is not run by the private Python: {line}")
    for line in notes_for_summary:
        say(f"  Note: {line}")
    for line in report["warnings"]:
        say(f"  Warning: {line}")
    say(f"  The programs are not signed. Details are in {out / REPORT}")
    say(f"  Time: {report['seconds']} seconds")
    return out


def main():
    parser = argparse.ArgumentParser(description="Build the Windows desktop app of MarkZeroPDF.")
    parser.add_argument("--out", required=True, type=Path, help="folder for the results; it must be outside the program folder")
    parser.add_argument("--verify", action="store_true", help="after building, start the results and check that they work")
    arguments = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    try:
        out = build(arguments.out)
        if arguments.verify:
            import verify_windows
            return verify_windows.run_checks(out)
    except BuildProblem as problem:
        say()
        say("The build stopped.")
        say(str(problem))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
