# Third-party notices

MarkZeroPDF's own code is released under the MIT License (see `LICENSE`). It works together with the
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

### What the PyMuPDF license means for you

PyMuPDF is licensed under the GNU Affero General Public License version 3, not under MIT. Using MarkZeroPDF,
changing it and sharing it as open source is in line with that license. If you distribute MarkZeroPDF together
with PyMuPDF (the Windows app does), you must pass on the AGPL terms for PyMuPDF and make the corresponding source
available, which this public repository does. If you want to ship a closed-source product built on MarkZeroPDF,
you need a commercial PyMuPDF license from Artifex or a different PDF engine. This is a summary, not legal advice.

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
