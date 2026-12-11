// Where everything is for this start: the program beside the launcher, the review records, and the per-user
// state (settings, logs, the app window's profile) that belongs to those records.
using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace MarkZeroPDF
{
    sealed class AppPaths
    {
        public string Home;             // the folder MarkZeroPDF.exe is in
        public string Python;           // the private Python that runs the service, without a console window
        public string ProgramFolder;    // the Python program
        public string Program;
        public string Records;          // the review records; the service calls this its data folder
        public string State;            // settings, logs and window profile for these records
        public string Key;              // a short name for these records, shared by every copy that uses them

        public string SettingsFile { get { return Path.Combine(State, "app.json"); } }
        public string LogFolder { get { return Path.Combine(State, AppInfo.LogFolderName); } }
        public string LogFile { get { return Path.Combine(LogFolder, "service.log"); } }
        public string WindowProfile { get { return Path.Combine(State, AppInfo.WindowFolderName); } }

        // The name of a Windows object (mutex, event, shared memory) that copies of the launcher for the same
        // records use to find each other. "Local" keeps it within this person's sign-in session.
        public string SharedName(string purpose)
        {
            return "Local\\" + AppInfo.Name + "-" + Key + (purpose.Length > 0 ? "-" + purpose : "");
        }

        public static AppPaths Resolve(Options options)
        {
            AppPaths paths = new AppPaths();
            paths.Home = Path.GetDirectoryName(Path.GetFullPath(typeof(AppPaths).Assembly.Location));
            paths.Python = Path.Combine(paths.Home, "runtime", "pythonw.exe");
            paths.ProgramFolder = Path.Combine(paths.Home, "app");
            paths.Program = Path.Combine(paths.ProgramFolder, "qc.py");

            // Records: the folder named on the command line, else a "data" folder beside the program (a portable
            // copy that carries its records with it), else this person's own folder.
            string standard = Path.GetFullPath(AppInfo.DefaultRecordsFolder());
            string portable = Path.Combine(paths.Home, "data");
            if (options.Data != null) paths.Records = Path.GetFullPath(options.Data);
            else if (Directory.Exists(portable)) paths.Records = portable;
            else paths.Records = standard;
            paths.Records = paths.Records.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            if (paths.Records.EndsWith(":", StringComparison.Ordinal)) paths.Records += Path.DirectorySeparatorChar;      // a whole drive

            using (SHA256 hash = SHA256.Create())
            {
                byte[] digest = hash.ComputeHash(Encoding.UTF8.GetBytes(paths.Records.ToUpperInvariant()));
                paths.Key = BitConverter.ToString(digest, 0, 8).Replace("-", "").ToLowerInvariant();
            }

            // Each set of records has its own port, log and window profile, so two sets can be open side by side.
            // They always live in the per-user folder of this computer, also for a portable copy: a browser
            // profile does not work reliably on a memory stick or a network drive.
            bool isStandard = String.Equals(paths.Records, standard, StringComparison.OrdinalIgnoreCase);
            paths.State = isStandard ? AppInfo.UserFolder() : Path.Combine(AppInfo.UserFolder(), "instances", paths.Key);
            return paths;
        }
    }
}
