// Opening a PDF on its own: outside any project, the way a PDF reader opens a file that Windows hands it.
//
// The launcher does not read the file itself. It runs the program's own "open" command with the private
// Python, the same command a person can type:
//     python qc.py open <file> --url <address of the service> --address
// The command hands the file to the running service and prints the address that shows it. When the file
// cannot be opened it prints the reason in plain words instead, and those words are what the person is shown.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

namespace MarkZeroPDF
{
    // What became of one file that was to be opened.
    sealed class OpenedPdf
    {
        public string File;         // the file, with its whole path
        public string Request;      // what to add to the service's address to see it, such as /?pdf=c3076c91e79a4328
        public string Problem;      // why it could not be opened, when Request is null
        public bool Cancelled;      // the launcher stopped waiting for it
    }

    static class PdfOpener
    {
        // The command itself gives the service three minutes. A little more is allowed here for reading a
        // large file from a slow disk; after that the command is ended.
        const int SecondsToOpen = 300;
        const int MostToRead = 256 * 1024;       // the command prints one line; nothing it says is this long
        const string RequestStart = "/?pdf=";

        // Open a file in the service that answers at an address such as http://127.0.0.1:8747. Takes as long
        // as the file is large, so it is called on a worker thread. Setting "cancel" ends it early.
        public static OpenedPdf Open(AppPaths paths, string service, string file, WaitHandle cancel)
        {
            OpenedPdf opened = new OpenedPdf();
            opened.File = file;
            // One file at a time, across all copies of the launcher. A person can select a dozen large plan
            // sets and open them in one go; Windows then starts a copy for each, and without taking turns
            // the service would have to hold all of the files in memory at the same moment.
            using (Mutex turn = new Mutex(false, paths.SharedName("opening")))
            {
                bool mine;
                try { mine = WaitHandle.WaitAny(new WaitHandle[] { cancel, turn }) == 1; }
                catch (AbandonedMutexException) { mine = true; }      // a copy was ended while it had the turn
                if (!mine)
                {
                    opened.Cancelled = true;
                    return opened;
                }
                try { Run(paths, service, file, cancel, opened); }
                finally { turn.ReleaseMutex(); }
            }
            return opened;
        }

        static void Run(AppPaths paths, string service, string file, WaitHandle cancel, OpenedPdf opened)
        {
            // The same Python, the same switches and the same surroundings as the service itself (Service.cs).
            Dictionary<string, string> environment = new Dictionary<string, string>();
            environment["MARKZERO_DATA"] = paths.Records;
            environment["MARKZERO_PORT"] = new Uri(service).Port.ToString();
            string arguments = "-I -B " + Native.Quote(paths.Program) + " open " + Native.Quote(file) + " --url " + service + " --address";
            IntPtr job = IntPtr.Zero;
            Native.Started command = null;
            try
            {
                try
                {
                    job = Native.CreateKillOnCloseJob();
                    command = Native.StartInJob(job, paths.Python, arguments, paths.ProgramFolder, environment, true);
                }
                catch (Win32Exception problem)
                {
                    opened.Problem = "Windows could not start " + paths.Python + ": " + problem.Message;
                    return;
                }
                Reader printed = new Reader(command.Output), complaints = new Reader(command.Errors);
                DateTime deadline = DateTime.UtcNow.AddSeconds(SecondsToOpen);
                bool ended;
                while (!(ended = command.HasExited(100)) && DateTime.UtcNow < deadline)
                {
                    if (!cancel.WaitOne(0)) continue;
                    opened.Cancelled = true;
                    break;
                }
                if (!ended)
                {
                    Native.TerminateJobObject(job, 1);
                    command.HasExited(5000);
                }
                string output = printed.Text(), errors = complaints.Text();
                if (opened.Cancelled) return;
                if (!ended)
                {
                    opened.Problem = "Opening it took longer than " + (SecondsToOpen / 60) + " minutes, so MarkZeroPDF stopped trying.";
                    return;
                }
                int code = command.ExitCode();
                if (code == 0)
                {
                    foreach (string line in output.Split('\n'))
                    {
                        string address = line.Trim();
                        if (!address.StartsWith(service, StringComparison.Ordinal) || !IsRequest(address.Substring(service.Length))) continue;
                        opened.Request = address.Substring(service.Length);
                        return;
                    }
                    opened.Problem = "The program opened the file but did not say where it is shown.";
                    return;
                }
                opened.Problem = errors.Length > 0 ? LastPart(errors, 800) : "The program ended with code " + code + " without saying why.";
            }
            finally
            {
                if (command != null) command.Dispose();
                if (job != IntPtr.Zero) Native.CloseHandle(job);
            }
        }

        // Whether a text is what the open command prints after the service's address: /?pdf= and the PDF's
        // ID, written the way addresses are. Checked again by the copy that shows the window, because the
        // text reaches it through memory that other programs of this person could write to (Mailbox.cs),
        // and it ends up on a browser's command line.
        public static bool IsRequest(string text)
        {
            if (text == null || text.Length <= RequestStart.Length || text.Length > 300) return false;
            if (!text.StartsWith(RequestStart, StringComparison.Ordinal)) return false;
            for (int index = RequestStart.Length; index < text.Length; index++)
            {
                char character = text[index];
                bool plain = (character >= 'A' && character <= 'Z') || (character >= 'a' && character <= 'z') || (character >= '0' && character <= '9');
                if (!plain && "-._~%".IndexOf(character) < 0) return false;
            }
            return true;
        }

        // A file's own name, without its folder, for telling the person which file is meant.
        public static string NameOf(string file)
        {
            try
            {
                string name = Path.GetFileName(file);
                return String.IsNullOrEmpty(name) ? file : name;
            }
            catch (ArgumentException) { return file; }       // a name with characters no file can have
        }

        // The message for the person when files could not be opened: each file, and under it the reason the
        // program gave.
        public static string Describe(List<OpenedPdf> failed)
        {
            StringBuilder text = new StringBuilder();
            text.Append(failed.Count == 1 ? "MarkZeroPDF could not open this file:" : "MarkZeroPDF could not open these files:");
            foreach (OpenedPdf one in failed)
            {
                if (failed.Count > 1) text.Append("\r\n");
                text.Append("\r\n").Append(one.File).Append("\r\n");
                if (failed.Count == 1) text.Append("\r\n");
                text.Append(one.Problem);
            }
            return text.ToString();
        }

        // The end of a long text. An error the program did not expect comes with many lines of detail, and the
        // last lines are the ones that say what happened.
        static string LastPart(string text, int most)
        {
            return text.Length <= most ? text : "…" + text.Substring(text.Length - most);
        }

        // Reads everything a program writes to one of its outputs, on a thread of its own, so that the
        // program is never held up by output nobody takes.
        sealed class Reader
        {
            readonly MemoryStream bytes = new MemoryStream();
            readonly Thread thread;

            public Reader(IntPtr pipe)
            {
                thread = new Thread(delegate()
                {
                    try
                    {
                        using (FileStream stream = new FileStream(new SafeFileHandle(pipe, true), FileAccess.Read, 4096, false))
                        {
                            byte[] buffer = new byte[4096];
                            int read;
                            while ((read = stream.Read(buffer, 0, buffer.Length)) > 0)
                                lock (bytes) { if (bytes.Length < MostToRead) bytes.Write(buffer, 0, read); }
                        }
                    }
                    catch (IOException) { }      // the pipe closes when the program ends
                });
                thread.IsBackground = true;
                thread.Start();
            }

            // What was written, once the program has ended. The program writes UTF-8.
            public string Text()
            {
                thread.Join(3000);
                byte[] all;
                lock (bytes) { all = bytes.ToArray(); }
                try { return new UTF8Encoding(false, true).GetString(all).Trim(); }
                catch (ArgumentException) { return Encoding.Default.GetString(all).Trim(); }
            }
        }
    }
}
