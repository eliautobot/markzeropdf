"""Checks that a computer can run MarkZeroPDF, and builds a clean copy of the program to share.

Neither function reads or writes review records. The shareable copy holds the program only, so projects,
documents, assistant chats and saved connections stay with the person who made them.
"""
import importlib
import importlib.util
import io
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import zipfile

import store
from store import Problem

MIN_PYTHON = (3, 10)
MIN_PDF = (1, 27)        # the PDF engine release the markup writer is verified against
PACKAGES = [("pymupdf", "PyMuPDF", "reading PDFs and drawing markups"), ("openpyxl", "openpyxl", "Excel registers"),
            ("jwt", "PyJWT", "ChatGPT sign-in"), ("cryptography", "cryptography", "ChatGPT sign-in")]
if os.name == "nt":
    PACKAGES.append(("win32crypt", "pywin32", "protecting saved assistant connections"))
# Add-on packages. The program starts without them; each one switches on the feature named beside it.
ADDONS = [("anthropic", "anthropic", "Claude models"), ("websockets", "websockets", "OpenAI speech playback")]
# The same add-ons by their package name, for tools that bundle the program with its packages.
OPTIONAL = {package.lower() for _, package, _ in ADDONS}
# The license and the third-party notices travel with every copy, as those licenses require.
PROGRAM = ("*.py", "requirements.txt", "README.md", "GUIDE.md", "CHANGELOG.md", "SECURITY.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "Start MarkZeroPDF.cmd")
EXISTS = "A file with that name already exists. Remove it or choose another name:\n  "


def packaged():
    """Whether this copy is the Windows app, which carries its own Python in a "runtime" folder beside the program.

    The reader of such a copy has no Python command and no pip. What it lacks comes with another build of the app.
    """
    return store.packaged()


def how_to_get(package, newer=False):
    """One sentence that tells the reader how to add a missing package to the copy of MarkZeroPDF they are running,
    or with `newer` how to replace a release of it that is too old."""
    if packaged() or store.android():
        return ("Install a newer version of the MarkZeroPDF app." if newer else
                "This build of the MarkZeroPDF app does not include it. Install a version of the app that does.")
    return f"Run python -m pip install {'--upgrade ' if newer else ''}{package} and try again."


def check(out=print):
    """Explain anything that would stop MarkZeroPDF on this computer.

    Returns 0 when ready, 3 when only required packages are missing (the launcher offers to install them) and
    4 for anything the reviewer has to fix first. A missing add-on is mentioned, and the program still starts.
    """
    if sys.version_info < MIN_PYTHON:
        out(f"MarkZeroPDF needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer. This computer runs Python {platform.python_version()}.")
        out("Install a current Python from https://www.python.org/downloads/ and start MarkZeroPDF again.")
        return 4
    missing = []
    for module, package, purpose in PACKAGES:
        try:
            found = importlib.import_module(module)
        except ImportError:
            missing.append(f"  {package}  ({purpose})")
            continue
        except Exception as exc:
            missing.append(f"  {package}  (installed, but it failed to load: {exc})")
            continue
        if module == "pymupdf":
            version = tuple(int(n) for n in re.findall(r"\d+", str(getattr(found, "VersionBind", "0")))[:2])
            if version < MIN_PDF:
                missing.append(f"  PyMuPDF {MIN_PDF[0]}.{MIN_PDF[1]} or newer  (this computer has {found.VersionBind})")
    if missing:
        out("MarkZeroPDF needs these Python packages before it can start:")
        for line in missing:
            out(line)
        return 3
    try:
        store.DATA.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=store.DATA):
            pass
    except OSError as exc:
        out("MarkZeroPDF cannot save files in its data folder:")
        out("  " + str(store.DATA))
        out("  " + str(exc))
        out("Move the MarkZeroPDF folder to a place where you can save files, such as Documents, and start it again.")
        return 4
    for module, package, purpose in ADDONS:
        if importlib.util.find_spec(module) is None:
            out(f"Optional: {purpose} need the {package} package. " +
                ("This build of the MarkZeroPDF app does not include it." if packaged() else
                 f"To add it, run:  python -m pip install {package}"))
    return 0


def _members():
    """Every file of the program as (file on disk, its name inside the shared folder). Tests and records stay behind."""
    home = store.HOME
    files = sorted({p for pattern in PROGRAM for p in home.glob(pattern) if p.is_file() and not p.name.startswith("test_")})
    web = sorted(p for p in store.ASSETS.rglob("*") if p.is_file())
    if not any(p.name == "qc.py" for p in files) or not (store.ASSETS / "index.html").is_file():
        raise Problem("This MarkZeroPDF folder is incomplete, so a copy cannot be made from it.")
    # Only ship program illustrations. Never traverse a user's documents.
    images=[home / "docs" / "images" / (name + ".png") for name in ("home","sheet","register","assistant")]
    return ([(p, "MarkZeroPDF/" + p.name) for p in files] +
            [(p, "MarkZeroPDF/docs/images/" + p.name) for p in images
             if p.is_file() and p.resolve()==home.resolve() / "docs" / "images" / p.name] +
            [(p, "MarkZeroPDF/web/" + p.relative_to(store.ASSETS).as_posix()) for p in web])


def _zip(target, members):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path, name in members:
            archive.write(path, name)


def shareable(version):
    """The shareable copy as a download: its file name and its bytes. Nothing is written on this computer.

    The archive extracts to a "MarkZeroPDF" folder that starts with an empty workspace on the default port.
    """
    held = io.BytesIO()
    _zip(held, _members())
    return f"MarkZeroPDF {version}.zip", held.getvalue()


def package(version, destination=None):
    """Write the shareable copy to a file and return where it is.

    Without a destination it is saved beside this folder under the first free name, so making a copy twice neither
    fails nor replaces the earlier one. A destination you name is never overwritten.
    """
    if destination:
        choices = [Path(destination).resolve()]
        if choices[0].suffix.lower() != ".zip":
            raise Problem("Name the shareable copy with a .zip ending.")
        if choices[0].exists():
            raise Problem(EXISTS + str(choices[0]))
    else:
        stem = f"MarkZeroPDF {version}"
        choices = [store.HOME.parent / (stem + (f" ({n})" if n > 1 else "") + ".zip") for n in range(1, 100)]
    folder = choices[0].parent
    if not folder.is_dir():
        raise Problem("That folder does not exist:\n  " + str(folder))
    members = _members()
    try:
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as handle:
            partial = Path(handle.name)
    except OSError as exc:
        raise Problem("The shareable copy cannot be saved in this folder:\n  " + str(folder) + "\n  " + str(exc)) from None
    try:
        _zip(partial, members)
        # The archive appears under its final name only once it is complete.
        for dest in choices:
            if dest.exists():
                continue
            try:
                os.rename(partial, dest)        # on Windows a rename never replaces a file
            except FileExistsError:
                continue
            return dict(package=str(dest), files=len(members), megabytes=round(dest.stat().st_size / 1e6, 1))
        raise Problem(EXISTS + str(choices[0]))
    finally:
        partial.unlink(missing_ok=True)
