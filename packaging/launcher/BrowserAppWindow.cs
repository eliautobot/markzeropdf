// MarkZeroPDF in a browser window of its own: no address bar, no tabs ("app mode" of Microsoft Edge or Chrome).
//
// The browser runs with a profile kept only for MarkZeroPDF and with syncing off, so the person's own browsing
// stays out of it. The launcher follows the one browser process that owns the window. When the person closes
// the window, that process ends by itself within a second, and that is how the launcher knows.
//
// One more window, for a PDF that is opened from Windows, comes from starting the browser once more with the
// same profile. That second start finds the browser running, hands it the address, and ends; the running
// browser opens the window. All windows belong to the same browser process, so the process ends when the
// last of them is closed, whichever that is, and closing one window leaves the others alone.
//
// The launcher ends as little of the browser as it can. Everything the browser start led to is held together
// (in a Windows "job") for two purposes only: to find the window, and so that no dead window stays behind if
// the launcher itself is ended by force. Once the window has been closed, the launcher lets go of all of it.
// This matters because a closing Edge may start its background helper for the person's own browsing
// ("startup boost"), and that helper must not be ended along with MarkZeroPDF.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    sealed class BrowserAppWindow : IAppWindow
    {
        const int SecondsToAppear = 45;
        const int ChecksPerSecond = 2;
        const int SecondsToEnd = 5;              // how long the browser gets to end by itself once its window is closed
        const int SecondsForAnother = 15;        // how long one more window gets to appear in a browser that is open
        const int SecondsAfterTheLast = 10;      // the same, when the last window was closed in the same moment

        // One more window that was asked for and has not been seen yet.
        sealed class Another
        {
            public string Url;
            public DateTime Asked;
            public bool AskedTwice;
        }

        readonly string browserName, program, profile;
        readonly Log log;
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly List<Another> expected = new List<Another>();
        HashSet<IntPtr> seen = new HashSet<IntPtr>();      // the browser's windows at the last look
        IntPtr job = IntPtr.Zero;                // holds every process the browser starts led to
        Native.Started browser;
        DateTime started;
        int owner;                               // id of the browser process that owns the windows; 0 until a window was seen
        IntPtr ownerProcess = IntPtr.Zero;       // that process, kept open so that its end is noticed and its id stays its own
        IntPtr ownerBefore = IntPtr.Zero;        // the browser process that owned the windows before, while it is still ending
        DateTime ownerBeforeSince;
        int checksWithoutWindow;
        bool finished;

        public event Action Opened;
        public event Action<string> Unavailable;
        public event Action Closed;

        public BrowserAppWindow(string browserName, string program, string profile, Log log)
        {
            this.browserName = browserName;
            this.program = program;
            this.profile = profile;
            this.log = log;
            timer.Interval = 1000 / ChecksPerSecond;
            timer.Tick += delegate { Check(); };
        }

        public string Kind { get { return browserName + " app window"; } }

        public void Open(string url)
        {
            if (program == null)
            {
                GiveUp(browserName + " was not found on this computer.");
                return;
            }
            try
            {
                Directory.CreateDirectory(profile);
                job = Native.CreateKillOnCloseJob();
                browser = Native.StartInJob(job, program, Arguments(url), Path.GetDirectoryName(program), null, false);
                log.Write("launcher", "Started " + program + " (process " + browser.ProcessId + ") with the profile in " + profile);
            }
            catch (Win32Exception problem) { GiveUp(browserName + " could not be started: " + problem.Message); return; }
            catch (IOException problem) { GiveUp("The folder for the app window's profile could not be made: " + problem.Message); return; }
            catch (UnauthorizedAccessException problem) { GiveUp("The folder for the app window's profile could not be made: " + problem.Message); return; }
            started = DateTime.UtcNow;
            timer.Start();
        }

        // What the browser is started with, for the first window and for every window after it.
        // --disable-sync: on a computer whose Windows account is a work or Microsoft account, Edge signs a new
        // profile in with that account by itself, starts copying the person's favourites, passwords and
        // history into it, and puts a notice about that over the app. This profile is for MarkZeroPDF only, so
        // syncing stays off.
        string Arguments(string url)
        {
            return Native.Quote("--app=" + url) + " " + Native.Quote("--user-data-dir=" + profile) + " --no-first-run --no-default-browser-check --disable-sync";
        }

        public bool OpenAnother(string url)
        {
            if (finished || owner == 0) return false;
            if (Native.HasEnded(ownerProcess) || Windows().Count == 0) return false;        // closed a moment ago; Closed follows
            Another one = new Another();
            one.Url = url;
            if (Ask(one)) expected.Add(one);
            return true;
        }

        // Start the browser once more with the profile that is in use. False when that could not be done; the
        // address is then shown in the person's default browser, so that it is shown at all.
        bool Ask(Another one)
        {
            one.Asked = DateTime.UtcNow;
            try
            {
                using (Native.StartInJob(job, program, Arguments(one.Url), Path.GetDirectoryName(program), null, false)) { }
                return true;
            }
            catch (Win32Exception problem)
            {
                log.Write("launcher", browserName + " could not be started for one more window: " + problem.Message + " " + one.Url + " opens in the default browser instead.");
                Ui.OpenWithWindows(one.Url);
                return false;
            }
        }

        public string[] Unshown()
        {
            List<string> addresses = new List<string>();
            foreach (Another one in expected) addresses.Add(one.Url);
            return addresses.ToArray();
        }

        // Look at the browser, twice a second.
        void Check()
        {
            if (finished) return;
            if (owner == 0)
            {
                LookForTheWindow();
                return;
            }
            LetGoOfTheOwnerBefore();
            bool ended = Native.HasEnded(ownerProcess);
            List<IntPtr> windows = ended ? new List<IntPtr>() : Windows();
            if (windows.Count == 0 && expected.Count > 0 && FollowAnotherBrowser())
            {
                ended = false;
                windows = Windows();
            }
            Note(windows);
            if (windows.Count > 0)
            {
                checksWithoutWindow = 0;
                AskAgainForWhatDidNotCome();
                return;
            }
            if (StillComing(ended)) return;
            if (!ended)
            {
                checksWithoutWindow++;
                if (checksWithoutWindow < SecondsToEnd * ChecksPerSecond) return;
                EndOwner();
            }
            Finish(false);
            Raise(Closed);
        }

        // Waiting for the window to appear. The process that was started is not always the one that shows it,
        // because Edge sometimes starts itself a second time. The job knows them all.
        void LookForTheWindow()
        {
            List<int> processes = Native.JobProcesses(job);
            List<IntPtr> windows = processes.Count > 0 ? Native.MainWindows(new HashSet<int>(processes)) : new List<IntPtr>();
            if (windows.Count > 0)
            {
                int process = Native.ProcessOf(windows[0]);
                IntPtr followed = Native.Follow(process);
                if (followed == IntPtr.Zero) return;        // it ended at this very moment; the next look decides
                owner = process;
                ownerProcess = followed;
                seen = new HashSet<IntPtr>(Windows());
                Raise(Opened);
            }
            else if (processes.Count == 0)
            {
                // A browser that ends at once has usually handed the address to a copy of itself that was
                // already running with this profile, outside the launcher's reach. That window cannot be followed.
                GiveUp(browserName + " ended without opening a window.");
            }
            else if ((DateTime.UtcNow - started).TotalSeconds > SecondsToAppear)
            {
                GiveUp(browserName + " did not open a window within " + SecondsToAppear + " seconds.");
            }
        }

        // The windows of MarkZeroPDF in the browser: the app window, the windows for PDFs that were opened on
        // their own, and any second window opened from one of them.
        List<IntPtr> Windows()
        {
            return Native.MainWindows(new int[] { owner });
        }

        // Each window that was not there at the last look is one that was asked for, the one asked for first.
        void Note(List<IntPtr> windows)
        {
            foreach (IntPtr window in windows)
                if (!seen.Contains(window) && expected.Count > 0) expected.RemoveAt(0);
            seen = new HashSet<IntPtr>(windows);
        }

        // A window that was asked for in the very moment the person closed the last one is opened by a browser
        // process of its own: the start that was to hand the address over found the old browser leaving, and
        // became the browser itself. It is in the job like everything else, and from here on it is the
        // process the launcher follows. The old one is left to finish ending.
        bool FollowAnotherBrowser()
        {
            List<int> processes = Native.JobProcesses(job);
            processes.Remove(owner);
            if (processes.Count == 0) return false;
            List<IntPtr> windows = Native.MainWindows(new HashSet<int>(processes));
            if (windows.Count == 0) return false;
            int process = Native.ProcessOf(windows[0]);
            IntPtr followed = Native.Follow(process);
            if (followed == IntPtr.Zero) return false;
            log.Write("launcher", "The window that was asked for while the last one was closing is shown by a new " + browserName + " process (" + process + ").");
            if (ownerBefore != IntPtr.Zero) Native.CloseHandle(ownerBefore);
            ownerBefore = ownerProcess;
            ownerBeforeSince = DateTime.UtcNow;
            owner = process;
            ownerProcess = followed;
            checksWithoutWindow = 0;
            return true;
        }

        // The browser process that was left behind gets the same few seconds to end by itself as any other.
        void LetGoOfTheOwnerBefore()
        {
            if (ownerBefore == IntPtr.Zero) return;
            if (!Native.HasEnded(ownerBefore))
            {
                if ((DateTime.UtcNow - ownerBeforeSince).TotalSeconds < SecondsToEnd) return;
                Native.End(ownerBefore);
                log.Write("launcher", "The " + browserName + " process that showed the windows before was still running " + SecondsToEnd + " seconds later, and was ended.");
            }
            Native.CloseHandle(ownerBefore);
            ownerBefore = IntPtr.Zero;
        }

        // No window is open, but one was asked for a moment ago and may still be on its way: from the browser
        // that is closing, or from a browser of its own that the start which asked for it has become.
        bool StillComing(bool ownerEnded)
        {
            bool askedLately = false;
            foreach (Another one in expected)
                if ((DateTime.UtcNow - one.Asked).TotalSeconds < SecondsAfterTheLast) askedLately = true;
            if (!askedLately) return false;
            if (!ownerEnded) return true;
            // The browser that had the windows has ended. Only another browser process could still open the
            // window, and when none is left there is nothing to wait for: the launcher opens it anew.
            List<int> processes = Native.JobProcesses(job);
            processes.Remove(owner);
            return processes.Count > 0;
        }

        // The browser is open, and a window that was asked for has not appeared in all this time. It is asked
        // for once more, and after that it is given up, with a line in the log.
        void AskAgainForWhatDidNotCome()
        {
            for (int index = expected.Count - 1; index >= 0; index--)
            {
                Another one = expected[index];
                if ((DateTime.UtcNow - one.Asked).TotalSeconds < SecondsForAnother) continue;
                if (one.AskedTwice)
                {
                    log.Write("launcher", browserName + " did not open a window for " + one.Url + ".");
                    expected.RemoveAt(index);
                    continue;
                }
                log.Write("launcher", browserName + " has not opened a window for " + one.Url + " in " + SecondsForAnother + " seconds. Asking once more.");
                one.AskedTwice = true;
                if (!Ask(one)) expected.RemoveAt(index);
            }
        }

        // The window is closed for good, but the browser process that owned it is still there. End that one
        // process, so that the profile is free the next time MarkZeroPDF starts.
        void EndOwner()
        {
            Native.End(ownerProcess);
            log.Write("launcher", browserName + " (process " + owner + ") was still running " + SecondsToEnd + " seconds after its window was closed, and was ended.");
        }

        public bool Activate()
        {
            if (finished) return false;
            if (owner == 0) return true;                    // the window is about to appear
            List<IntPtr> windows = Windows();
            if (windows.Count == 0) return false;           // closed a moment ago; the browser is still ending
            Native.BringToFront(windows[0]);                // the one used most recently
            return true;
        }

        // MarkZeroPDF is stopping. Ask the browser to close its windows and give it a moment. A window that
        // stays open, because its page asks about unsaved work, is left to the person.
        public void Close()
        {
            if (finished) return;
            if (owner != 0)
            {
                foreach (IntPtr window in Windows()) Native.AskToClose(window);
                DateTime deadline = DateTime.UtcNow.AddSeconds(SecondsToEnd);
                while (!Native.HasEnded(ownerProcess) && DateTime.UtcNow < deadline) Thread.Sleep(100);
                if (!Native.HasEnded(ownerProcess) && Windows().Count == 0) EndOwner();
            }
            Finish(owner == 0);
        }

        // This kind of window cannot be used. Whatever was started for it has shown nothing, and is ended.
        void GiveUp(string reason)
        {
            Finish(true);
            Action<string> handler = Unavailable;
            if (handler != null) handler(reason);
        }

        void Raise(Action handler)
        {
            if (handler != null) handler();
        }

        // Stop following the browser. Either end everything that was started, or let go of it.
        void Finish(bool endEverything)
        {
            finished = true;
            timer.Stop();
            if (job != IntPtr.Zero)
            {
                if (endEverything)
                {
                    Native.TerminateJobObject(job, 0);
                    Native.CloseHandle(job);
                }
                else if (!Native.ReleaseJob(job))
                {
                    log.Write("launcher", "Windows did not let go of what " + browserName + " started, so that was ended with MarkZeroPDF.");
                }
                job = IntPtr.Zero;
            }
            if (ownerProcess != IntPtr.Zero) Native.CloseHandle(ownerProcess);
            ownerProcess = IntPtr.Zero;
            if (ownerBefore != IntPtr.Zero) Native.CloseHandle(ownerBefore);
            ownerBefore = IntPtr.Zero;
            if (browser != null) browser.Dispose();
            browser = null;
        }

        public void Dispose()
        {
            Finish(owner == 0);
            timer.Dispose();
        }
    }
}
