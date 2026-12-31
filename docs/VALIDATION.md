# Studio 0.1.0: validation and limits

**Before you upgrade:** keep a separate, verified backup of your workspace and your PDFs. Studio migrates workspace data to format 6. Installing an old program over converted data is not a rollback. Use the matching old program with a separate pre-upgrade backup. See [Upgrading to Studio](../GUIDE.md#upgrading-to-studio).

## Tested workflows

- **PDF exchange.** A four-page file from a separate writer supplied 56 editable annotations, including notes, highlights, callouts, linework, ink and measurements. After three more drawings, a save and an outside edit, all 59 reopened as editable marks. The page-content-only copy had none of those marks. Checks used pypdf, qpdf, PDFium and Poppler. Separate Windows output retained links, a form widget and a popup alongside editable art.
- **Windows.** The installer and portable package were exercised on Windows in isolated folders with registration and shortcuts disabled. Checks included an upgrade from 0.0.2, retained review state, local English OCR, undo, editing an imported callout and reopening the saved PDF. A separate 0.0.2 source update and restore checked original PDF bytes, page order, comments and undo/redo. These checks do not certify every Windows integration or physical printer.
- **Android.** The release APK is signed for 64-bit ARM. Checks covered signature continuity, native library alignment, an in-place device update, and opening an existing review after upgrading from 0.0.2 on an Android 16 emulator with ARM translation. Tests of the same Studio code also covered the 0.0.3 preview migration, rollback from a backup, OCR, file picking and export. A successful device install is not an end-to-end test with a user's private documents.
- **Human interface.** Fourteen Chromium journeys plus desktop and touch checks in WebKit covered the Studio interface. Targeted checks included keyboard editing, touch undo/redo, reduced motion, responsive controls, saving and selective review. Automated accessibility checks do not establish full accessibility conformance.
- **Agent access.** Five permission roles, each with and without downloads, were checked for consistency across HTTP, CLI and MCP, review scope and revocation. Separate checks covered approval, undo, stale requests, ordered concurrent edits and restricted reads. These do not guarantee the accuracy of any AI provider.
- **Exhibition.** The walkthrough uses example documents, real app interactions and a scripted demonstration model. Timing is edited. Optional speech or model services may have separate costs. The video is not a benchmark.

## Regression results

The complete Python run was **not all green**: 503 passed out of 528, including **107 of 107 Studio tests**. There were 22 failures, two errors and one skipped Windows-only printing test. The same 24 older cases failed or errored in the reviewed build and release run. They remain visible; a focused pass is not a substitute for the full suite.

| Where the older checks differ | Current behavior and focused coverage |
| --- | --- |
| Reopening identical bytes, renames, and previously saved files | Identical content alone must not silently merge separate reviews. Use a trusted file identity or request Resume. See `test_studio_trust`, `test_studio_interop` and `test_studio_tools`. |
| Immediate assistant edits, multi-step reviews and spoken changes | Individual changes can require approval, not only batches. Existing-record edits remain guarded. See `test_studio_approvals`, `test_studio_assistant` and `test_studio_undo`. |
| Scan fixture and agent schema | A read without the required revision can fail closed; the open operation now exposes a resume choice. See `test_studio_trust` and `test_studio_access`. |
| Workspace and undo history | Old checks assume an earlier schema, a fixed table list or removal of retained original bytes. See `test_studio_snapshots`, `test_studio_original`, `test_studio_legacy_history` and `test_studio_review_cleanup`. |
| Queued writes to the sample PDF | The original fixture contains a sticky note that is now imported. Separate tests with a note and a highlight checked read availability, ordered saves, timeouts and stale-write rejection. |

Of 26 older browser scripts, 23 did not pass against the redesigned controls. Several stop at old selectors; assertions after those steps have not all been exercised. Do not treat this as full legacy coverage.

## Important limits

- A flattened mark is page artwork, not an annotation. Locked or unsupported objects are not made editable. PDF applications can differ on appearance, proprietary metadata and measurements. The independent-reader checks above are **not** a certification by Acrobat or Bluebeam Revu. Round-trip a representative copy before standardizing a workflow.
- An Android 15 emulator using 16 KB pages showed an intermittent WebView MemoryInfra crash. A minimal WebView control reproduced the same crash; this image is not counted as passing. Separate Android 15 (4 KB) and Android 16 (16 KB) runs passed the exercised workflows.
- The Windows downloads are not code-signed. Use the [official release](https://github.com/eliautobot/markzeropdf/releases/tag/v0.1.0) and check the published SHA-256 values.
- A visible ink signature is not a digital certificate. Redacted copies are image-based; inspect the finished file before sending. Keep the editable original separate.
