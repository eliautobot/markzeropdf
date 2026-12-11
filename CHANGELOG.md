# Changelog

All notable changes to MarkZeroPDF are listed here. Versions follow [Semantic Versioning](https://semver.org).

## 0.0.1

The first public release. MarkZeroPDF grew out of an in-house plan-review tool and is published under the MIT
License.

### Fixed before release

- The program loads the PDF engine by its current name, `pymupdf`, instead of the deprecated `fitz`. PyMuPDF 1.28 and
  newer print a deprecation warning to standard output on `import fitz`, which broke tools that read the service's
  first output line. `requirements.txt` now holds PyMuPDF to the releases the tests pass on (1.27.2 to 1.28.x).
- The Windows app now includes the `anthropic` package, so Claude works in the installed and portable app.
- **Print** opened a second time showed the picture of the last preview for a moment, without its page number. It now
  clears it and says a new preview is being prepared.
- **Esc** pressed right after double-clicking a text box to edit it could leave the box open. It now always closes it
  without saving.
- The browser tests no longer depend on the test computer having on-device speech recognition installed, and wait for
  three messages the page shows a moment after the event that causes them.

### Review and markup

- Review plan sets sheet by sheet with pinned comments, dispositions, a comment register and Excel import and export.
- Markup tools on the sheet: highlighter, pen, text boxes, callouts, arrows, lines, rectangles, ellipses, revision
  clouds, polylines, polygons, stamps and pictures, with undo and redo, copy and paste, and export to a standard
  PDF that opens in Bluebeam, Acrobat or a browser.
- A callout's arrow stays on what it points at when its text box is moved, and the leader joins the nearest side
  of the box so it never crosses the text. Selecting both moves them together.
- Highlights draw over text boxes and other marks. Bring forward, send backward, bring to front and send to back
  are on the right-click menu.
- Measuring tools with a scale for each sheet: length, length along a path, area and perimeter, angle, radius
  and count, with a table of measurements.

### Workspace

- Open a PDF on its own, without a project, the way a PDF reader opens a file: **Open PDF** on the start screen,
  a PDF dropped on it, or a PDF opened from File Explorer with the Windows app. It gets the same markup, measuring
  and comment tools. What is drawn is kept in MarkZeroPDF and found again when the same PDF is opened, and the
  file itself is never changed. The assistant and outside agents can do the same (`pdf_open`), and
  `python qc.py open` does it from the command line.
- The tools are grouped into eight modules: Project / Review, PDF, Filters, Sheet, Comments and pins, Markup,
  Measure and Pages. Each one can be docked on any edge, floated over the sheet, collapsed, hidden or locked, and the
  layout can be put back to its default at any time. The default layout puts the drawing tools above the sheet, the
  page and comment controls below it, and the pages on the left.
- The tools that serve the whole document are on the top bar: undo and redo (markup changes, then page changes),
  delete, show or hide markups, **Save** and **Print**.
- **Pages** module: a thumbnail of every page, to go to a page, drag pages into a new order, delete them, copy and
  paste them (also from a PDF copied in File Explorer), insert pages from a file, and extract one or more pages as
  their own PDF or a PDF for each page. Markups, measurements, scales and pins move with their pages, and every
  change can be undone.
- **Save** writes the markups and page changes into the PDF file, as editable annotations, and **Save as** into a
  new file. **Download a copy** takes the place of the Marked-up PDF button.
- **Print** (Ctrl+P) with a preview of each sheet, the printers and their state, page range or the current view,
  paper size or automatic paper, orientation, document and markups or either alone, copies, collate, reverse order,
  rotation, fit, actual size or a custom scale, centering or offsets, dimmed page content and comment pins. A printer
  that only saves a file, such as Microsoft Print to PDF, points to Save as instead.
- Add a PDF to a review, or remove one, from the PDF module.
- Delete a project or a single review from the Projects screen. The app says what would be lost and asks for a
  deliberate confirmation first. The assistant and outside agents can do the same (`project_delete`,
  `review_delete`); the assistant always waits for your approval.

### AI

- Connections come in three kinds. **Brain**: sign in with ChatGPT, use Claude, or connect any OpenAI-compatible
  server such as OpenAI, OpenRouter, Ollama or LM Studio. **Voice**: speech to text and reading aloud on this
  device, through OpenAI, through ElevenLabs or through a compatible endpoint. **Decision**: an optional small, fast
  model (TypeSafe JEV, Claude or any compatible endpoint) that the assistant uses to sort and filter long lists.
- The built-in assistant can do everything a reviewer can, including drawing markups and arranging the screen,
  and asks before applying a batch of changes.
- Outside agents get the same operations through the REST API, the command line and MCP, page changes, saving
  and printing included. The **Agents** tab under
  Connections shows ready-to-copy settings for this copy of the app.
- On-device speech recognition is installed from inside the app, with one button.

### Getting it

- A Windows app with an installer and a portable version, with everything it needs inside.
- After installing, Windows offers MarkZeroPDF under **Open with** for PDF files. A PDF opened that way gets a
  window of its own, also while MarkZeroPDF is already running. Setup never makes MarkZeroPDF the regular PDF
  program: that choice stays with the person.
- Or run it from source on any computer with Python 3.10 or newer.
- One logo everywhere: the browser tab, the top bar of the app, the Windows app, its installer and its shortcuts
  show the same icon, and its small sizes are drawn pixel by pixel so the thin lines stay sharp.
