# MarkZeroPDF guide

The complete guide to MarkZeroPDF: every screen, tool and setting, and the operations agents use. For a short
overview, see the [README](README.md). The running app serves this file at `/guide`.

## Get MarkZeroPDF

**The Windows app.** Download `MarkZeroPDF-Setup-<version>.exe` from the project's Releases page and run it. It
installs for your Windows user only, needs no administrator rights and no Python, and puts MarkZeroPDF in the Start
menu. The portable zip beside it needs no installation: extract it anywhere and run `MarkZeroPDF.exe`. See
[The Windows app](#the-windows-app) for where it keeps your records and how to update it.

**The Android app** (64-bit ARM phones and tablets, Android 7 or newer). Download `MarkZeroPDF-<version>-android.apk` from the
Releases page on the phone and open it. See [The Android app](#the-android-app).

**From source.** On Windows, follow [Start on Windows](#start-on-windows) below. The service is plain Python and is
expected to run on macOS and Linux with `python -m pip install -r requirements.txt` and
`python qc.py serve --open`, but only Windows is tested, and the on-device speech recognizer is Windows-only.

## What it is

A local HTML workspace for reviewing marked plans, estimates, quantity reports and off-sheet comments, and for marking up the sheets themselves. The dashboard, command line and MCP adapter use the same review service. Agents can operate on documents, follow review state and propose changes within their assigned scope. Approvals, credentials, local file access and other host-only actions stay with the reviewer. It is also a plain PDF app: it opens any PDF by itself, with the same markup and measuring tools and nothing to set up.

## Start on Windows

1. Extract or copy the entire MarkZeroPDF folder to a place where you can save files, such as Documents or the Desktop.
2. Double-click **Start MarkZeroPDF.cmd**. It is the only command file in the folder, and Windows lists it with the type "Windows Command Script". It finds Python 3.10 or newer, checks the packages it needs and offers to install any that are missing (PyMuPDF, openpyxl, PyJWT and pywin32, together with the optional anthropic and websockets add-ons, from the Python Package Index, once per computer). When only an optional add-on is missing, the window names it with the command that adds it, and MarkZeroPDF starts anyway. Then it starts the service and opens the dashboard in your browser.
3. Keep the black service window open while you work. Close it to stop MarkZeroPDF. Double-clicking the launcher again reuses a copy that is already running.
4. In **Workspace**, set your activity log name. Names identify who claimed an edit. They are self-reported, not authenticated accounts.

If Python is not installed, the launcher says so and points to https://www.python.org/downloads/. Tick "Add python.exe to PATH" on the installer's first screen. To prepare a computer by hand, run `python -m pip install -r requirements.txt` in the folder, then `python qc.py serve --open`. `python qc.py check` reports anything that would stop MarkZeroPDF on a computer.

An unconfigured copy listens on port 8743 and keeps its records in the `data` folder beside the program. `instance.json` in the folder can set `port`, `data_directory` and `web_directory`. If the port is taken, the launcher tells you whether another copy of MarkZeroPDF or a different program has it and how to choose a free one. The bundled PDF viewer works offline.

## Upgrading to Studio

1. Finish editing, save important PDFs back to files and keep a separate copy of your existing workspace. On desktop, close the app before copying its data folder, or use the backup command in [Recovery](#recovery-and-verification) on versions that provide it. A saved PDF alone does not contain the entire review history.
2. Install the Windows update over the same installation, use a separate extracted folder for a portable copy, or update a source copy in place. On Android, use the signed ARM64 APK from the project release and choose **Update**, not uninstall. Removing the Android app can erase its private workspace.
3. On first open, Studio checks an older review database and archives it privately under its data folder in **snapshots** before upgrading to format 6. Keep enough free space for the additional copy. If a source file is missing or the backup fails, address that problem and retry. Do not delete the originals or the snapshot.
4. Check an existing review, its page order, marks and comments. An older app cannot read format 6. For rollback, use your separate pre-upgrade copy with the matching older version, not the live Studio data. The automatic snapshot is not an off-device backup. Android's private storage is not an ordinary Downloads folder.

The 0.0.2 source updater installs the program but may omit the optional README illustrations and release documentation. [The website](https://markzeropdf.com/) and [repository](https://github.com/eliautobot/markzeropdf) have those materials. The complete user guide is bundled in the app.

## Start here: the Studio workspace

Open a PDF from Home, or pick up an existing review. You do not need to connect a model or create a project. Use the document tabs to switch files. **Ctrl+K** finds commands by name. Star a command to keep it nearby. The professional dock layout is available when you want several panels on screen.

- **Read** keeps the page in focus. Search across sheets with **Ctrl+F**, select text, follow a result or add a bookmark. Text selection needs a text layer. For scans, choose **PDF tools → Recognize text**.
- **Mark up** brings forward drawing and measurement tools. Select an existing object to change it; double-click text to edit. On a small screen tap **All** to find and star tools, then **Style** for color, fill, width and opacity. Changes apply as you go. Tap **Done** to return to the drawing. Undo and redo are separate from the PDF save.
- **Review** shows comments, drawings, measurements and protected items together. Select a record to visit its page. Search, filter, assign work and check the current sign-off. Link a pin rather than retyping an existing finding.

### Work with PDFs from other editors

An editable PDF annotation is an object on the page. Supported notes, text markups, shapes, strokes and callouts can be selected, modified and saved as annotations. Preserve the source while checking the results. Read-only, locked or unsupported objects may be visible without handles. A flattened mark or a scan is just page content: OCR can make text searchable, not reconstruct a drawing or its author. Use a new annotation for corrections. A PDF containing certificate signatures may lose signature validity if changed; keep the signed original.

### PDF tools

- **Fill a form** edits supported PDF fields. Apply or discard your draft in the current tab. **Sign by hand** places visible ink, not a cryptographic signature or an identity check.
- **Recognize text** uses the included English language data locally. The quality depends on the scan; check the words before relying on them. Use page Undo for an unwanted conversion.
- Organize or split pages, merge another PDF, rotate selected sheets, manage bookmarks or compress a copy. Check the resulting page order, size and fields. Compression does not guarantee a smaller output.
- **Redact a copy** creates a separate image-based PDF. Mask each sensitive region, inspect the preview and verify every resulting page. The derivative sacrifices searchable text, links, forms and editable annotations. The original, workspace and backups still contain the information. Drawing an opaque rectangle or flattening is not redaction.

### Choose exactly what to send

| Include | What the recipient receives |
|---|---|
| Current review | Current pages with the reviewed annotations. Include public responses only when intended. Flatten only when you do not want the annotation objects. |
| Page content only | Removes annotations. Existing page artwork, form entries and links can still convey information. Not a privacy scrub. |
| Source marks on current pages | The source annotations, **including ones removed from the review**, with today's page order and form entries. |
| Original file · all pages | The earliest file retained here, including any removed pages, annotations, form values and attachments. It may not predate a legacy workspace. |

Check the recipient preview. Files containing annotations can include authors, notes or metadata. Review the file itself before sending, even if private workflow notes are excluded from a register.

### Review changes with an assistant

1. Open the assistant. Choose the smallest useful sharing scope and check the provider. Restrict both data and write permissions. Read only prevents edits, not transmission of data you explicitly share.
2. Ask a specific question. Specialist review can combine independent checks with verification. A source chip opens the cited page and, when available, the exact point. If evidence is stale or missing, ask for a fresh check. Evidence locates a claim; it does not establish that the claim is correct.
3. Inspect the action cards. Uncheck any unwanted actions. Dependent edits are grouped. Choose **Before & after** where a page preview is available. **Details** exposes the recorded operation; colors, text and other changed values are compared separately.
4. Approve only the selection you reviewed, or cancel. A stale transaction must be proposed again. Expand the usage receipt for reported tokens and cost. Missing provider prices are unknown, not zero. Undo is available for eligible edits only, while the required revision still matches.

### Prepare a review package

Save a reusable drawing style into a tool set; place it without copying private review notes. Check the drawing scale before taking quantities. Compare revisions with side-by-side, overlay or swipe views; verify page matching if pages moved. Select comments to assign an owner and due date. Review quantities by compatible units and export the itemized workbook. Submit the current revision for a human decision. A later change makes the previous approval out of date.

Inspect the delivery preview, then open the resulting ZIP: a marked PDF, public register, summary, quantity workbook and manifest. The manifest checks file integrity, not identity. This is a local review workflow, not multi-user authentication or an organization-wide approval system.

## Open a PDF on its own

**Open PDF**, at the top of the start screen, takes any PDF and shows it with the markup, measuring and comment tools, the way a PDF reader opens a file. Nothing has to be set up first, and the PDF belongs to no project. A PDF dropped on the start screen opens the same way. With the Windows app installed, a PDF can also be opened straight from File Explorer: see [The Windows app](#the-windows-app).

- **Keep a copy separate or resume.** Your workspace saves edits separately from the PDF. Matching file content alone never chooses a client. Choose the existing review from Home, or use **Resume** only when the match is the job you want. For another job, open an independent copy. A known desktop path with matching content can reopen its own review. A file that changed elsewhere opens separately. Downloading or opening a copy is not consent to copy over another client’s private review notes.
- **PDFs without a project**, on the start screen, lists the PDFs opened this way with what each holds, the one opened last first. **Delete** takes a PDF out of MarkZeroPDF together with what was drawn and written on it there. The file on your computer is not touched.
- **One PDF each.** A PDF opened on its own takes no second file, and comments are not carried into or out of it. For a plan set of several files that comes back submittal after submittal, create a project.
- **Size.** PDFs of up to about 119 MB open. A PDF protected with a password is refused until the password is removed.

Agents do the same with `pdf_open`, and the workspace assistant opens a PDF that is attached to its chat: see [Agent quick start](#agent-quick-start). From the command line, `python qc.py open plans.pdf --show` opens a file in the copy that is running. In `catalog` and `workspace_overview`, a PDF opened on its own is a review whose `project` is null.

## Projects, submittals and the workspace assistant

The home dashboard lists projects and the reviews within each project. Use **New project**, **New review**, or **Edit** to record names, client, project number, lead, scope, due date and instructions. Open a review name to work its register or drawing. Select its document count to upload or open sources. Progress counts addressed and disagreed comments as disposed.

**Delete a project or a review.** **Delete project** beside a project's name, and **Delete** on a review's row, remove it for good with everything in it: documents, comments and pins, markups and measurements, hand-off chats and history. MarkZeroPDF first says what would be lost and, when there is anything, waits for you to tick a box. A hand-off that someone is working on at that moment keeps its review until the work has finished or been released. Another open window that was showing a deleted review says so and turns to what is left. A file is removed from the disk once no other review and no stamp uses it, and the workspace keeps one line saying what was deleted, when and by whom. Nothing brings a deleted project back, so make a backup first if you may want it again: see [Recovery and verification](#recovery-and-verification), or [The Windows app](#the-windows-app) for an installed copy.

Open **Assistant** for a browser-private workspace conversation. Choose **New chat** for a separate thread. Select a model and reasoning effort. Model default lets the inference server choose. The active connection receives selected records, project instructions, conversation history, source names and requested evidence. Attach an explicitly selected file to make it available to the conversation. Chats and their attachments persist in the workspace database and its backups. Signing out stops future model requests. Anyone with operating-system access to the database can read stored workspace data.

The assistant can create and rename projects and reviews, update their information, register documents, read marked sheets, scan PDFs, create and move pins, draw and edit markups with every tool in the Markup module, place stamps and pictures, set a sheet's scale, measure lengths, areas, angles, radii and counts, read the measurement totals, add an attached image to the stamp library, offer the marked-up PDF, reorder, insert and delete the pages of a PDF, delete comments, assign work, change dispositions and official responses, carry open items forward, navigate the workspace, arrange the tool modules of the screen, remove a PDF from a review, open an attached PDF on its own without a project, delete a project or a review and export registers. A deletion of a project or a review is always shown to you for approval first, also in a chat that is set to save automatically. Select a markup, or several, and say "make these blue" or "delete this markup", or ask it to "measure the sidewalk along the north side", or to "cloud the note about the curb ramp and add a callout". Its tools use the same validated operations as the API and MCP bridge. The separate **Run with assistant** button on a hand-off provides an evidence-based recommendation for a human reviewer.

**Scan with AI** can capture existing reviewer annotations and visually inspect flattened marks. Ask explicitly for new engineering findings when desired. The register distinguishes reviewer markups and new AI findings. Use **Preview pin** in a batch to check its location on the source page. Check visual interpretation, especially on dense sheets, before using a result as engineering evidence.

Each conversation has separate permissions. **Ask before changes** is the default, even for one edit or deletion. **Read only** prevents changes. **Auto-add only** may save eligible new drawings and comments; edits, deletions and sign-off do not become automatic. Always inspect the exact actions, not just the model’s answer. Changing permission to read only blocks an older pending proposal too.

Inside **Assistant**, use **Chat history** to open the conversation sidebar or **New chat** to start another session. Drag the panel divider to resize it, or focus the divider and use the arrow keys. On small screens the divider adjusts the panel height. The message box wraps and grows as you type or dictate. Chat follows new replies as they stream. Scroll up to hold your place. Select the down arrow, **Jump to latest message**, or scroll to the bottom to resume following.

Each sent message appears immediately with its delivery status. During a turn you can see the tool being used, the sheet or comment it targets, and the reply as the provider produces text. Expand **Activity** in the turn to inspect its steps. Streaming models show partial replies. A service that only supplies a completed answer shows its reply when it arrives. When the assistant needs a disposition, it asks in the same chat. For example, you can say “Save that wording in Notes and keep the comment open.” A clarification does not apply a proposed edit.

Each **microphone** recording can last up to five minutes. The waveform shows the input signal. A partial transcript appears in the composer as the selected service recognizes audio. At the end of the recording, the service transcribes the full clip for the final wording. Metered speech services can bill both interim and final transcription requests. Open **Advanced settings → Microphone and playback** to select an input, hear the last recording, or enable **Send after recording**.

Select **Live conversation** for hands-free back-and-forth. The microphone light and waveform show recording activity. After speech pauses, a countdown shows how long the microphone will stay open. Speak again to continue the same message, or tap the microphone to finish immediately. After recording ends, the composer shows transcription and delivery progress. **Sent** appears when the service has accepted the message.

The default pause is four seconds. Under **Advanced settings → Microphone and playback → Live conversation pause**, choose 2, 4, 6 or 10 seconds, or **Finish manually**. The choice is saved in this browser. At the five-minute recording limit, the transcript stays in the composer for review. You can send it or tap the microphone to add more. The app releases the microphone during processing and playback, then listens for your answer. When it asks about a proposal, say “Yes, apply all changes” or “Cancel the changes.” You can also type your answer or use the buttons on the proposal. Turn off live conversation at any time, or ask the assistant to end it.

Open **Advanced settings** to edit or restore the plan reviewer instructions for the selected assistant connection. The **Speech services** form there is the same one as **Connections → Voice**, described under [Connections](#connections): select speech recognition and playback independently, on this device, through OpenAI, through ElevenLabs or through an OpenAI-compatible endpoint. Speech services receive the microphone audio or reply text needed for their role. API keys are kept in the browser profile's protected credential file.

Until speech recognition is installed or another service is chosen, the microphone explains that it is not set up, and the speech settings show the same note with a button that installs it. A recording in progress is transcribed, not discarded, when the window is covered or the microphone is unplugged. For the compatible audio request formats, see the [transcription API](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create) and [speech API](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create).

**Carry forward** previews unresolved items from an earlier review within the project. It preserves the source record and links back to its original ID and version. A pin keeps its location only if the destination contains an identical file revision. Other items enter the destination register for placement on revised documents. Repeating the transfer skips existing carried items. Markups stay with the sheet they were drawn on and are not carried forward: download the marked-up PDF, or redraw on the revised sheet.

External agents can discover project and review information through `workspace_overview`, create submittals with `project_create` and `review_create`, update metadata with versioned `project_update` and `review_update`, delete with `project_delete` and `review_delete`, open a PDF on its own with `pdf_open`, and use `carry_forward` for submittal progression. The API schema is available at `/openapi.json`.

To verify a copy, run `python -m unittest discover` for the service, markup, export and set-up tests, then each browser test under `tests` with Node.js, for example `node tests/markups.cjs`, `node tests/markup-tools.cjs`, `node tests/browser.cjs`, `node tests/live.cjs` and `node tests/voice-conversation.cjs`. The browser tests need the `playwright-core` package and Microsoft Edge, and every test works in a disposable store. Run the voice tests on their own: they follow a simulated microphone in real time. On Windows, setting REVIEW_TEST_AUDIO to a WAV file containing a spoken review request also exercises microphone capture through a simulated browser audio device.

The browser remembers the selected scope and sheet for each review. Review counts and exports cover individual comment records, including linked occurrences in different documents.

**Start MarkZeroPDF.cmd** and the command line use the port in `instance.json`. Agents and integrations use the address shown in the service window, for example `http://127.0.0.1:8743`.

## Follow an agent live

The assistant starts with the selected comment, its saved version, the open sheet, and the active filters. Looking up the project or searching the register keeps the viewer on the current sheet. Ask the assistant to open a particular sheet, pin, or register when you want to move there.

The **Agent activity** card appears above the assistant’s message input while work is underway. Select its heading to collapse or expand it. When chat is closed or work has ended, select **Live** to open the card and its recent steps. Following is on by default. A sheet read opens the PDF page. A pin draft appears at its reported position with the agent's current description. The amber outline identifies the component in use. Saved changes open the actual record. Proposals awaiting approval stay labeled until applied or canceled. Follow holds your view while you edit. **Pause follow** keeps your place. A PDF that you open yourself from Windows is your own doing and is not announced as an agent's step, so the windows that are open stay on what they show, and the window that opens for it starts on that PDF whatever the agents were doing just before. Choose an agent to follow a specific run, or open **Recent steps** and select an entry to revisit it. Recent steps are temporary and shared with viewers of this workspace. The review’s Activity tab retains the saved change history.

Ask the assistant to delete a comment by number or select the pin and say “Delete this comment.” You can name several duplicate IDs and the ID to keep. Deletion removes the record from the register, sheet and work queue and records the change in Activity. For a marker-only change, say “Remove the pin and keep the comment.” The assistant clears the pin coordinates and keeps the comment on its sheet. External agents can do that with `comment_update` and `changes: {"x": null, "y": null}`.

For an external agent using browser controls, open the dashboard in a separate tab with `?agent=Roadway%20QA` appended to its URL. The tab shows **Broadcasting**. Other viewers can follow its sheet navigation, pin placement, comment drafts and saved changes. Use a distinct, descriptive name for each agent. Ordinary reviewer tabs stay in viewing mode.

API, CLI and MCP tools report their target automatically. For REST, send a descriptive `X-Actor`, the integration name in `X-Client` and a stable `X-Agent-Session` for each concurrent run. The MCP adapter identifies its session automatically. Between tool calls, report the real selection and each meaningful draft change with `agent_focus`. Call this when reviewing an external drawing or preparing a comment outside MarkZeroPDF so the reviewer can follow the related sheet. Never report invented positions. For example, send this body to `POST /api/agent_focus` using IDs from the current review:

```json
{"review":"R","action":"draft","doc":"PLANS","page":2,"id":"C-12","x":0.32,"y":0.61,"field":"text","text":"Clarify the curb ramp slope."}
```

Pages start at 1. Coordinates are fractions measured from the top left of the displayed page. Use `view` for inspection, `draft` for proposed content, and `finish` or `cancel` when external work ends. Drafts never create a database record. Save with the normal versioned comment tools. Send only text intended for the review workspace.

## Work a comment

Choose a PDF and page, then select its pin or queue entry. The header always shows the saved state. Drag its grip to move the card. Use the minus/plus to collapse/expand, or the split-panel button to dock/float. The PDF keeps its original colors in dark mode. Multiple source marks sharing one location can be selected individually in the sidebar. For a crowded page, switch All pins to Selected pin. Toggle **PDF marks** to isolate the dashboard pins. Click **Add pin** then click a point on the page to create a comment. **Next comment** and **Previous comment** step forward and back through matching sheet records, across sheets. The trash button on an open card deletes: for a pinned comment, **Remove pin only** takes the pin off the sheet and keeps the comment in the Register, and **Delete comment** removes the comment with its pin. Both are recorded in Activity. The page selector counts matching comments for each sheet.

The dock shows one selected comment by default. Choose Expand all or Free float to compare multiple cards. A curved line connects each visible card to its recorded drawing point and follows drag, zoom and scroll. A comment with only a sheet reference can open from the queue. The × closes that card. The minus keeps its compact summary visible.

| Sheet control | Action |
|---|---|
| Expand all | Open every comment matching the current filters on this sheet with its details. Cards that were already open but folded unfold too. |
| Collapse all | Close every card on this sheet, including cards hidden by a filter. Unsaved edits remain available when you reopen a card during this session. |
| Dock panels | Drag the divider left to fit more cards across, or right for a single column. Your browser remembers the width. Double-click the divider to restore its default, or focus it and use the arrow keys. On narrow screens the grid appears below the drawing. |
| Free float | Return to the floating positions and drag each card independently. |

Each sheet remembers its open cards and layout as you navigate during the session. Each Save changes button applies to its own comment.

| Disposition | Meaning | Saved fields |
|---|---|---|
| Red · ○ Not addressed | The review item is open. | Reopening keeps the saved response and notes. A reviewer can explicitly record a response while leaving the item open. |
| Orange · ◷ Pending review | Further analysis, coordination or information is needed. | Notes describe what is pending. |
| Purple · Hand-Off | Queued and available for a worker. A slow pulse indicates a current claim. | The working label identifies activity and the queue shows the claimant. |
| Purple · Human input needed | An agent posted a blocking request. A faster pulse calls attention to it. | Open AI Agent Chat and send your reply. |
| Blue · ↩ Disagreed | A response explains why the requested change was declined. | Response required. |
| Yellow · ✓ Addressed & closed | The comment has been addressed and answered. | Response required. |

Set a person's or team's name in **Assigned to**. The independent **Assign to AI Agent** checkbox can be used alone or with a human lead. Assignment puts the item in the AI queue. An agent retrieves that queue through the API, CLI or MCP. It does not start an agent process. Change fields together and select **Save changes**, or Ctrl+Enter. To reopen a completed item while preserving its response, select Pending review and record the outstanding work. All previous values stay in history. Two inherited historical records display the source's checked resolution and have no original written response.

**Register** shows matching records across sheets. **Miscellaneous** shows cards with no assigned PDF page, including notes with supporting email or other source files and comments created without a source. Drag off-sheet tiles to arrange your board on this device. **Source** opens the original, location, evidence and linked comment IDs. **Activity** displays edits with names, interfaces, UTC-backed times and before/after values. Enable project intake to include imported records. Search with **/**. Reset clears every filter including scope. Export view includes exactly the matching register rows. Export full review includes all review comments.

## Arrange the tools

The controls of the review screen are grouped into eight modules. Each one has a handle of six dots and its name. The tools that serve the whole document (undo, redo, delete, show or hide markups, save and print) are on the top bar instead, wherever the modules are.

| Module | What it holds |
|---|---|
| Project / Review | The project and the review that are open. |
| PDF | The PDFs of the review, **PDF marks**, **Add PDF** and **Remove**. |
| Filters | Review scope, search, disposition, and the comments on the page. |
| Sheet | The page and the zoom. |
| Comments & pins | Pin visibility, **Previous comment**, **Next comment**, **Add pin** and the comment panels. |
| Markup | The drawing tools, with the guidance and settings of the tool in hand. |
| Measure | The measuring tools, the sheet's scale and **Measurements**. |
| Pages | A thumbnail of every page of the open PDF, to go to, reorder, copy, insert, extract and delete pages. |

In the default layout the Markup, Measure and PDF modules share a row above the sheet, Sheet and Comments & pins share a row below it, and Project / Review, Filters and Pages are on the left. Project / Review, Filters, Comments & pins and Measure start collapsed to their names: click a name to open it.

**Move a module.** Drag it by its handle. Every dock shows a dashed outline while you carry it: the top, the bottom, the left and the right of the workspace. A line shows where the module will land, beside another module or in a row of its own. Let go over the sheet instead and the module floats there. A floating module comes to rest against the edges of the sheet area and of other floating modules when it is brought near them, and it always stays wholly in view. Press Esc to call a move off. With the handle in focus, Alt and an arrow key moves the module one place among its neighbours.

**Collapse, hide and lock.** Click a module's name to collapse it to that name, and again to open it. Click its handle for a menu: **Collapse**, **Hide**, **Lock in place**, **Move earlier**, **Move later**, a dock to send it to, and **Float over the sheet**. A locked module shows a padlock for a handle and cannot be moved until it is unlocked. Drag the inner edge of the left or the right dock to make it wider or narrower. The guidance and settings of the tool in hand stay with the drawing tools that are on show: with **Markup** collapsed they appear with **Measure**.

**Layout** in the top bar lists every module so a hidden one can be shown again, locks or unlocks all of them at once, and has **Reset to the default layout**. The number beside it counts the hidden modules.

The arrangement is saved with the workspace, so it is the same the next time MarkZeroPDF starts and in every window that has this workspace open. The PDF, Sheet, Comments & pins, Markup, Measure and Pages modules belong to an open sheet and step aside in the other views. On a phone the modules stack in one order: they can be collapsed and hidden there, not moved.

**Add or remove a PDF.** **Add PDF** in the PDF module adds another PDF to the open review. **Remove** takes the open PDF out of the review, with the markups, measurements and sheet scales drawn on it. A PDF that still has comments on it stays until they are moved or deleted. The file itself is deleted from the workspace once no review uses it.

An agent arranges the screen with the same choices: `layout_get` reads the arrangement and the list of modules, `layout_set` moves, hides, collapses or locks them, and `layout_reset` restores the default.

## Mark up a sheet

Open a PDF in **Sheet review**. The **Markup** module holds the drawing tools. In the default layout it sits above the drawing. Pick a tool, draw on the sheet, and the markup is saved at once. Hover over a tool for its name and shortcut key.

| Tool | Key | How to use it |
|---|---|---|
| Select | V | Click a markup to select it. Drag it to move it, drag a handle to resize or reshape it, press Delete to remove it. Arrow keys nudge it. Double-click text to reword it. Right-click for a menu. |
| Highlighter | H | Draw over what you want to highlight, as with a marker. Hold Shift for a straight stroke. The line width goes up to 40 pt. Choose **Area** beside the colors to drag a box over an area instead. The highlighter stays on until you pick another tool. |
| Pen | P | Draw freehand with the pointer held down. Hold Shift for a straight stroke. The pen stays on until you pick another tool. |
| Text box | T | Click or drag where the text goes, type, then click away or press Ctrl+Enter. The box grows to fit its words. |
| Callout | Q | Press where the arrow should point, drag to where the text goes, then type. |
| Arrow, Line | A, L | Drag from one end to the other. An arrow points at the end of the drag. Hold Shift to keep it level, upright or at 45°. |
| Rectangle, Ellipse | R, E | Drag from corner to corner. Hold Shift for a square or a circle. |
| Revision cloud | C | Drag around the area to cloud. |
| Polyline, Polygon | Y, G | Click each point. Double-click, right-click or press Enter to finish. Backspace takes back the last point. |
| Stamp | S | Choose a text stamp such as APPROVED or REVISE AND RESUBMIT, type your own wording, or pick an image. Then click the sheet. |
| Picture | I | Choose an image file, then click the sheet to place it. A copied screenshot can be pasted straight onto the sheet with Ctrl+V. |

A tool is used once and hands back to Select. Double-click a tool to keep it on. Press Esc to cancel.

The row under the tools shows the settings of the selected markup or the active tool: color, fill, line width, text size, opacity and dashed lines, then a short tip on what to do next. A choice applies to the selected markup and becomes the default the next time you use that tool.

**Select several.** Hold Ctrl or Shift and click to add a markup to the selection or take it out. Drag across the sheet with the right mouse button to draw a selection box. Drawn from left to right, the solid blue box takes every markup that lies wholly inside it. Drawn from right to left, the dashed green box takes every markup it touches. Hold Ctrl while you drag to add to what is already selected. On a touchpad or with a pen, hold Shift and drag on bare sheet for the same box. Ctrl+A selects every markup on the sheet. Drag any one of the selected markups to move them all, nudge them with the arrow keys, or change the settings they share. One undo takes back the whole move.

**Copy and paste.** Ctrl+C copies the selected markups and Ctrl+X cuts them. Ctrl+V pastes them at the pointer in the same arrangement, on this sheet or on another one. Ctrl+Shift+V pastes them at the exact place they were copied from, which repeats a markup on the next sheet. Ctrl+D duplicates the selection beside itself. Every pasted markup is its own copy to move and edit. A copy does not keep its link to a comment. The right-click menu offers the same commands.

**Text boxes and arrows.** A callout is a text box with one or more arrows. Right-click a text box and choose **Add arrow**, or press **Add arrow** in the settings row, then click where the arrow should point. Hold Shift to add several, up to 20. Each arrow leaves the box from the side that faces the place it points at, so it never runs across the words.

The text box and its arrows are selected separately, and a drag moves what is selected. Click the box and drag it: the box moves and every arrow keeps pointing where it did, re-attaching to whichever side of the box now faces it. Hold Shift and click an arrow to select it as well, shown by its filled round handle; the box and that arrow then move together. A selection box takes the text box and each arrow it catches, and Ctrl+A takes them all. Click an arrow alone and drag it, or drag the round handle at its point, to aim it somewhere else. Delete then removes just that arrow, and so does **Delete this arrow** in the right-click menu. A callout whose last arrow is deleted is a plain text box again.

**Front and back.** Markups lie in a stack on each sheet, and a new one goes on top. A highlight tints whatever lies under it, a text box included, as it does in the exported PDF. Right-click a markup and choose **Bring to front**, **Bring forward**, **Send backward** or **Send to back** to change the order; forward and backward step past the next markup that overlaps it. On Windows the keys are Ctrl+Shift+], Ctrl+], Ctrl+[ and Ctrl+Shift+[. The order is the same on screen, in the pages an agent reads and in the exported PDF.

**Sizing a text box.** Drag any of the four corners to size the box, and the words wrap inside it. A box sized this way keeps its height: right-click it and choose **Fit the box to its text** to make it hug the words again. Dragging the left or right side only changes where the words wrap.

**Pictures and pasting.** Besides the **Picture** tool, you can copy a screenshot or any image and press Ctrl+V on the sheet, or drag an image file from a folder onto the sheet. The picture becomes a markup of its own that you can move, and resize from its corners without stretching it. Text copied from another program pastes as a text box, up to 4,000 characters. A PNG is kept as it is. A photo is saved as a JPEG turned the right way up, without the hidden details a camera adds such as where it was taken. Other kinds of picture become PNG. A picture over 10 MB or 10,000 pixels on a side is scaled down to fit.

**Scale and measuring.** The **Measure** module holds the measuring tools and the sheet's scale. In the default layout it is collapsed beside the Markup module: click its name to open it. Pressing the key of a measuring tool, such as D, opens it too, and **Layout** shows it again when it is hidden. Set the scale first. Choose a standard scale such as 1 in = 20 ft, type a custom scale, or enter a ratio such as 1:100. For a sheet with no printed scale, or one printed to fit the paper, choose **Pick two points on the sheet** and click the two ends of a distance you know, such as a dimension or a scale bar. The scale can apply to this sheet, to every sheet of the PDF or to the pages you list. For a profile or cross section, tick its box and enter the vertical exaggeration. A sheet with no scale reads inches on the paper, and the bar says so.

| Measuring tool | Key | How to use it |
|---|---|---|
| Length | D | Click one end, then the other, or drag from end to end. Hold Shift to keep it level, upright or at 45°. |
| Path length | N | Click each point along the path. Double-click, right-click or press Enter to finish. |
| Area | M | Click each corner. The reading includes the perimeter. |
| Angle | J | Click a point on one side, then the corner, then a point on the other side. |
| Radius | O | Click three points along the curve. The reading includes the length of the arc through them. |
| Count | K | Click each item. Each gets a numbered dot. |

A selected measurement shows what it reads at the start of the settings row. There you can give it a **Label**, choose its **Unit** (feet, feet and inches, yards, miles or metric lengths; square feet, square yards, acres or metric areas) and choose how finely it is rounded. Drag one of its points to measure something else. Changing the scale of a sheet works out every measurement on it again.

**Measurements** opens a table of every measurement on this sheet, this PDF or the whole review, with totals of the lengths, areas and counts that share a label and a unit. Give measurements the same label, such as Sidewalk, to add them up. **Copy table** puts the table on the clipboard, ready to paste into a spreadsheet, and **Download CSV** saves it as a file. The link at the start of a row goes to that measurement on its sheet.

**Comment tabs.** **Comment** in the settings row links a text box or a callout to a comment on the same sheet. The box then carries that comment's numbered tab on its edge, in the color of the comment's status, and the tab follows the box wherever it moves. Click the tab to open the comment. Any markup an agent links to a comment glows when that comment is selected. In the marked-up PDF a linked shape, highlight or stamp carries the comment's text as its note, and a text box or callout keeps its own words.

**Stamps.** **Upload an image** adds a PNG or JPEG to the stamp library shared by every review in this workspace: a seal, a signature, a company stamp. A PNG with a clear background works best. Tick **Add my name and today's date** to put a second line under a text stamp. Removing a picture from the library leaves the sheets that already carry it alone.

**Undo, redo and visibility.** **Undo** and **Redo** on the top bar, or Ctrl+Z and Ctrl+Y, undo and redo your markup edits on the open sheet, and then the page changes of the PDF. **Delete** on the top bar removes the selected markups. The eye button on the top bar hides or shows markups. **PDF marks** separately hides or shows embedded annotations that stay on the underlying page.

**PDFs marked up in other editors.** Open the PDF and use Select, just as for your own work. No import command is needed. Drag or resize a drawing, change its color, double-click text or a sticky note to edit it, or delete it. Undo and redo work as usual. This includes common PDF boxes, ellipses, clouds, lines and arrows, polygons, polylines, pen strokes, highlights, underlines, strikeouts, squiggles, free text and callouts. Stamp artwork can be moved and resized as a picture. Importing into the comment register is a separate, optional operation.

Use **Save as…** for a copy other editors can change. Untouched annotations keep their PDF appearances. The editing view and edited drawings use MarkZeroPDF’s rendering; fonts, line ends, rich text and leader routes can look different. Other apps decide which PDF annotation types they can edit. Locked or read-only marks, replies, special measurements, unsupported annotations and layer-dependent items stay embedded. A scan, print-to-PDF or flattened markup is page content, not an editable annotation. Ask for the original unflattened PDF in that case.

The first open of this version upgrades existing review workspaces. Back up your workspace before upgrading; older versions cannot open the upgraded workspace.

**Zoom and move.** Hold Ctrl and turn the mouse wheel, or pinch on a touchpad, to zoom at the pointer. Drag the bare sheet, or drag with the middle mouse button, to move around. The zoom buttons step between 25% and 500%.

**Save a copy.** Use **Current review** to write supported editable PDF annotations. Add comment pins and public responses if intended. Flattening turns annotations into page artwork, which is not selectable as a separate drawing. Standard annotations improve portability, but appearance, editing tools, measurement information and vendor-specific fields can differ. Check critical output in the recipient’s editor before issue.

Markups are part of the review record. Another reviewer's tab, or an agent, sees a new markup within a few seconds. Every markup edit appears in **Activity** with the person or agent who made it.

## Pages, saving and printing

**Pages.** The **Pages** module shows a thumbnail of every page of the open PDF, numbered, with a mark on the pages that have markups or comment pins. Click a thumbnail to go to that page. Hold Ctrl and click to choose several, or Shift and click for a run of pages; Ctrl+A in the module chooses them all. The − and + buttons make the thumbnails smaller or larger.

- **Reorder.** Drag thumbnails to their new place, or press Alt and an arrow key. Markups, measurements, sheet scales and comment pins move with their pages.
- **Delete.** Press Delete, or right-click and choose **Delete**. MarkZeroPDF says what is on the pages first. A PDF keeps at least one page.
- **Copy and paste.** Ctrl+C copies the chosen pages and Ctrl+V pastes them after the current page; the right-click menu can paste before or after any page, also into another PDF. A PDF file copied in File Explorer pastes its pages the same way, and PDF files dragged onto the thumbnails go in where they are dropped. **Insert pages from a file…** does it with a file you choose.
- **Extract.** Right-click a page and choose **Extract page…** to save it as a PDF of its own. With several pages chosen, **Extract pages…** makes one PDF of them, or a PDF for each page in a folder you choose, with or without the markups. The pages stay where they are.

Every page change can be undone with **Undo** on the top bar or Ctrl+Z, and it changes the PDF kept in MarkZeroPDF. The file on your computer changes when you save.

**Save and Save as.** Use Save (Ctrl+S) to write an editable PDF or Save as to choose a different destination. Apply form drafts first. Local workspace storage, a browser download and a confirmed save are different states; use the save status to check the last confirmed revision. A browser may not report whether you kept a download. Inspect the resulting file before replacing an original.

**Print.** **Print** on the top bar, or Ctrl+P, opens the Print dialog. On the left it shows each sheet as it will print, with a dashed line where the printer's reach ends, the paper size and the scale, and arrows to go from sheet to sheet. On the right:

| Setting | What it does |
|---|---|
| Printer | The printers of this computer, with the state of the one chosen, such as Ready or Offline. A printer that saves a file instead of printing, such as Microsoft Print to PDF, is listed but not printed to: Windows would ask where to save the file in a window that can open behind MarkZeroPDF. To make a PDF, use **Save as** or **Download a copy**. |
| Pages | All pages, the current page, **Current view** (only the part of the current page the screen shows), or pages such as 1-3, 5. |
| Size and Auto | The paper. **Auto** takes, for each page, the smallest paper of the printer that it fits on at its own size. |
| Orientation | Auto turns the paper to suit each page; or always portrait or landscape. |
| Print | Document and markups, the document only, or the markups only. |
| Copies, Collate, Reverse | How many copies, whether each copy is printed whole before the next, and the last page first. |
| Rotation | Turns the pages a quarter or a half turn on the paper. |
| Page scaling and Scale | Fit to paper, actual size, shrink only the pages that are too large, or a scale in percent. |
| Placement and Offset | Centered on the paper, or placed the given inches from the top left of the area the printer can reach. |
| Dim page content | Prints the PDF itself lighter so that the markups stand out. |
| Print comment pins | Adds the comment pins to the sheets. |

**Restore defaults** puts every setting back. The dialog keeps the printer and the settings for the next time, apart from the pages and the copies. While a job prints, the dialog shows how far it is and **Stop printing** stops it; closing the dialog lets it go on. The markups are printed as part of each page, so every printer prints them the same way. The printer driver's own settings window is not offered; to print to a file, use **Save as** or **Download a copy** instead.

An agent does the same with `pages_list`, `pages_order`, `pages_delete`, `pages_insert`, `pages_extract`, `pages_undo` and `pages_redo`, saves with `pdf_save`, and prints with `printers_list`, `print_preview`, `print_start`, `print_status` and `print_cancel`.

## Hand-Off and AI Agent Chat

Choose **Hand-Off** and save the card. This selects AI assignment by default. For a human hand-off, clear the AI checkbox before saving. A person can choose **Start my work** or **Stop my work** on the card. The active browser sends a heartbeat every 40 seconds while the review is visible. An AI worker sends its own heartbeats. Claims expire after two minutes without renewal. On the next refresh, an expired claim returns to queued and the light stops pulsing. The visible dashboard checks roughly every four seconds. Text labels also convey each state for users who prefer reduced motion.

Each comment has an **AI Agent Chat** for instructions, questions and replies with its assigned hand-off worker. The workspace assistant can post a message there on your behalf. You or the workspace assistant can withdraw a pending instruction with **Delete**. A withdrawn message disappears from the thread and the worker’s hand-off packet. Activity records the withdrawal. Once the assigned worker receives an instruction or replies, it stays in the thread. Older instructions with recorded worker activity may show **Prior hand-off activity** because those sessions predate delivery receipts. Opening the thread as a reviewer or asking the workspace assistant to read it keeps pending instructions available to withdraw. Use **Response** for the engineering response of record. A reply to a blocking question returns the hand-off to the ready queue. **Copy resume prompt** gives a worker the service address, review ID, comment ID and instructions for retrieving the thread.

### Worker instructions

1. Start a connected agent and tell it to check MarkZeroPDF. Call `work_list` with `{"review":"pilot-90","phase":"queued","ai":true}`. Select an authorized comment, call `work_claim` with its review and ID, and keep the returned token private to the worker. Each claim has one owner. Use a distinct actor per worker and the same actor on subsequent calls.
2. Read `comment_get`, its sources, and `chat_list` before acting. Pass your claim token to `chat_list` or `handoff_context` when receiving instructions as the assigned worker. Page through chat with `after` set to the last message sequence. While doing the work, call `work_heartbeat` about every 40 seconds with review, ID and token. A claim acknowledges recent worker activity. Only renew while actively working.
3. Send a progress message with `chat_post` and your token. To ask for input, call `work_ask` with review, ID, token, message and a stable request_id. This writes the question, changes the disposition, and releases the claim in one transaction. Use the same request_id when retrying a send after a lost response.
4. For an immediate reply, call `chat_wait` with review, ID, `after` set to the question's returned seq and `timeout` of up to 30 seconds. It returns messages and the next cursor. If it times out, the agent may wait again or end the session. A later reply stays in the thread and returns the item to the queued AI inbox if still assigned to AI. A running agent host can poll that inbox. Starting a stopped agent session requires the host or a person to launch it.
5. On resumption, claim again and read the latest thread and comment version. Use `handoff_context` and `source_read` to inspect evidence. Finish with `work_ask` and a recommended action, proposed reviewer response, source/page links and a request for human review. A reviewer decides the final disposition. Call `work_release` if returning unfinished work to the queue. A stale claim or record version returns HTTP 409. Re-read the record and queue before proceeding. Both the messages and transitions appear in Activity and its JSONL export.

## Connections

**Connections** in the header, or the connection name in the assistant panel, opens one dialog with four tabs. What you save there belongs to this browser profile on this computer. Keys are kept in its protected credential file, never in the review records, a backup or the shareable copy.

### Brain: the AI model

The brain is the model that reads the review, answers and makes changes. One connection is active at a time. It serves the workspace assistant and newly launched hand-offs in this browser profile. The panel shows the destination and records the connection and model on new turns. Use a new chat when switching providers if you want to start with an empty conversation.

- **ChatGPT.** Sign in with your ChatGPT plan. See [Run a hand-off with your ChatGPT plan](#run-a-hand-off-with-your-chatgpt-plan).
- **Claude.** Anthropic's models through the Claude API. Choose **Claude** as the active connection, paste an API key from the [Claude Console](https://platform.claude.com/settings/keys) and select **Save key**. If this computer is already signed in with Anthropic's `ant auth login`, or has `ANTHROPIC_API_KEY` set, leave the field empty and MarkZeroPDF uses that instead. Either way the usage is billed by Anthropic to a Claude Console account. A Claude.ai chat plan is a separate product: other apps cannot use it and it is never charged, although the owner of some plans can claim monthly API credits in the Console. **Test connection** proves the key and the chosen model with one small tool call. Claude always thinks before it answers, and the reasoning effort sets how deeply. For Claude Opus and Sonnet, MarkZeroPDF turns on Anthropic's server-side fallback: when the model declines a request under Anthropic's safety rules, the service may answer with another Claude model that it recommends, billed at that model's rate. This connection needs Anthropic's `anthropic` package, which is listed in `requirements.txt`; the dialog says so when it is missing.
- **Any OpenAI-compatible server.** Choose **Add connection**, pick **OpenAI API**, **OpenRouter**, **Ollama**, **LM Studio** or **Custom endpoint**, enter its API base URL and optional key, and select **Save and use**. Ollama defaults to `http://127.0.0.1:11434/v1` and LM Studio to `http://127.0.0.1:1234/v1`. The MarkZeroPDF service must be able to reach that address.

For a compatible server the app discovers models from `GET /models` and runs inference with `POST /chat/completions` under the configured base URL. Enter a preferred model ID for servers without a catalog. Choose a tool-capable model for workspace actions and a vision-capable model for rendered sheets. **Test connection** asks the selected model to call a harmless tool. Model default omits the optional reasoning-effort parameter. On compatible models, **None** can reduce latency during visual scans. Review proposed pin locations on the rendered sheet. A saved key is retained when editing the same URL. Changing the URL requires re-entering the key.

### Voice: listening and reading aloud

Live conversation works with every brain, because MarkZeroPDF does the listening and the speaking itself: your speech becomes text, the brain answers in text, and the answer is read aloud. The voice modes inside the ChatGPT and Claude apps belong to those apps and do not come along with a sign-in, so the Voice tab is where you choose the services. Speech to text and text to speech are chosen separately, and the choice stays the same when you change the brain.

- **On this device.** Whisper for listening and a voice installed in Windows for reading aloud. Nothing leaves the computer. Listening needs a one-time download of about 250 MB: choose **Install speech recognition on this computer** on the Voice tab, or run `python install_speech.py`. Each download is checked against a known SHA-256. Set `MARKZERO_SPEECH` to keep the engine in a folder of your choice, for example one that several Windows users share.
- **OpenAI API.** With your own OpenAI API key, billed by OpenAI.
- **ElevenLabs.** With your ElevenLabs API key, billed by ElevenLabs. One key serves both directions. **Show my voices** lists the voices of your account by name. Choose one of them if your ElevenLabs plan cannot use the voice MarkZeroPDF starts with.
- **OpenAI-compatible endpoint.** Any server that offers `/audio/transcriptions` or `/audio/speech`, including one on your own computer. For the request formats, see the [transcription API](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create) and [speech API](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create).
- **Automatic** means this device, or OpenAI audio while ChatGPT is the brain and an OpenAI audio key is saved with that sign-in.

### Decision: an optional fast model

A decision model answers one multiple-choice question about many items at once, quickly and cheaply. When one is connected, the assistant gets a `decide` tool and uses it for bulk sorting and filtering, such as finding which of a review's 300 comments concern drainage, instead of reading every comment with its large model. The answer groups the items under the offered labels, each with a confidence, and the assistant checks doubtful answers itself. It never treats an answer as a reviewer's decision. Without a decision model the assistant does this work itself, so nothing depends on having one. The tool belongs to the built-in assistant: an outside agent brings its own models.

- **JEV (TypeSafe).** A purpose-built decision service that judges one item per request. Needs a TypeSafe API key.
- **Claude.** A fast Claude model, through the Claude connection of the Brain tab.
- **OpenAI-compatible endpoint.** Any fast model on OpenAI, OpenRouter, Ollama, LM Studio or your own server.

**Test** asks the saved model one small question and reports the answer and how long it took. The text of the items being sorted is sent to the service you choose, and to no other.

### Agents: let an outside agent work in MarkZeroPDF

The **Agents** tab shows the address of this running copy and ready-to-copy settings for MCP agents, command-line agents and REST, with this copy's own file paths filled in. An agent connected this way can do everything a reviewer can do on screen. It cannot read or change the connections themselves. See [Agent quick start](#agent-quick-start).

## Run a hand-off with your ChatGPT plan

Select **ChatGPT** in **Connections**, then **Continue with ChatGPT** in the local browser. Sign in on OpenAI’s page and grant ChatGPT plan usage. Sign-in and plan permission are checked separately. An eligible account can select an available model under **AI inbox → Ready for AI → Run with assistant**. A saved Hand-Off with **Assign to AI Agent** is required. **Manage usage** opens ChatGPT settings.

The run sends the selected comment, complete chat, linked records and the review’s source inventory to OpenAI. For a pinned comment, the marked PDF page is included. The worker can request other registered PDF pages, detail crops, images, workbook rows, notes and emails from this review. The reviewer’s latest instructions belong in AI Agent Chat. Attach new or revised evidence under Workspace. Opening a DGN, editing a TEXTRD file or verifying live ORD geometry requires the desktop CAD workflow. Record the resulting sheet or proof as a source.

The worker posts its proposed response and citations in AI Agent Chat, then requests human review. A provider failure or newer human feedback returns the hand-off to the queue. Starting another run is an explicit action. Two embedded runs may execute at once, with 12 model turns and a 12-minute work deadline per run. An interrupted service releases its abandoned claims by lease expiry.

ChatGPT registration and credentials belong to the browser profile that connected. Windows protects them with the current user's DPAPI outside the project and its backups. Browser cookies contain an opaque session identifier. Clearing cookies requires a new connection. **Sign out** attempts to revoke the renewable session. OpenAI controls plan eligibility, models, and usage limits. The supported deployment here is a trusted local workstation. Review activity names are display names.

[OpenAI registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Plan usage](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)

After sign-in, **Connections → Test connection** sends a short test phrase using the first eligible model and reports whether OpenAI returned a completed response. This check is independent of project data.

## Updates

MarkZeroPDF tells you when a new version is out. While the dashboard is open it asks GitHub for the latest release, at
most twice a day; the request carries nothing about your computer or your records. A small notice then says
**MarkZeroPDF x.y.z is available**. **Hide** puts it away for a day in that browser.

- **Update now** shows the release notes, downloads the new version, checks its size and SHA-256 against the ones the
  release publishes (a file that does not match is deleted and never used), installs it, and starts MarkZeroPDF again.
  Your projects, documents, markups and settings are not touched.
  - The **Windows app installed with Setup** runs the new Setup with `/update`: MarkZeroPDF closes, the new version is
    installed in the same folder with the same shortcuts, and it opens again by itself.
  - A **copy run from source** replaces its program files with those of `MarkZeroPDF-<version>-source.zip`, keeps the
    old program in a zip in the records folder (`updates\program-before-<date>.zip`), and restarts. Started with
    **Start MarkZeroPDF**, the black window starts the new version itself. When the new version needs a Python package
    that is not installed yet, MarkZeroPDF says so instead: start it again with Start MarkZeroPDF, which offers to
    install it.
  - The **Android app** downloads `MarkZeroPDF-<version>-android.apk` and hands it to Android, which asks you to
    confirm the update. The first time, Android also asks whether MarkZeroPDF may install apps: turn on **Allow from
    this source** and go back. Google Play Protect may then offer to scan the app, as it does for any app installed
    from outside the Play Store: **Scan app** checks it and goes on with the install. When it is installed, tap
    **Open**. If you cancel, **Update now** goes straight back to Android's question; the download is kept until the
    new version runs.
  - The **portable zip** and a **Git checkout** get the notice with a link to the release: download the new zip, or
    `git pull`.
- **Workspace, Updates** shows the version you have, has **Check now**, and the switch **Tell me when a new version is
  out**. `MARKZERO_UPDATE_CHECK=0` turns the check off for the whole computer, for example on a machine without
  internet access. `MARKZERO_UPDATE_REPO` points a fork at its own releases.
- After an update, the browser says once **Updated to MarkZeroPDF x.y.z**, with a link to what is new.

Agents and scripts cannot start an update: it is a control of the dashboard only.

## Recovery and verification

Run `python qc.py backup review-backup.zip` with the live workspace selected. The command snapshots SQLite and verifies every referenced source and stamp image while creating the archive. Markups travel inside the database. Supply a new filename on a local filesystem that supports hard links. To verify recovery, run `python qc.py restore review-backup.zip recovered-data` into a new directory. Start a second service with `MARKZERO_DATA` set to the recovered directory and a different port to inspect it. The archive contains review files and comment history.

GET `/ready` checks that the database opens and all registered source files exist at their recorded sizes. Backup and restore check SHA-256 content hashes. Run `python -m unittest -v test_review` to exercise synthetic sign-in, provider responses, review tools, concurrency and recovery in disposable workspaces. With Node.js, playwright-core and Microsoft Edge available, run `node tests/browser.cjs` for the two-browser sign-in and hand-off regression. This test uses a synthetic provider and files. Set BROWSER_CHANNEL to select a different installed Playwright browser channel.

## Share with a teammate

**Give someone the program.** The simplest way is the Windows app: send them `MarkZeroPDF-Setup-<version>.exe` or point them to the Releases page (see [The Windows app](#the-windows-app)). To pass on the program as source instead, open **Workspace** in the running app and choose **Shareable copy (.zip)** under **Share MarkZeroPDF**. Your browser downloads `MarkZeroPDF <version>.zip`. The zip holds the program only: no projects, documents, markups, assistant chats or saved connections. Your teammate extracts it, double-clicks **Start MarkZeroPDF.cmd** and starts with an empty workspace of their own. An agent or script gets the same file with GET `/program-copy`, or writes it beside this folder with `python qc.py package`.

**Move to a newer version.** With the Windows app, close it and run the newer Setup. With a source folder, close the black service window to stop MarkZeroPDF. Extract the new `MarkZeroPDF <version>.zip`, open the `MarkZeroPDF` folder that comes out of it, select everything inside and copy it into the folder you already use, letting Windows replace the files that are there. The zip holds no records, so your `data` folder, your `instance.json` settings and your saved connections stay as they are. Start MarkZeroPDF again. It brings the records up to date by itself the first time it opens them. To be able to go back, make a backup first with `python qc.py backup before-update.zip` (see Recovery): records that a newer version has opened must not be opened by an older one, and an older program stops with an explanation instead of opening them.

**Do not share the folder itself through OneDrive, SharePoint or a network drive for two people to run.** Your records live in the `data` folder inside it, and two computers each running their own service on a synced copy would overwrite each other's work. MarkZeroPDF guards against this: while a workspace is open, a marker file in `data` names the computer using it, and a second computer that sees a fresh marker stops with an explanation. A folder kept in OneDrive for backup and used from one computer at a time works normally. To keep the records out of a synced folder altogether, set `data_directory` in `instance.json` to a local path such as `C:/MarkZeroPDFData`.

**Give someone your records.** Send a backup made with `python qc.py backup` (see Recovery), or stop the service and copy the whole folder. Opening separate copies creates independent workspaces. To collaborate on one live record, run one service and have each local agent use that service. A remote teammate with authorized SSH access to the service machine can forward a local port with `ssh -L 8744:127.0.0.1:8743 user@service-machine`. Open http://127.0.0.1:8744 on that teammate's machine and set the agent URL to the same address. The service binds to loopback. No team-hosted service or user account system is provisioned. See the forwarding note below.

For a fresh workspace, set `MARKZERO_DATA` to an empty local directory before starting the server. Create a project, then a review. To copy the latest project rather than the packaged snapshot, stop the service before copying the complete data directory, including any SQLite sidecar files. The source store uses SHA-256 names. SQLite contains their original names, review associations and page metadata.

## The Windows app

The Windows app is the same MarkZeroPDF as an ordinary Windows program: one Setup file, a Start menu entry and a window of its own. The people who use it need no Python and no command line.

- **Install.** Run `MarkZeroPDF-Setup-<version>.exe`. It installs for your Windows user only, without administrator rights, into `%LOCALAPPDATA%\Programs\MarkZeroPDF` unless you choose another folder. The file carries no publisher's signature yet, so Windows may show "Windows protected your PC" after a download: choose **More info**, then **Run anyway**.
- **Portable.** Extract `MarkZeroPDF-<version>-portable.zip` anywhere and start `MarkZeroPDF.exe`. Nothing is installed. Make a folder named `data` beside the program and the review records are kept inside it, for example on a drive you carry.
- **The window.** MarkZeroPDF opens in a window of its own, without tabs or an address bar. Closing its last window stops MarkZeroPDF. Starting MarkZeroPDF while it runs brings its window to the front.
- **Open PDFs with it.** After Setup, Windows offers MarkZeroPDF for PDF files: right-click a PDF, choose **Open with**, then **MarkZeroPDF**. To make it your regular PDF program, choose **Choose another app** in that same menu, select MarkZeroPDF and choose **Always**. Setup never makes that choice for you. The PDF opens in a window of its own with the markup, measuring and comment tools, in no project (see [Open a PDF on its own](#open-a-pdf-on-its-own)). When MarkZeroPDF is running already, the PDF gets one more window and the windows that are open stay as they are. The portable copy registers nothing with Windows: pick its `MarkZeroPDF.exe` yourself under **Choose another app**. A script does the same with `MarkZeroPDF.exe plans.pdf`.
- **Your records.** Projects, documents, comments and markups are kept in `%LOCALAPPDATA%\MarkZeroPDF\workspace`, apart from the program. To back them up, close MarkZeroPDF and copy that folder.
- **Update.** Close MarkZeroPDF and run the newer Setup. It replaces the program and leaves the records alone.
- **Remove.** Windows Settings > Apps > Installed apps > MarkZeroPDF > Uninstall. The records stay unless you tick the box that deletes them too.
- **Everything else works as it does from source.** The sign-ins, the four kinds of connection, voice, and outside agents. The **Agents** tab of an installed copy shows settings that start the copy of Python inside the app, so an agent needs nothing else installed. A script or an agent that wants MarkZeroPDF running without any window starts `MarkZeroPDF.exe --no-window`.

To build the Setup file and the zip yourself, on Windows, from this source and with nothing downloaded:

```
python -m pip install -r requirements.txt
python packaging\build_windows.py --out C:\MarkZeroPDF-build --verify
```

[packaging/README.md](packaging/README.md) has the details: what is inside the app, where everything is kept, the command-line switches, how to sign the programs, and what the build checks.

## The Android app

The same MarkZeroPDF on a phone or a tablet: the program and its PDF engine run inside the app, and your records stay
on the device.

- **Install.** On the phone, download `MarkZeroPDF-<version>-android.apk` from the Releases page and open it. Android
  asks once whether your browser (or file manager) may install apps: allow it for that app, then install. The APK is
  signed with MarkZeroPDF's own key; its certificate's SHA-256 is in [packaging/README.md](packaging/README.md), and
  the file's SHA-256 is in `SHA256SUMS` of the release.
- **Open a PDF.** **Open PDF** shows Android's file picker. From Files, mail or another app, choose **Open with** or
  **Share**, then **MarkZeroPDF**. The PDF is copied into the app, as on a computer, and opens on its own.
- **Save and export.** **Save** (and Save as), the Excel register, extracted pages and other downloads ask where they
  go: **Save to this device** opens Android's Save screen, **Share** the share sheet, and PDFs and workbooks can open in
  another app. The app needs no storage permission.
- **Print.** The Print dialog works as on a computer, with its preview. **Print** then opens Android's print dialog,
  where you choose the printer (or Save as PDF).
- **Touch.** One finger moves the sheet, two fingers pinch it bigger or smaller. With a markup tool, a finger draws;
  two fingers still move and zoom. Tap a markup to select it, then drag it or its handles. A long press does what a
  right-click does (the markup menu, the page menu). **Select area**, beside the markup tools, makes the next drag a
  selection box. Shapes made of taps (polylines, areas, counts) end with **Finish**. On a phone, **Tools** opens the
  markup and sheet tools from the bottom, **Comments** opens the project, filters, comments and pages from the left,
  and ☰ holds the header's buttons. In the page thumbnails, a long press offers **Move page earlier** and **later**.
- **Permissions.** The microphone, the first time you talk to the assistant. Installing updates, the first time you
  update. Nothing else.
- **AI and voice.** ChatGPT, Claude and OpenAI-compatible connections work as on a computer. **Continue with ChatGPT**
  opens OpenAI's sign-in in your browser (where your saved passwords and Google sign-in work); when it is done, tap
  **Return to MarkZeroPDF**. Speech goes through OpenAI, ElevenLabs or a compatible service: recognising speech on the
  device itself (the Windows speech download) is not available in the Android app.
- **Updates.** See [Updates](#updates). Nothing installs without you confirming it in Android's own dialog.
- **Your records** are in the app's private storage. They are not backed up to the cloud and are removed when the app
  is uninstalled: to keep a review, save its PDF and export its register first.
- **Connected agents on Android.** A trusted app on this device may use the local address and an explicit scoped key from Connections. Android keeps its owner session separate. A key is not a way to expose the app to other devices. The CLI and MCP bridge run on systems with their own Python environment. The app must stay active; Android can stop a background process. Reopen the app and check the recorded result before retrying a write.

## Agent quick start

**Connect without handing over the owner session.** On desktop, use Connections to enable protected access with a workspace passphrase. Existing unkeyed integrations will need credentials. Create a named, expiring connection for one review. **Read only** can inspect; **Suggest changes** sends proposals without writing directly; **Review & mark up** can write comments and drawings; **Edit documents** also changes pages, forms and OCR. **Whole workspace** is broader, including future reviews and libraries. Enable downloads only when necessary. Transfer the key privately and revoke it when done. A connected agent cannot grant itself access or approve its own inbox request.

For native clients, use the operation list returned for the connection. The API, CLI and MCP bridge use the same service contracts and permissions. Pass stable review, document and record IDs, not pin labels or positions in the sidebar. Read revision tokens and versions before writing. The host owns file pickers, credentials, printing and final review decisions.

- Read the workspace with `document_state`, `review_items`, `source_read`, `source_find` and `pdf_annotations`. Use `agent_focus` for visible navigation. The reviewer can pause following without stopping the underlying work.
- Prepare eligible edits with `agent_preview`. Use the returned `expected` and the same request ID and steps for `agent_propose` (owner decides in the inbox) or, when allowed, `agent_apply`. Inspect `agent_receipt` before retrying. An eligible `agent_undo` needs the matching revision and permission. Do not automatically retry a conflict with a new token.
- Other operations include `pdf_bookmarks`, `pdf_bookmark`, `pdf_form_fields`, `pdf_form_fill`, `pdf_ocr`, `pdf_rotate`, `pdf_compress`, `redaction_preview`, `pdf_redact`, `revision_match`, `revision_compare`, `toolset_list`, `toolset_apply`, `review_assign`, `takeoff_summary`, `review_status`, `review_submit` and `delivery_manifest`. Operations and downloads depend on the grant.


Read `/openapi.json` or run `python qc.py tools` for the machine-readable contract. All operations take JSON objects. `review` is the stable review ID from `catalog`. `id` identifies a source or comment within that review. Authorized native operations share their arguments between MCP and HTTP POST `/api/<operation>`.

| Operation | Purpose |
|---|---|
| catalog, project_create, review_create | Discover IDs and create workspaces. |
| project_delete, review_delete | Delete a project with every review in it, or one review, for good. An empty one is deleted directly. One that holds records is refused with their counts unless `contents` is true, which deletes its sources, comments, markups, hand-off chats and history. Refused while a hand-off in it is being worked on. The files are deleted once no review and no stamp uses them. |
| pdf_open | Open a standalone PDF from a name and base64 content. A fresh copy is the default. To resume explicitly, pass the matching review ID as `resume` instead of a new `id`. A known desktop file path and matching bytes can identify its existing review. A mismatch is not silently rebound. |
| sources_list, source_get, source_add | Register original file bytes, read revision hashes and page dimensions. |
| source_remove | Take a source out of a review. A source with comments on it is refused until they are moved or deleted. A source with markups is refused unless `markups` is true, which deletes them and its sheet scales with it. The file is deleted once no review and no stamp uses it. |
| pdf_import, comments_import | Preview and commit native PDF markups or prepared comment JSON. |
| comments_list, comment_get, comment_create, comment_update | Filter by scope, AI queue, assignee, page or status. Create pins and off-sheet comments. Edit metadata, text, notes, responses, linkage and state. |
| comment_renumber | Change a comment ID and its displayed pin number. Provide `review`, current `id`, `version` and exactly one of `new_id` for an exact number or `series` for the next available number in a sequence such as `PL-`. The result includes the new ID and version. Provide your claim token when the hand-off is actively claimed. |
| comment_delete | Delete a comment from the active register along with its dashboard pin. Provide `review`, `id`, and the current `version`. Supply your claim token for an active hand-off. Deletion is recorded in Activity. The original source document and earlier history remain available. |
| chat_list, chat_delete | Read the thread’s messages and their delivery status. To withdraw a pending message, send its `review`, comment `id` and integer message `seq` to `chat_delete`. |
| handoff_context, source_read | Read the comment, full chat, links and source inventory, then inspect evidence and marked pages. A PDF page image shows the team's markups, and the result lists them with their IDs. MCP returns images as image content. |
| source_find | Find words printed on a PDF source. Each match has its page and a box in page fractions, ready to use for a pin or a markup. |
| markups_list, markup_get | List the markups on a review, a source or one page, or read one with its full geometry and version. |
| markup_create | Draw a highlight, text box, callout, arrow, line, rectangle, ellipse, cloud, polyline, polygon, pen stroke, stamp or picture, or measure with type `dimension`, `polylength`, `area`, `angle`, `radius` or `count`. Set `markup.doc`, `markup.page` and `markup.type`. Use `rect` [left, top, right, bottom] or `points` [[x, y], ...] in page fractions, `tips` [[x, y], ...] for the arrows that make a text box a callout, `paths` for a highlight drawn by hand, `at` to let a text box, stamp or picture size itself, or `find` to mark words printed on the sheet. A measurement comes back with `measure`: the value, unit and text it reads at the sheet's scale. |
| markup_update, markup_delete | Move, resize, restyle, reword or erase a markup using its current `version`. A stale version returns HTTP 409. |
| markup_order | Change which markups lie on top of others on their sheet. `ids` names the markups and `to` is `front`, `forward`, `backward` or `back`. Markups are listed from the bottom of each sheet's stack to the top, and each row's `z` is its place in it. |
| markup_batch | Make several changes together, such as pasting, moving, restyling or erasing a group. `actions` is a list of `{"create": markup}`, `{"update": {id, version, changes}}` and `{"delete": {id, version}}`. Either every change is saved or none is. |
| image_add | Store a PNG or JPEG picture as base64 `content` with a `name`. Use the returned `id` as `markup.image` in a markup of type `image`. |
| scale_get, scale_set | Read or set how distance on a sheet relates to real distance. `scale` is `{paper, paper_unit, real, unit}` for 1 in = 20 ft, `{ratio, unit}` for 1:100, or `{points, distance, unit}` to calibrate from two points a known distance apart. Add `exaggeration` for a profile. `all_pages` or `pages` gives other sheets of the PDF the same scale, and a null `scale` removes it. |
| measurements_list | List what every measurement reads, with totals of the lengths, areas and counts that share a label and unit. Filter by `doc` and `page`. |
| stamps_list, stamp_add, stamp_delete | Read the stamp library, add a PNG or JPEG as base64 `content`, or remove an image from it. Use a stamp `id` as `markup.stamp`. |
| review_sync | Load an atomic review snapshot. Poll its event cursor for changes and active leases. |
| pages_list, pages_order, pages_delete, pages_insert, pages_undo, pages_redo | Read the pages of a PDF source with what is recorded on each, and change them as the Pages module does: a new `order`, deleting `pages`, inserting pages before `at` from base64 `content` or from another source (`from_id`, `from_review`), and undo or redo. Markups, measurements, sheet scales and comment pins move with their pages. |
| pages_extract | Make a new PDF of some `pages` of a source, with the markups unless `markups` is false. Returns base64 `content` and a file name. The source is not changed. |
| pdf_save, pdf_saved | Save a PDF source with its markups as annotations to a file on this computer: over the file it was opened from, or to a full `path` like Save As. `pdf_saved` records a copy the caller saved, by its `sha256`, so that opening that file opens the same record. |
| printers_list, print_preview, print_start, print_status, print_cancel | List the printers of this computer and, with `printer`, its papers. Preview a sheet as it prints as a PNG, print a PDF source with `settings` (pages, paper, orientation, content, copies, collate, reverse, rotation, scaling, scale, center, offsets, dim, pins), follow the job and stop it. |
| layout_get, layout_set, layout_reset | Read or change how the tool modules of the screen are arranged. `layout_get` returns `areas` (rows of module IDs for `top` and `bottom`, lists for `left` and `right`), `floating` (a place for each floating module as fractions of the workspace), the `hidden`, `collapsed` and `locked` lists, the dock `sizes` and the `modules` that exist. To move one module pass `module` and `to` (`top`, `bottom`, `left`, `right` or `float`), with `row` and `position` counted from 1, or `x` and `y` for a floating one. To hide, collapse or lock, pass the whole new list. Open windows follow the change. |
| events_list | Read ordered events by review or comment. Resume after the last sequence number. |

Example read-only commands, from the app folder in PowerShell:

```powershell
python qc.py call catalog
'{"review":"pilot-90","ai":true}' | Set-Content -Encoding utf8 ai-queue.json
python qc.py call comments_list --file ai-queue.json
```

`python qc.py open plans.pdf` hands a PDF on this computer to the running copy, to be shown on its own, and prints the review that holds it with the address that shows it. Add `--show` to open that address in the default browser, or `--address` to print the address alone. It is what the Windows app runs when a PDF is opened from File Explorer. An agent that opens a PDF as a step of its work uses `pdf_open`, which is announced to the viewers like its other steps.

Use a named actor on writes, for example `python qc.py call comment_update --file edit.json --actor "Roadway QA agent"`. The payload below illustrates an update. Read the actual version immediately before submitting. Replace the sample note with the project's real outstanding question.

```json
{"review":"pilot-90","id":"PL-037","version":1,"changes":{"status":"pending","ai":true,"notes":"Awaiting review of the curb detail."}}
```

For HTTP, set `Content-Type: application/json` and `X-Actor` on writes. Percent-encode non-ASCII names. Optionally identify your integration using `X-Client`; the CLI and MCP adapter supply this automatically. A stale version returns HTTP 409. Read the current record and reconcile your intended fields before retrying. Repeated unchanged updates do not generate duplicate events.

### Create a project and import a review

1. Call `project_create` with `{"id":"pilot","name":"Pilot project"}`, then `review_create` with `{"id":"pilot-90","project":"pilot","name":"90% review"}`.
2. Run `python qc.py upload pilot-90 plans.pdf --id plans-r1`. A revised source gets a new ID. Full original bytes are available at `/file/pilot-90/plans-r1`.
3. Call `pdf_import` with `{"review":"pilot-90","id":"plans-r1","dry_run":true}`. Review the proposed IDs, then repeat with `dry_run:false`. Graphics-only annotations get a visual-review flag. Flattened marks have no native annotation objects. Inspect those sheets visually and create pins with comment_create. Shared drawings or captions may cover multiple issues.
4. For a prepared register, use JSON, CSV or Excel with stable IDs and text. The CLI reads the exported Review comments worksheet, an ERC Comments worksheet, or matching CSV headers. `python qc.py import pilot-90 comments.json` previews the transaction. Add `--commit` to write it. Repeat imports skip matching IDs, report conflicting identities and preserve existing assignments and responses. Import the referenced sources first. For other spreadsheet layouts or email, map the rows or messages to the JSON schema and retain the original file with source_add.
5. Create a new issue with `comment_create` and `{"review":"pilot-90","comment":{"text":"Verify curb tie-in","doc":"plans-r1","page":1,"x":0.42,"y":0.63,"ai":true}}`. Omit doc, page, x and y for miscellaneous comments. Page numbers start at 1. Coordinates are fractions of the displayed cropped, rotated PDF page from its top left. Imported records keep native xrefs and available geometry under meta. A page reference without precise coordinates appears in the list without a fabricated pin.
6. Mark up the sheet. `{"review":"pilot-90","markup":{"doc":"plans-r1","page":1,"type":"cloud","find":"TYPE F CURB"}}` sent to `markup_create` clouds those printed words. `{"review":"pilot-90","markup":{"doc":"plans-r1","page":1,"type":"callout","rect":[0.55,0.30,0.80,0.34],"tips":[[0.42,0.63]],"text":"Verify curb tie-in"}}` adds a callout whose arrow points at the pin from step 5. Coordinates use the same page fractions as pins. To measure, set the scale with `scale_set` and `{"review":"pilot-90","doc":"plans-r1","page":1,"scale":{"paper":1,"paper_unit":"in","real":20,"unit":"ft"},"all_pages":true}`, then send `{"review":"pilot-90","markup":{"doc":"plans-r1","page":1,"type":"dimension","points":[[0.20,0.40],[0.60,0.40]],"text":"Sidewalk"}}` to `markup_create` and read `measure` in the result. Read the result with `source_read`. GET `/markup-pdf/pilot-90/plans-r1` downloads the marked-up PDF; add `?pins=1` for comment pins as sticky notes and `&flatten=1` to burn the marks into the pages.
7. Read new events with `events_list` and `{"review":"pilot-90","after":0,"limit":250}`. Advance after to the last returned seq; a short page completes the read. GET `/export/pilot-90/jsonl` downloads all audit events. GET `/export/pilot-90/json` and `/export/pilot-90/xlsx` download the register.

### Connect an MCP-capable agent

Start the HTTP service. Register the following stdio command with your agent host. Replace the two example paths and the actor name, and use the address shown in the service window as the URL. Host-specific configuration keys may differ. Use an absolute Python executable and qc.py path on the teammate's machine.

```json
{
  "mcpServers": {
    "markzeropdf": {
      "command": "C:/Path/To/python.exe",
      "args": ["-B", "C:/Path/To/MarkZeroPDF/qc.py", "mcp", "--actor", "Roadway QA agent", "--url", "http://127.0.0.1:8743"]
    }
  }
}
```

The bridge implements the handshake-based MCP stdio protocol (through 2025-11-25). Tool discovery uses tools/list. Writes from MCP carry that configured actor and the mcp interface label. The API remains usable by agents without MCP support. Use a separate actor name for each teammate or agent.

### Forwarded localhost ports

Use the same port number on both ends of SSH forwarding where possible, for example `ssh -L 8743:127.0.0.1:8743 user@service-machine`. If using a different local port, set the remote service's `MARKZERO_FORWARD_PORT` to that local port before launch so browser Host/Origin checks recognize it. The loopback port must be unused on the teammate's computer.

## Portable contents

- qc.py serves HTML, the JSON API, the CLI and stdio MCP.
- store.py owns validation, transaction boundaries, concurrency checks and audit history.
- markups.py validates and stores markups, pictures and the stamp library. markup_measure.py holds sheet scales and works out what each measurement reads. markup_draw.py computes every shape once, and markup_pdf.py writes those shapes into PDFs, so the sheet on screen, the page an agent reads and the exported file match.
- distribution.py checks a new computer and builds the shareable copy. workspace_lock.py keeps two computers off one workspace.
- inference.py, chatgpt_account.py and claude_models.py are the brain connections. openai_voice.py, elevenlabs_voice.py, audio_profiles.py, dictation.py and install_speech.py are the voice. decisions.py is the optional decision model.
- workspace_agent.py is the built-in assistant and review_agent.py the hand-off worker. layout.py keeps the arrangement of the tool modules.
- packaging builds the Windows app and its installer.
- web contains the local UI and PDF.js 5.6.205, including its bundled license.
- data/reviews.sqlite3 holds projects, review state, markups and history. data/files holds immutable original documents, reference images and stamp pictures.
- requirements.txt lists the supported Python dependencies.

The server periodically refreshes comments from other clients. Local unsaved card edits remain drafts until Save. Concurrent updates are checked by record version. Source corrections are traceable through stored import events; editing an imported issue never alters its original PDF or email.

## License

MarkZeroPDF is released under the GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later), see [LICENSE](LICENSE). The components it works with keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). To report a security problem, see [SECURITY.md](SECURITY.md). To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).
