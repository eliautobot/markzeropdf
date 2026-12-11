// What the launcher does once it knows it is the only copy for its records: start the service, show the app
// window, show one more window for every PDF that is opened from Windows, and stop the service when the last
// window is closed.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    sealed class Launcher : ApplicationContext
    {
        // The port for a first start. 8743 is what the program uses when it is run from its source folder, so
        // the app stays clear of that one.
        const int DefaultPort = 8747;

        readonly Options options;
        readonly AppPaths paths;
        readonly Log log;
        readonly Settings settings;
        readonly Service service;
        readonly Mailbox mailbox;                            // where later copies of the launcher leave the PDFs they opened
        readonly List<string> files;                         // the PDFs this copy was started with
        readonly List<string> toShow = new List<string>();   // addresses that still need a window, first come first
        readonly ManualResetEvent ending = new ManualResetEvent(false);     // set when stopping, for work on other threads
        readonly SynchronizationContext mainThread = new WindowsFormsSynchronizationContext();      // lets other threads hand work to the main thread
        readonly EventWaitHandle showRequest, quitRequest;   // set by a later copy of the launcher
        readonly RegisteredWaitHandle showWait, quitWait, mailWait;
        MemoryMappedFile announcement;                       // the service's address, for later copies to read
        WaitingForm starting;
        IAppWindow window;
        Queue<IAppWindow> candidates;
        string firstAddress;                                 // what the window that is being opened shows
        bool windowOpen;                                     // the window is on screen, so more windows can be added to it
        bool serving;                                        // the service runs and its address is known
        bool openingFiles;                                   // busy with the PDFs this copy was started with
        bool wantedAgain;                                    // started again while its window was closing
        bool wantedEarly;                                    // started again before a copy without a window was ready to show one
        bool failing;                                        // telling the person that MarkZeroPDF cannot go on
        bool stopping;

        public int ExitCode { get; private set; }

        public Launcher(Options options, AppPaths paths, Log log, Mailbox mailbox, List<string> files)
        {
            this.options = options;
            this.paths = paths;
            this.log = log;
            this.mailbox = mailbox;
            this.files = files;
            settings = Settings.Load(paths.SettingsFile);
            service = new Service(paths, log);
            service.Ended = delegate { OnMainThread(ServiceEndedByItself); };
            mailbox.Failed = false;             // whatever stopped the copy before this one, this is a new start
            showRequest = new EventWaitHandle(false, EventResetMode.AutoReset, paths.SharedName("show"));
            quitRequest = new EventWaitHandle(false, EventResetMode.AutoReset, paths.SharedName("quit"));
            showWait = ThreadPool.RegisterWaitForSingleObject(showRequest, delegate { OnMainThread(ShowRequested); }, null, Timeout.Infinite, false);
            quitWait = ThreadPool.RegisterWaitForSingleObject(quitRequest, delegate { OnMainThread(delegate { Stop(0); }); }, null, Timeout.Infinite, false);
            mailWait = ThreadPool.RegisterWaitForSingleObject(mailbox.Posted, delegate { OnMainThread(ShowWhatWaits); }, null, Timeout.Infinite, false);
            if (!options.NoWindow)
            {
                starting = new WaitingForm(WaitingForm.Starting);
                starting.FormClosed += delegate { if (starting != null) Stop(0); };      // the person gave up waiting
                starting.Show();
            }
            ThreadPool.QueueUserWorkItem(delegate { StartService(); });
        }

        void OnMainThread(MethodInvoker work)
        {
            try { mainThread.Post(delegate { work(); }, null); }
            catch (System.ComponentModel.InvalidAsynchronousStateException) { }      // the launcher is already closing
        }

        // Runs on a worker thread: starting the service takes a second or more.
        void StartService()
        {
            ServiceState state;
            string explanation = null;
            try
            {
                bool chosenByPerson = options.Port.HasValue;
                int port = options.Port ?? settings.Port ?? DefaultPort;
                state = service.Start(port);
                if (state == ServiceState.Failed && !Service.PortIsFree(port))
                {
                    // Another program has the port. Unless the port was asked for by name, move to a free one
                    // and remember it, so the next start goes straight there.
                    int free = chosenByPerson ? 0 : Service.FirstFreePort(DefaultPort);
                    if (free == 0)
                    {
                        explanation = "Port " + port + " is being used by another program." +
                            (chosenByPerson ? " Start MarkZeroPDF without --port, or with another number." : " No free port was found near it.");
                    }
                    else
                    {
                        log.Write("launcher", "Port " + port + " is being used by another program. Using port " + free + " from now on.");
                        port = free;
                        state = service.Start(port);
                    }
                }
                if (state != ServiceState.Failed && !chosenByPerson && settings.Port != port)
                {
                    settings.Port = port;
                    string problem = settings.Save();
                    if (problem != null) log.Write("launcher", "The port could not be saved in " + paths.SettingsFile + ": " + problem);
                }
                if (explanation == null) explanation = service.Failure;
            }
            catch (Exception problem)
            {
                // Whatever went wrong here, the person gets the message window with the log instead of a crash.
                state = ServiceState.Failed;
                explanation = problem.Message;
                log.Write("launcher", problem.ToString());
            }
            OnMainThread(delegate { ServiceStarted(state, explanation); });
        }

        void ServiceStarted(ServiceState state, string explanation)
        {
            if (stopping) return;
            if (state == ServiceState.Failed)
            {
                Fail("MarkZeroPDF could not start.", explanation);
                return;
            }
            Announce();
            if (stopping) return;
            serving = true;
            if (files.Count == 0)
            {
                FilesOpened(new List<OpenedPdf>());
                return;
            }
            openingFiles = true;
            ThreadPool.QueueUserWorkItem(delegate { OpenFiles(); });
        }

        // Make the address known: to later copies of the launcher, and to whoever started this one.
        void Announce()
        {
            byte[] address = Encoding.UTF8.GetBytes(service.Url);
            // The memory may still be there under this name: a later copy can be reading the address of the
            // copy that ran before this one at this very moment. It is then written over, the length last,
            // so that nobody reads half an address.
            announcement = MemoryMappedFile.CreateOrOpen(paths.SharedName("address"), 1024);
            using (MemoryMappedViewAccessor view = announcement.CreateViewAccessor())
            {
                view.Write(0, 0);
                view.WriteArray(4, address, 0, address.Length);
                view.Write(0, address.Length);
            }
            string problem = Program.WriteAddress(options, service.Url);
            if (problem != null) Fail("MarkZeroPDF could not write its address.", problem);
        }

        // ---- the PDFs this copy was started with -------------------------------------------------------------

        // Runs on a worker thread: a large PDF takes a while to open.
        void OpenFiles()
        {
            List<OpenedPdf> opened = new List<OpenedPdf>();
            foreach (string file in files)
            {
                string name = PdfOpener.NameOf(file);
                OnMainThread(delegate { if (starting != null) starting.Say(WaitingForm.Opening(name)); });
                OpenedPdf one;
                try
                {
                    one = PdfOpener.Open(paths, service.Url, file, ending);
                }
                catch (Exception problem)
                {
                    // Whatever went wrong, it is this file that could not be opened, and the person is told so.
                    log.Write("launcher", problem.ToString());
                    one = new OpenedPdf();
                    one.File = file;
                    one.Problem = problem.Message;
                }
                if (one.Cancelled) return;           // MarkZeroPDF is stopping
                opened.Add(one);
            }
            OnMainThread(delegate { FilesOpened(opened); });
        }

        void FilesOpened(List<OpenedPdf> opened)
        {
            if (stopping) return;
            List<OpenedPdf> failed = new List<OpenedPdf>();
            foreach (OpenedPdf one in opened)
            {
                if (one.Request == null)
                {
                    failed.Add(one);
                    log.Write("launcher", one.File + " could not be opened: " + one.Problem);
                }
                else
                {
                    log.Write("launcher", "Opened " + one.File + " on its own: " + one.Request);
                    // A copy that was started without a window shows none for its own files either. It
                    // writes out where each one can be seen, after the service's address, in the order the
                    // files were given: an empty line stands for a file that could not be opened.
                    if (!options.NoWindow) toShow.Add(service.Url + one.Request);
                }
            }
            if (options.NoWindow && opened.Count > 0)
            {
                try
                {
                    foreach (OpenedPdf one in opened) Console.Out.WriteLine(one.Request == null ? "" : service.Url + one.Request);
                    Console.Out.Flush();
                }
                catch (IOException) { }
            }
            // The person reads this before anything else happens. The start window opens afterwards all the same.
            if (failed.Count > 0) Program.Say(options, PdfOpener.Describe(failed), true, starting);
            openingFiles = false;
            if (stopping || failing) return;
            // Nothing of its own to show: MarkZeroPDF opens on its start screen, as on any other start. A copy
            // that was started without a window does so only when a person started MarkZeroPDF in the meantime.
            bool startScreen = toShow.Count == 0 && (!options.NoWindow || wantedEarly);
            wantedEarly = false;
            if (startScreen) OpenWindow(service.Url);
            else ShowWhatWaits();
        }

        // ---- windows -----------------------------------------------------------------------------------------

        // Give a window to every PDF that waits for one: those this copy was started with, and those that
        // later copies left in the mailbox. Called whenever something happened that may make it possible.
        void ShowWhatWaits()
        {
            if (stopping || failing || !serving || openingFiles) return;
            while (true)
            {
                if (window != null && !windowOpen) return;       // a window is being opened; this is called again when it is there
                string address = NextToShow();
                if (address == null) return;
                if (window == null)
                {
                    log.Write("launcher", "Opening a window for " + address);
                    OpenWindow(address);
                    return;
                }
                if (!window.OpenAnother(address))
                {
                    // The person closed the last window a moment ago. The window reports that shortly, and
                    // a new one is opened for this address then.
                    toShow.Insert(0, address);
                    return;
                }
                log.Write("launcher", "One more window, for " + address);
            }
        }

        // The next address that needs a window, or null. A request is taken out of the mailbox only here, at
        // the moment it is shown: until then the copy that left it knows that nothing has happened yet.
        string NextToShow()
        {
            if (toShow.Count > 0)
            {
                string address = toShow[0];
                toShow.RemoveAt(0);
                return address;
            }
            while (true)
            {
                string request = mailbox.TakeFirst();
                if (request == null) return null;
                if (PdfOpener.IsRequest(request)) return service.Url + request;
                log.Write("launcher", "Something in the mailbox was not a request to show a PDF, and was left out.");
            }
        }

        void OpenWindow(string address)
        {
            // Kinds of window that were not needed the last time are put away before new ones are made.
            if (candidates != null) foreach (IAppWindow unused in candidates) unused.Dispose();
            candidates = new Queue<IAppWindow>(WindowFactory.Candidates(paths, settings, log));
            firstAddress = address;
            windowOpen = false;
            TryNextWindow();
        }

        void TryNextWindow()
        {
            IAppWindow candidate = candidates.Dequeue();
            window = candidate;
            candidate.Opened += delegate
            {
                log.Write("launcher", "Window: " + candidate.Kind + ".");
                CloseStarting();
                if (window != candidate || stopping) return;
                windowOpen = true;
                ShowWhatWaits();
            };
            candidate.Unavailable += delegate(string reason)
            {
                log.Write("launcher", "No " + candidate.Kind + ": " + reason);
                candidate.Dispose();
                if (!stopping) TryNextWindow();
            };
            candidate.Closed += delegate
            {
                if (window != candidate || stopping) return;
                log.Write("launcher", "The window was closed.");
                // Windows that were asked for in the very moment the last one was closed never came.
                toShow.InsertRange(0, candidate.Unshown());
                candidate.Dispose();
                window = null;
                windowOpen = false;
                ShowWhatWaits();
                if (window != null)
                {
                    wantedAgain = false;
                    log.Write("launcher", "A PDF was opened while the window was closing, so a new window was opened for it.");
                }
                else if (wantedAgain)
                {
                    wantedAgain = false;
                    log.Write("launcher", "MarkZeroPDF was started again while the window was closing. Opening a new window.");
                    OpenWindow(service.Url);
                }
                // Started with --no-window, the service keeps running until this launcher is told to stop.
                else if (!options.NoWindow) Stop(0);
            };
            candidate.Open(firstAddress);
        }

        // A later start of MarkZeroPDF asks the running copy to show itself.
        void ShowRequested()
        {
            if (stopping || failing) return;
            if (window != null)
            {
                // A window that the person closed a moment ago cannot come to the front. They want
                // MarkZeroPDF again, so a new window opens as soon as the old one has gone for good.
                if (!window.Activate()) wantedAgain = true;
            }
            else if (starting != null) starting.Activate();
            else if (serving && !openingFiles) OpenWindow(service.Url);
            // A copy that was started without a window is not ready yet. The window opens as soon as it is.
            else wantedEarly = true;
        }

        void ServiceEndedByItself()
        {
            if (stopping) return;
            Fail("MarkZeroPDF stopped unexpectedly.",
                 "The service that keeps your review records ended by itself. Everything that was saved is still there. Start MarkZeroPDF again to continue.");
        }

        void Fail(string heading, string explanation)
        {
            if (failing) return;
            failing = true;
            log.Write("launcher", heading + " " + explanation);
            // Copies that wait with a PDF to open leave quietly when they read this. One message is enough.
            mailbox.Failed = true;
            if (window != null)
            {
                window.Close();
                window.Dispose();
                window = null;
            }
            CloseStarting();
            if (options.NoWindow) Program.Say(options, heading + "\r\n" + explanation + "\r\nLog: " + log.FilePath, true);
            else using (FailureForm form = new FailureForm(heading, explanation, log.Tail(40), log.FilePath)) form.ShowDialog();
            Stop(1);
        }

        void CloseStarting()
        {
            if (starting == null) return;
            WaitingForm form = starting;
            starting = null;
            form.Close();
            form.Dispose();
        }

        // Close the window, stop the service if this launcher started it, and end.
        void Stop(int exitCode)
        {
            if (stopping) return;
            stopping = true;
            ExitCode = exitCode;
            ending.Set();
            showWait.Unregister(null);
            quitWait.Unregister(null);
            mailWait.Unregister(null);
            CloseStarting();
            if (window != null)
            {
                window.Close();
                window.Dispose();
                window = null;
            }
            // The address is taken back before the service stops: a later copy that reads it would only be
            // sent to a service that is no longer there.
            if (announcement != null)
            {
                using (MemoryMappedViewAccessor view = announcement.CreateViewAccessor()) view.Write(0, 0);
                announcement.Dispose();
            }
            service.Stop();
            showRequest.Dispose();
            quitRequest.Dispose();
            log.Write("launcher", "MarkZeroPDF has stopped.");
            ExitThread();
        }
    }
}
