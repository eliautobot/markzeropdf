// The MarkZeroPDF service: the Python program that keeps the review records and answers the app window.
//
// The launcher starts it without a console, inside a job, so the service can never outlive the launcher. What the
// service prints goes to the log. A service that was already running when the launcher started is used as it
// is and is never stopped from here.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

namespace MarkZeroPDF
{
    enum ServiceState { Serving, AlreadyRunning, Failed }

    sealed class Service
    {
        const string HealthName = "markzeropdf";     // what the service calls itself at /health
        const int SecondsToStart = 90;

        readonly AppPaths paths;
        readonly Log log;
        readonly object gate = new object();
        IntPtr job = IntPtr.Zero;
        Native.Started process;
        Thread watcher;
        bool stopping;

        public string Url { get; private set; }             // where the service answers
        public string Failure { get; private set; }         // why it did not start, in words for the person
        public Action Ended;                                // called when a service started here ends by itself

        public Service(AppPaths paths, Log log)
        {
            this.paths = paths;
            this.log = log;
        }

        // Whether this launcher started the service that is answering, and so is the one to stop it.
        public bool Owned { get { return process != null; } }

        public int ProcessId { get { return process != null ? process.ProcessId : 0; } }

        public static string Address(int port)
        {
            return "http://127.0.0.1:" + port;
        }

        // Start the service on a port and wait until it answers.
        //   Serving:        this launcher started it.
        //   AlreadyRunning: the same program with the same records was serving on that port already.
        //   Failed:         Failure says why. The port may be in use by something else; see PortIsFree.
        public ServiceState Start(int port)
        {
            Url = null;
            Failure = null;
            Dictionary<string, string> environment = new Dictionary<string, string>();
            environment["MARKZERO_DATA"] = paths.Records;
            environment["MARKZERO_PORT"] = port.ToString();
            // -I: use nothing from this computer's Python settings or folders. -B: write nothing into the program folder.
            string arguments = "-I -B " + Native.Quote(paths.Program) + " serve --port " + port;
            log.Write("launcher", "Starting the service on port " + port + ". Records: " + paths.Records);

            string announced = null;
            List<string> complaints = new List<string>();
            Native.Started started;
            Thread output, errors;
            try
            {
                job = Native.CreateKillOnCloseJob();
                started = Native.StartInJob(job, paths.Python, arguments, paths.ProgramFolder, environment, true);
            }
            catch (Win32Exception problem)
            {
                Release(null);
                Failure = "Windows could not start " + paths.Python + ": " + problem.Message;
                log.Write("launcher", Failure);
                return ServiceState.Failed;
            }
            // The service prints its address on its output once it is serving. Its error output explains a failure.
            output = Follow(started.Output, Encoding.UTF8, "service", delegate(string line)
            {
                if (line.StartsWith("http://127.0.0.1:", StringComparison.Ordinal)) lock (gate) { announced = line.Trim(); }
            });
            errors = Follow(started.Errors, Encoding.Default, "service error", delegate(string line)
            {
                lock (gate) { if (complaints.Count < 40) complaints.Add(line); }
            });

            DateTime deadline = DateTime.UtcNow.AddSeconds(SecondsToStart);
            while (true)
            {
                bool exited = started.HasExited(100);
                bool serving;
                lock (gate) { serving = announced != null; }
                if (serving && !exited)
                {
                    if (Healthy(port, 15000))
                    {
                        process = started;
                        Url = Address(port);
                        log.Write("launcher", "The service is running at " + Url + " (process " + started.ProcessId + ").");
                        Watch();
                        return ServiceState.Serving;
                    }
                    Failure = "The service started but did not answer at " + Address(port) + ".";
                    break;
                }
                if (exited)
                {
                    output.Join(3000);
                    errors.Join(3000);
                    int code = started.ExitCode();
                    // The program ends at once with code 0 when the same program is already serving these records there.
                    if (code == 0 && Healthy(port, 3000))
                    {
                        Release(started);
                        Url = Address(port);
                        log.Write("launcher", "MarkZeroPDF was already running at " + Url + ". Using that copy.");
                        return ServiceState.AlreadyRunning;
                    }
                    lock (gate) { Failure = String.Join(Environment.NewLine, complaints.ToArray()).Trim(); }
                    if (Failure.Length == 0) Failure = "The service ended at once (code " + code + ") without saying why.";
                    break;
                }
                if (DateTime.UtcNow > deadline)
                {
                    Failure = "The service did not start within " + SecondsToStart + " seconds.";
                    break;
                }
            }
            Native.TerminateJobObject(job, 1);
            started.HasExited(5000);
            Release(started);
            log.Write("launcher", "The service did not start: " + Failure);
            return ServiceState.Failed;
        }

        // Stop the service, if this launcher started it.
        public void Stop()
        {
            lock (gate) { stopping = true; }
            if (process == null) return;
            log.Write("launcher", "Stopping the service (process " + process.ProcessId + ").");
            Native.TerminateJobObject(job, 0);
            process.HasExited(10000);
            if (watcher != null) watcher.Join(3000);
            Native.Started ended = process;
            process = null;
            Release(ended);
        }

        void Release(Native.Started started)
        {
            if (started != null) started.Dispose();
            if (job != IntPtr.Zero) Native.CloseHandle(job);
            job = IntPtr.Zero;
        }

        // Tell the launcher when the service ends although nobody asked it to.
        void Watch()
        {
            IntPtr handle = process.Process;
            watcher = new Thread(delegate()
            {
                Native.WaitForSingleObject(handle, Native.INFINITE);
                bool unexpected;
                lock (gate) { unexpected = !stopping; }
                if (!unexpected) return;
                log.Write("launcher", "The service ended by itself.");
                Action ended = Ended;
                if (ended != null) ended();
            });
            watcher.IsBackground = true;
            watcher.Start();
        }

        // Copy what the service writes to one of its outputs into the log, line by line.
        Thread Follow(IntPtr pipe, Encoding encoding, string source, Action<string> each)
        {
            Thread thread = new Thread(delegate()
            {
                try
                {
                    using (FileStream stream = new FileStream(new SafeFileHandle(pipe, true), FileAccess.Read, 4096, false))
                    using (StreamReader reader = new StreamReader(stream, encoding))
                    {
                        string line;
                        while ((line = reader.ReadLine()) != null)
                        {
                            log.Write(source, line);
                            each(line);
                        }
                    }
                }
                catch (IOException) { }      // the pipe closes when the service ends
            });
            thread.IsBackground = true;
            thread.Start();
            return thread;
        }

        // Whether a MarkZeroPDF service answers on this port of this computer.
        public static bool Healthy(int port, int waitMilliseconds)
        {
            DateTime deadline = DateTime.UtcNow.AddMilliseconds(waitMilliseconds);
            while (true)
            {
                try
                {
                    HttpWebRequest request = (HttpWebRequest)WebRequest.Create(Address(port) + "/health");
                    request.Proxy = null;                  // this computer, never through a proxy
                    request.Timeout = 3000;
                    request.ReadWriteTimeout = 3000;
                    request.KeepAlive = false;
                    request.AllowAutoRedirect = false;
                    using (WebResponse response = request.GetResponse())
                    using (StreamReader reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                    {
                        char[] text = new char[4096];      // the real answer is a few dozen characters
                        int length = reader.ReadBlock(text, 0, text.Length);
                        Dictionary<string, object> answer = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(new string(text, 0, length));
                        object name;
                        return answer != null && answer.TryGetValue("service", out name) && HealthName.Equals(name as string);
                    }
                }
                catch (WebException) { }
                catch (IOException) { }
                catch (ArgumentException) { return false; }            // something answered, but not with JSON
                catch (InvalidOperationException) { return false; }
                if (DateTime.UtcNow > deadline) return false;
                Thread.Sleep(200);
            }
        }

        // Whether a program could start listening on this port now, the same way the service does.
        public static bool PortIsFree(int port)
        {
            Socket socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            try
            {
                socket.ExclusiveAddressUse = true;
                socket.Bind(new IPEndPoint(IPAddress.Loopback, port));
                return true;
            }
            catch (SocketException)
            {
                return false;
            }
            finally
            {
                socket.Close();
            }
        }

        // The first free port counting up from a starting number. Zero when a thousand in a row are taken.
        public static int FirstFreePort(int from)
        {
            for (int port = from; port < from + 1000 && port <= 65535; port++)
                if (PortIsFree(port)) return port;
            return 0;
        }
    }
}
