// The work of installing and removing MarkZeroPDF, without any windows.
//
// Review records are never part of this. They live in the person's own folder (or wherever that person keeps
// them), and installing or updating does not look at them. Removing deletes them only when asked in so many words.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Threading;

namespace MarkZeroPDF
{
    static class SetupWork
    {
        public const string ShortcutDescription = "Review plan sets and mark up PDFs";

        public sealed class Plan
        {
            public string Folder;
            public bool StartMenuShortcut, DesktopShortcut;
            public bool Register;       // list the installation in Windows, and take the place of the one listed before
        }

        // The app folder as a zip file inside this program. The copy of Setup that an installation keeps as
        // its uninstaller is built without it, which is how that copy knows it can only remove.
        public static bool CanInstall()
        {
            using (Stream payload = Payload()) return payload != null;
        }

        static Stream Payload()
        {
            return typeof(SetupWork).Assembly.GetManifestResourceStream("Payload");
        }

        // Why a folder cannot be used for installing, or null when it can.
        public static string FolderProblem(string folder)
        {
            string full;
            try
            {
                full = Installation.Normalize(folder);
            }
            catch (Exception problem)
            {
                if (!(problem is ArgumentException || problem is NotSupportedException || problem is IOException)) throw;
                return "This is not a usable folder name:\r\n" + folder;
            }
            if (!Path.IsPathRooted(folder) || Path.GetPathRoot(full) == full) return "Choose a folder on a drive, not the drive itself:\r\n" + folder;
            string user = AppInfo.UserFolder();
            if (Installation.SameFolder(full, user) || Installation.IsInside(full, user))
                return "MarkZeroPDF keeps your review records and settings in this folder, so the program cannot be installed inside it:\r\n" + user;
            if (!Installation.CanInstallInto(full))
                return "This folder already holds other files. Choose an empty folder, or a new one:\r\n" + full;
            return null;
        }

        // Every folder whose programs must not be running while this plan is carried out.
        public static List<string> RunningPrograms(Plan plan)
        {
            List<string> running = Installation.RunningPrograms(plan.Folder);
            string listed = plan.Register ? Installation.RegisteredFolder() : null;
            if (listed != null && !Installation.SameFolder(listed, plan.Folder) && Installation.InstalledFiles(listed) != null)
                running.AddRange(Installation.RunningPrograms(listed));
            return running;
        }

        // The version this plan would replace, when that version is newer than this Setup. Null otherwise.
        public static string NewerVersionInPlace(Plan plan)
        {
            string newest = null;
            foreach (string version in new string[] { Installation.InstalledVersion(plan.Folder), plan.Register ? Installation.RegisteredVersion() : null })
                if (version != null && Installation.IsNewer(version, BuildInfo.Version) && (newest == null || Installation.IsNewer(version, newest)))
                    newest = version;
            return newest;
        }

        // Install, or update in place. "progress" is told how many percent of the files are written.
        public static void Install(Plan plan, Action<int> progress)
        {
            string folder = plan.Folder;
            string listed = plan.Register ? Installation.RegisteredFolder() : null;
            if (Installation.InstalledFiles(folder) != null) Installation.RemoveProgram(folder, null);      // the version that was here
            Directory.CreateDirectory(folder);

            List<string> installed = new List<string>();
            string top = AppInfo.Name + "/";
            using (Stream payload = Payload())
            using (ZipArchive archive = new ZipArchive(payload, ZipArchiveMode.Read))
            {
                long total = 0, written = 0;
                int shown = -1;
                foreach (ZipArchiveEntry entry in archive.Entries) total += entry.Length;
                byte[] buffer = new byte[81920];
                foreach (ZipArchiveEntry entry in archive.Entries)
                {
                    if (!entry.FullName.StartsWith(top, StringComparison.Ordinal) || entry.FullName.EndsWith("/", StringComparison.Ordinal)) continue;
                    string name = entry.FullName.Substring(top.Length).Replace('/', Path.DirectorySeparatorChar);
                    string target = Path.Combine(folder, name);
                    if (!Installation.IsInside(target, folder)) throw new InvalidDataException("The Setup program is damaged: it holds a file that belongs outside the program folder.");
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (Stream source = entry.Open())
                    using (FileStream file = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        int read;
                        while ((read = source.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            file.Write(buffer, 0, read);
                            written += read;
                            int percent = total == 0 ? 100 : (int)(written * 100 / total);
                            if (percent != shown) progress(shown = percent);
                        }
                    }
                    File.SetLastWriteTime(target, entry.LastWriteTime.LocalDateTime);
                    installed.Add(name);
                }
            }
            if (installed.Count == 0) throw new InvalidDataException("The Setup program is damaged: it holds no program files.");

            // The uninstaller is this same program, built without the app inside, so it stays small.
            using (Stream uninstaller = typeof(SetupWork).Assembly.GetManifestResourceStream("Uninstaller"))
            using (FileStream file = new FileStream(Path.Combine(folder, AppInfo.UninstallerFile), FileMode.Create, FileAccess.Write, FileShare.None))
                uninstaller.CopyTo(file);
            installed.Add(AppInfo.UninstallerFile);
            installed.Add(Installation.FileList);
            Installation.WriteInstalledFiles(folder, installed);

            string program = Path.Combine(folder, AppInfo.LauncherFile);
            bool moved = listed != null && !Installation.SameFolder(listed, folder);
            if (moved) Installation.RemoveShortcuts(listed);
            if (plan.StartMenuShortcut) Shortcut.Create(Installation.StartMenuShortcut(), program, ShortcutDescription);
            if (plan.DesktopShortcut) Shortcut.Create(Installation.DesktopShortcut(), program, ShortcutDescription);
            if (plan.Register)
            {
                Installation.Register(folder);
                // The installation Windows lists is also the one it offers for opening PDF files.
                OpenWith.Register(folder);
                // The installation Windows listed before was in another folder. This one takes its place.
                if (moved && Installation.InstalledFiles(listed) != null) Installation.RemoveProgram(listed, null);
            }
        }

        public sealed class Removal
        {
            public bool WasListed;          // it was the installation Windows lists, so its per-user things were removed too
            public bool FolderIsClear;      // nothing is left in the folder except, perhaps, the running uninstaller
            public bool RecordsDeleted;
        }

        // Remove the installation in a folder: its program files, its shortcuts and, when it is the installation
        // Windows lists, its entry there, its app-window profile and its logs. "later" names the uninstaller's
        // own file when it is the program running this, because a running program cannot delete itself.
        //
        // The per-user folders go first. They are the part that can be refused, when a browser still has the
        // app window's profile open, and a refusal then leaves the installation whole, so that removing it
        // can simply be tried again.
        public static Removal Remove(string folder, string later, bool recordsToo)
        {
            Removal removal = new Removal();
            removal.WasListed = Installation.SameFolder(Installation.RegisteredFolder(), folder);
            if (removal.WasListed)
            {
                string user = AppInfo.UserFolder();
                if (recordsToo)
                {
                    DeleteWhenFree(user);
                    removal.RecordsDeleted = true;
                }
                else
                {
                    DeleteWhenFree(Path.Combine(user, AppInfo.WindowFolderName));
                    DeleteWhenFree(Path.Combine(user, AppInfo.LogFolderName));
                }
            }
            Installation.RemoveShortcuts(folder);
            removal.FolderIsClear = Installation.RemoveProgram(folder, later);
            if (removal.WasListed)
            {
                OpenWith.Unregister(folder);
                Installation.Unregister();
            }
            return removal;
        }

        // Delete one of MarkZeroPDF's per-user folders. The browser that showed the app window can still be
        // closing its files for a moment after MarkZeroPDF has ended, so a refusal is tried again for five
        // seconds before it counts.
        static void DeleteWhenFree(string folder)
        {
            for (int attempt = 1; ; attempt++)
            {
                try
                {
                    Installation.DeleteFolder(folder);
                    return;
                }
                catch (IOException) { if (attempt == 25) throw; }
                catch (UnauthorizedAccessException) { if (attempt == 25) throw; }
                Thread.Sleep(200);
            }
        }
    }
}
