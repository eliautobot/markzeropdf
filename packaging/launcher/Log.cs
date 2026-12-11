// The log file: what the service prints and what the launcher does. It never grows past about one megabyte:
// when full it becomes service.old.log, replacing the one before, and a new file is started.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace MarkZeroPDF
{
    sealed class Log : IDisposable
    {
        const long Limit = 1024 * 1024;
        const int Remembered = 200;

        readonly object gate = new object();
        readonly string file;
        readonly Queue<string> recent = new Queue<string>();
        StreamWriter writer;
        long size;

        public string FilePath { get { return file; } }

        public Log(string file)
        {
            this.file = file;
            Open();
        }

        // A log that cannot be written must never stop the app, so problems with the file end logging quietly.
        void Open()
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                FileStream stream = new FileStream(file, FileMode.Append, FileAccess.Write, FileShare.Read | FileShare.Delete);
                size = stream.Length;
                writer = new StreamWriter(stream, new UTF8Encoding(false));
                writer.AutoFlush = true;
            }
            catch (IOException) { writer = null; }
            catch (UnauthorizedAccessException) { writer = null; }
        }

        public void Write(string source, string text)
        {
            string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [" + source + "] " + text;
            lock (gate)
            {
                recent.Enqueue("[" + source + "] " + text);
                while (recent.Count > Remembered) recent.Dequeue();
                if (writer == null) return;
                try
                {
                    if (size > Limit) StartNewFile();
                    if (writer == null) return;
                    writer.WriteLine(line);
                    size += Encoding.UTF8.GetByteCount(line) + 2;
                }
                catch (IOException) { writer = null; }
            }
        }

        void StartNewFile()
        {
            writer.Dispose();
            writer = null;
            string old = Path.Combine(Path.GetDirectoryName(file), Path.GetFileNameWithoutExtension(file) + ".old" + Path.GetExtension(file));
            try
            {
                File.Delete(old);
                File.Move(file, old);
            }
            catch (IOException) { return; }
            catch (UnauthorizedAccessException) { return; }
            Open();
        }

        // The last lines written since this launcher started.
        public string Tail(int lines)
        {
            lock (gate)
            {
                string[] all = recent.ToArray();
                int first = Math.Max(0, all.Length - lines);
                return String.Join(Environment.NewLine, all, first, all.Length - first);
            }
        }

        public void Dispose()
        {
            lock (gate)
            {
                if (writer != null) writer.Dispose();
                writer = null;
            }
        }
    }
}
