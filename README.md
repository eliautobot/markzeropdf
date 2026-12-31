<p align="center"><img src="web/logo.png" alt="The MarkZeroPDF logo" width="96"></p>

# MarkZeroPDF

**Read, mark up and review PDFs in a local workspace.** Fill forms, compare revisions, measure plans and prepare client packages. AI is optional; you choose what to share and which changes to approve.

**Studio 0.1.0** · [Start here](GUIDE.md#start-here-the-studio-workspace) · [Watch the walkthrough](https://markzeropdf.com/#trailer) · [Release notes](https://github.com/eliautobot/markzeropdf/releases/tag/v0.1.0)

**Upgrading?** Keep a separate backup first. Studio takes a verified snapshot before migrating an existing workspace to format 6. Never point an older app at the migrated data. [Upgrade and recovery](GUIDE.md#upgrading-to-studio).

![A plan sheet with markups, measurements and comment pins](docs/images/sheet.png)

## Download

**Windows:** download `MarkZeroPDF-Setup-<version>.exe` from
[Releases](https://github.com/eliautobot/markzeropdf/releases/latest) and run it. No administrator rights and no
Python needed. A portable zip is there too.

> The Windows build is not code-signed. Download only from this project’s release page and compare the file’s SHA-256 to the published checksum before opening it.

**Android** (64-bit ARM phones and tablets, Android 7+): download `MarkZeroPDF-<version>-android.apk` from the same page on the phone and open
it. See the [Guide](GUIDE.md#the-android-app).

**From source** (Python 3.10 or newer):

```
python -m pip install -r requirements.txt
python qc.py serve --open
```

The Windows packages include the runtime. The source can also run on macOS and Linux; platform integrations differ.

## What it does

- **Read and edit:** tabs, bookmarks, text search, local English OCR, supported form fields, visible ink signatures, page tools and image-based redacted copies.
- **Review and issue:** comparison overlays, reusable tool sets, assignments, deadlines, quantity workbooks, revision-bound decisions and client packages.
- **Edit existing PDF annotations:** select and edit supported markups from other editors. Save as standard PDF annotations, not flattened page artwork.
- **Mark up:** highlighter, pen, text boxes, callouts, arrows, clouds, shapes, stamps and pictures, with undo,
  copy and paste, and stacking order.
- **Measure:** length, path, area, angle, radius and count, at each sheet's scale.
- **Track comments:** pinned comments with dispositions, assignees, history, a register and Excel import and export.
- **Pages, save and print:** reorder, insert, extract and delete pages; save markups into the PDF as editable
  annotations; print with a preview.
- **Open any PDF:** use it as a plain PDF markup app, without setting up a project.
- **AI assistant:** draws markups, measures, scans sheets and updates comments, and asks before individual or bulk
  edits by default. Works with ChatGPT, Claude or any OpenAI-compatible server (OpenRouter, Ollama, LM Studio). AI is optional.
- **Voice:** talk to the assistant, with speech on your computer or through OpenAI or ElevenLabs.
- **Agents:** use the native API, CLI and MCP with scoped connections, proposal previews and receipts. Host-only actions stay with the reviewer.
- **Updates:** review new releases in the app. Android asks for system confirmation; portable Windows copies update manually.

| | |
|---|---|
| ![The assistant proposing two review pins](docs/images/assistant.png) | ![The unified review list](docs/images/register.png) |
| The assistant proposes changes and waits for your approval. | Comments, drawings and protected objects in one register. |

![The new Home screen with quick-start actions](docs/images/home.png)

## Learn more

- **[GUIDE.md](GUIDE.md):** the complete guide to every screen, tool and setting, and the agent operations.
- **Agents:** read `/openapi.json` from the running app, or run `python qc.py tools`. Connect an MCP client with
  `python qc.py mcp --url http://127.0.0.1:8743 --actor "My agent"`.
- **Building the Windows and Android apps:** [packaging/README.md](https://github.com/eliautobot/markzeropdf/blob/main/packaging/README.md).
- **Tests:** see [validation and known differences](https://github.com/eliautobot/markzeropdf/blob/main/docs/VALIDATION.md), including historical expectations for automatic edits and reopening duplicate PDFs.
- **Security and privacy:** [SECURITY.md](https://github.com/eliautobot/markzeropdf/blob/main/SECURITY.md). **Changes:** [CHANGELOG.md](https://github.com/eliautobot/markzeropdf/blob/main/CHANGELOG.md).

## License

Copyright (C) 2026 MarkZeroPDF contributors. Licensed under the GNU Affero General Public License v3.0 or later
(`AGPL-3.0-or-later`), see [LICENSE](LICENSE).

You may use, modify and share MarkZeroPDF. If you change it and pass it on, or let others use it over a network,
you must offer them the source code of your version under the same license. Third-party components keep their own
licenses: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
