// The Windows functions the launcher calls directly, and small helpers around them.
//
// .NET's own Process class cannot do two things the launcher needs: put a new process into a "job" before it
// runs its first instruction, and hand it exactly three handles and no others. So processes are started here.
using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace MarkZeroPDF
{
    static class Native
    {
        // ---- kernel32: processes, pipes and jobs -------------------------------------------------------------

        [StructLayout(LayoutKind.Sequential)]
        struct SECURITY_ATTRIBUTES
        {
            public int nLength;
            public IntPtr lpSecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)] public bool bInheritHandle;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct STARTUPINFO
        {
            public int cb;
            public IntPtr lpReserved, lpDesktop, lpTitle;
            public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
            public short wShowWindow, cbReserved2;
            public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct STARTUPINFOEX
        {
            public STARTUPINFO StartupInfo;
            public IntPtr lpAttributeList;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct PROCESS_INFORMATION
        {
            public IntPtr hProcess, hThread;
            public int dwProcessId, dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct IO_COUNTERS
        {
            public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount, ReadTransferCount, WriteTransferCount, OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        const int JobObjectBasicProcessIdList = 3;
        const int JobObjectExtendedLimitInformation = 9;
        const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;
        // A process may leave the job only when it is started with CREATE_BREAKAWAY_FROM_JOB: the new Setup that "Update now"
        // starts must outlive the app it replaces. Every other process of the job still ends with it.
        const uint JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x800;
        const int HANDLE_FLAG_INHERIT = 1;
        const int STARTF_USESTDHANDLES = 0x100;
        const uint CREATE_SUSPENDED = 0x4, CREATE_UNICODE_ENVIRONMENT = 0x400, EXTENDED_STARTUPINFO_PRESENT = 0x80000, CREATE_NO_WINDOW = 0x8000000;
        const uint GENERIC_READ = 0x80000000, FILE_SHARE_READ = 1, FILE_SHARE_WRITE = 2, OPEN_EXISTING = 3;
        const int PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x20002;
        const int ERROR_MORE_DATA = 234;
        static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);
        public const uint WAIT_OBJECT_0 = 0, WAIT_TIMEOUT = 258, INFINITE = 0xFFFFFFFF;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CreatePipe(out IntPtr readEnd, out IntPtr writeEnd, ref SECURITY_ATTRIBUTES attributes, int size);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetHandleInformation(IntPtr handle, int mask, int flags);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateFileW(string name, uint access, uint share, ref SECURITY_ATTRIBUTES attributes, uint creation, uint flags, IntPtr template);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateProcessW(string application, StringBuilder commandLine, IntPtr processAttributes, IntPtr threadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool inheritHandles, uint flags, IntPtr environment, string folder,
            ref STARTUPINFOEX startup, out PROCESS_INFORMATION information);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr attribute, IntPtr value, IntPtr size, IntPtr previous, IntPtr returned);

        [DllImport("kernel32.dll")]
        static extern void DeleteProcThreadAttributeList(IntPtr list);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateJobObjectW(IntPtr attributes, string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetInformationJobObject(IntPtr job, int kind, ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION information, int size);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool QueryInformationJobObject(IntPtr job, int kind, IntPtr information, int size, out int returned);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool TerminateJobObject(IntPtr job, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool TerminateProcess(IntPtr process, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern uint ResumeThread(IntPtr thread);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CloseHandle(IntPtr handle);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, int processId);

        const uint PROCESS_TERMINATE = 0x1, SYNCHRONIZE = 0x100000;

        // Open a running process, to learn when it ends and to be able to end it. As long as this is open,
        // Windows gives the process's id to no other process. Zero when the process cannot be opened, which
        // for a process of the same person means it has ended. Give the result to CloseHandle when done.
        public static IntPtr Follow(int processId)
        {
            return OpenProcess(SYNCHRONIZE | PROCESS_TERMINATE, false, processId);
        }

        public static bool HasEnded(IntPtr process)
        {
            return WaitForSingleObject(process, 0) == WAIT_OBJECT_0;
        }

        // End one process. What it started is not touched.
        public static void End(IntPtr process)
        {
            TerminateProcess(process, 0);
        }

        // A job that ends every process in it when its last handle closes. The launcher holds the only handle,
        // so whatever happens to the launcher, the processes it started do not stay behind.
        public static IntPtr CreateKillOnCloseJob()
        {
            IntPtr job = CreateJobObjectW(IntPtr.Zero, null);
            if (job == IntPtr.Zero) throw new Win32Exception();
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref limits, Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION))))
            {
                int error = Marshal.GetLastWin32Error();
                CloseHandle(job);
                throw new Win32Exception(error);
            }
            return job;
        }

        // Let go of a job without ending the processes in it. False when Windows would not change the job, in
        // which case its processes end after all.
        public static bool ReleaseJob(IntPtr job)
        {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION noLimits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            bool released = SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref noLimits, Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION)));
            CloseHandle(job);
            return released;
        }

        // The ids of the processes that are in a job right now.
        public static List<int> JobProcesses(IntPtr job)
        {
            int room = 256;
            while (true)
            {
                int size = 8 + IntPtr.Size * room;
                IntPtr buffer = Marshal.AllocHGlobal(size);
                try
                {
                    int returned;
                    if (QueryInformationJobObject(job, JobObjectBasicProcessIdList, buffer, size, out returned))
                    {
                        List<int> ids = new List<int>();
                        int listed = Marshal.ReadInt32(buffer, 4);
                        for (int index = 0; index < listed; index++)
                            ids.Add((int)Marshal.ReadIntPtr(buffer, 8 + IntPtr.Size * index).ToInt64());
                        return ids;
                    }
                    int error = Marshal.GetLastWin32Error();
                    if (error != ERROR_MORE_DATA) throw new Win32Exception(error);
                    room = Marshal.ReadInt32(buffer, 0) + 64;      // the first number is how many there are
                }
                finally
                {
                    Marshal.FreeHGlobal(buffer);
                }
            }
        }

        // A process started by StartInJob. Close it when done.
        public sealed class Started : IDisposable
        {
            public IntPtr Process;
            public int ProcessId;
            public IntPtr Output = IntPtr.Zero;      // read ends of the pipes, when output is captured
            public IntPtr Errors = IntPtr.Zero;

            public bool HasExited(uint waitMilliseconds)
            {
                return WaitForSingleObject(Process, waitMilliseconds) == WAIT_OBJECT_0;
            }

            public int ExitCode()
            {
                uint code;
                return GetExitCodeProcess(Process, out code) ? unchecked((int)code) : -1;
            }

            public void Dispose()
            {
                if (Process != IntPtr.Zero) CloseHandle(Process);
                Process = IntPtr.Zero;
            }
        }

        // Start a program inside a job. With captureOutput the program gets pipes for what it prints and an empty
        // input, and inherits nothing else. Without it the program inherits no handles at all.
        public static Started StartInJob(IntPtr job, string program, string arguments, string folder, IDictionary<string, string> extraEnvironment, bool captureOutput)
        {
            SECURITY_ATTRIBUTES inheritable = new SECURITY_ATTRIBUTES();
            inheritable.nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES));
            inheritable.bInheritHandle = true;
            IntPtr input = IntPtr.Zero, outputRead = IntPtr.Zero, outputWrite = IntPtr.Zero, errorsRead = IntPtr.Zero, errorsWrite = IntPtr.Zero;
            IntPtr attributeList = IntPtr.Zero, handleList = IntPtr.Zero, environment = IntPtr.Zero;
            bool listReady = false;
            PROCESS_INFORMATION information = new PROCESS_INFORMATION();
            bool started = false;
            try
            {
                STARTUPINFOEX startup = new STARTUPINFOEX();
                startup.StartupInfo.cb = Marshal.SizeOf(captureOutput ? typeof(STARTUPINFOEX) : typeof(STARTUPINFO));
                if (captureOutput)
                {
                    if (!CreatePipe(out outputRead, out outputWrite, ref inheritable, 0)) throw new Win32Exception();
                    if (!CreatePipe(out errorsRead, out errorsWrite, ref inheritable, 0)) throw new Win32Exception();
                    // Only the writing ends go to the new process.
                    if (!SetHandleInformation(outputRead, HANDLE_FLAG_INHERIT, 0) || !SetHandleInformation(errorsRead, HANDLE_FLAG_INHERIT, 0))
                        throw new Win32Exception();
                    input = CreateFileW("NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, ref inheritable, OPEN_EXISTING, 0, IntPtr.Zero);
                    if (input == INVALID_HANDLE_VALUE) { input = IntPtr.Zero; throw new Win32Exception(); }
                    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
                    startup.StartupInfo.hStdInput = input;
                    startup.StartupInfo.hStdOutput = outputWrite;
                    startup.StartupInfo.hStdError = errorsWrite;

                    // Name the three handles, so that no other inheritable handle of the launcher leaks into the program.
                    IntPtr size = IntPtr.Zero;
                    InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
                    attributeList = Marshal.AllocHGlobal(size);
                    if (!InitializeProcThreadAttributeList(attributeList, 1, 0, ref size)) throw new Win32Exception();
                    listReady = true;
                    handleList = Marshal.AllocHGlobal(IntPtr.Size * 3);
                    Marshal.WriteIntPtr(handleList, 0, input);
                    Marshal.WriteIntPtr(handleList, IntPtr.Size, outputWrite);
                    Marshal.WriteIntPtr(handleList, IntPtr.Size * 2, errorsWrite);
                    if (!UpdateProcThreadAttribute(attributeList, 0, (IntPtr)PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handleList, (IntPtr)(IntPtr.Size * 3), IntPtr.Zero, IntPtr.Zero))
                        throw new Win32Exception();
                    startup.lpAttributeList = attributeList;
                }
                environment = Marshal.StringToHGlobalUni(EnvironmentBlock(extraEnvironment));
                StringBuilder commandLine = new StringBuilder(Quote(program) + (String.IsNullOrEmpty(arguments) ? "" : " " + arguments));
                uint flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | (captureOutput ? EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW : 0);
                if (!CreateProcessW(program, commandLine, IntPtr.Zero, IntPtr.Zero, captureOutput, flags, environment, folder, ref startup, out information))
                    throw new Win32Exception();
                started = true;
                // The process is not running yet. It joins the job first, so everything it starts is in the job too.
                if (!AssignProcessToJobObject(job, information.hProcess)) throw new Win32Exception();
                if (ResumeThread(information.hThread) == 0xFFFFFFFF) throw new Win32Exception();
                Started result = new Started();
                result.Process = information.hProcess;
                result.ProcessId = information.dwProcessId;
                result.Output = outputRead;
                result.Errors = errorsRead;
                outputRead = errorsRead = IntPtr.Zero;      // the caller owns these now
                information.hProcess = IntPtr.Zero;
                return result;
            }
            catch
            {
                if (started && information.hProcess != IntPtr.Zero) TerminateProcess(information.hProcess, 1);
                throw;
            }
            finally
            {
                if (information.hThread != IntPtr.Zero) CloseHandle(information.hThread);
                if (information.hProcess != IntPtr.Zero) CloseHandle(information.hProcess);
                foreach (IntPtr handle in new IntPtr[] { input, outputWrite, errorsWrite, outputRead, errorsRead })
                    if (handle != IntPtr.Zero) CloseHandle(handle);
                if (listReady) DeleteProcThreadAttributeList(attributeList);
                if (attributeList != IntPtr.Zero) Marshal.FreeHGlobal(attributeList);
                if (handleList != IntPtr.Zero) Marshal.FreeHGlobal(handleList);
                if (environment != IntPtr.Zero) Marshal.FreeHGlobal(environment);
            }
        }

        // This process's environment with a few values set or replaced, in the form CreateProcess wants:
        // name=value entries in alphabetical order, each ended by a zero character, and one more zero at the end.
        static string EnvironmentBlock(IDictionary<string, string> extra)
        {
            SortedDictionary<string, string> values = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (DictionaryEntry entry in Environment.GetEnvironmentVariables())
                values[(string)entry.Key] = (string)entry.Value;
            if (extra != null)
                foreach (KeyValuePair<string, string> entry in extra)
                    values[entry.Key] = entry.Value;
            StringBuilder block = new StringBuilder();
            foreach (KeyValuePair<string, string> entry in values)
                block.Append(entry.Key).Append('=').Append(entry.Value).Append('\0');
            block.Append('\0');
            return block.ToString();
        }

        // One command-line argument, quoted the way Windows programs read it back.
        public static string Quote(string argument)
        {
            if (argument.Length > 0 && argument.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return argument;
            StringBuilder quoted = new StringBuilder("\"");
            int backslashes = 0;
            foreach (char character in argument)
            {
                if (character == '\\') { backslashes++; continue; }
                if (character == '"') quoted.Append('\\', backslashes * 2 + 1);
                else quoted.Append('\\', backslashes);
                backslashes = 0;
                quoted.Append(character);
            }
            quoted.Append('\\', backslashes * 2).Append('"');
            return quoted.ToString();
        }

        // ---- user32: finding and addressing windows -----------------------------------------------------------

        delegate bool EnumWindowsCallback(IntPtr window, IntPtr parameter);

        const int GW_OWNER = 4, GWL_EXSTYLE = -20, SW_RESTORE = 9;
        const long WS_EX_TOOLWINDOW = 0x80;
        const uint WM_CLOSE = 0x10;
        const int ASFW_ANY = -1;

        [DllImport("user32.dll")]
        static extern bool EnumWindows(EnumWindowsCallback callback, IntPtr parameter);

        [DllImport("user32.dll")]
        static extern int GetWindowThreadProcessId(IntPtr window, out int processId);

        [DllImport("user32.dll")]
        static extern bool IsWindowVisible(IntPtr window);

        [DllImport("user32.dll")]
        static extern IntPtr GetWindow(IntPtr window, int relation);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
        static extern IntPtr GetWindowLongPtr(IntPtr window, int index);

        [DllImport("user32.dll")]
        static extern bool IsIconic(IntPtr window);

        [DllImport("user32.dll")]
        static extern bool ShowWindow(IntPtr window, int command);

        [DllImport("user32.dll")]
        static extern bool SetForegroundWindow(IntPtr window);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern bool PostMessageW(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        static extern bool AllowSetForegroundWindow(int processId);

        // The windows a person can see and switch to that belong to any of the given processes.
        public static List<IntPtr> MainWindows(ICollection<int> processIds)
        {
            List<IntPtr> found = new List<IntPtr>();
            EnumWindowsCallback each = delegate(IntPtr window, IntPtr unused)
            {
                int owner;
                GetWindowThreadProcessId(window, out owner);
                if (processIds.Contains(owner) && IsWindowVisible(window) && GetWindow(window, GW_OWNER) == IntPtr.Zero
                    && (GetWindowLongPtr(window, GWL_EXSTYLE).ToInt64() & WS_EX_TOOLWINDOW) == 0)
                    found.Add(window);
                return true;
            };
            EnumWindows(each, IntPtr.Zero);
            GC.KeepAlive(each);
            return found;
        }

        // The id of the process a window belongs to.
        public static int ProcessOf(IntPtr window)
        {
            int owner;
            GetWindowThreadProcessId(window, out owner);
            return owner;
        }

        public static void BringToFront(IntPtr window)
        {
            if (IsIconic(window)) ShowWindow(window, SW_RESTORE);
            SetForegroundWindow(window);
        }

        // Ask a window to close, the same as clicking its X.
        public static void AskToClose(IntPtr window)
        {
            PostMessageW(window, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
        }

        // Windows lets a program bring a window to the front only when the program the person is using allows it.
        // A second start of the launcher is that program, and gives the permission to the copy already running.
        public static void LetOthersTakeTheFront()
        {
            AllowSetForegroundWindow(ASFW_ANY);
        }
    }
}
