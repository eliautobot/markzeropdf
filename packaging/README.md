# MarkZeroPDF for Windows and Android

This folder builds the two apps: the Windows app (most of this page) and the Android app (see
[The Android app](#the-android-app) at the end).

## MarkZeroPDF for Windows: the desktop app

This folder turns MarkZeroPDF into an ordinary Windows program: one Setup file to double-click, a Start
menu entry, a window of its own, an entry in Windows' list of installed apps, and a place among the
programs Windows offers for opening a PDF. The people who use it need no Python and no command line.

Nothing here changes how MarkZeroPDF works. The app is the same program (`qc.py` and the `web` folder).
A small launcher starts it with a private copy of Python and shows it in a window.

## What the build makes

| Result | What it is |
|---|---|
| `MarkZeroPDF-Setup-<version>.exe` | The installer to hand to people. One file. Installs for one person, without administrator rights. |
| `MarkZeroPDF-<version>-portable.zip` | The same app as a zip file. Extract it anywhere and start `MarkZeroPDF.exe`. Nothing is installed. |
| `MarkZeroPDF\` | The app folder itself, exactly as the two files above contain it. |
| `build-report.json` | What was built: versions, sizes, the Python and packages used, and anything left out. |

The app folder:

```
MarkZeroPDF\
  MarkZeroPDF.exe    the launcher; this is what the shortcuts start
  runtime\           a private copy of Python with the packages MarkZeroPDF needs
  app\               the MarkZeroPDF program, the same files as a source copy
  licenses\          the license texts of everything inside, and THIRD-PARTY-NOTICES.txt
```

With Python 3.14 and the packages of version 0.0.1, the app folder is about 116 MB, and the Setup file and
the zip are about 49 MB each.

## How to build

You need:

- Windows 10 or 11, 64-bit.
- The standard 64-bit Python from python.org, version 3.10 or newer, with MarkZeroPDF's packages installed:
  `python -m pip install -r requirements.txt`. The build copies this Python, so the app gets the Python
  version you build with.
- Nothing else. The two programs are compiled with the C# compiler that is part of Windows (.NET Framework 4,
  found under `%WINDIR%\Microsoft.NET\Framework64`). The build downloads nothing.

In the program folder, run:

```
python packaging\build_windows.py --out C:\somewhere\outside\the\program\folder --verify
```

`--out` names the folder for the results. It has to be outside the program folder, and the build only ever
empties a folder that an earlier build made. `--verify` starts the results afterwards and checks them
(see "What is checked" below). To check an existing build again: `python packaging\verify_windows.py --out <folder>`.

The build prints what it does in nine steps and stops with a plain message when something is missing. Things
worth knowing:

- **Packages come from `requirements.txt`**, with everything those packages need in turn. Nothing is hard-coded.
  A package that `distribution.py` lists as optional (`OPTIONAL`) and that is not installed is left out with a
  clear warning, and the feature that needs it is not in that build. Any other missing package stops the build.
- **The private Python is sealed off** from any other Python on the computer: it does not read `PYTHONPATH`,
  `PYTHONHOME`, the registry or the person's own package folder. The build proves this by starting it with
  those set to a trap, and by having it use every needed package for real (write and read a PDF, a workbook,
  a signed token, a protected value, the records database).
- **The app icon** is `packaging\app.ico`. The launcher, Setup and the uninstaller carry it, and their windows
  take from it the size made for each place. The build stops when the file is missing, is not a whole icon
  file, or lacks one of the sizes Windows asks for. It is not made by the build: see "The logo and the icon"
  below.
- **The version** is the `VERSION` line in `qc.py`.

## What people get

**Installing.** Setup shows one window: where to install (the default is
`%LOCALAPPDATA%\Programs\MarkZeroPDF`), whether to put a shortcut on the desktop, and a short notice about
the open-source licenses. It needs no administrator rights and installs for the person who runs it. Setup
also tells Windows that MarkZeroPDF can open PDF files. It does not make MarkZeroPDF the program that opens
them: that choice stays with the person.

**Starting.** The Start menu shortcut starts `MarkZeroPDF.exe`. A small "Starting MarkZeroPDF…" window shows
until the app is ready, usually a second or two. Then the app window opens. If the app cannot start, a
window says why in plain words, shows the last lines of the log, and offers to open the log folder.

**The app window.** The launcher uses the first of these that works:

1. Its own window (only in builds made with the WebView2 files, see below).
2. Microsoft Edge in "app mode": a window with no address bar and no tabs. Edge is part of Windows 10 and 11.
3. Google Chrome in app mode.
4. The person's default browser, plus a small MarkZeroPDF window with "Open MarkZeroPDF" and "Quit".

For 2 and 3 the browser runs with a profile kept only for MarkZeroPDF and with syncing switched off
(`--disable-sync`), so the person's history, favourites, passwords and extensions stay out of it. One thing
cannot be switched off from outside: on a computer whose Windows account is a work or Microsoft account, Edge
signs every new profile in with that account by itself. With syncing off, Edge copies nothing into the
profile and shows no notice about it over the app.

**Opening a PDF from Windows.** Once MarkZeroPDF is installed, Windows offers it for PDF files: right-click a
PDF, **Open with**, **MarkZeroPDF** (the first time it may be under **Choose another app**). To have every PDF
open in MarkZeroPDF on a double-click, pick it in that same list and choose **Always**, or pick it in
Windows Settings > Apps > Default apps. The PDF opens in an app window with all the tools, on its own: it
belongs to no project, and is listed under "PDFs without a project". When MarkZeroPDF is open already, the PDF
gets one more window and the windows that are open stay as they are. A file that cannot be opened (not a
PDF, protected with a password, too large) gets a message that names the file and says why. Opening a large
PDF takes a moment; when it takes longer than about a second and a half, a small "Opening <file name>…"
window shows until the PDF is there. Several PDFs opened at once each get their window.

**Closing.** MarkZeroPDF stops when its last window is closed, whichever window that is. Everything saved
stays saved. If something is not saved yet, such as a comment being typed, the window asks first.

**One copy at a time.** Starting MarkZeroPDF while it is running brings its window to the front instead of
starting it twice. Opening a PDF while it is running adds a window to the copy that runs.

**Updating.** Run the newer Setup. It replaces the program and does not look at the review records. If
MarkZeroPDF is running, Setup says so and waits until the person has closed it. It never closes it for them.

**Removing.** Windows Settings > Apps > Installed apps > MarkZeroPDF > Uninstall. The review records are
kept unless the person ticks the box to delete them too, and confirms. Removing only ever deletes files that
Setup put there; anything else found in the program folder is left alone. Windows no longer offers
MarkZeroPDF for PDF files afterwards; if it was the person's choice for PDFs, Windows asks again the next
time a PDF is opened.

## Where things are kept

| What | Where |
|---|---|
| The program | `%LOCALAPPDATA%\Programs\MarkZeroPDF` (or the folder chosen in Setup) |
| Review records: projects, documents, comments, markups | `%LOCALAPPDATA%\MarkZeroPDF\workspace` |
| Settings of the app: the port and, in builds with the own window, that window's size and place | `%LOCALAPPDATA%\MarkZeroPDF\app.json` |
| Log | `%LOCALAPPDATA%\MarkZeroPDF\logs\service.log` (at most about 1 MB, plus the one before it, `service.old.log`) |
| The app window's browser profile | `%LOCALAPPDATA%\MarkZeroPDF\window` |
| Saved assistant connections and the optional speech engine (kept by the program itself) | other folders inside `%LOCALAPPDATA%\MarkZeroPDF` |
| Shortcuts | Start menu, and the desktop if chosen |
| The entry in "Installed apps" | `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Uninstall\MarkZeroPDF` |
| What tells Windows that MarkZeroPDF opens PDF files | Five places under `HKEY_CURRENT_USER\Software`, listed in "Opening PDFs from Windows" below |

`%LOCALAPPDATA%` is the person's own folder on that computer, normally `C:\Users\<name>\AppData\Local`. It
is not synchronised to other computers.

**The port.** MarkZeroPDF serves its pages on this computer only (`127.0.0.1`). The first start uses port
8747 and remembers it in `app.json`. Sign-ins and saved sessions belong to the port, so the app uses the same
one every time. Only when another program has taken that port does MarkZeroPDF move to the next free one, and
then it remembers the new one.

**Portable use.** If a folder named `data` exists beside `MarkZeroPDF.exe`, the review records are kept there
instead, so the whole folder can be carried on a drive. Make that folder yourself; the zip does not contain
it. Settings, the log and the window profile of such a copy still live on the computer, under
`%LOCALAPPDATA%\MarkZeroPDF\instances\<a code for that data folder>`, because a browser profile does not
work reliably on a memory stick or a network drive. Records kept in another folder (with `--data`) work the
same way, and two different sets of records can be open side by side.

**Commands with the app's own Python.** A command such as
`runtime\python.exe app\qc.py backup my-backup.zip`, run in the app's folder, reads the records the app
shows: the `data` folder beside `MarkZeroPDF.exe` if there is one, else
`%LOCALAPPDATA%\MarkZeroPDF\workspace`. For records opened with `--data <folder>`, set `MARKZERO_DATA` to
that folder first. Nothing is ever kept in the `app` folder. The file `Start MarkZeroPDF.cmd` in there
belongs to the source form of the program, which the app can hand out as a zip; started inside the app's
folder it simply starts the app.

**What removing leaves behind.** With the records kept, the folder `%LOCALAPPDATA%\MarkZeroPDF` stays,
without the window profile and the log. The `instances` folder of portable copies stays too. Ticking "Also
delete my review records and settings" deletes the whole folder. A copy of the uninstaller of about 50 KB
stays in the Temp folder (a running program cannot delete itself) until Setup runs the next time or Windows
clears that folder.

## Switches

`MarkZeroPDF.exe`:

| Switch | What it does |
|---|---|
| (none) | Start MarkZeroPDF and open its window. Closing its last window stops it. |
| `<PDF file> ...` | Open each PDF on its own, outside any project, in a window of its own. This is how Windows starts MarkZeroPDF when a person opens a PDF with it. When MarkZeroPDF is already running for the same records, the running copy shows the PDF in one more window and this start ends. Anything on the command line that does not begin with a dash is taken as a file. |
| `--no-window` | Start the service without any window and keep it running until this program is stopped. The address is written to standard output and to the file named with `--url-file`. Nothing is ever shown on screen; problems go to standard error. If MarkZeroPDF is already running for the same records, the address of that copy is written and this start ends. For scripts and AI agents. With PDF files: each one is opened in the service and no window is shown; one more line is written for each file, in the order given, with the address that shows it (`<address>/?pdf=<id>`), or an empty line when it could not be opened. |
| `--port N` | Use port N this time. The remembered port is not changed. |
| `--data <folder>` | Keep the review records in this folder. |
| `--url-file <file>` | Write the address of the running service into this file. |
| `--quit` | Stop the copy of MarkZeroPDF that is running for the same records. Cannot be combined with a file. |
| `--help` | Show the switches. |

Exit codes: 0 fine, 1 MarkZeroPDF could not start or stopped with a problem, 2 the command line was not
understood. A start that hands its PDFs to the running copy ends with 0 when all of them were opened and
with 1 when one could not be; the copy that keeps running reports such a file in a message (on standard
error with `--no-window`) and goes on. What the launcher writes to standard output and standard error is
UTF-8 on every computer, so the name of a file arrives as it is, whatever its letters.

`MarkZeroPDF-Setup-<version>.exe`:

| Switch | What it does |
|---|---|
| (none) | Install or update, in a window. |
| `/quiet` | Show no windows. Messages go to standard output and standard error. |
| `/dir "<folder>"` | Install in this folder. With `/uninstall`: remove the copy in this folder. |
| `/noshortcuts` | Make no Start menu and no desktop shortcut. |
| `/nodesktop` | Make no desktop shortcut. |
| `/noregister` | Install a separate copy: it is not listed in "Installed apps" and not offered for PDF files, and the listed installation is left as it is. |
| `/downgrade` | With `/quiet`: replace a newer installed version with this one. |
| `/update` | Used by **Update now** in the app (implies `/quiet`): close the MarkZeroPDF in `/dir`, update it with its shortcuts and its listing in Windows as they are, and start it again. When the install fails, the old version opens again. |
| `/uninstall` | Remove MarkZeroPDF. With `/quiet` the review records are always kept. |

Exit codes: 0 done, 1 failed, 2 the command line was not understood, 3 MarkZeroPDF is running (close it and
run Setup again), 4 a newer version is installed, 5 cancelled by the person.

An installation's own `Uninstall.exe` takes `/quiet` too.

## Updates

**Update now** in the app (see the Guide, Updates) downloads the new `MarkZeroPDF-Setup-<version>.exe` from the GitHub
release into the records folder, checks its size and SHA-256 against the release, and starts it as
`Setup.exe /update /dir "<the installation's folder>"`. The launcher runs the service in a Windows job that ends all of
its processes when the launcher quits; the job allows a process to leave it only when it is started with
`CREATE_BREAKAWAY_FROM_JOB`, which is how the new Setup outlives the app it replaces. Setup then asks the running copy
to close (`MarkZeroPDF.exe --quit`), waits for its programs to end, installs, and starts `MarkZeroPDF.exe` again. The
portable zip has no Setup in its folder and is updated by hand.

Every release carries four files, made by the build: `MarkZeroPDF-Setup-<version>.exe`,
`MarkZeroPDF-<version>-portable.zip`, `MarkZeroPDF-<version>-source.zip` (the program alone, which a copy run from
source installs over itself) and `SHA256SUMS`. GitHub also publishes a SHA-256 for every file of a release; the app
uses that, or the line in `SHA256SUMS` when GitHub has none. A file without a checksum is never installed.

## Opening PDFs from Windows

**What Windows runs.** When a person opens a PDF with MarkZeroPDF, Windows starts
`"<program folder>\MarkZeroPDF.exe" "<the PDF's whole path>"`, one copy of the launcher for each file. The
launcher hands the file to the service with the program's own command, run with the private Python the same
way the service is: `qc.py open <file> --url <address> --address`. That command stores the PDF as one that
was opened on its own and answers with the address that shows it, `<address>/?pdf=<id>`. When it cannot, it
says why in plain words, and the launcher shows those words under the file's name.

**When nothing is running,** that copy starts the service, opens its files, and opens the window directly on
the first PDF; further files get further windows. A file that could not be opened is reported first, and
then MarkZeroPDF opens on its start screen as on any other start.

**When MarkZeroPDF is running,** the copy that runs is the only one that may hold the review records and the
windows (see "One copy at a time"), so the later copy starts nothing. It

1. reads the running copy's address from a small piece of shared memory, and waits for it if the running
   copy is still starting;
2. opens its PDF in the running service itself, one PDF at a time across all copies;
3. leaves a request to show it, the short text `/?pdf=<id>`, in the **mailbox**: another piece of shared
   memory, with a lock so that two copies never write at once, and a signal that wakes the running copy;
4. waits until the running copy has taken the request out, which it does at the moment it opens the window,
   and ends.

The names of the shared memory, the lock and the signal are made from the records folder, so copies for
different records never meet. The running copy accepts nothing from the mailbox but `/?pdf=<id>` and puts
its own address in front, so the mailbox cannot be used to make it show anything else. A later copy that is
still at work after about a second and a half shows the small "Opening <file name>…" window; closing that
window gives the file up.

Windows starts all the copies at the same instant when several PDFs are opened together, perhaps while the
first of them is still starting the service. No file gets lost, because a request stays in the mailbox until
it is shown, and the copy that left it stays until then. If the running copy ends first, because the person
closed the last window in that very moment, the waiting copy takes its place: it takes its request back,
starts MarkZeroPDF itself and shows its file, and it shows what other waiting copies left in the mailbox as
well. If the running copy could not start at all, it has told the person so; it says the same in the
mailbox, and the copies that wait leave without a second message.

**One more window.** With the Edge or Chrome app window, the launcher starts the browser once more with the
same profile and the new address; the browser that is running opens the window and the second start ends.
All windows belong to one browser process, which ends when the last of them is closed, and that is still how
the launcher knows when to stop. A window that was asked for in the very moment the last one was closed is
shown all the same: the launcher follows the browser that opened it after all, or asks for it again once
the old browser has gone. With the own window (see below) each PDF gets one more window of that kind. With
the default-browser stand-in each PDF opens as one more page in the person's browser.

**With `--no-window`** nothing may appear on screen, so nothing is asked of the running copy: the PDF is
opened in the service, and the address that shows it is written out instead (see "Switches").

**What Setup writes** so that Windows offers MarkZeroPDF for PDF files, all under
`HKEY_CURRENT_USER\Software`, for the person who installs and without administrator rights:

| Key | What is in it |
|---|---|
| `Classes\MarkZeroPDF.pdf` | What a PDF is to MarkZeroPDF: a name for the kind of file ("PDF Document"), the icon, and the command `"<program folder>\MarkZeroPDF.exe" "%1"`. |
| `Classes\.pdf\OpenWithProgids` | One value named `MarkZeroPDF.pdf`: offer it under "Open with" for `.pdf` files. |
| `Classes\Applications\MarkZeroPDF.exe` | The name to show for the program, the same command, and that `.pdf` is a kind of file it takes. |
| `MarkZeroPDF\Capabilities` | The same once more, the way Settings > Apps > Default apps reads it. |
| `RegisteredApplications` | One value named `MarkZeroPDF` that says where those capabilities are. |

Setup then tells Windows that this list has changed (`SHChangeNotify`), so the entry shows without signing
out. It never writes which program opens PDFs: not the default of `.pdf`, and not the person's own choice,
which Windows keeps and guards itself. Nothing that another program wrote is changed. Running Setup again
writes the same entries again, with the new folder if the program moved.

Removing takes away exactly these entries. The keys that other programs use too (`.pdf`, `OpenWithProgids`,
`Applications`, `RegisteredApplications`) are deleted only when Setup had to make them and nothing else is
in them; which ones it made is noted in the value `KeysMadeBySetup` of the key `MarkZeroPDF`. An entry whose
command no longer starts the installation being removed is left alone: something else has written it since.

A copy installed with `/noregister` and the portable zip write none of this. A person can still choose a
portable `MarkZeroPDF.exe` by hand, with **Open with** > **Choose another app** > **Choose an app on your
PC**; Windows then keeps its own note of that choice.

## The optional own window (Microsoft Edge WebView2)

By default the app window is Microsoft Edge in app mode. That works well, with two small drawbacks: Windows
counts the window as one of Microsoft Edge's, which shows in small ways such as how the taskbar groups and
pins it, and the window's size and place are Edge's business, not MarkZeroPDF's.

The launcher can instead show MarkZeroPDF in a window that is really its own, using WebView2, the part of
Microsoft Edge that other programs can build into their windows. That needs three files from Microsoft's
WebView2 SDK. They are not in this repository, and the build does not download them. To build with the own
window:

1. Get the NuGet package `Microsoft.Web.WebView2` from Microsoft (a `.nupkg` file is a zip file).
2. Copy these files from it into `packaging\vendor\webview2\` (make the folder):
   - `lib\net462\Microsoft.Web.WebView2.Core.dll` (in older packages the folder is `lib\net45`)
   - `lib\net462\Microsoft.Web.WebView2.WinForms.dll`
   - `runtimes\win-x64\native\WebView2Loader.dll`
   - `LICENSE.txt`, so that Microsoft's license text travels with the app
3. Build as usual. The build says which window it built, in its summary and in `build-report.json`.

When any of the three files is missing, the build makes the Edge variant and says so. The own window:

- has MarkZeroPDF's icon, is named after the PDF or review it shows, and remembers its size and place in
  `app.json`;
- gives every PDF that is opened from Windows one more window of the same kind. MarkZeroPDF stays open until
  the last of all these windows is closed: when the main window is closed while PDF windows are open, it only
  goes out of sight, and starting MarkZeroPDF again brings it back;
- keeps its browser data in `%LOCALAPPDATA%\MarkZeroPDF\window`;
- allows the microphone (for dictation) and reading the clipboard (for pasting pictures) to MarkZeroPDF's own
  pages only, and refuses every such request from any other site without asking;
- opens links to other websites in the person's default browser, and links to MarkZeroPDF's own pages in a
  second MarkZeroPDF window;
- lets downloads through as a browser does;
- asks before closing when something is not saved yet.

At run time the own window needs the WebView2 Runtime, which is part of Windows 11 and is on most Windows 10
computers. If it is missing or does not start, the launcher goes on to the Edge app window by itself, and
the log says why.

## The programs are not signed

`MarkZeroPDF.exe`, the Setup file and `Uninstall.exe` carry no publisher's signature, because signing needs a
code-signing certificate, which costs money and belongs to a person or an organisation. What that means for
the people who install it:

- A Setup file downloaded from the internet makes Windows show "Windows protected your PC" (Microsoft
  Defender SmartScreen). **More info** and then **Run anyway** continues.
- On computers where Smart App Control is on, or where an organisation only allows signed programs, an
  unsigned program does not run at all. There the choices are a signed build, or running MarkZeroPDF from
  source with Python.
- A zip downloaded from the internet is marked by Windows as coming from another computer. Open the zip's
  Properties and tick **Unblock** before extracting it, or the same warning appears at the first start.

To sign: all three programs are made by one function, `compile_program` in `build_windows.py`. Sign the
finished program at the end of that function, for example with Microsoft's `signtool sign /fd SHA256 /tr
<timestamp service> /td SHA256` and your certificate. Each program is then signed before it is packed into
the next one: the launcher before the zip, the uninstaller before Setup, and Setup last. `signtool` comes with
the Windows SDK, which is why this is not part of a build that uses only what Windows has.

The copy of Python inside keeps the signature of the Python Software Foundation when the builder's Python
came from python.org, because its files are copied unchanged.

## Licenses of what is inside

MarkZeroPDF itself is under the GNU AGPL-3.0-or-later. The app folder also contains the following, each under its own
license. The build copies every license text into `licenses\` and writes `licenses\THIRD-PARTY-NOTICES.txt`,
which names each part, its version, its license and where its text is.

| Part | License |
|---|---|
| Python, with the libraries that are part of it (OpenSSL, SQLite, zlib, bzip2, liblzma, libffi, expat and others) | Python Software Foundation License; the parts under their own permissive licenses |
| **PyMuPDF and MuPDF** (the PDF engine) | **GNU Affero General Public License version 3**, or a commercial license from Artifex Software |
| pywin32 | Python Software Foundation License |
| cryptography, cffi, pycparser, PyJWT, openpyxl, et_xmlfile, websockets | Apache 2.0, BSD or MIT |
| Microsoft Visual C++ runtime files (`vcruntime140.dll`, `msvcp140.dll`) | Microsoft's terms for redistributable code |
| Microsoft WebView2 SDK files (only in builds with the own window) | Microsoft's WebView2 SDK license |

The list of packages follows `requirements.txt`, so trust `THIRD-PARTY-NOTICES.txt` of the build over this table.

About the AGPL: MarkZeroPDF and PyMuPDF are both under the GNU Affero General Public License. In short, and
without this being legal advice: whoever passes MarkZeroPDF on, as Setup, as a zip or as a service that others
use over a network, has to make the complete source code of that version available under the AGPL. The full
texts are in `licenses\`, and `THIRD-PARTY-NOTICES.txt` begins with this point.

`msvcp140.dll` is copied from the build computer's Windows folder when a bundled package needs it, because it
is not part of Windows and the package would not load without it. It is one of the files Microsoft lists as
redistributable with programs built with Visual Studio. `THIRD-PARTY-NOTICES.txt` says which copy was taken.
A project that would rather not pass it on can ask people to install the Microsoft Visual C++ Redistributable
instead; the build has no switch for that today.

## The logo and the icon

The logo is one picture, `packaging\logo.png`: a black tile with a white zero and a red bar across it, on a
clear ground. Everything that shows the logo is made from it by one command, which needs nothing but the
packages MarkZeroPDF needs anyway:

```
python packaging\make_icons.py
```

It writes four files, and they are kept in the repository like any other source file:

| File | What it is |
|---|---|
| `packaging\app.ico` | The icon for Windows, in fifteen sizes from 16 to 256 pixels: every size Windows asks for at its screen scalings from 100 to 400 percent, for title bars, the taskbar, Start and File Explorer. The build puts it into the launcher, Setup and the uninstaller. |
| `web\favicon.ico` | The icon for browsers: the same pictures, in the seven sizes from 16 to 64 pixels. A browser tab shows it, and so does the title bar of the app window, which is a browser window. |
| `web\logo.png` | The logo at 256 pixels, for the read-me page. |
| `web\logo-small.svg` | The logo as the top bar of the app shows it. |

From 60 pixels up, the icon is the picture made smaller. Below that, the zero and the bar are taken out of the
picture and drawn afresh on its tile, each line one pixel thick and on whole pixels, because the picture's own
lines would be a fraction of a pixel thick there and fade to grey.

Two things about the icon files are deliberate:

- **Browsers get a file of their own.** Browsers built on Chromium, Microsoft Edge and Chrome among them, read
  only the eight largest pictures of an icon file and shrink one of those for a size they did not read. Given
  the file with all fifteen sizes, they never see the small ones, and the tab and the app window's title bar
  show a large picture shrunk to a grey smudge. So `web\favicon.ico` stops at 64 pixels.
- **Only the 256-pixel picture is a PNG; the smaller ones are plain bitmaps.** The .NET Framework, which draws
  the windows of the launcher and of Setup, misreads a small size that is stored as a PNG.

**To change the logo**, replace `packaging\logo.png` with a square picture on a clear ground, run the command
above, and build. If the new logo is not a zero with a bar, also change the shapes at the top of
`make_icons.py`, which say where the zero and the bar are: they are what is drawn afresh for the small sizes.
`python -m unittest test_logo` tells whether the four files are what the command makes from the picture.

**What Windows does with it.** A shortcut, the Start menu, File Explorer, "Open with" and the windows of the
launcher and of Setup take the picture made for their size from the program file. The app window is different
while it is Microsoft Edge or Chrome in app mode, because its icon is then the browser's to give. Measured with
Microsoft Edge at 100 percent scaling: the title bar gets the 16-pixel picture as it is, and the taskbar gets a
32-pixel picture that the browser makes by enlarging the 16-pixel one, so the taskbar button of the app window
is a little softer than a shortcut of MarkZeroPDF beside it. The own window (see "The optional own window")
is MarkZeroPDF's, and takes its pictures from the program file like the windows of the launcher: measured the
same way, its title bar gets the 16-pixel picture and its taskbar button the 32-pixel one, each as it is.

Windows remembers the icons it has shown. After an update that changes the icon, a shortcut or the taskbar can
keep showing the old one for a while, until Windows refreshes what it remembers or the person signs out and in.
A browser remembers a site's icon as well, usually for some days, so a tab can lag behind in the same way.

## What is checked, and what is not

`--verify` (the file `verify_windows.py`) starts the built results on scratch folders and checks, each time:

- the private Python: MarkZeroPDF's own self-check, from another folder and with `PYTHONPATH` and
  `PYTHONHOME` pointing at a trap; a command that is told nothing looks for the records in the person's own
  folder and not in the program folder; every needed package imported and used for real;
- the service: started with the private Python, `/health` answers, a project is created and listed, and
  exactly that process is stopped;
- the launcher with `--no-window`: the address on standard output and in the `--url-file`, the service is its
  child process, the log is written, a second start reports the same address, `--quit` stops it, the saved
  port is used again, a port taken by another program makes it move and remember, and ending the launcher by
  force ends the service;
- the launcher with `--no-window` and a PDF file whose name has letters from other languages: it writes the
  address that shows the PDF, the service lists the PDF under its name and in no project, a later start with
  the same PDF ends and writes the same address, a file that is not a PDF gives exit code 1 with the reason
  and its exact name and does not stop the PDF beside it from being opened, and none of the later starts made
  the running copy start anything;
- Setup with `/quiet`: every installed file is identical to the built one, the entry in "Installed apps",
  the entries that offer MarkZeroPDF for PDF files, that the program which opens PDFs and every other
  program's entries are left as they were, the installed app starts, updating and removing are refused while
  it runs, updating in place, removing leaves files that are not Setup's own, the review records survive, and
  all of Setup's entries are gone afterwards;
- the icon: `MarkZeroPDF.exe`, Setup and the installed `Uninstall.exe` each carry every size of
  `packaging\app.ico`, unchanged, and the icon for the browser tab in the app folder holds the same pictures,
  few enough for a browser to read them all;
- that none of this opened a window: no launcher started a browser.

It ends by listing what it could not check, because it opens no windows on purpose.

Setup's entries go into the registry of the person who runs the build, because that cannot be pointed at a
scratch folder; they are removed again before the checks end. On a computer where MarkZeroPDF is already
installed for that person, or where Windows already offers a `MarkZeroPDF.exe` for their PDF files because
they chose one by hand, the test installation is made with `/noregister` instead, and the checks make sure
the registry stayed as it was.

Before the first release the windows were also exercised by test scripts on a hidden Windows desktop (Windows 11,
Microsoft Edge), where they can be driven and photographed without appearing on the screen: the Starting
window, the Edge app window on a first start with a brand-new profile, a second start, closing, starting
again right after closing, `--quit` while the window is open, the window shown when the app cannot start and
the one shown when the service ends by itself, ending the launcher by force and starting again after that,
Setup's install and update views, and removing through the uninstaller's window. The first start was tested
on a computer whose Windows account is a work account, which is where Edge would otherwise put its notice
about syncing over the app. The own window was tested the same way in a build with WebView2 SDK
1.0.3124.44; the launcher also compiles with SDK 1.0.1072.54. The Google Chrome app window was tested with a
launcher compiled from the same source files but with a list of window kinds that starts at Chrome, because
on a computer with Edge the real launcher never gets that far. Those scripts are not part of this folder.

The icon was looked at in the same place: the title bar of each of those windows was photographed and compared
with the icon file, and the app window was asked which pictures it hands to Windows for its title bar and for
the taskbar. What came out is under "What Windows does with it" above.

Opening PDFs was exercised the same way, with the Edge app window and, in a launcher made as described
above, with the Chrome app window: a first start with a PDF, a PDF opened while MarkZeroPDF runs or is still
starting, the same PDF twice, several files in one command, four PDFs at the same instant with and without
MarkZeroPDF running, a file that is not a PDF and one that does not exist, file names with signs and letters
from other languages, a PDF of 73 MB and one over the size limit, a PDF opened at many moments around the
closing of the last window, closing the windows in different orders until the last one stops MarkZeroPDF,
and `--no-window` with files. In a build with the own window: a first start with a PDF, more PDFs while it
runs, the question about unsaved work in a PDF's window and in the main window, closing the main window
while PDF windows are open and bringing it back, closing the windows in different orders, and `--quit`.
Setup's entries for PDF files were written and removed on a registry that held nothing, on one with other
programs' entries, and after something else had changed a command. Windows itself, asked which programs it
offers for `.pdf` (the list behind "Open with"), named MarkZeroPDF after installing and no longer after
removing.

Not tested at all so far, and worth a person's look on a clean Windows computer before a release:

- everything on a real screen: how the windows look next to the taskbar, the app window coming to the
  front on a second start, and a PDF's window coming to the front when the PDF is opened from File Explorer;
- MarkZeroPDF in the real **Open with** menu of a PDF and in Settings > Apps > Default apps, choosing it
  there as the program for PDFs, and a double-click on a PDF after that;
- the Start menu and desktop shortcuts in their real places (writing a shortcut file was tested in a scratch
  folder), and how the entry looks in Windows Settings > Apps;
- the SmartScreen warning as people will see it;
- the default-browser stand-in with its small status window, also for PDFs opened from Windows: a test of
  it would open a page in the browser on the tester's own screen, and it is only reached on a computer with
  neither Edge nor Chrome;
- in the Edge app window: the browser's question before closing with unsaved work (the own window's question
  was tested);
- in the own window: a link to another website, a download, and dictation with a microphone;
- Windows 10, and Windows on ARM.

## The files in this folder

| File | What it is |
|---|---|
| `build_windows.py` | The build. |
| `logo.png` | The logo: the one picture every icon file is made from. |
| `make_icons.py` | Makes the icon files from `logo.png`. See "The logo and the icon". |
| `app.ico` | The icon the Windows programs carry, made by `make_icons.py`. |
| `bundle_packages.py` | Finds the packages `requirements.txt` asks for and copies them with their license files. |
| `runtime_probe.py` | Runs inside the private Python during the build and proves that it is complete and sealed off. |
| `verify_windows.py` | The checks behind `--verify`. |
| `common\` | C# code shared by the launcher and Setup: names, folders, window helpers. |
| `launcher\` | `MarkZeroPDF.exe`. `window-edge\` and `window-webview2\` hold the part that differs between the two kinds of build. `PdfOpener.cs`, `LaterStart.cs` and `Mailbox.cs` are the part that opens PDFs from Windows. |
| `setup\` | The Setup program. The same code, built without the app inside, is `Uninstall.exe`. `OpenWith.cs` writes and removes what offers MarkZeroPDF for PDF files. |
| `vendor\webview2\` | Not in the repository. Where a builder puts the WebView2 SDK files. |

The C# code is written for the compiler that is part of Windows, which understands C# 5. Newer language
features will not compile.

## The Android app

The Android app is the same program (`qc.py` and `web/`), run by Python 3.13 inside the app
([Chaquopy](https://chaquo.com/chaquopy/)) and shown in a WebView. It is built from this repository; nothing is copied
by hand. `android/` is the Gradle project, `packaging/android/` holds what the build needs besides it, and
`packaging/build_android.py` makes the release file.

### What the build makes

| Result | What it is |
|---|---|
| `MarkZeroPDF-<version>-android.apk` | The app for phones and tablets (arm64-v8a, Android 7 or newer), signed with the release key. The release asset. |
| `SHA256SUMS` | Gets the APK's line; the lines of the other files already there (the Windows build's) are kept. |
| `MarkZeroPDF-<version>-android-x86_64.apk` | With `--abi x86_64`: the same app for emulators. Not a release file. |

The APK is about 60 MB: Python with its standard library, PyMuPDF and MuPDF (the largest part), the packages of
`requirements.txt`, and the program with PDF.js.

### Studio candidate checks

The English OCR data and its notices are in `web/vendor/tessdata`. Android builds must include OCR in
the native PDF engine for each ABI; a language file alone is insufficient. Use the pinned source build and a
separate build cache from pre-OCR wheels. Verify 16 KB native-library and ZIP alignment. Exercise OCR and
Undo on an actual image-only page, and verify page text after reopening. Also check existing annotations,
the file chooser and exports, touch selection, large type, the soft keyboard, connected suggestions and revocation.
Review builds and their keys are not a replacement for release signing or on-device checks.

### How to build

On Linux (or macOS), with:

- the Android SDK in `ANDROID_HOME`, with platform 35, build-tools 35 or newer and the NDK named in
  `packaging/android/pins.sh` (`sdkmanager "ndk;27.3.13750724"`);
- a JDK 17 or newer in `JAVA_HOME` (Gradle comes with the project's wrapper);
- a Python 3.13 (`python3.13` on PATH, or `MARKZERO_BUILD_PYTHON`), and `uv` and `curl` for the wheel builds;
- the release keystore (see Signing).

```
python3 packaging/build_android.py --out ~/markzeropdf-release
```

The build:

1. checks the tools;
2. builds the wheels that neither PyPI nor Chaquopy has, unless they are cached: PyMuPDF (with MuPDF, from source,
   with the NDK), and jiter and pydantic-core (the Rust parts of the `anthropic` package, with cibuildwheel). Versions
   and SHA-256 of every source are in `packaging/android/pins.sh`; downloads are checked against them. Everything
   goes to `MARKZERO_ANDROID_CACHE` (default `~/.cache/markzeropdf-android`), never into the repository. The first time
   this takes about 10 minutes;
3. runs Gradle. Gradle packs the program at build time with `packaging/android/make_bundle.py`: the files that
   `distribution.PROGRAM` names (no tests) and `web/`, with PDF.js's legacy build of the same version in
   `web/vendor/` (Android System WebView before Chromium 126 cannot run the modern build), and every module compiled
   for Python 3.13. The Python packages are `requirements.txt`, held to the versions in
   `packaging/android/constraints.txt`. The version name is qc.py's `VERSION`; the version code is
   major × 1,000,000 + minor × 1,000 + patch;
4. copies the APK to `--out` and checks it: `apksigner verify` with the release certificate, `zipalign -c -P 16`, every
   native library (also those Python unpacks on the device) aligned for 16 KB pages, only the one ABI inside, and the
   program's version;
5. writes the APK's line into `SHA256SUMS`.

`--abi x86_64` builds for emulators, `--debug` a debug build (WebView debugging on, debug key) for the smoke test,
`--version X.Y.Z` a build that calls itself another version, and `--test-update-api http://127.0.0.1:<port>` a build
that asks a stand-in for GitHub (see Testing). None of these is a release file. `packaging/android/make_icons.py` makes
the launcher icons from `packaging/logo.png`.

Run the Android build after the Windows build when both go into one folder: `build_windows.py` writes `SHA256SUMS`
anew, and `build_android.py` adds its line to what is there.

### Signing

The release key signs every APK that is published, and Android installs an update only over an app signed with the
same key. **Keep the keystore and its password safe and backed up; a lost key means that installed apps cannot be
updated any more and people have to uninstall and reinstall.**

- The keystore is **outside the repository**: `~/.config/markzeropdf/android/markzeropdf-release.p12` (PKCS12), with
  its password in `keystore.password` beside it (folder mode 700, files 600). `MARKZERO_KEYSTORE` and
  `MARKZERO_KEYSTORE_PASSWORD_FILE` name others. Alias `markzeropdf`, RSA 4096, `CN=MarkZeroPDF`, valid until 2059.
- **Certificate SHA-256** (public; people can check an APK against it with
  `apksigner verify --print-certs MarkZeroPDF-<version>-android.apk`):

  ```
  4C:6F:21:C5:F2:7A:5A:F8:67:02:BC:DF:9B:16:54:6A:C1:58:20:6B:1E:E3:7A:C9:3F:EF:AB:4F:10:DE:DF:72
  ```

- The build stops when an APK is signed with any other certificate. A fork with its own key sets
  `MARKZERO_RELEASE_CERT` to its certificate's SHA-256 (or leaves the check out by using its own `MARKZERO_KEYSTORE`).
- To make a new keystore (only for a fork; the project has one):
  `keytool -genkeypair -keystore markzeropdf-release.p12 -storetype PKCS12 -alias markzeropdf -keyalg RSA -keysize 4096
  -validity 12000 -dname "CN=MarkZeroPDF" -storepass:file keystore.password -keypass:file keystore.password`.

### How the app works

- **The service** runs in the app's process on `127.0.0.1`, on a port chosen at random the first time and kept (the
  page's own storage belongs to the address). A fresh owner token is supplied to the WebView as an HttpOnly cookie.
  Other local apps are denied by default. Explicit named, expiring keys can grant a client on this device
  a limited set of operations. Never expose the owner token to a connector. Keep Android debug builds and
  test workspaces separate from published builds. The usual Host and Origin checks still apply.
- **The records** are in the app's private storage (`files/workspace`), excluded from cloud backup and device transfer.
- **Android ends the app** in the background when it needs memory; the next start starts the service again and loads
  the page. When the WebView's renderer is ended, the app makes a new one.
- **Files** come in through Android's picker (the page's file input), Open with and Share (`application/pdf`): the
  bytes are copied into the app, as `qc.py open` does on a computer. Files go out through the app: downloads and files
  the page makes are offered to Android's Save screen (`ACTION_CREATE_DOCUMENT`), the share sheet, or another app. No
  storage permission.
- **Printing** uses `printing.host_printer`: the sheets are laid out as on a computer, then handed as one PDF to
  Android's print dialog (`PrintManager`).
- **Links** to other websites open in the browser. ChatGPT's sign-in opens in the browser (a Custom Tab where one
  exists); OpenAI sends the browser back to the service, which accepts only the answer to the sign-in it started and
  links back to the app (`markzeropdf://signed-in`). Without any browser, the sign-in runs in the app.
- **The microphone**: `RECORD_AUDIO`, asked when the page first asks for it. Speech goes through OpenAI, ElevenLabs or a
  compatible service; the Windows speech engine is not offered.
- **Updates**: `updates.py` kind `android` (the app sets `MARKZERO_PLATFORM=android`). The APK is downloaded, its size
  and SHA-256 checked, and handed to Android's installer (`ACTION_VIEW` through the app's own file provider), which asks
  the person to confirm; the first time, the app explains "Allow from this source" and opens that setting. Android's
  "App installed" screen has **Open**. The new version removes the download when it starts.
- **The WebView**: debugging only in debug builds; no file or content access; no mixed content; its cache is cleared
  when the app changes; Back closes the page's dialog or drawer first.

### Testing

- `python -m unittest discover` and the browser tests in `tests/` (with `tests/touch.cjs` for touch screens and phones).
- `packaging/android/smoke_test.py` on an emulator or a phone with a debug build: start, the access token, the file
  picker, thumbnails, a markup drawn, changed and deleted with a finger, a pinned comment, moving a page, extracting
  pages, Save PDF, the Excel register, Android's print dialog, an AI connection, the microphone prompt, ChatGPT's
  sign-in page, Android ending the app, and Open with from the Files app. Screenshots and `report.json` go to `--out`.
- Update now, end to end: build A and B with `--test-update-api http://127.0.0.1:18765` (A `--version 0.0.2`, B
  `--version 0.0.3`), install A, start `packaging/android/fake_release.py --port 18765 --version 0.0.3 --apk <B>`,
  `adb reverse tcp:18765 tcp:18765`, then `packaging/android/update_test.py --from 0.0.2 --to 0.0.3`.

### Licenses

Inside the APK, besides MarkZeroPDF (AGPL-3.0-or-later): Python (PSF), PyMuPDF and MuPDF (AGPL-3.0), Chaquopy's
runtime (MIT), OpenSSL, SQLite and libffi (permissive), PDF.js (Apache 2.0), and the packages of `requirements.txt`
with their licenses (as for the Windows app). The app is AGPL: whoever passes the APK on offers its source, which is
this repository at the release's tag, with `packaging/android/` and `android/`.
