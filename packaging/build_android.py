"""Build the MarkZeroPDF Android app: the signed APK a release carries, checked, with its line in SHA256SUMS.

    python packaging/build_android.py --out <folder> [--abi arm64-v8a|x86_64] [--version X.Y.Z] [--debug]

What it does, in order:
  1. Checks the tools: the Android SDK (ANDROID_HOME) with the NDK of packaging/android/pins.sh, a JDK 17 or newer,
     a Python 3.13 for compiling, and the release keystore.
  2. Builds the wheels Android has nowhere else (PyMuPDF, jiter, pydantic-core) into the cache, unless they are there.
  3. Runs Gradle (android/, through its wrapper) for a release build of the ABI. The program inside is this folder's
     qc.py and web/, packed at build time (packaging/android/make_bundle.py).
  4. Copies the APK to --out as MarkZeroPDF-<version>-android.apk (arm64-v8a, the release) or
     MarkZeroPDF-<version>-android-x86_64.apk (emulators; not a release file).
  5. Checks it: apksigner verify with the expected certificate, zipalign -c -P 16, every native library 16 KB-aligned
     (also those that Chaquopy unpacks on the device), only the one ABI inside, and the version.
  6. Writes its line into --out/SHA256SUMS, keeping the lines of the other files there (the Windows build's).

The keystore is never in the repository. By default it is ~/.config/markzeropdf/android/markzeropdf-release.p12 with
its password in keystore.password beside it (alias markzeropdf); MARKZERO_KEYSTORE and MARKZERO_KEYSTORE_PASSWORD_FILE
name others. --debug makes a debug build (WebView debugging on, debug key) for testing; it is never a release file.
--version builds the app as another version than qc.py says, for testing updates; a release uses qc.py's.
"""
import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
PINS = dict(re.findall(r"(?m)^([A-Z0-9_]+)=(\S+)", (ROOT / "packaging" / "android" / "pins.sh").read_text(encoding="utf-8")))
CACHE = Path(os.environ.get("MARKZERO_ANDROID_CACHE", Path.home() / ".cache" / "markzeropdf-android"))
KEYS = Path.home() / ".config" / "markzeropdf" / "android"
# The certificate of the release key (SHA-256). An APK signed with any other key cannot update an installed app.
RELEASE_CERT = "4c6f21c5f27a5af86702bcdf9b16546ac158206b1ee37ac93fefab4f10dedf72"
FLAVOR = {"arm64-v8a": "arm64", "x86_64": "x86_64"}


def say(text):
    print(text, flush=True)


def stop(text):
    say("\nThe Android build stopped: " + text)
    sys.exit(1)


def version_of_qc():
    found = re.search(r'(?m)^VERSION="(\d+\.\d+\.\d+)"\s*$', (ROOT / "qc.py").read_text(encoding="utf-8"))
    if not found:
        stop('qc.py has no VERSION="x.y.z" line.')
    return found.group(1)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tools():
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or "")
    if not sdk.is_dir():
        stop("set ANDROID_HOME to the Android SDK.")
    ndk = sdk / "ndk" / PINS["NDK_VERSION"]
    if not (ndk / "source.properties").is_file():
        stop(f'the NDK {PINS["NDK_VERSION"]} is missing: sdkmanager "ndk;{PINS["NDK_VERSION"]}"')
    builds = sorted((sdk / "build-tools").glob("*/apksigner"), key=lambda p: [int(n) for n in re.findall(r"\d+", p.parent.name)])
    if not builds:
        stop("the Android build-tools (apksigner, zipalign) are missing: sdkmanager \"build-tools;35.0.0\"")
    build_tools = builds[-1].parent
    java = Path(os.environ["JAVA_HOME"]) / "bin" / "java" if os.environ.get("JAVA_HOME") else shutil.which("java")
    if not java or not Path(java).exists():
        stop("no Java found: set JAVA_HOME to a JDK 17 or newer.")
    python = os.environ.get("MARKZERO_BUILD_PYTHON") or shutil.which("python3.13")
    if not python:
        try:
            python = subprocess.run(["uv", "python", "find", "3.13"], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            python = ""
    if not python or not Path(python).exists():
        stop("no Python 3.13 found for compiling: install one, or set MARKZERO_BUILD_PYTHON.")
    readelf = ndk / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin" / "llvm-readelf"
    return dict(sdk=sdk, build_tools=build_tools, python=python, readelf=readelf)


def keystore():
    store = Path(os.environ.get("MARKZERO_KEYSTORE") or KEYS / "markzeropdf-release.p12")
    password = Path(os.environ.get("MARKZERO_KEYSTORE_PASSWORD_FILE") or store.parent / "keystore.password")
    if not store.is_file() or not password.is_file():
        stop(f"the release keystore is missing ({store} and {password}). See packaging/README.md, Android, Signing.")
    return store, password


def wheels(abi, env):
    folder = CACHE / "wheels" / abi
    wanted = [f"pymupdf-{PINS['PYMUPDF_VERSION']}-1ocr-", f"jiter-{PINS['JITER_VERSION']}-", f"pydantic_core-{PINS['PYDANTIC_CORE_VERSION']}-"]
    have = [p.name for p in folder.glob("*.whl")] if folder.is_dir() else []
    if all(any(n.startswith(w) for n in have) for w in wanted):
        say(f"2. Wheels for {abi}: in the cache ({folder})")
        return
    say(f"2. Wheels for {abi}: building (about 5 minutes the first time)")
    subprocess.run(["bash", str(ROOT / "packaging" / "android" / "build_wheels.sh"), abi], env=env, check=True)


def gradle(abi, version, debug, signing, env, t, test_api=""):
    variant = FLAVOR[abi][0].upper() + FLAVOR[abi][1:] + ("Debug" if debug else "Release")
    command = ["./gradlew", "--no-daemon", "--console=plain", f":app:assemble{variant}", f"-PmarkzeroBuildPython={t['python']}",
               f"-PmarkzeroAndroidCache={CACHE}"]
    if version != version_of_qc():
        command.append(f"-PmarkzeroVersion={version}")
    if test_api:
        command.append(f"-PmarkzeroUpdateApi={test_api}")
    if signing and not debug:
        command += [f"-PmarkzeroKeystore={signing[0]}", f"-PmarkzeroKeystorePasswordFile={signing[1]}"]
    say(f"3. Gradle: {variant}, version {version}")
    done = subprocess.run(command, cwd=ANDROID, env=env)
    if done.returncode:
        stop("Gradle failed (see above).")
    kind = "debug" if debug else "release"
    built = ANDROID / "app" / "build" / "outputs" / "apk" / FLAVOR[abi] / kind
    apks = sorted(built.glob("*.apk"))
    if len(apks) != 1:
        stop(f"expected one APK in {built}, found {len(apks)}.")
    return apks[0]


def elf_alignment(data, readelf):
    with tempfile.NamedTemporaryFile(suffix=".so") as f:
        f.write(data); f.flush()
        out = subprocess.run([str(readelf), "-lW", f.name], capture_output=True, text=True).stdout
    return [int(line.split()[-1], 16) for line in out.splitlines() if line.strip().startswith("LOAD")]


def check(apk, abi, version, debug, t, expected_cert):
    say("5. Checks")
    tools_dir = t["build_tools"]
    signed = subprocess.run([str(tools_dir / "apksigner"), "verify", "--verbose", "--print-certs", str(apk)], capture_output=True, text=True)
    if signed.returncode:
        stop("apksigner verify failed:\n" + signed.stdout + signed.stderr)
    certs = re.findall(r"Signer #1 certificate SHA-256 digest: ([0-9a-f]{64})", signed.stdout)
    schemes = re.findall(r"Verified using (v[\d.]+) scheme[^:]*: true", signed.stdout)
    if not debug and expected_cert and certs != [expected_cert]:
        stop(f"the APK is signed with {certs}, not the release certificate {expected_cert}.")
    if not debug and not {"v2", "v3"} & set(schemes):
        stop("the APK carries no v2 or v3 signature: " + signed.stdout)
    say(f"   signature: {', '.join(schemes)} verified; certificate SHA-256 {certs[0] if certs else '?'}")
    aligned = subprocess.run([str(tools_dir / "zipalign"), "-c", "-P", "16", "4", str(apk)], capture_output=True, text=True)
    if aligned.returncode:
        stop("zipalign -c -P 16 failed: the native libraries are not 16 KB-aligned in the APK.\n" + aligned.stdout[-2000:])
    say("   zipalign -c -P 16: aligned for 16 KB pages")
    abis, libraries, problems = set(), 0, []
    with zipfile.ZipFile(apk) as z:
        for info in z.infolist():
            if info.filename.startswith("lib/") and info.filename.endswith(".so"):
                abis.add(info.filename.split("/")[1])
                if info.compress_type != zipfile.ZIP_STORED:
                    problems.append(info.filename + " is compressed")
                libraries += 1
                aligns = elf_alignment(z.read(info), t["readelf"])
                if not aligns or min(aligns) < 16384:
                    problems.append(f"{info.filename} LOAD alignment {aligns}")
            elif info.filename.startswith("assets/") and info.filename.endswith(".so"):
                libraries += 1                         # Python's own modules, which Chaquopy unpacks on the device
                aligns = elf_alignment(z.read(info), t["readelf"])
                if not aligns or min(aligns) < 16384:
                    problems.append(f"{info.filename} LOAD alignment {aligns}")
            elif info.filename.startswith("assets/chaquopy/") and info.filename.endswith(".imy"):
                # The Python packages Chaquopy unpacks on the device: their libraries must suit 16 KB pages too.
                with zipfile.ZipFile(io.BytesIO(z.read(info))) as inner:
                    for member in inner.namelist():
                        if member.endswith(".so"):
                            libraries += 1
                            aligns = elf_alignment(inner.read(member), t["readelf"])
                            if not aligns or min(aligns) < 16384:
                                problems.append(f"{info.filename}:{member} LOAD alignment {aligns}")
        names = set(z.namelist())
        if "assets/markzero.zip" not in names:
            problems.append("assets/markzero.zip (the program) is missing")
        else:
            with zipfile.ZipFile(io.BytesIO(z.read("assets/markzero.zip"))) as program:
                found = re.search(rb'(?m)^VERSION="([0-9.]+)"', program.read("qc.py"))
                if not found or found.group(1).decode() != version:
                    problems.append(f"the program inside is version {found.group(1).decode() if found else '?'}, not {version}")
    if abis != {abi}:
        problems.append(f"native libraries for {sorted(abis)}, expected only {abi}")
    if problems:
        stop("the APK did not pass its checks:\n  " + "\n  ".join(problems))
    say(f"   {libraries} native libraries, all 16 KB-aligned; only {abi}; program version {version}")


def write_sums(out, apk):
    sums = out / "SHA256SUMS"
    lines = [line for line in (sums.read_text(encoding="utf-8").splitlines() if sums.is_file() else [])
             if line.strip() and not re.match(r"^[0-9a-fA-F]{64}\s+\*?" + re.escape(apk.name) + r"\s*$", line)]
    lines.append(f"{sha256_of(apk)}  {apk.name}")
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    say(f"6. SHA256SUMS: {apk.name} added ({len(lines)} files listed)")


def main():
    ap = argparse.ArgumentParser(description="Build the MarkZeroPDF Android app.")
    ap.add_argument("--out", required=True, type=Path, help="folder for the APK and SHA256SUMS (outside the program folder)")
    ap.add_argument("--abi", default="arm64-v8a", choices=sorted(FLAVOR), help="arm64-v8a: the release; x86_64: emulators")
    ap.add_argument("--version", help="build as this version instead of qc.py's (tests of updates)")
    ap.add_argument("--debug", action="store_true", help="a debug build (WebView debugging on), for testing only")
    ap.add_argument("--test-update-api", default="", help="tests of Update now only: ask http://127.0.0.1:<port> for releases instead of GitHub")
    a = ap.parse_args()
    out = a.out.resolve()
    if out == ROOT or ROOT in out.parents:
        stop("--out must be outside the program folder.")
    version = a.version or version_of_qc()
    if not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", version):
        stop("--version takes x.y.z")
    say(f"MarkZeroPDF {version} for Android ({a.abi}{', debug' if a.debug else ''})")
    t = tools()
    say(f"1. Tools: SDK {t['sdk']}, build-tools {t['build_tools'].name}, Python {t['python']}")
    signing = None if a.debug else keystore()
    env = dict(os.environ, ANDROID_HOME=str(t["sdk"]), ANDROID_SDK_ROOT=str(t["sdk"]), MARKZERO_ANDROID_CACHE=str(CACHE))
    wheels(a.abi, env)
    if a.test_update_api and a.abi == "arm64-v8a" and not a.version:
        stop("--test-update-api makes a test build: give it a --version too, so it is never mistaken for the release.")
    built = gradle(a.abi, version, a.debug, signing, env, t, a.test_update_api)
    out.mkdir(parents=True, exist_ok=True)
    name = f"MarkZeroPDF-{version}-android" + ("" if a.abi == "arm64-v8a" else "-" + a.abi) + ("-debug" if a.debug else "") + \
        ("-updatetest" if a.test_update_api else "") + ".apk"
    apk = out / name
    shutil.copyfile(built, apk)
    say(f"4. {apk} ({apk.stat().st_size / 1e6:.1f} MB)")
    # Another key (a fork's own) is checked against MARKZERO_RELEASE_CERT when that is set.
    expected = os.environ.get("MARKZERO_RELEASE_CERT", "" if os.environ.get("MARKZERO_KEYSTORE") else RELEASE_CERT).lower().replace(":", "")
    check(apk, a.abi, version, a.debug, t, None if a.debug else expected or None)
    if not a.debug and a.abi == "arm64-v8a" and not a.test_update_api:
        write_sums(out, apk)
    say(f"\nDone: {apk}\n  SHA-256 {sha256_of(apk)}")


if __name__ == "__main__":
    main()
