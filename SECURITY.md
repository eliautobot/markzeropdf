# Security

## How MarkZeroPDF is meant to run

MarkZeroPDF is a single-user program. Its service listens on `127.0.0.1` only, so other computers cannot reach it,
and existing desktop workspaces are open to local clients until protected access is enabled. Do not expose it at a public address or behind a proxy without appropriate
authentication in front of it. To reach it from another machine, use an SSH tunnel as [GUIDE.md](GUIDE.md) describes.

## What it protects

- **Browser requests.** Every request must name the local address in its `Host` header, and a request from a web page
  must come from the app's own page. Connection settings, sign-ins, voice and the built-in assistant are browser-only
  operations: command-line tools and outside agents cannot reach them.
- **Saved connections.** API keys and sign-in tokens are kept per browser profile, outside the data folder. On Windows
  they are encrypted with Windows Data Protection (DPAPI) for the signed-in Windows user. On other systems they are
  stored unencrypted, in a folder only your user account can open. They are never written to backups, exports or the
  shareable copy.
- **Outgoing calls.** The program calls a service only after you connect it. Calls to custom endpoints do not follow
  redirects.
- **Documents.** PDFs and comments stay in the data folder on your computer. A page or comment leaves the computer
  only when you ask an AI model, voice service or decision model that runs elsewhere to work on it.

## What it does not protect against

- Other programs running as your Windows user. They can read what you can read, including the data folder.
- Malicious instructions in documents. Choose read only for untrusted work. The default approval policy holds individual and bulk document changes; inspect the exact actions before approving. Auto-add permits eligible additions without prompting.
- Accidental transmission by a provider or client you choose to trust. Read access can include comments, text, page images and form data. Share the minimum, revoke unneeded access and keep exported files separate from backups.

## Local agent access and recovery

Enable protected connections before granting outside programs access on a shared desktop. Use a distinct expiring key per integration and review. A workspace-wide key is intentionally broad. Never include a key in a URL, issue report, screenshot or shared file. Keys, owner sessions and local access settings are separate from portable review data; verify access after moving a workspace. Android starts protected and supports scoped clients on the same device. These controls do not protect against compromised operating-system accounts.

Back up and verify before upgrading. Existing workspaces migrate forward; do not use an older app with upgraded data. Keep pre-upgrade backups separately. A redacted derivative does not purge source files, page history, backups or copies already shared.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use **Report a vulnerability** on the repository's
Security tab (GitHub private vulnerability reporting). Include the version (`/health` shows it), what you did and
what happened. You will get an answer, and a fix or an explanation, as soon as the maintainers can provide one.
