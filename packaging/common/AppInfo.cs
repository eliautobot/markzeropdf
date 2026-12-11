// Names and folders that the launcher and the Setup program have to agree on.
using System;
using System.IO;

namespace MarkZeroPDF
{
    static class AppInfo
    {
        public const string Name = "MarkZeroPDF";
        public const string Publisher = "MarkZeroPDF contributors";
        public const string LauncherFile = "MarkZeroPDF.exe";
        public const string UninstallerFile = "Uninstall.exe";

        // Folders inside the per-user folder. The Python program keeps its own things there too
        // (saved connections and the optional speech engine), under other names.
        public const string RecordsFolderName = "workspace";
        public const string WindowFolderName = "window";
        public const string LogFolderName = "logs";

        // The per-user folder for settings, logs, the app window's profile and, by default, the review records.
        // The LOCALAPPDATA variable is read first because the Python program reads the same variable for its
        // saved connections, so the two always agree on the place.
        public static string UserFolder()
        {
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (String.IsNullOrEmpty(local) || !Path.IsPathRooted(local))
                local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, Name);
        }

        public static string DefaultRecordsFolder()
        {
            return Path.Combine(UserFolder(), RecordsFolderName);
        }
    }
}
