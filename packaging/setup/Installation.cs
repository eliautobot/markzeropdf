// What Setup knows about a MarkZeroPDF installation: its folder, its list of files, its entry in Windows'
// list of installed apps, its shortcuts, and whether it is in use right now.
//
// Setup only ever deletes files it put there itself. Every installation carries a list of its own files
// (installed-files.txt); anything else found in the folder is left alone.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Microsoft.Win32;

namespace MarkZeroPDF
{
    static class Installation
    {
        public const string FileList = "installed-files.txt";
        const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + AppInfo.Name;

        // ---- folders ---------------------------------------------------------------------------------------------

        // Where Windows expects programs that are installed for one person, without administrator rights.
        public static string DefaultFolder()
        {
            return Path.Combine(Path.GetDirectoryName(AppInfo.UserFolder()), "Programs", AppInfo.Name);
        }

        public static string Normalize(string folder)
        {
            string full = Path.GetFullPath(folder).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            return full.EndsWith(":", StringComparison.Ordinal) ? full + Path.DirectorySeparatorChar : full;
        }

        public static bool SameFolder(string one, string other)
        {
            return one != null && other != null && String.Equals(Normalize(one), Normalize(other), StringComparison.OrdinalIgnoreCase);
        }

        public static bool IsInside(string path, string folder)
        {
            return Normalize(path).StartsWith(Normalize(folder).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
        }

        public static string StartMenuShortcut()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), AppInfo.Name + ".lnk");
        }

        public static string DesktopShortcut()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), AppInfo.Name + ".lnk");
        }

        // ---- the list of installed files -------------------------------------------------------------------------

        // The files Setup put into a folder, as paths inside it. Null when the folder is not an installation.
        public static List<string> InstalledFiles(string folder)
        {
            string list = Path.Combine(folder, FileList);
            if (!File.Exists(list)) return null;
            List<string> files = new List<string>();
            foreach (string line in File.ReadAllLines(list, Encoding.UTF8))
            {
                string name = line.Trim();
                // A line that points outside the folder is not something Setup wrote.
                if (name.Length > 0 && !Path.IsPathRooted(name) && IsInside(Path.Combine(folder, name), folder)) files.Add(name);
            }
            return files;
        }

        public static void WriteInstalledFiles(string folder, List<string> files)
        {
            File.WriteAllLines(Path.Combine(folder, FileList), files.ToArray(), new UTF8Encoding(false));
        }

        // Whether a folder can take an installation: it is empty or missing, or it holds an installation already.
        public static bool CanInstallInto(string folder)
        {
            if (!Directory.Exists(folder)) return !File.Exists(folder);
            return InstalledFiles(folder) != null || Directory.GetFileSystemEntries(folder).Length == 0;
        }

        // ---- in use? ---------------------------------------------------------------------------------------------

        // The programs of an installation that are running now. Windows does not let a running program be
        // opened for writing, which is how this finds out without looking at other people's processes.
        public static List<string> RunningPrograms(string folder)
        {
            List<string> running = new List<string>();
            List<string> candidates = new List<string>();
            candidates.Add(Path.Combine(folder, AppInfo.LauncherFile));
            string runtime = Path.Combine(folder, "runtime");
            if (Directory.Exists(runtime))
            {
                candidates.AddRange(Directory.GetFiles(runtime, "*.exe"));
                candidates.AddRange(Directory.GetFiles(runtime, "python*.dll"));
            }
            foreach (string file in candidates)
            {
                if (!File.Exists(file)) continue;
                try
                {
                    using (new FileStream(file, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { }
                }
                catch (IOException) { running.Add(file); }
                catch (UnauthorizedAccessException) { running.Add(file); }
            }
            return running;
        }

        // ---- removing --------------------------------------------------------------------------------------------

        // Delete the files of an installation, except the one named in "later" (the uninstaller that is running).
        // Folders that end up empty are removed. Returns true when nothing but "later" is left in the folder.
        public static bool RemoveProgram(string folder, string later)
        {
            List<string> files = InstalledFiles(folder);
            if (files == null) return false;
            foreach (string name in files)
            {
                string file = Path.Combine(folder, name);
                if (later != null && String.Equals(Path.GetFullPath(file), Path.GetFullPath(later), StringComparison.OrdinalIgnoreCase)) continue;
                DeleteFile(file);
            }
            // Python writes compiled copies of program files into __pycache__ folders when it is run by hand.
            // Only the two folders that hold Python code are looked at, never a folder the person may have added.
            foreach (string part in new string[] { "app", "runtime" })
            {
                if (!Directory.Exists(Path.Combine(folder, part))) continue;
                foreach (string cache in Directory.GetDirectories(Path.Combine(folder, part), "__pycache__", SearchOption.AllDirectories))
                    foreach (string compiled in Directory.GetFiles(cache, "*.pyc"))
                        DeleteFile(compiled);
            }
            RemoveEmptyFolders(folder);
            if (!Directory.Exists(folder)) return true;
            string[] left = Directory.GetFileSystemEntries(folder);
            return left.Length == 0 || (left.Length == 1 && later != null && String.Equals(Path.GetFullPath(left[0]), Path.GetFullPath(later), StringComparison.OrdinalIgnoreCase));
        }

        public static void DeleteFile(string file)
        {
            if (!File.Exists(file)) return;
            File.SetAttributes(file, FileAttributes.Normal);      // a read-only file cannot be deleted
            File.Delete(file);
        }

        // Remove every folder below (and including) this one that holds nothing.
        public static void RemoveEmptyFolders(string folder)
        {
            if (!Directory.Exists(folder)) return;
            foreach (string inner in Directory.GetDirectories(folder)) RemoveEmptyFolders(inner);
            if (Directory.GetFileSystemEntries(folder).Length == 0) Directory.Delete(folder);
        }

        // Delete a folder with everything in it. Used only for folders that belong to MarkZeroPDF as a whole.
        public static void DeleteFolder(string folder)
        {
            if (!Directory.Exists(folder)) return;
            foreach (string file in Directory.GetFiles(folder, "*", SearchOption.AllDirectories))
                File.SetAttributes(file, FileAttributes.Normal);
            Directory.Delete(folder, true);
        }

        // Delete the shortcuts that start the program in this folder. A shortcut to another copy is left alone.
        public static void RemoveShortcuts(string folder)
        {
            foreach (string shortcut in new string[] { StartMenuShortcut(), DesktopShortcut() })
            {
                if (!File.Exists(shortcut)) continue;
                string target = Shortcut.Target(shortcut);
                if (target != null && IsInside(target, folder)) DeleteFile(shortcut);
            }
        }

        // ---- the entry in Windows' list of installed apps ------------------------------------------------------------

        static string Registered(string value)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RegistryPath))
                return key == null ? null : key.GetValue(value) as string;
        }

        // The folder of the installation that Windows lists, or null.
        public static string RegisteredFolder()
        {
            string folder = Registered("InstallLocation");
            return String.IsNullOrEmpty(folder) ? null : folder;
        }

        public static string RegisteredVersion()
        {
            return Registered("DisplayVersion");
        }

        public static void Register(string folder)
        {
            long bytes = 0;
            foreach (string name in InstalledFiles(folder))
            {
                FileInfo file = new FileInfo(Path.Combine(folder, name));
                if (file.Exists) bytes += file.Length;
            }
            string uninstaller = "\"" + Path.Combine(folder, AppInfo.UninstallerFile) + "\"";
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RegistryPath))
            {
                key.SetValue("DisplayName", AppInfo.Name);
                key.SetValue("DisplayVersion", BuildInfo.Version);
                key.SetValue("Publisher", AppInfo.Publisher);
                key.SetValue("InstallLocation", folder);
                key.SetValue("DisplayIcon", Path.Combine(folder, AppInfo.LauncherFile));
                key.SetValue("UninstallString", uninstaller + " /uninstall");
                key.SetValue("QuietUninstallString", uninstaller + " /uninstall /quiet");
                key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd", CultureInfo.InvariantCulture));
                key.SetValue("EstimatedSize", (int)Math.Min(Int32.MaxValue, bytes / 1024), RegistryValueKind.DWord);
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }

        public static void Unregister()
        {
            Registry.CurrentUser.DeleteSubKeyTree(RegistryPath, false);
        }

        // ---- versions --------------------------------------------------------------------------------------------

        // The version of the MarkZeroPDF installed in a folder, read from its program file. Null when there is none.
        public static string InstalledVersion(string folder)
        {
            string program = Path.Combine(folder, AppInfo.LauncherFile);
            if (InstalledFiles(folder) == null || !File.Exists(program)) return null;
            string version = System.Diagnostics.FileVersionInfo.GetVersionInfo(program).ProductVersion;
            return String.IsNullOrEmpty(version) ? null : version;
        }

        // Whether version "one" is newer than version "other", comparing the numbers at the start of each (1.10 is newer than 1.9).
        public static bool IsNewer(string one, string other)
        {
            int[] left = Numbers(one), right = Numbers(other);
            for (int index = 0; index < Math.Max(left.Length, right.Length); index++)
            {
                int a = index < left.Length ? left[index] : 0, b = index < right.Length ? right[index] : 0;
                if (a != b) return a > b;
            }
            return false;
        }

        static int[] Numbers(string version)
        {
            List<int> numbers = new List<int>();
            foreach (string part in (version ?? "").Split('.'))
            {
                int digits = 0;
                while (digits < part.Length && Char.IsDigit(part[digits])) digits++;
                int number;
                if (digits == 0 || !Int32.TryParse(part.Substring(0, digits), NumberStyles.None, CultureInfo.InvariantCulture, out number)) break;
                numbers.Add(number);
                if (digits < part.Length) break;         // "3-beta": the number counts, what follows does not
            }
            return numbers.ToArray();
        }
    }
}
