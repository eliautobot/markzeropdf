"""Make the program bundle of the Android app: MarkZeroPDF's own files, taken from this repository at build time.

    python packaging/android/make_bundle.py <out.zip> [--repo <folder>] [--version X.Y.Z] [--cache <folder>]

The bundle holds what a source copy runs: the program files that distribution.PROGRAM names (no tests) and web/. Two
things differ from a source copy:
  * web/vendor/pdf.min.mjs and pdf.worker.min.mjs are PDF.js's "legacy" build of the same version, which runs on
    Android System WebView before Chromium 126. It is downloaded once into the cache and checked against pins.sh.
  * Every .py file is also compiled for Python 3.13 (unchecked-hash .pyc), so the first start compiles nothing.
--version replaces the VERSION line of qc.py, for test builds that must call themselves another version.
The zip is the same byte for byte for the same input: names sorted and one fixed date. Its SHA-256 is printed and
written beside it (<out>.sha256); the app unpacks a bundle again only when that changes.
"""
import argparse
import ast
import hashlib
import importlib.util
import io
import py_compile
import re
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEGACY = {"web/vendor/pdf.min.mjs": "package/legacy/build/pdf.min.mjs",
          "web/vendor/pdf.worker.min.mjs": "package/legacy/build/pdf.worker.min.mjs"}
LEAVE_OUT = {"Start MarkZeroPDF.cmd", "instance.json"}   # the Windows start script; a person's own settings
DATE = (1980, 1, 1, 0, 0, 0)


def pins():
    """The NAME=value lines of pins.sh."""
    return dict(re.findall(r"(?m)^([A-Z0-9_]+)=(\S+)", (HERE / "pins.sh").read_text(encoding="utf-8")))


def program_patterns(repo):
    """distribution.PROGRAM, read from the source so the bundle and a shareable copy take the same files."""
    tree = ast.parse((repo / "distribution.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "PROGRAM" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("distribution.PROGRAM not found")


def pdfjs_legacy(cache, version, sha256):
    """The two files of PDF.js's legacy build, checked against the pinned checksum."""
    tgz = cache / "dl" / f"pdfjs-dist-{version}.tgz"
    if not tgz.is_file():
        tgz.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(f"https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-{version}.tgz", timeout=120) as reply:
            data = reply.read()
        tgz.write_bytes(data)
    data = tgz.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"{tgz} does not match its pinned SHA-256. Delete it and try again.")
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for target, member in LEGACY.items():
            out[target] = tar.extractfile(member).read()
    return out


def pyc(name, source):
    """The .pyc of one module for this Python (3.13, as on the device), valid whatever the file dates."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / Path(name).name
        src.write_bytes(source)
        out = Path(tmp) / "out.pyc"
        py_compile.compile(str(src), cfile=str(out), dfile=name, doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        return out.read_bytes()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--repo", type=Path, default=HERE.parent.parent)
    ap.add_argument("--version", help="replace the VERSION line of qc.py (test builds)")
    ap.add_argument("--cache", type=Path, default=None)
    a = ap.parse_args()
    repo = a.repo.resolve()
    p = pins()
    cache = a.cache or Path(__import__("os").environ.get("MARKZERO_ANDROID_CACHE", Path.home() / ".cache" / "markzeropdf-android"))

    vendor = (repo / "web/vendor/pdf.min.mjs").read_text(encoding="utf-8", errors="replace")
    if f'"{p["PDFJS_VERSION"]}"' not in vendor:
        raise SystemExit(f"web/vendor holds another PDF.js than {p['PDFJS_VERSION']}: update PDFJS_VERSION and PDFJS_SHA256 in pins.sh.")
    swapped = pdfjs_legacy(cache, p["PDFJS_VERSION"], p["PDFJS_SHA256"])

    files = {}
    for pattern in program_patterns(repo):
        for path in repo.glob(pattern):
            if path.is_file() and not path.name.startswith("test_") and path.name not in LEAVE_OUT:
                files[path.name] = path.read_bytes()
    for path in (repo / "web").rglob("*"):
        rel = path.relative_to(repo).as_posix()
        if path.is_file() and "__pycache__" not in path.parts:
            files[rel] = swapped.get(rel, path.read_bytes())
    if "qc.py" not in files or "web/index.html" not in files:
        raise SystemExit("This is not a MarkZeroPDF folder: " + str(repo))
    version = re.search(rb'(?m)^VERSION="(\d+\.\d+\.\d+)"\s*$', files["qc.py"]).group(1).decode()
    if a.version:
        if not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", a.version):
            raise SystemExit("--version takes x.y.z")
        files["qc.py"] = re.sub(rb'(?m)^VERSION="[0-9.]+"', b'VERSION="' + a.version.encode() + b'"', files["qc.py"])
        version = a.version
    compiled = sys.version_info[:2] == (3, 13)
    if compiled:
        tag = sys.implementation.cache_tag
        for name in [n for n in files if n.endswith(".py") and "/" not in n]:
            files[f"__pycache__/{name[:-3]}.{tag}.pyc"] = pyc(name, files[name])

    a.out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, files[name])
    digest = hashlib.sha256(a.out.read_bytes()).hexdigest()
    Path(str(a.out) + ".sha256").write_text(f"{digest} {version}\n", encoding="utf-8")
    print(f"{a.out}: version {version}, {len(files)} files, {a.out.stat().st_size / 1e6:.1f} MB, "
          f"PDF.js {p['PDFJS_VERSION']} legacy, {'with' if compiled else 'without'} .pyc, sha256 {digest}")


if __name__ == "__main__":
    main()
