# Contributing to MarkZeroPDF

Thank you for helping. This page tells you how to run the program from source, how it is put together, and the
few rules that keep it dependable.

## Run it from source

1. Install Python 3.10 or newer.
2. `python -m pip install -r requirements.txt`
3. `python qc.py serve --open` (on Windows you can double-click `Start MarkZeroPDF.cmd` instead).

Records go to the `data` folder beside the program. Set `MARKZERO_DATA` to use another folder, which is the safe
way to try changes without touching real reviews.

## How it is put together

- `qc.py` is the service, the command line and the MCP server. Every operation of the program is one entry in
  `qc.OPS`, and that one table is what the browser, the REST API, the command line, MCP agents and the built-in
  assistant all use.
- `store.py` holds the records (SQLite). `markups.py`, `markup_draw.py`, `markup_measure.py` and `markup_pdf.py`
  hold the drawing and measuring tools. `layout.py` holds the arrangement of the tool modules.
- `inference.py`, `chatgpt_account.py`, `claude_models.py`, `openai_voice.py`, `elevenlabs_voice.py`,
  `audio_profiles.py` and `decisions.py` are the connections: brain, voice and decision model.
- `workspace_agent.py` is the built-in assistant. `review_agent.py` is the hand-off worker.
- `web/` is the browser side: plain JavaScript modules, no build step.
- `packaging/` builds the Windows app and its installer.

## The rules

1. **Anything a person can do, an agent can do.** A new capability is an operation in `qc.OPS` first, and the
   screen calls that operation. Never add a screen-only feature.
2. **No new dependency without a reason.** The service uses Python's standard library. A package is added only when
   it replaces a lot of risky code, and optional features must not stop the program from starting (see `ADDONS` in
   `distribution.py`).
3. **Plain words.** Messages are read by engineers who review plans, not by programmers. Say what happened and
   what to do next.
4. **Nothing specific to one computer, company or project** in code, tests or defaults.
5. **Records are precious.** Changes to stored data need a migration and a test that old data still opens.
6. **Never commit** the `data` folder, keys, tokens or real project documents.

## Tests

```
python -m unittest                         # the whole unit suite
node tests/<name>.cjs                      # one browser test (needs Node, playwright-core and Microsoft Edge)
```

The browser tests start their own throwaway service and data folder. Run the voice tests one at a time. A change
is ready when the unit suite passes and the browser tests that touch your area pass.

## Sending a change

Open an issue first for anything larger than a fix, so the approach can be agreed before you spend time on it.
Keep a pull request to one subject, describe how you tested it, and add or update the tests and the GUIDE.md section
that cover it. By contributing you agree that your work is released under this project's license, the GNU AGPL-3.0-or-later.
