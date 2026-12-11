# Security

## How MarkZeroPDF is meant to run

MarkZeroPDF is a single-user program. Its service listens on `127.0.0.1` only, so other computers cannot reach it,
and it has no login of its own. Do not put it behind a public address or a reverse proxy without adding your own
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
- An AI model following instructions hidden inside a document. Unless you switch the assistant to automatic, it holds
  a change that touches several records for your approval. Keep it that way for documents you do not trust, and check
  the activity log, which records every change and who made it.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use **Report a vulnerability** on the repository's
Security tab (GitHub private vulnerability reporting). Include the version (`/health` shows it), what you did and
what happened. You will get an answer, and a fix or an explanation, as soon as the maintainers can provide one.
