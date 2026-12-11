// MarkZeroPDF Setup: installs, updates and removes MarkZeroPDF for one person, without administrator rights.
//
// The same program is built twice. With the app folder inside it is the Setup that people download. Without
// it, it is the small Uninstall.exe that an installation keeps.
using System;
using System.Diagnostics;
using System.IO;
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
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            SetupOptions options = SetupOptions.Parse(arguments);
            try
            {
                if (options.Error != null)
                {
                    Say(options, options.Error + "\r\n\r\n" + SetupOptions.Usage, true);
                    return SetupOptions.BadCommandLine;
                }
                if (options.Help)
                {
                    Say(options, SetupOptions.Usage, false);
                    return SetupOptions.Done;
                }
                if (options.FinishFor != 0) return FinishRemoving(options);
                DeleteLeftoverCopies();
                if (options.Uninstall || !SetupWork.CanInstall()) return Remove(options);
                return Install(options);
            }
            catch (Exception problem)
            {
                // The last line of defence: a plain message instead of the .NET fault window.
                Say(options, "Setup ran into a problem and has to close.\r\n\r\n" + problem.Message, true);
                return SetupOptions.Failed;
            }
        }

        // ---- installing ------------------------------------------------------------------------------------------

        static int Install(SetupOptions options)
        {
            if (!Environment.Is64BitOperatingSystem)
            {
                Say(options, "MarkZeroPDF needs 64-bit Windows 10 or Windows 11. This computer runs a 32-bit Windows.", true);
                return SetupOptions.Failed;
            }
            if (!options.Quiet)
            {
                using (InstallForm form = new InstallForm(options))
                {
                    Application.Run(form);
                    return form.ExitCode;
                }
            }
            // Without a window: the folder named on the command line, else where MarkZeroPDF is installed now, else the usual place.
            string folder = options.Folder ?? (options.NoRegister ? null : Installation.RegisteredFolder()) ?? Installation.DefaultFolder();
            string problem = SetupWork.FolderProblem(folder);
            if (problem != null)
            {
                Say(options, problem, true);
                return SetupOptions.Failed;
            }
            SetupWork.Plan plan = new SetupWork.Plan();
            plan.Folder = Installation.Normalize(folder);
            plan.StartMenuShortcut = !options.NoShortcuts;
            plan.DesktopShortcut = !options.NoShortcuts && !options.NoDesktop;
            plan.Register = !options.NoRegister;
            if (options.Update)
            {
                // Update now: the installation stays set up as it is, with the shortcuts it has and listed only if it was.
                plan.StartMenuShortcut = PointsInto(Installation.StartMenuShortcut(), plan.Folder);
                plan.DesktopShortcut = PointsInto(Installation.DesktopShortcut(), plan.Folder);
                plan.Register = Installation.SameFolder(Installation.RegisteredFolder(), plan.Folder);
            }
            string newer = SetupWork.NewerVersionInPlace(plan);
            if (newer != null && !options.Downgrade)
            {
                Say(options, "Version " + newer + " is installed, which is newer than this one (" + BuildInfo.Version + "). Add /downgrade to replace it anyway.", true);
                return SetupOptions.NewerInstalled;
            }
            if (options.Update && !CloseApp(plan))
            {
                Say(options, "MarkZeroPDF did not close, so it was not updated.", true);
                return SetupOptions.AppIsRunning;
            }
            if (SetupWork.RunningPrograms(plan).Count > 0)
            {
                Say(options, "MarkZeroPDF is running. Close it, then run Setup again.", true);
                return SetupOptions.AppIsRunning;
            }
            try
            {
                SetupWork.Install(plan, delegate(int percent) { });
            }
            catch (Exception failure)
            {
                if (!(failure is IOException || failure is UnauthorizedAccessException || failure is InvalidDataException)) throw;
                Say(options, "Setup could not finish: " + failure.Message, true);
                if (options.Update) StartApp(plan.Folder);      // whatever is in place opens again: nobody is left without the app
                return SetupOptions.Failed;
            }
            if (options.Update) StartApp(plan.Folder);
            return SetupOptions.Done;
        }

        // ---- Update now ------------------------------------------------------------------------------------------

        // Ask the MarkZeroPDF in this folder to close (MarkZeroPDF.exe --quit), then wait until none of its programs runs.
        static bool CloseApp(SetupWork.Plan plan)
        {
            if (SetupWork.RunningPrograms(plan).Count == 0) return true;
            string app = Path.Combine(plan.Folder, AppInfo.LauncherFile);
            if (File.Exists(app))
            {
                try
                {
                    ProcessStartInfo quit = new ProcessStartInfo(app, "--quit");
                    quit.UseShellExecute = false;
                    quit.CreateNoWindow = true;
                    using (Process asked = Process.Start(quit)) asked.WaitForExit(45000);
                }
                catch (System.ComponentModel.Win32Exception) { }
            }
            for (int waited = 0; waited < 90000; waited += 500)
            {
                if (SetupWork.RunningPrograms(plan).Count == 0) return true;
                Thread.Sleep(500);
            }
            return false;
        }

        static void StartApp(string folder)
        {
            string app = Path.Combine(folder, AppInfo.LauncherFile);
            if (!File.Exists(app)) return;
            try
            {
                ProcessStartInfo start = new ProcessStartInfo(app);
                start.UseShellExecute = true;
                start.WorkingDirectory = folder;
                using (Process.Start(start)) { }
            }
            catch (System.ComponentModel.Win32Exception) { }
        }

        static bool PointsInto(string shortcut, string folder)
        {
            if (!File.Exists(shortcut)) return false;
            string target = Shortcut.Target(shortcut);
            return target != null && Installation.IsInside(target, folder);
        }

        // ---- removing --------------------------------------------------------------------------------------------

        static int Remove(SetupOptions options)
        {
            // Which installation: the one named, else the one this program sits in, else the one Windows lists.
            string self = Path.GetFullPath(Application.ExecutablePath);
            string own = Path.GetDirectoryName(self);
            string folder = options.Folder ?? (Installation.InstalledFiles(own) != null ? own : Installation.RegisteredFolder());
            if (folder == null || !Path.IsPathRooted(folder) || !Directory.Exists(folder) || Installation.InstalledFiles(folder) == null)
            {
                Say(options, folder == null ? "MarkZeroPDF is not installed for you on this computer."
                                            : "There is no MarkZeroPDF installation in:\r\n" + folder, true);
                return SetupOptions.Failed;
            }
            folder = Installation.Normalize(folder);
            bool recordsToo = false;
            if (!options.Quiet)
            {
                using (UninstallForm form = new UninstallForm(folder, Installation.SameFolder(Installation.RegisteredFolder(), folder)))
                {
                    if (form.ShowDialog() != DialogResult.OK) return SetupOptions.Cancelled;
                    recordsToo = form.RecordsToo;
                }
            }
            // MarkZeroPDF is never closed for the person.
            while (Installation.RunningPrograms(folder).Count > 0)
            {
                if (options.Quiet)
                {
                    Say(options, "MarkZeroPDF is running. Close it, then remove it again.", true);
                    return SetupOptions.AppIsRunning;
                }
                if (MessageBox.Show("MarkZeroPDF is running. Close its window, then choose Retry.", "Remove " + AppInfo.Name,
                        MessageBoxButtons.RetryCancel, MessageBoxIcon.Information) != DialogResult.Retry)
                    return SetupOptions.Cancelled;
            }
            // A running program cannot delete its own file. When this is the installation's own uninstaller,
            // a copy in the Temp folder does the work and removes this file last.
            if (Installation.IsInside(self, folder)) return HandOverToCopy(self, folder, options.Quiet, recordsToo);
            string report;
            int result = RemoveNow(folder, null, recordsToo, out report);
            if (!options.Quiet || result != SetupOptions.Done) Say(options, report, result != SetupOptions.Done);
            return result;
        }

        // Do the removing and put into words how it went.
        static int RemoveNow(string folder, string later, bool recordsToo, out string report)
        {
            SetupWork.Removal removal;
            try
            {
                removal = SetupWork.Remove(folder, later, recordsToo);
            }
            catch (Exception problem)
            {
                if (!(problem is IOException || problem is UnauthorizedAccessException)) throw;
                report = "MarkZeroPDF could not be removed completely.\r\n\r\n" + problem.Message + "\r\n\r\nClose MarkZeroPDF if it is running, then try again.";
                return SetupOptions.Failed;
            }
            report = "MarkZeroPDF has been removed.";
            if (!removal.FolderIsClear) report += "\r\n\r\nIts folder was kept, because it holds files that Setup did not put there:\r\n" + folder;
            if (removal.RecordsDeleted) report += "\r\n\r\nYour review records and settings were deleted.";
            else if (Directory.Exists(AppInfo.UserFolder())) report += "\r\n\r\nYour review records were kept. They are in:\r\n" + AppInfo.UserFolder();
            return SetupOptions.Done;
        }

        // First step of removing from inside the installation: start the copy, and end when it reports back.
        static int HandOverToCopy(string self, string folder, bool quiet, bool recordsToo)
        {
            int id = Process.GetCurrentProcess().Id;
            string copy = Path.Combine(Path.GetTempPath(), AppInfo.Name + "-Uninstall-" + id + ".exe");
            File.Copy(self, copy, true);
            ProcessStartInfo start = new ProcessStartInfo(copy);
            start.Arguments = "/finish " + id + " /dir \"" + folder + "\"" + (quiet ? " /quiet" : "") + (recordsToo ? " /records" : "");
            start.WorkingDirectory = Path.GetTempPath();
            start.UseShellExecute = false;
            start.RedirectStandardOutput = true;
            start.CreateNoWindow = true;
            using (Process finishing = Process.Start(start))
            {
                // The copy writes one line when the program files are gone. Only this program's own file and
                // the then-empty folder are left for it to remove, which it does as soon as this program ends.
                string line = finishing.StandardOutput.ReadLine();
                int result;
                if (line != null && line.StartsWith("finished ", StringComparison.Ordinal) && Int32.TryParse(line.Substring(9), out result)) return result;
                return SetupOptions.Failed;
            }
        }

        // Second step, run by the copy in the Temp folder.
        static int FinishRemoving(SetupOptions options)
        {
            if (options.Folder == null) return SetupOptions.BadCommandLine;
            string folder = Installation.Normalize(options.Folder);
            string uninstaller = Path.Combine(folder, AppInfo.UninstallerFile);
            string report;
            int result = RemoveNow(folder, uninstaller, options.Records, out report);
            Console.Out.WriteLine("finished " + result);
            Console.Out.Flush();
            if (result == SetupOptions.Done)
            {
                // Wait for the uninstaller that started this copy to end, then remove its file and the empty folder.
                try
                {
                    using (Process first = Process.GetProcessById(options.FinishFor)) first.WaitForExit(30000);
                }
                catch (ArgumentException) { }                // it has ended already
                catch (InvalidOperationException) { }
                for (int attempt = 0; attempt < 50 && File.Exists(uninstaller); attempt++)
                {
                    try { Installation.DeleteFile(uninstaller); }
                    catch (IOException) { Thread.Sleep(200); }
                    catch (UnauthorizedAccessException) { Thread.Sleep(200); }
                }
                try { Installation.RemoveEmptyFolders(folder); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            if (!options.Quiet) Say(options, report, result != SetupOptions.Done);
            return result;
        }

        // Copies that earlier removals left in the Temp folder. A program cannot delete itself, so each copy stays
        // until the next time Setup runs.
        static void DeleteLeftoverCopies()
        {
            string self = Path.GetFullPath(Application.ExecutablePath);
            foreach (string copy in Directory.GetFiles(Path.GetTempPath(), AppInfo.Name + "-Uninstall-*.exe"))
            {
                if (String.Equals(Path.GetFullPath(copy), self, StringComparison.OrdinalIgnoreCase)) continue;
                try { File.Delete(copy); }
                catch (IOException) { }                      // still at work
                catch (UnauthorizedAccessException) { }
            }
        }

        // Tell the person something. With /quiet nothing is shown on screen: the text goes to standard output or
        // standard error, for the script that started Setup.
        static void Say(SetupOptions options, string text, bool problem)
        {
            try
            {
                TextWriter writer = problem ? Console.Error : Console.Out;
                writer.WriteLine(text);
                writer.Flush();
            }
            catch (IOException) { }
            if (!options.Quiet)
                MessageBox.Show(text, AppInfo.Name + " Setup", MessageBoxButtons.OK, problem ? MessageBoxIcon.Warning : MessageBoxIcon.Information);
        }
    }
}
