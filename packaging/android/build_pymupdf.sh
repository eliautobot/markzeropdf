#!/usr/bin/env bash
# Build the PyMuPDF wheel for Android (CPython 3.13 as Chaquopy runs it) with the NDK.
#
# Usage: packaging/android/build_pymupdf.sh arm64-v8a|x86_64
#
# PyMuPDF's own setup.py (pipcl backend) runs in host mode with:
#   * NDK clang wrappers as CC/CXX/LD: API $ANDROID_API, 16 KB page alignment, -llog, and an empty libpthread.a
#     (bionic has pthreads in libc);
#   * a python-config that points at the Android CPython headers and libpython3.13.so;
#   * a pkg-config that finds nothing, so MuPDF never takes a library of the build computer;
#   * two MuPDF source fixes: fonts embedded as C (no objcopy when cross-compiling) and temporary files under $TMPDIR
#     (Android has no /tmp);
#   * Tesseract and Leptonica from the pinned MuPDF tree for offline OCR.
# The wheel is then stripped, gets libc++_shared.so beside the MuPDF libraries, and is tagged android_<api>_<abi>.
# (cibuildwheel's Android platform cannot build PyMuPDF yet: neither pipcl nor MuPDF's mupdfwrap has an Android branch.)
set -euo pipefail
source "$(dirname "$0")/common.sh"

ABI="${1:?usage: build_pymupdf.sh arm64-v8a|x86_64}"
case "$ABI" in
  x86_64)    HOST=x86_64-linux-android;  PLAT=android_${ANDROID_API}_x86_64;    PY_SHA=$PY_SHA256_X86_64 ;;
  arm64-v8a) HOST=aarch64-linux-android; PLAT=android_${ANDROID_API}_arm64_v8a; PY_SHA=$PY_SHA256_ARM64 ;;
  *) echo "unknown ABI $ABI" >&2; exit 2 ;;
esac
OUT="$(abi_dir "$ABI")"
if ls "$OUT"/pymupdf-"$PYMUPDF_VERSION"-1ocr-*.whl >/dev/null 2>&1; then echo "PyMuPDF $PYMUPDF_VERSION for $ABI is already built."; exit 0; fi

WORK="$CACHE/work/pymupdf-$ABI"
VENV="$CACHE/venv-pymupdf"
PY_TGZ=$(fetch "https://repo.maven.apache.org/maven2/com/chaquo/python/python/$PY_VERSION/python-$PY_VERSION-$HOST.tar.gz" "$PY_SHA")
MU_TGZ=$(fetch "https://mupdf.com/downloads/archive/mupdf-$MUPDF_VERSION-source.tar.gz" "$MUPDF_SHA256")
PM_TGZ=$(fetch "https://files.pythonhosted.org/packages/source/p/pymupdf/pymupdf-$PYMUPDF_VERSION.tar.gz" "$PYMUPDF_SHA256")

if [ ! -x "$VENV/bin/python" ]; then
  uv venv -q -p 3.13 "$VENV"
  uv pip install -q -p "$VENV/bin/python" "pipcl==$PIPCL_VERSION" "libclang==$LIBCLANG_VERSION" "swig==$SWIG_VERSION" build wheel
fi

rm -rf "$WORK"; mkdir -p "$WORK/tools" "$WORK/stublib"
tar -xzf "$PY_TGZ" -C "$WORK" --one-top-level=python
tar -xzf "$MU_TGZ" -C "$WORK"; mv "$WORK/mupdf-$MUPDF_VERSION-source" "$WORK/mupdf"
tar -xzf "$PM_TGZ" -C "$WORK" --exclude="pymupdf-$PYMUPDF_VERSION/tests/resources/*"; mv "$WORK/pymupdf-$PYMUPDF_VERSION" "$WORK/pymupdf"
PYPREFIX="$WORK/python/prefix"

# MuPDF fix 1: embed fonts as C sources (Termux does the same); `ld -r -b binary` cannot pick the target.
grep -q 'HAVE_OBJCOPY := yes' "$WORK/mupdf/Makerules"
sed -i 's/HAVE_OBJCOPY := yes/HAVE_OBJCOPY := no/' "$WORK/mupdf/Makerules"
# MuPDF fix 2: temporary files under $TMPDIR, which Chaquopy sets to the app's cache folder.
"$VENV/bin/python" - "$WORK/mupdf/source/fitz/document.c" <<'EOF'
import sys
p = sys.argv[1]; s = open(p).read()
old = '\tchar namebuf[] = "/tmp/fztmpXXXXXX";\n'
new = ('\tchar namebuf[4096];\n'
       '\tconst char *tmpdir_ = getenv("TMPDIR");\n'
       '\tif (!tmpdir_ || !*tmpdir_) tmpdir_ = "/tmp";\n'
       '\tfz_snprintf(namebuf, sizeof namebuf, "%s/fztmpXXXXXX", tmpdir_);\n')
assert s.count(old) == 1, "MuPDF changed: the tmpdir fix no longer applies"
open(p, "w").write(s.replace(old, new))
EOF

"$TC/bin/llvm-ar" rc "$WORK/stublib/libpthread.a"
for kind in cc cxx; do
  if [ $kind = cc ]; then drv="$TC/bin/${HOST}${ANDROID_API}-clang"; else drv="$TC/bin/${HOST}${ANDROID_API}-clang++"; fi
  cat > "$WORK/tools/$kind" <<EOF
#!/bin/sh
# NDK compiler; the Android link flags only when linking.
link=1
for a in "\$@"; do case "\$a" in -c|-E|-S|-M|-MM) link=0;; esac; done
if [ \$link = 1 ]; then
  exec "$drv" -D__BIONIC_NO_PAGE_SIZE_MACRO "\$@" -L"$WORK/stublib" \\
    -Wl,--build-id=sha1 -Wl,--no-rosegment -Wl,-z,max-page-size=16384 -lm -llog
else
  exec "$drv" -D__BIONIC_NO_PAGE_SIZE_MACRO "\$@"
fi
EOF
  chmod +x "$WORK/tools/$kind"
done
printf '#!/bin/sh\nexit 1\n' > "$WORK/tools/pkg-config"; chmod +x "$WORK/tools/pkg-config"
cat > "$WORK/tools/python-config" <<EOF
#!/bin/sh
case "\$1" in
  --includes) echo "-I$PYPREFIX/include/python3.13" ;;
  --ldflags)  echo "-L$PYPREFIX/lib -lpython3.13" ;;
  *) exit 1 ;;
esac
EOF
chmod +x "$WORK/tools/python-config"

export PATH="$WORK/tools:$VENV/bin:$PATH"
export CC="$WORK/tools/cc" CXX="$WORK/tools/cxx" LD="$WORK/tools/cxx"
export AR="$TC/bin/llvm-ar" RANLIB="$TC/bin/llvm-ranlib" NM="$TC/bin/llvm-nm" STRIP="$TC/bin/llvm-strip"
unset CFLAGS CXXFLAGS LDFLAGS
export PIPCL_PYTHON_CONFIG="$WORK/tools/python-config" PIPCL_SHOW_ENV=0
export USE_SONAME=no                       # plain libmupdf.so and libmupdfcpp.so
export AUDITWHEEL_PLAT="$PLAT"             # pipcl takes the wheel's platform tag from this
export PYMUPDF_SETUP_MUPDF_BUILD="$WORK/mupdf"
export PYMUPDF_SETUP_MUPDF_TESSERACT=1
export MAKEFLAGS="-j${JOBS:-$(nproc)}"
export TMPDIR="$WORK/tmp"; mkdir -p "$TMPDIR"

start=$(date +%s)
( cd "$WORK/pymupdf" && python -m build --wheel --no-isolation --skip-dependency-check -o "$WORK/dist" )
echo "PyMuPDF $ABI built in $(( $(date +%s) - start )) s"

python "$HERE/fix_wheel.py" "$WORK"/dist/*.whl "$OUT" \
  --libcxx "$TC/sysroot/usr/lib/$HOST/libc++_shared.so" --strip "$STRIP" --readelf "$TC/bin/llvm-readelf"
rm -rf "$WORK"
