// What a copy of the launcher does when it was started with a PDF to open and finds MarkZeroPDF running
// already for the same records. This is the usual case when a person opens a PDF from Windows: MarkZeroPDF
// is open, and Windows starts MarkZeroPDF.exe once more with the file's name.
//
// This copy opens the PDF in the running service, leaves the address that shows it in the mailbox for the
// running copy (Mailbox.cs), waits until the running copy has taken it, and ends. The running copy shows
// the PDF in one more window; the windows that are open stay as they are.
//
// The running copy can be at any point of its life when this happens:
//   - still starting: there is no address yet, and this copy waits for it;
//   - closing: nothing answers at its address any more. This copy waits until the running copy has let go
//     of the records, takes its place, and starts MarkZeroPDF itself with the files it still has;
//   - unable to go on: it says so in the mailbox, and this copy leaves without a second message.
// Whichever it is, a file is given up only for a reason the person is told.
//
// With --no-window nothing is asked of the running copy, because nothing may appear on screen: the PDF is
// opened in the service, and its address is written out for the script or agent that started this copy.
using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    sealed class LaterStart : ApplicationContext
    {
        // A small PDF is handed over in about a second, and for that no "Opening" window is worth showing.
        const int MillisecondsUntilSeen = 1500;
        // How long the running copy gets to show a sign of life. Starting the service alone may take 90 seconds.
        const int SecondsWithoutAnswer = 200;

        readonly Options options;
        readonly AppPaths paths;
        readonly Mutex running;                  // held by the copy that runs MarkZeroPDF for these records
        readonly Mailbox mailbox;
        readonly List<string> files;
        readonly ManualResetEvent cancel = new ManualResetEvent(false);      // tells the worker thread to stop
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly DateTime began = DateTime.UtcNow;
        readonly Thread worker;
        WaitingForm waiting;
        bool ending;

        // What the worker thread and the main thread both use, always inside lock (gate).
        readonly object gate = new object();
        readonly List<string> left;                                  // the files the running copy has not taken yet
        readonly List<OpenedPdf> settled = new List<OpenedPdf>();    // what became of each file so far
        string doing;                // the name of the file being opened now
        string service;              // the running copy's address, as last read
        int ticket;                  // this copy's request in the mailbox; 0 when none is there
        string ticketFile;           // the file that request is for
        string stuck;                // why this copy cannot go on
        bool done;                   // every file has been dealt with

        // True when the running copy ended and this one has taken its place. Remaining then lists the files
        // that still have to be opened, and the launcher goes on as on any first start.
        public bool TookOver { get; private set; }
        public List<string> Remaining { get; private set; }
        public int ExitCode { get; private set; }

        public LaterStart(Options options, AppPaths paths, Mutex running, Mailbox mailbox, List<string> files)
        {
            this.options = options;
            this.paths = paths;
            this.running = running;
            this.mailbox = mailbox;
            this.files = files;
            left = new List<string>(files);
            Remaining = new List<string>();
            // The person has just started this copy, so it is the program that may say who comes to the front.
            if (!options.NoWindow) Native.LetOthersTakeTheFront();
            worker = new Thread(Work);
            worker.IsBackground = true;
            worker.Start();
            timer.Interval = 100;
            timer.Tick += delegate { Look(); };
            timer.Start();
        }

        // ---- the main thread: ten times a second ------------------------------------------------------------

        void Look()
        {
            if (ending) return;
            bool finished;
            string problem, name;
            lock (gate)
            {
                finished = done;
                problem = stuck;
                name = doing;
            }
            if (finished || problem != null)
            {
                Finish(problem);
                return;
            }
            if (mailbox.Failed)
            {
                // The running copy could not start, or its service ended, and it has told the person so.
                Note("MarkZeroPDF is not running: the copy that was starting it ran into a problem.");
                Leave(1);
                return;
            }
            // Only the thread that takes hold of the records can let go of them again, which is why this is
            // looked at here, on the main thread, and not where the files are opened.
            if (Program.Acquire(running, 0))
            {
                TakeOver();
                return;
            }
            if (options.NoWindow) return;
            if (waiting == null && name != null && (DateTime.UtcNow - began).TotalMilliseconds > MillisecondsUntilSeen)
            {
                waiting = new WaitingForm(WaitingForm.Opening(name));
                waiting.FormClosed += delegate { if (!ending) Leave(1); };      // the person gave up waiting
                waiting.Show();
            }
            else if (waiting != null && name != null) waiting.Say(WaitingForm.Opening(name));
        }

        // Every file has been dealt with, or this copy cannot go on. Say what there is to say, and end.
        void Finish(string problem)
        {
            ending = true;
            timer.Stop();
            List<OpenedPdf> all, failed = new List<OpenedPdf>();
            string address;
            lock (gate)
            {
                all = new List<OpenedPdf>(settled);
                address = service;
            }
            foreach (OpenedPdf one in all)
                if (one.Request == null) failed.Add(one);
            if (address != null)
            {
                // The service's address, as every start with --no-window or --url-file gives it. With --no-window
                // one more line follows for each file, in the order the files were given: the address that
                // shows it, or nothing when it could not be opened.
                string unwritten = Program.WriteAddress(options, address);
                if (unwritten != null && problem == null) problem = unwritten;
                if (options.NoWindow)
                {
                    try
                    {
                        foreach (OpenedPdf one in all) Console.Out.WriteLine(one.Request == null ? "" : address + one.Request);
                        Console.Out.Flush();
                    }
                    catch (IOException) { }
                }
            }
            if (failed.Count > 0) Program.Say(options, PdfOpener.Describe(failed), true, waiting);
            if (problem != null) Program.Say(options, problem, true, waiting);
            ExitCode = failed.Count > 0 || problem != null ? 1 : 0;
            CloseWaiting();
            ExitThread();
        }

        // The running copy has ended. This copy holds the records now and goes on as the one that runs
        // MarkZeroPDF, with every file the copy before it did not show.
        void TakeOver()
        {
            StopWorking();
            lock (gate) { Remaining = new List<string>(left); }
            CloseWaiting();
            if (Remaining.Count == 0)
            {
                // Everything was shown before the other copy ended. There is nothing to start MarkZeroPDF for.
                running.ReleaseMutex();
                ExitCode = 0;
            }
            else TookOver = true;
            ExitThread();
        }

        void Leave(int exitCode)
        {
            StopWorking();
            ExitCode = exitCode;
            CloseWaiting();
            ExitThread();
        }

        // Stop the worker thread and take back the request that the running copy has not taken.
        void StopWorking()
        {
            ending = true;
            timer.Stop();
            cancel.Set();
            worker.Join(15000);          // it looks at "cancel" many times a second
            lock (gate)
            {
                // A request that is no longer in the mailbox was taken, and that file is being shown.
                if (ticket != 0 && !mailbox.Withdraw(ticket)) left.Remove(ticketFile);
                ticket = 0;
            }
        }

        void CloseWaiting()
        {
            if (waiting == null) return;
            WaitingForm form = waiting;
            waiting = null;
            form.Close();
            form.Dispose();
        }

        // For whoever started this copy from a script. Nothing is shown: the person already has the message
        // of the running copy in front of them.
        static void Note(string text)
        {
            try
            {
                Console.Error.WriteLine(text);
                Console.Error.Flush();
            }
            catch (IOException) { }
        }

        // ---- the worker thread: opening the files, one after the other --------------------------------------

        void Work()
        {
            try
            {
                foreach (string file in files)
                {
                    lock (gate) { doing = PdfOpener.NameOf(file); }
                    OpenedPdf one = Settle(file);
                    if (one == null) return;         // told to stop, or stuck
                    lock (gate) { settled.Add(one); }
                }
                lock (gate) { done = true; }
            }
            catch (Exception problem)
            {
                // Whatever goes wrong on this thread, the person gets a message and not a crash.
                lock (gate) { stuck = "MarkZeroPDF ran into a problem while opening the file.\r\n\r\n" + problem.Message; }
            }
        }

        // Open one file in the running service and have the running copy show it. Returns what became of
        // the file, or null when this copy was told to stop or cannot go on.
        OpenedPdf Settle(string file)
        {
            DateTime lastSign = DateTime.UtcNow;
            while (!cancel.WaitOne(0))
            {
                if ((DateTime.UtcNow - lastSign).TotalSeconds > SecondsWithoutAnswer)
                {
                    lock (gate)
                    {
                        stuck = "MarkZeroPDF is running already, but it does not answer, so " + PdfOpener.NameOf(file) + " was not opened.\r\n\r\n" +
                                "Close MarkZeroPDF, then open the file again.";
                    }
                    return null;
                }
                string address = Program.AnnouncedAddress(paths);
                if (address == null)
                {
                    cancel.WaitOne(100);             // the running copy is still starting, or has just gone
                    continue;
                }
                OpenedPdf one = PdfOpener.Open(paths, address, file, cancel);
                if (one.Cancelled) return null;
                if (one.Request == null)
                {
                    // A service that answers has refused the file, and its reason is about the file. When
                    // nothing answers, the running copy is closing or has lost its service: what happens
                    // next is seen on the main thread, and until then this keeps trying.
                    if (Service.Healthy(new Uri(address).Port, 0))
                    {
                        lock (gate) { service = address; }
                        return one;
                    }
                    cancel.WaitOne(300);
                    continue;
                }
                lock (gate) { service = address; }
                if (options.NoWindow) return one;
                return HandOver(one.Request, file) ? one : null;
            }
            return null;
        }

        // Leave the request in the mailbox and stay until the running copy has taken it. False when this
        // copy was told to stop first.
        bool HandOver(string request, string file)
        {
            int posted;
            while ((posted = mailbox.Post(request)) == 0)
                if (cancel.WaitOne(250)) return false;       // full for the moment; the running copy empties it
            lock (gate)
            {
                ticket = posted;
                ticketFile = file;
            }
            Native.LetOthersTakeTheFront();
            while (mailbox.Holds(posted))
                if (cancel.WaitOne(50)) return false;        // the main thread takes the request back
            lock (gate)
            {
                ticket = 0;
                left.Remove(file);
            }
            return true;
        }
    }
}
