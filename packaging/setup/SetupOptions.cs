// What was asked for on the Setup program's command line.
using System;

namespace MarkZeroPDF
{
    sealed class SetupOptions
    {
        public bool Quiet;          // show no windows; the exit code tells how it went
        public bool Uninstall;
        public bool NoShortcuts;    // no Start Menu and no Desktop shortcut
        public bool NoDesktop;      // no Desktop shortcut
        public bool NoRegister;     // a side-by-side copy: not listed in Windows, and the listed installation is left alone
        public bool Downgrade;      // with /quiet: replace a newer installed version
        public bool Update;         // Update now in MarkZeroPDF: close it, update it as it is set up, start it again (implies /quiet)
        public bool Help;
        public string Folder;       // where to install, or which installation to remove
        public int FinishFor;       // used by Setup itself: the second step of removing, started by the process with this id
        public bool Records;        // used by Setup itself: the person chose to delete the review records too
        public string Error;

        // The exit codes of Setup.
        public const int Done = 0, Failed = 1, BadCommandLine = 2, AppIsRunning = 3, NewerInstalled = 4, Cancelled = 5;

        public const string Usage =
            "MarkZeroPDF Setup\r\n\r\n" +
            "  (no switches)      Install or update MarkZeroPDF for you, in a window.\r\n" +
            "  /quiet             Show no windows. Exit code 0 means done, 1 failed, 2 the command line was\r\n" +
            "                     not understood, 3 MarkZeroPDF is running, 4 a newer version is installed.\r\n" +
            "  /dir \"<folder>\"    Install in this folder, or with /uninstall remove the copy in this folder.\r\n" +
            "  /noshortcuts       Make no Start Menu and no Desktop shortcut.\r\n" +
            "  /nodesktop         Make no Desktop shortcut.\r\n" +
            "  /noregister        Install a separate copy: do not list it in Windows \"Installed apps\" and\r\n" +
            "                     leave the listed installation as it is.\r\n" +
            "  /downgrade         With /quiet: replace a newer installed version with this one.\r\n" +
            "  /update            Used by Update now in MarkZeroPDF: close the copy in /dir (or the one installed),\r\n" +
            "                     update it with its shortcuts and listing as they are, and start it again. Implies /quiet.\r\n" +
            "  /uninstall         Remove MarkZeroPDF. Review records are kept; only the window asks about them.";

        public static SetupOptions Parse(string[] arguments)
        {
            SetupOptions options = new SetupOptions();
            // Looked for first, so that a mistake elsewhere on the command line still opens no window.
            foreach (string argument in arguments)
                if (String.Equals(argument.TrimStart('/', '-'), "quiet", StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(argument.TrimStart('/', '-'), "update", StringComparison.OrdinalIgnoreCase)) options.Quiet = true;
            for (int index = 0; index < arguments.Length; index++)
            {
                string name = arguments[index], value = null;
                if (name.Length < 2 || (name[0] != '/' && name[0] != '-'))
                {
                    options.Error = "Not understood: " + name;
                    return options;
                }
                name = name.TrimStart('/', '-').ToLowerInvariant();
                int equals = name.IndexOf('=');
                if (equals > 0)
                {
                    value = arguments[index].Substring(arguments[index].IndexOf('=') + 1);
                    name = name.Substring(0, equals);
                }
                switch (name)
                {
                    case "quiet": options.Quiet = true; break;
                    case "uninstall": options.Uninstall = true; break;
                    case "noshortcuts": options.NoShortcuts = true; break;
                    case "nodesktop": options.NoDesktop = true; break;
                    case "noregister": options.NoRegister = true; break;
                    case "downgrade": options.Downgrade = true; break;
                    case "update": options.Update = true; options.Quiet = true; break;
                    case "records": options.Records = true; break;
                    case "help": case "?": case "h": options.Help = true; break;
                    case "dir":
                    case "finish":
                        if (value == null && index + 1 < arguments.Length) value = arguments[++index];
                        if (String.IsNullOrEmpty(value)) { options.Error = "/" + name + " needs a value."; return options; }
                        if (name == "dir") options.Folder = value;
                        else if (!Int32.TryParse(value, out options.FinishFor) || options.FinishFor <= 0) { options.Error = "Not understood: /finish " + value; return options; }
                        break;
                    default:
                        options.Error = "Unknown switch: " + arguments[index];
                        return options;
                }
            }
            return options;
        }
    }
}
