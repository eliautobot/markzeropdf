#!/usr/bin/env bash
# Build one Rust/PyO3 dependency of the anthropic package (jiter or pydantic-core) for Android, from its unchanged
# source, with cibuildwheel's Android platform and a pinned Rust toolchain.
#
# Usage: packaging/android/build_rust_wheel.sh jiter|pydantic-core arm64-v8a|x86_64
#
# 16 KB pages: cibuildwheel puts -z max-page-size=16384 into LDFLAGS, which rustc does not read, so it is also passed
# to the linker through RUSTFLAGS. Without it the libraries are 4 KB-aligned and do not load on 16 KB devices.
set -euo pipefail
source "$(dirname "$0")/common.sh"

PKG="${1:?usage: build_rust_wheel.sh jiter|pydantic-core arm64-v8a|x86_64}"; ABI="${2:?ABI}"
case "$PKG" in
  jiter)         VER=$JITER_VERSION;         SUM=$JITER_SHA256;         SDIST="jiter-$VER.tar.gz" ;;
  pydantic-core) VER=$PYDANTIC_CORE_VERSION; SUM=$PYDANTIC_CORE_SHA256; SDIST="pydantic_core-$VER.tar.gz" ;;
  *) echo "unknown package $PKG" >&2; exit 2 ;;
esac
case "$ABI" in arm64-v8a) ARCH=arm64_v8a; TARGET=aarch64-linux-android ;; x86_64) ARCH=x86_64; TARGET=x86_64-linux-android ;; *) echo "unknown ABI $ABI" >&2; exit 2 ;; esac
OUT="$(abi_dir "$ABI")"
under="${PKG//-/_}"
if ls "$OUT/$under-$VER"-*.whl >/dev/null 2>&1; then echo "$PKG $VER for $ABI is already built."; exit 0; fi

# Rust, private to this cache.
export RUSTUP_HOME="$CACHE/rust/rustup" CARGO_HOME="$CACHE/rust/cargo"
export PATH="$CARGO_HOME/bin:$PATH"
if [ ! -x "$CARGO_HOME/bin/rustup" ]; then
  curl -fsSL --retry 3 https://sh.rustup.rs -o "$DL/rustup-init.sh"
  sh "$DL/rustup-init.sh" -y --no-modify-path --profile minimal --default-toolchain "$RUST_TOOLCHAIN"
fi
rustup toolchain install "$RUST_TOOLCHAIN" --profile minimal >/dev/null
rustup default "$RUST_TOOLCHAIN" >/dev/null
rustup target add --toolchain "$RUST_TOOLCHAIN" "$TARGET" >/dev/null

VENV="$CACHE/venv-cibuildwheel"
if [ ! -x "$VENV/bin/cibuildwheel" ]; then
  uv venv -q -p 3.13 "$VENV"
  uv pip install -q -p "$VENV/bin/python" "cibuildwheel==$CIBUILDWHEEL_VERSION"
fi

SRC_TGZ=$(fetch "https://files.pythonhosted.org/packages/source/${PKG:0:1}/$PKG/$SDIST" "$SUM")
WORK="$CACHE/work/$PKG-$ABI"
rm -rf "$WORK"; mkdir -p "$WORK/tmp"
tar -xzf "$SRC_TGZ" -C "$WORK"
SRC=$(find "$WORK" -mindepth 1 -maxdepth 1 -type d -iname "*-$VER" | head -1)

export ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK"
export CIBW_CACHE_PATH="$CACHE/cibw-cache" CIBW_BUILD_FRONTEND=build CIBW_TEST_SKIP='*' TMPDIR="$WORK/tmp"
export CIBW_ENVIRONMENT_ANDROID='RUSTFLAGS="-C link-arg=-Wl,-z,max-page-size=16384"'
"$VENV/bin/cibuildwheel" --only "cp313-android_$ARCH" --output-dir "$OUT" "$SRC"

# Check the result: 16 KB alignment of every library in the wheel.
python3 - "$OUT" "$under-$VER" "$TC/bin/llvm-readelf" <<'EOF'
import glob, os, subprocess, sys, tempfile, zipfile
out, stem, readelf = sys.argv[1:]
[wheel] = glob.glob(os.path.join(out, stem + "-*.whl"))
with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(wheel) as z:
    for name in z.namelist():
        if name.endswith(".so"):
            path = z.extract(name, tmp)
            loads = subprocess.run([readelf, "-lW", path], capture_output=True, text=True, check=True).stdout
            aligns = [int(l.split()[-1], 16) for l in loads.splitlines() if l.strip().startswith("LOAD")]
            if not aligns or min(aligns) < 16384:
                os.remove(wheel); sys.exit(f"{name} in {wheel} is not 16 KB-aligned ({aligns}); removed")
print("16 KB-aligned:", os.path.basename(wheel))
EOF
rm -rf "$WORK"
