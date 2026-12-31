"""Finish an Android PyMuPDF wheel made by build_pymupdf.sh.

* strips the ELF files (their debug information would add about 100 MB),
* puts libc++_shared.so beside libmupdfcpp.so (what auditwheel or cibuildwheel would graft),
* prints each library's DT_NEEDED and RUNPATH, and stops when one needs a library Android does not have,
* checks that every library is aligned for 16 KB pages,
* rewrites RECORD.

Usage: fix_wheel.py <wheel> <out folder> --libcxx <libc++_shared.so> --strip <llvm-strip> --readelf <llvm-readelf>
"""
import argparse, base64, hashlib, os, re, shutil, subprocess, sys, tempfile, zipfile

ap = argparse.ArgumentParser()
ap.add_argument("wheel"); ap.add_argument("outdir")
ap.add_argument("--libcxx", required=True); ap.add_argument("--strip", required=True)
ap.add_argument("--readelf", required=True)
a = ap.parse_args()

ALLOWED = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libpython3.13.so",
           "libmupdf.so", "libmupdfcpp.so", "libc++_shared.so"}

tmp = tempfile.mkdtemp()
with zipfile.ZipFile(a.wheel) as z:
    z.extractall(tmp)
pkg = os.path.join(tmp, "pymupdf")
shutil.copy(a.libcxx, os.path.join(pkg, "libc++_shared.so"))

bad = []
for root, _, files in os.walk(tmp):
    for f in files:
        p = os.path.join(root, f)
        with open(p, "rb") as fh:
            if fh.read(4) != b"\x7fELF":
                continue
        subprocess.run([a.strip, "--strip-unneeded", p], check=True)
        dyn = subprocess.run([a.readelf, "-d", p], capture_output=True, text=True, check=True).stdout
        needed = re.findall(r"\(NEEDED\)\s+Shared library: \[(.+?)\]", dyn)
        runpath = re.findall(r"\((?:RUNPATH|RPATH)\)\s+Library (?:runpath|rpath): \[(.+?)\]", dyn)
        hdr = subprocess.run([a.readelf, "-h", p], capture_output=True, text=True).stdout
        machine = re.search(r"Machine:\s+(.+)", hdr).group(1).strip()
        print(f"{os.path.relpath(p, tmp):32s} {os.path.getsize(p)/1e6:7.2f} MB  {machine}  NEEDED={needed} RUNPATH={runpath}")
        bad += [(f, n) for n in needed if n not in ALLOWED]
        loads = subprocess.run([a.readelf, "-lW", p], capture_output=True, text=True, check=True).stdout
        aligns = [int(line.split()[-1], 16) for line in loads.splitlines() if line.strip().startswith("LOAD")]
        if not aligns or min(aligns) < 16384:
            bad.append((f, f"LOAD alignment {aligns}: not 16 KB"))

dist_info = next(d for d in os.listdir(tmp) if d.endswith(".dist-info"))
# The PEP 427 build tag keeps older, non-OCR builds of the same library
# version from winning cache selection on developer and CI machines.
with open(os.path.join(tmp, dist_info, "WHEEL"), "a") as f:
    f.write("Build: 1ocr\n")
record = os.path.join(tmp, dist_info, "RECORD")
rows = []
for root, _, files in os.walk(tmp):
    for f in files:
        p = os.path.join(root, f); rel = os.path.relpath(p, tmp)
        if p == record:
            continue
        data = open(p, "rb").read()
        h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append(f"{rel},sha256={h},{len(data)}")
rows.append(f"{dist_info}/RECORD,,")
open(record, "w").write("\n".join(sorted(rows)) + "\n")

os.makedirs(a.outdir, exist_ok=True)
name, version, tags = os.path.basename(a.wheel).split("-", 2)
out = os.path.join(a.outdir, f"{name}-{version}-1ocr-{tags}")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, _, files in os.walk(tmp):
        for f in sorted(files):
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, tmp))
shutil.rmtree(tmp)
print("wheel:", out, f"{os.path.getsize(out)/1e6:.1f} MB")
if bad:
    print("PROBLEMS:", bad); sys.exit(1)
