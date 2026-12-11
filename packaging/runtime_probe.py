"""Run by the build inside the packaged Python, to prove that it is complete and stands on its own.

    runtime\\python.exe -I -B runtime_probe.py <request.json> <answer.json>

The request names the app folder, the modules that must load and the folders of the build computer that the
packaged Python must never read from. The answer lists what was loaded, where each file came from, and every
problem found. This file is not part of the app. It changes nothing in the app folder: the one thing it writes,
besides the answer, is a small trial database in the records folder the request names.
"""
import ctypes
import importlib
import io
import json
import os
from pathlib import Path
import sys


def inside(path, folder):
    """Whether a file lies in a folder, ignoring upper and lower case as Windows does."""
    path, folder = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return path == folder or path.startswith(folder.rstrip("\\") + "\\")


def loaded_libraries():
    """The file of every program library (DLL) loaded into this process right now."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    lister = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    lister.EnumProcessModules.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    lister.GetModuleFileNameExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
    process = kernel.GetCurrentProcess()
    room = 1024
    while True:
        handles = (ctypes.c_void_p * room)()
        needed = ctypes.c_ulong()
        if not lister.EnumProcessModules(process, handles, ctypes.sizeof(handles), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        count = needed.value // ctypes.sizeof(ctypes.c_void_p)
        if count <= room:
            break
        room = count + 64
    files = []
    for handle in handles[:count]:
        name = ctypes.create_unicode_buffer(32768)
        if lister.GetModuleFileNameExW(process, handle, name, len(name)):
            files.append(name.value)
    return files


def pdf_engine():
    import pymupdf as fitz
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "MarkZeroPDF packaging check")
    page.add_rect_annot(fitz.Rect(60, 50, 300, 90))
    saved = document.tobytes()
    again = fitz.open(stream=saved, filetype="pdf")
    text = again[0].get_text()
    picture = again[0].get_pixmap(dpi=50).tobytes("png")
    if "MarkZeroPDF packaging check" not in text or not picture.startswith(b"\x89PNG") or not list(again[0].annots()):
        raise RuntimeError("a PDF written and read back did not come out the same")
    return f"wrote a PDF with a markup, read it back and drew it ({len(saved)} bytes, PyMuPDF {fitz.VersionBind}, MuPDF {fitz.VersionFitz})"


def excel_registers():
    import openpyxl
    book = openpyxl.Workbook()
    book.active["A1"] = "MarkZeroPDF"
    saved = io.BytesIO()
    book.save(saved)
    if openpyxl.load_workbook(io.BytesIO(saved.getvalue())).active["A1"].value != "MarkZeroPDF":
        raise RuntimeError("a workbook written and read back did not come out the same")
    return f"wrote a workbook and read it back (openpyxl {openpyxl.__version__})"


def sign_in_tokens():
    import cryptography
    from cryptography.hazmat.primitives.asymmetric import rsa
    import jwt
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode({"sub": "packaging check"}, key, algorithm="RS256")
    if jwt.decode(token, key.public_key(), algorithms=["RS256"])["sub"] != "packaging check":
        raise RuntimeError("a signed token did not verify")
    return f"signed and verified an RS256 token (PyJWT {jwt.__version__}, cryptography {cryptography.__version__})"


def windows_data_protection():
    import win32crypt
    secret = b"MarkZeroPDF packaging check"
    # The same two calls the program uses to protect saved connections. Flag 1 means: never show a prompt.
    locked = win32crypt.CryptProtectData(secret, "MarkZeroPDF", None, None, None, 1)
    if win32crypt.CryptUnprotectData(locked, None, None, None, 1)[1] != secret:
        raise RuntimeError("protected data did not come back the same")
    return "protected a value with Windows data protection and read it back"


def speech_playback():
    import websockets
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect
    return f"the connection functions load (websockets {websockets.__version__}, {connect.__name__}, {WebSocketException.__name__})"


def records_database(records):
    import sqlite3
    import store
    store.initialize()
    with sqlite3.connect(":memory:") as database:
        value = database.execute("select json_extract('{\"a\": 5}', '$.a')").fetchone()[0]
    if value != 5 or not inside(store.DATA, records) or not (Path(records) / "reviews.sqlite3").is_file():
        raise RuntimeError(f"the records database was not created in {records}")
    return f"created an empty records database in the trial folder (SQLite {sqlite3.sqlite_version})"


def secure_connections():
    import hashlib
    import ssl
    context = ssl.create_default_context()
    hashlib.sha256(b"check").hexdigest()
    return f"{ssl.OPENSSL_VERSION}, {len(context.get_ca_certs())} trusted certificates read from Windows"


def compression():
    import bz2
    import lzma
    import zlib
    data = b"MarkZeroPDF" * 100
    if not (zlib.decompress(zlib.compress(data)) == bz2.decompress(bz2.compress(data)) == lzma.decompress(lzma.compress(data)) == data):
        raise RuntimeError("compressed data did not come back the same")
    return "zlib, bz2 and lzma work"


# Each check is tied to the module whose presence makes it meaningful. None means: always.
CHECKS = [("PDF engine", "pymupdf", pdf_engine), ("Excel registers", "openpyxl", excel_registers), ("sign-in tokens", "jwt", sign_in_tokens),
          ("Windows data protection", "win32crypt", windows_data_protection), ("speech playback", "websockets", speech_playback),
          ("secure connections", None, secure_connections), ("compression", None, compression)]


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    stage = request["stage"]
    problems = []
    answer = dict(python=sys.version, executable=sys.executable, prefix=sys.prefix, path=list(sys.path), problems=problems,
                  flags={name: getattr(sys.flags, name) for name in ("isolated", "ignore_environment", "no_site", "no_user_site",
                                                                     "safe_path", "dont_write_bytecode", "optimize", "utf8_mode")},
                  modules=[], checks={})

    # 1. This Python looks for modules only inside its own folder.
    if "site" in sys.modules:
        problems.append("the \"site\" start-up step ran, which can add packages from the user's own profile")
    for entry in sys.path:
        if not inside(entry, stage):
            problems.append(f"the module search path has an entry outside the package: {entry}")
    if not inside(sys.prefix, stage):
        problems.append(f"this Python believes it is installed outside the package: {sys.prefix}")

    # 2. Every module the program says it needs can be imported.
    wanted = set()
    for entry in request["modules"]:
        wanted.add(entry["module"])
        try:
            module = importlib.import_module(entry["module"])
            where = os.path.relpath(module.__file__, stage) if inside(module.__file__, stage) else module.__file__
            result = f"ok, from {where}"
        except Exception as problem:
            result = f"FAILED: {type(problem).__name__}: {problem}"
            problems.append(f"import {entry['module']} ({entry['package']}): {type(problem).__name__}: {problem}")
        answer["modules"].append(dict(entry, result=result))

    # 3. Every module of the program itself can be imported.
    program = sorted(path.stem for path in (Path(stage) / "app").glob("*.py") if not path.name.startswith("test_"))
    for name in program:
        try:
            importlib.import_module(name)
        except Exception as problem:
            problems.append(f"the program module {name} does not load: {type(problem).__name__}: {problem}")
    answer["program_modules"] = len(program)

    # 4. The packages do real work, not just load.
    for title, module, check in CHECKS:
        if module is not None and module not in wanted:
            continue
        try:
            answer["checks"][title] = check()
        except Exception as problem:
            answer["checks"][title] = f"FAILED: {type(problem).__name__}: {problem}"
            problems.append(f"{title}: {type(problem).__name__}: {problem}")
    try:
        answer["checks"]["records database"] = records_database(request["records"])
    except Exception as problem:
        answer["checks"]["records database"] = f"FAILED: {type(problem).__name__}: {problem}"
        problems.append(f"records database: {type(problem).__name__}: {problem}")

    # 5. Nothing that was loaded came from the build computer's own Python or any other folder outside the package.
    forbidden = request["forbidden"]
    module_files = sorted({module.__file__ for name, module in list(sys.modules.items())
                           if name != "__main__" and isinstance(getattr(module, "__file__", None), str)})
    for path in module_files:
        if not inside(path, stage):
            problems.append(f"a Python module was loaded from outside the package: {path}")
    windows = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    libraries = sorted(set(loaded_libraries()), key=str.lower)
    other = []
    by_name = {}
    for path in libraries:
        by_name.setdefault(os.path.basename(path).lower(), set()).add(os.path.normcase(path))
        if any(inside(path, folder) for folder in forbidden):
            problems.append(f"a library was loaded from the build computer's own Python: {path}")
        elif not inside(path, stage) and not inside(path, windows):
            other.append(path)       # added to every program by other software on this computer, such as a virus scanner
    for name, paths in sorted(by_name.items()):
        if len(paths) > 1:
            problems.append(f"the library {name} was loaded twice, from: " + " and ".join(sorted(paths)))
    answer.update(module_files=[os.path.relpath(path, stage) for path in module_files if inside(path, stage)],
                  libraries=[os.path.relpath(path, stage) for path in libraries if inside(path, stage)],
                  windows_libraries=len([path for path in libraries if inside(path, windows)]),
                  other_libraries=other)
    Path(sys.argv[2]).write_text(json.dumps(answer, indent=2), encoding="utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
