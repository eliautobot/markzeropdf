# Shared setup for the Android wheel builds. Sourced, not run.
#
# Needs: ANDROID_HOME (or ANDROID_SDK_ROOT) pointing at an Android SDK, and uv and curl on PATH.
# Everything that is downloaded or built goes to MARKZERO_ANDROID_CACHE (default ~/.cache/markzeropdf-android), never
# into the repository. The MuPDF and pipcl build scripts do not quote paths, so the cache path must have no spaces;
# the SDK may (it is reached through a link inside the cache).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/pins.sh"

CACHE="${MARKZERO_ANDROID_CACHE:-$HOME/.cache/markzeropdf-android}"
case "$CACHE" in *" "*) echo "MARKZERO_ANDROID_CACHE must not contain spaces: $CACHE" >&2; exit 2 ;; esac
SDK_REAL="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
[ -n "$SDK_REAL" ] && [ -d "$SDK_REAL" ] || { echo "Set ANDROID_HOME to the Android SDK." >&2; exit 2; }
mkdir -p "$CACHE/dl" "$CACHE/wheels" "$CACHE/work"
ln -sfn "$SDK_REAL" "$CACHE/sdk"
SDK="$CACHE/sdk"
NDK="$SDK/ndk/$NDK_VERSION"
TC="$NDK/toolchains/llvm/prebuilt/linux-x86_64"
DL="$CACHE/dl"
WHEELS="$CACHE/wheels"

if [ ! -e "$NDK/source.properties" ]; then
  echo "The Android NDK $NDK_VERSION is missing. Install it with: sdkmanager \"ndk;$NDK_VERSION\"" >&2
  exit 2
fi

# fetch URL SHA256: download once into the cache and check it every time it is used.
fetch() {
  local url="$1" sum="$2" f="$DL/$(basename "$1")"
  if [ ! -f "$f" ]; then curl -fsSL --retry 3 "$url" -o "$f.part" && mv "$f.part" "$f"; fi
  if ! echo "$sum  $f" | sha256sum -c - >/dev/null 2>&1; then
    echo "Checksum mismatch for $f (expected $sum). Delete it and try again." >&2; exit 3
  fi
  echo "$f"
}

# The wheel folder of an ABI, as the Gradle build reads it.
abi_dir() { case "$1" in arm64-v8a|arm64_v8a) echo "$WHEELS/arm64-v8a" ;; x86_64) echo "$WHEELS/x86_64" ;; *) echo "unknown ABI $1" >&2; exit 2 ;; esac; }
