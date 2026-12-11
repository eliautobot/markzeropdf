"""The Android build's own pieces that run on any computer: SHA256SUMS, the pins, the program bundle, the version."""
import ast
import hashlib
import importlib.util
import io
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import distribution

HOME = Path(__file__).resolve().parent


def load(relative, name):
    spec = importlib.util.spec_from_file_location(name, HOME / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load("packaging/build_android.py", "build_android")
bundle = load("packaging/android/make_bundle.py", "make_bundle")


class AndroidPackaging(unittest.TestCase):
    def test_sha256sums_gets_the_apk_line_and_keeps_the_windows_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            windows = "a" * 64 + "  MarkZeroPDF-Setup-0.0.3.exe\n" + "b" * 64 + "  MarkZeroPDF-0.0.3-portable.zip\n"
            (out / "SHA256SUMS").write_text(windows + "c" * 64 + "  MarkZeroPDF-0.0.3-android.apk\n", encoding="utf-8")
            apk = out / "MarkZeroPDF-0.0.3-android.apk"; apk.write_bytes(b"PK the app")
            with patch("sys.stdout", io.StringIO()):
                build.write_sums(out, apk)
            lines = (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[:2], windows.splitlines(), "the Windows build's lines stay")
            self.assertEqual(lines[2], hashlib.sha256(b"PK the app").hexdigest() + "  MarkZeroPDF-0.0.3-android.apk")
            self.assertEqual(len(lines), 3, "the old line of the APK is replaced, not repeated")
            # The format is the one updates.py reads.
            import updates
            self.assertTrue(all(re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line) for line in lines))
            self.assertEqual(updates.asset_names("0.0.3")["android"], apk.name)

    def test_every_download_is_pinned_with_a_checksum(self):
        pins = bundle.pins()
        for key in ("PY_SHA256_ARM64", "PY_SHA256_X86_64", "PYMUPDF_SHA256", "MUPDF_SHA256", "JITER_SHA256", "PYDANTIC_CORE_SHA256", "PDFJS_SHA256"):
            self.assertRegex(pins[key], r"^[0-9a-f]{64}$", key)
        self.assertEqual(pins["ANDROID_API"], "24")
        constraints = (HOME / "packaging/android/constraints.txt").read_text(encoding="utf-8")
        for package, key in (("pymupdf", "PYMUPDF_VERSION"), ("jiter", "JITER_VERSION"), ("pydantic-core", "PYDANTIC_CORE_VERSION")):
            self.assertIn(f"{package}=={pins[key]}\n", constraints, "the wheels built are the versions installed")
        vendor = (HOME / "web/vendor/pdf.min.mjs").read_text(encoding="utf-8", errors="replace")
        self.assertIn('"' + pins["PDFJS_VERSION"] + '"', vendor, "the legacy PDF.js is the same version as web/vendor")

    def test_the_bundle_takes_the_program_as_a_shareable_copy_does(self):
        self.assertEqual(bundle.program_patterns(HOME), distribution.PROGRAM)

    def test_the_bundle_is_the_program_with_the_legacy_pdfjs_and_its_own_version(self):
        legacy = {name: f"legacy {name}".encode() for name in bundle.LEGACY}
        with tempfile.TemporaryDirectory() as temp, patch.object(bundle, "pdfjs_legacy", return_value=legacy), patch("sys.stdout", io.StringIO()):
            out = Path(temp) / "markzero.zip"
            for _ in range(2):
                with patch("sys.argv", ["make_bundle.py", str(out), "--repo", str(HOME), "--version", "9.8.7"]):
                    bundle.main()
                first = out.read_bytes() if _ == 0 else first
            self.assertEqual(out.read_bytes(), first, "the same input makes the same bytes")
            with zipfile.ZipFile(out) as z:
                names = set(z.namelist())
                self.assertIn('VERSION="9.8.7"', z.read("qc.py").decode())
                self.assertEqual(z.read("web/vendor/pdf.min.mjs"), legacy["web/vendor/pdf.min.mjs"])
                self.assertIn("web/index.html", names); self.assertIn("web/touch.js", names); self.assertIn("LICENSE", names)
            self.assertFalse([n for n in names if n.startswith("test_") or n.startswith("tests/") or n.startswith("packaging/")])
            self.assertNotIn("Start MarkZeroPDF.cmd", names)
            stamp = Path(str(out) + ".sha256").read_text(encoding="utf-8").split()
            self.assertEqual(stamp, [hashlib.sha256(out.read_bytes()).hexdigest(), "9.8.7"])

    def test_the_version_code_follows_qc_py(self):
        gradle = (HOME / "android/app/build.gradle").read_text(encoding="utf-8")
        self.assertIn("def code = parts[0] * 1000000 + parts[1] * 1000 + parts[2]", gradle)
        self.assertIn("targetSdk 35", gradle); self.assertIn("minSdk 24", gradle)
        self.assertEqual(build.version_of_qc(), re.search(r'(?m)^VERSION="([0-9.]+)"', (HOME / "qc.py").read_text()).group(1))
        manifest = (HOME / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn('android:allowBackup="false"', manifest)
        self.assertNotIn("WRITE_EXTERNAL_STORAGE", manifest); self.assertNotIn("READ_EXTERNAL_STORAGE", manifest)
        self.assertIn('android:exported="false"', manifest.split("FilesProvider")[1][:300], "the file provider is never exported")


if __name__ == "__main__":
    unittest.main()
