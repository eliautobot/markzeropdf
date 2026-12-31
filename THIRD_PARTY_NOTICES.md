# Third-party notices

MarkZeroPDF's own code is released under the GNU AGPL-3.0-or-later (see `LICENSE`). It works together with the
components below, each under its own license. Nothing in this file changes those licenses.

## Shipped inside this repository

| Component | Where | License |
|---|---|---|
| PDF.js (Mozilla) | `web/vendor/pdf.min.mjs`, `web/vendor/pdf.worker.min.mjs` | Apache-2.0, see `web/vendor/PDFJS-LICENSE` |
| Adobe CMap resources | `web/vendor/cmaps/` | BSD-3-Clause, see `web/vendor/cmaps/LICENSE` |
| Foxit and Liberation standard fonts | `web/vendor/standard_fonts/` | see `LICENSE_FOXIT` and `LICENSE_LIBERATION` in that folder |
| ICC colour profiles | `web/vendor/iccs/` | CC0-1.0, see `web/vendor/iccs/LICENSE` |
| JBIG2, OpenJPEG and qcms decoders | `web/vendor/wasm/` | see the `LICENSE_*` files in that folder |

## Python packages installed from `requirements.txt`

These are not part of this repository. `pip` downloads them, and the Windows app bundles a copy of each with
its license text in the app's `licenses` folder.

| Package | Used for | License |
|---|---|---|
| PyMuPDF | reading PDFs, drawing and exporting markups | **AGPL-3.0**, or a commercial license from Artifex |
| openpyxl (with et_xmlfile) | Excel comment registers | MIT |
| PyJWT | ChatGPT sign-in | MIT |
| cryptography (with cffi, pycparser) | ChatGPT sign-in | Apache-2.0 or BSD-3-Clause |
| pywin32 | protecting saved connections on Windows | PSF-2.0 |
| websockets (optional) | OpenAI speech playback | BSD-3-Clause |
| anthropic (optional, with its own dependencies) | Claude models | MIT |

### PyMuPDF

PyMuPDF is licensed under the GNU Affero General Public License version 3, like MarkZeroPDF itself. The Windows app
bundles it; its license text and source location travel with the app in its `licenses` folder. A closed-source
product built on MarkZeroPDF would need a commercial PyMuPDF license from Artifex as well as different terms for
MarkZeroPDF. This is a summary, not legal advice.

## Inside the Android app

The Android app (`MarkZeroPDF-<version>-android.apk`, built from `android/` and `packaging/android/`) carries, besides
MarkZeroPDF and the packages above:

| Component | Used for | License |
|---|---|---|
| CPython 3.13 with its standard library, and the OpenSSL, SQLite, libffi, bzip2, xz and zlib it is built with | running MarkZeroPDF's program | PSF-2.0; the libraries under their own permissive licenses |
| Chaquopy runtime (com.chaquo.python) | running Python inside the app | MIT |
| MuPDF (inside PyMuPDF), built from source by `packaging/android/build_pymupdf.sh` | the PDF engine | **AGPL-3.0**, or a commercial license from Artifex |
| jiter and pydantic-core (with pydantic), built from source | the anthropic package | MIT |
| PDF.js legacy build (Mozilla), the same version as `web/vendor/` | showing PDFs on older Android WebViews | Apache-2.0 |
| libc++ of the Android NDK | PyMuPDF's C++ part | Apache-2.0 with LLVM exceptions |

## Downloaded only when you ask for it

The optional on-device speech recognizer is downloaded when you choose **Install speech recognition on this
computer** under Connections, Voice, or run `python install_speech.py`. It is not part of this repository or of
the Windows installer.

| Component | Source | License |
|---|---|---|
| whisper.cpp command-line program | github.com/ggml-org/whisper.cpp | MIT |
| Whisper speech models (ggml format) | huggingface.co/ggerganov/whisper.cpp | MIT |
| Silero voice-activity model | huggingface.co/ggml-org/whisper-vad | MIT |

## Online services

ChatGPT, the OpenAI API, the Claude API, ElevenLabs, TypeSafe JEV and any OpenAI-compatible server you connect are
separate services with their own terms and prices. MarkZeroPDF contacts a service only after you connect it, and
sends it only what the feature you use needs.

### Inter (Latin variable font)
Copyright 2016 The Inter Project Authors. Distributed unmodified under the SIL Open Font License 1.1; see web/vendor/Inter-LICENSE.txt.

### Tesseract tessdata_fast — English
Bundled eng.traineddata, copyright Hewlett Packard Company and Google Inc. Apache License 2.0. See web/vendor/tessdata/LICENSE and NOTICES.
