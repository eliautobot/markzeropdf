# Changelog

Versions follow [Semantic Versioning](https://semver.org).

## Unreleased

- **Comments & pins.** **Previous comment** beside **Next comment**. A trash button on an open card deletes
  a pin only (the comment stays in the Register) or the comment with its pin. **Expand all** now opens every card with
  its details, including cards that were open but folded.
- **Android app.** MarkZeroPDF for phones and tablets (Android 7 or newer), as `MarkZeroPDF-<version>-android.apk` in
  the release: the same program and PDF engine, running inside the app, with the records on the device. Open PDFs with
  Android's file picker, or Open with / Share from other apps; save, export and share through Android's Save screen and
  share sheet; print through Android's print dialog; the microphone for the assistant; ChatGPT sign-in in the browser.
  **Update now** downloads the new APK, checks it and hands it to Android to confirm.
- **Touch.** On touch screens one finger moves the sheet, two fingers pinch it, a finger draws with the markup tools,
  a long press opens the menus, **Select area** stands in for a right-drag, and shapes made of taps have **Finish**. On a
  phone the sheet takes the screen and the tools open from the bottom and the side. A mouse works as before.
- The service can require an access token on every request (`MARKZERO_ACCESS_TOKEN` or
  `qc.py serve --access-token-file`). Off unless set; the Android app sets it.

## 0.0.2

- **Updates from inside the app.** MarkZeroPDF checks for a new version (at most twice a day, and only when the
  dashboard is open) and shows a small notice with the release notes. **Update now** downloads the new version, checks
  its SHA-256 against the release, installs it and starts it again: the Windows app installed with Setup runs the new
  Setup, and a copy run from source replaces its program files, keeps a backup of the old ones, and restarts. The
  portable zip and Git checkouts get the notice with a link to the release. **Workspace, Updates** shows the version,
  has **Check now**, and a switch to turn the check off; `MARKZERO_UPDATE_CHECK=0` turns it off for the computer.
- Setup has an `/update` switch: it closes the running MarkZeroPDF, updates it with its shortcuts and listing as they
  are, and starts it again.
- Every release carries `MarkZeroPDF-<version>-source.zip` (the program alone) and a `SHA256SUMS` file.

## 0.0.1

The first public release, under the GNU AGPL-3.0-or-later.

- Plan review: sheets with pinned comments, dispositions, assignees, a comment register, history, and Excel import
  and export.
- Markup and measuring tools, with each sheet's own scale.
- Pages: reorder, insert, extract and delete; save markups into the PDF; print with a preview.
- Open any PDF on its own, without a project.
- AI assistant with ChatGPT, Claude or any OpenAI-compatible server, plus voice, an optional decision model, and
  the same operations for outside agents through REST, the command line and MCP.
- Windows app: an installer and a portable zip, with Claude support included.
