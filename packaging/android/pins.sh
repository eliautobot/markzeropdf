# What the Android build is made from: exact versions and their SHA-256. Sourced by the build scripts.
# Change a version only together with its checksum, and only after the tests and an Android smoke run pass with it.

# Python for Android: Chaquopy's build of CPython (the same one cibuildwheel uses), and the Chaquopy Gradle plugin.
PY_VERSION=3.13.15
PY_SHA256_ARM64=a51d1e153f68f1c40f612a5431e9f79870d993da795173b3d27564e42b056271
PY_SHA256_X86_64=2096ecd6e180274ad1637cf140f7d6c2a160fe5ef9bfb47fd318e3d963f2d929

# The PDF engine. PyMuPDF has no Android wheel on PyPI; it is built here from these sources.
PYMUPDF_VERSION=1.28.2
PYMUPDF_SHA256=5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249
MUPDF_VERSION=1.28.2
MUPDF_SHA256=44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156
# Host tools PyMuPDF's own build uses (pipcl backend).
PIPCL_VERSION=13
LIBCLANG_VERSION=18.1.1
SWIG_VERSION=4.4.1

# The Rust parts of the anthropic package (Claude), built with cibuildwheel's Android platform.
JITER_VERSION=0.19.0
JITER_SHA256=ba3064f8be276d7cfb83c2fb85c858be533da2c2f80f9b048c3781b45a57a195
PYDANTIC_CORE_VERSION=2.50.5
PYDANTIC_CORE_SHA256=1e740886083ff95530d694e6a3f09ed914bcf92a496d16acd307c6c3484fc36d
CIBUILDWHEEL_VERSION=4.4.0
RUST_TOOLCHAIN=1.100.1

# PDF.js: the "legacy" build of the version in web/vendor, for Android System WebView before Chromium 126.
PDFJS_VERSION=5.6.205
PDFJS_SHA256=e196561c11faacf04e224e177b5d792619136cec5bd2274d8c743e577239ebc7

# The Android NDK, and the oldest Android the wheels are built for (minSdk of the app).
NDK_VERSION=27.3.13750724
ANDROID_API=24
