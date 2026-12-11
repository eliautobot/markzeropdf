<p align="center"><img src="web/logo.png" alt="The MarkZeroPDF logo" width="96"></p>

# MarkZeroPDF

**Review plan sets, mark them up, measure them and track every comment, with an AI assistant that can do anything
you can do on screen.** It runs on your own computer, and your documents stay there. Free and open source.

**Website and trailer:** https://markzeropdf.com

![A plan sheet with markups, measurements and comment pins](docs/images/sheet.png)

## Download

**Windows:** download `MarkZeroPDF-Setup-<version>.exe` from
[Releases](https://github.com/eliautobot/markzeropdf/releases/latest) and run it. No administrator rights and no
Python needed. A portable zip is there too.

> The app is not code-signed yet. If Windows says "Windows protected your PC", choose **More info**, then **Run anyway**.

**Android** (phones and tablets): download `MarkZeroPDF-<version>-android.apk` from the same page on the phone and open
it. See the [Guide](GUIDE.md#the-android-app).

**From source** (Python 3.10 or newer):

```
python -m pip install -r requirements.txt
python qc.py serve --open
```

Windows is the tested platform. The source also runs on macOS and Linux, without on-device speech recognition.

## What it does

- **Mark up:** highlighter, pen, text boxes, callouts, arrows, clouds, shapes, stamps and pictures, with undo,
  copy and paste, and stacking order.
- **Measure:** length, path, area, angle, radius and count, at each sheet's scale.
- **Track comments:** pinned comments with dispositions, assignees, history, a register and Excel import and export.
- **Pages, save and print:** reorder, insert, extract and delete pages; save markups into the PDF as editable
  annotations; print with a preview.
- **Open any PDF:** use it as a plain PDF markup app, without setting up a project.
- **AI assistant:** draws markups, measures, scans sheets and updates comments, and asks before applying a batch of
  changes. Works with ChatGPT, Claude or any OpenAI-compatible server (OpenRouter, Ollama, LM Studio). AI is optional.
- **Voice:** talk to the assistant, with speech on your computer or through OpenAI or ElevenLabs.
- **Agents:** every operation is available through a REST API, the command line and MCP.
- **Updates:** a notice when a new version is out, and **Update now** installs it and starts it again.

| | |
|---|---|
| ![The assistant proposing two markups](docs/images/assistant.png) | ![The comment register](docs/images/register.png) |
| The assistant proposes changes and waits for your approval. | Every comment with its owner and disposition. |

![Projects and their submittal reviews](docs/images/home.png)

## Learn more

- **[GUIDE.md](GUIDE.md):** the complete guide to every screen, tool and setting, and the agent operations.
- **Agents:** read `/openapi.json` from the running app, or run `python qc.py tools`. Connect an MCP client with
  `python qc.py mcp --url http://127.0.0.1:8743 --actor "My agent"`.
- **Building the Windows and Android apps:** [packaging/README.md](packaging/README.md).
- **Tests:** `python -m unittest discover`, plus the browser tests in `tests/` (Node.js and `playwright-core`).
- **Security and privacy:** [SECURITY.md](SECURITY.md). **Changes:** [CHANGELOG.md](CHANGELOG.md).

## License

Copyright (C) 2026 MarkZeroPDF contributors. Licensed under the GNU Affero General Public License v3.0 or later
(`AGPL-3.0-or-later`), see [LICENSE](LICENSE).

You may use, modify and share MarkZeroPDF. If you change it and pass it on, or let others use it over a network,
you must offer them the source code of your version under the same license. Third-party components keep their own
licenses: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
