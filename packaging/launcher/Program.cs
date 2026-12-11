// MarkZeroPDF.exe: starts the MarkZeroPDF service from the folders beside it and shows it in a window.
//
// One copy runs for each set of review records. Starting MarkZeroPDF again brings the running window to the
// front instead of starting a second service on the same records. Starting it again with a PDF file, which
// is what Windows does when a person opens a PDF with MarkZeroPDF, has the running copy show that PDF in one
// more window (LaterStart.cs).
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    static class Program
    {
        [STAThread]
        static int Main(string[] arguments)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            // A fault on the main thread comes back to this method, which reports it, instead of the .NET fault window.
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            // What the launcher writes for a script or agent is UTF-8 on every computer, like what the service's
            // own commands write. Left to Windows it would be in the computer's own set of letters, and the
            // name of a file would lose every letter that set does not have.
            Console.SetOut(Utf8(Console.OpenStandardOutput()));
            Console.SetError(Utf8(Console.OpenStandardError()));

            Options options = Options.Parse(arguments);
            if (options.Error != null)
            {
                Say(options, options.Error + "\r\n\r\n" + Options.Usage, true);
                return 2;
            }
            if (options.Help)
            {
                Say(options, Options.Usage, false);
                return 0;
            }
            AppPaths paths;
            try
            {
                paths = AppPaths.Resolve(options);
            }
            catch (Exception problem)
            {
                if (!(problem is ArgumentException || problem is NotSupportedException || problem is IOException)) throw;
                Say(options, "The folder given with --data cannot be used: " + problem.Message, true);
                return 2;
            }
            if (!File.Exists(paths.Python) || !File.Exists(paths.Program))
            {
                Say(options, "MarkZeroPDF is not complete in this folder:\r\n" + paths.Home + "\r\n\r\n" +
                    "The folders \"runtime\" and \"app\" belong beside MarkZeroPDF.exe. If you opened it from inside a zip file, " +
                    "extract the whole zip first and start MarkZeroPDF from the extracted folder.", true);
                return 1;
            }
            // The files are named in full here, in the copy that was given them: a name like plans.pdf means
            // the file in the folder this copy was started in, and no other copy knows that folder.
            List<string> files = new List<string>();
            foreach (string file in options.Files) files.Add(FullPath(file));

            bool onlyCopy;
            using (Mutex running = new Mutex(true, paths.SharedName("running"), out onlyCopy))
            using (Mailbox mailbox = new Mailbox(paths))
            {
                int exitCode = 0;
                if (!onlyCopy && files.Count == 0) onlyCopy = TakeOverFromRunningCopy(running, options, paths, out exitCode);
                else if (!onlyCopy)
                {
                    // Another copy holds the records, and this one has PDFs for it to show.
                    LaterStart later = new LaterStart(options, paths, running, mailbox, files);
                    try
                    {
                        Application.Run(later);
                    }
                    catch (Exception problem)
                    {
                        Say(options, "MarkZeroPDF ran into a problem while opening the file.\r\n\r\n" + problem.Message, true);
                        return 1;
                    }
                    onlyCopy = later.TookOver;
                    exitCode = later.ExitCode;
                    files = later.Remaining;
                }
                if (!onlyCopy) return exitCode;
                try
                {
                    if (options.Quit) return 0;          // nothing was running
                    using (Log log = new Log(paths.LogFile))
                    {
                        log.Write("launcher", AppInfo.Name + " " + BuildInfo.Version + " starting from " + paths.Home);
                        try
                        {
                            Launcher launcher = new Launcher(options, paths, log, mailbox, files);
                            Application.Run(launcher);
                            return launcher.ExitCode;
                        }
                        catch (Exception problem)
                        {
                            // The last line of defence: say what happened and where the details are, then end.
                            // The service, if it was started, ends with this process.
                            log.Write("launcher", problem.ToString());
                            Say(options, "MarkZeroPDF ran into a problem and has to close.\r\n\r\n" + problem.Message + "\r\n\r\nLog: " + log.FilePath, true);
                            return 1;
                        }
                    }
                }
                finally
                {
                    running.ReleaseMutex();
                }
            }
        }

        // Standard output or standard error as a writer of UTF-8. When the launcher was started without one,
        // which is the usual case, what is written goes nowhere.
        static TextWriter Utf8(Stream stream)
        {
            StreamWriter writer = new StreamWriter(stream, new UTF8Encoding(false));
            writer.AutoFlush = true;
            return writer;
        }

        // A file's name with its whole path. A name that cannot be a file's is passed on as it is, and the
        // open command then says what is wrong with it.
        static string FullPath(string file)
        {
            try
            {
                return Path.GetFullPath(file);
            }
            catch (Exception problem)
            {
                if (!(problem is ArgumentException || problem is NotSupportedException || problem is IOException || problem is System.Security.SecurityException)) throw;
                return file;
            }
        }

        // Another copy holds the records. Ask it to show itself, or to stop when --quit was given.
        // Returns true when that copy turned out to be ending, so this one is now the only copy.
        static bool TakeOverFromRunningCopy(Mutex running, Options options, AppPaths paths, out int exitCode)
        {
            exitCode = 0;
            if (options.Quit)
            {
                Signal(paths.SharedName("quit"));
                if (Acquire(running, 30000)) return true;       // it has stopped; Main ends at once because of --quit
                Say(options, "MarkZeroPDF did not stop within 30 seconds.", true);
                exitCode = 1;
                return false;
            }
            // A start that asked for no window only wants the address. It must not make a window appear.
            if (!options.NoWindow)
            {
                Native.LetOthersTakeTheFront();
                Signal(paths.SharedName("show"));
            }
            // If the other copy was just closing, it is gone within moments and this start takes its place.
            if (Acquire(running, 3000)) return true;
            if (options.NoWindow || options.UrlFile != null)
            {
                string address = RunningAddress(paths, 60000);
                string problem = address == null ? "MarkZeroPDF is already running for these records, but its address could not be read."
                                                 : WriteAddress(options, address);
                if (problem != null)
                {
                    Say(options, problem, true);
                    exitCode = 1;
                }
            }
            return false;
        }

        // Take hold of the records if the copy that had them has let go. Only the thread that took hold can
        // let go again, so this is always called on the main thread.
        public static bool Acquire(Mutex mutex, int milliseconds)
        {
            try { return mutex.WaitOne(milliseconds); }
            catch (AbandonedMutexException) { return true; }     // the other copy ended without releasing it
        }

        static void Signal(string name)
        {
            try
            {
                using (EventWaitHandle request = EventWaitHandle.OpenExisting(name)) request.Set();
            }
            catch (WaitHandleCannotBeOpenedException) { }        // the other copy is not listening yet, or no longer
            catch (UnauthorizedAccessException) { }
        }

        // The address the running copy announced. It may still be starting, so this waits for it.
        static string RunningAddress(AppPaths paths, int milliseconds)
        {
            DateTime deadline = DateTime.UtcNow.AddMilliseconds(milliseconds);
            while (true)
            {
                string address = AnnouncedAddress(paths);
                if (address != null || DateTime.UtcNow > deadline) return address;
                Thread.Sleep(250);
            }
        }

        // The address the running copy has announced, or null when there is none at this moment.
        public static string AnnouncedAddress(AppPaths paths)
        {
            try
            {
                using (MemoryMappedFile shared = MemoryMappedFile.OpenExisting(paths.SharedName("address"), MemoryMappedFileRights.Read))
                using (MemoryMappedViewAccessor view = shared.CreateViewAccessor(0, 0, MemoryMappedFileAccess.Read))
                {
                    int length = view.ReadInt32(0);
                    if (length > 0 && length <= 1000)
                    {
                        byte[] address = new byte[length];
                        view.ReadArray(4, address, 0, length);
                        return Encoding.UTF8.GetString(address);
                    }
                }
            }
            catch (FileNotFoundException) { }
            catch (UnauthorizedAccessException) { }
            return null;
        }

        // Give the service's address to whoever started the launcher: on standard output when --no-window was
        // given, and in the file named with --url-file. Returns null, or what went wrong.
        public static string WriteAddress(Options options, string address)
        {
            try
            {
                if (options.NoWindow)
                {
                    Console.Out.WriteLine(address);
                    Console.Out.Flush();
                }
                if (options.UrlFile != null) File.WriteAllText(options.UrlFile, address + Environment.NewLine, new UTF8Encoding(false));
                return null;
            }
            catch (Exception problem)
            {
                if (!(problem is IOException || problem is UnauthorizedAccessException || problem is ArgumentException || problem is NotSupportedException)) throw;
                return "The address could not be written" + (options.UrlFile != null ? " to " + options.UrlFile : "") + ": " + problem.Message;
            }
        }

        // Tell the person something outside the app window. With --no-window nothing is ever shown on screen:
        // the text goes to standard output or standard error, for the script or agent that started the launcher.
        public static void Say(Options options, string text, bool problem)
        {
            Say(options, text, problem, null);
        }

        // The same, with the message in front of one of the launcher's own windows when one is open.
        public static void Say(Options options, string text, bool problem, IWin32Window over)
        {
            try
            {
                TextWriter writer = problem ? Console.Error : Console.Out;
                writer.WriteLine(text);
                writer.Flush();
            }
            catch (IOException) { }
            if (!options.NoWindow)
                MessageBox.Show(over, text, AppInfo.Name, MessageBoxButtons.OK, problem ? MessageBoxIcon.Warning : MessageBoxIcon.Information);
        }
    }
}
