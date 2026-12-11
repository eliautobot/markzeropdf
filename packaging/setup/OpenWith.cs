// MarkZeroPDF as a program that can open PDF files.
//
// Setup tells Windows that MarkZeroPDF opens .pdf files, so that it is offered under "Open with" for a PDF and
// among the choices in Settings > Apps > Default apps. Setup does not make MarkZeroPDF the program that opens
// PDFs when one is double-clicked: Windows keeps that choice for the person, and Setup leaves alone what they
// chose and everything any other program wrote.
//
// All of it is written for the person who installs, without administrator rights (under HKEY_CURRENT_USER):
//
//   Software\Classes\MarkZeroPDF.pdf                 what a PDF is to MarkZeroPDF: a name for the kind of file,
//                                                    its icon, and the command that opens one,
//                                                    "<folder>\MarkZeroPDF.exe" "%1"
//   Software\Classes\.pdf\OpenWithProgids            one value named MarkZeroPDF.pdf: offer it for .pdf files
//   Software\Classes\Applications\MarkZeroPDF.exe    the name to show for the program, the same command, and
//                                                    that .pdf is a kind of file it takes
//   Software\MarkZeroPDF\Capabilities                the same once more, the way Settings > Default apps reads it
//   Software\RegisteredApplications                  one value named MarkZeroPDF: where those capabilities are
//
// Removing takes away exactly these. The keys that other programs use as well (.pdf, OpenWithProgids,
// Applications, RegisteredApplications) are removed only when Setup made them and nothing else is in them;
// which ones Setup made is noted in Software\MarkZeroPDF. A command that no longer starts the installation
// being removed was put there by something else since, and stays.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace MarkZeroPDF
{
    static class OpenWith
    {
        const string Kind = AppInfo.Name + ".pdf";                  // the name Windows knows this kind of file by
        const string Classes = @"Software\Classes\";
        const string KindKey = Classes + Kind;
        const string ExtensionKey = Classes + ".pdf";
        const string OfferKey = ExtensionKey + @"\OpenWithProgids";
        const string ApplicationsKey = Classes + "Applications";
        const string ProgramKey = ApplicationsKey + @"\" + AppInfo.LauncherFile;
        const string OwnKey = @"Software\" + AppInfo.Name;
        const string CapabilitiesKey = OwnKey + @"\Capabilities";
        const string RegisteredKey = @"Software\RegisteredApplications";
        const string OpenCommand = @"\shell\open\command";
        const string MadeValue = "KeysMadeBySetup";

        // The keys that are not MarkZeroPDF's alone, innermost first.
        static readonly string[] Shared = { OfferKey, ExtensionKey, ApplicationsKey, RegisteredKey };

        // Write the registration for the installation in a folder, or bring it up to date.
        public static void Register(string folder)
        {
            string program = Path.Combine(folder, AppInfo.LauncherFile);
            string icon = program + ",0";
            List<string> made = Made();
            foreach (string key in Shared)
                if (!Exists(key) && !made.Contains(key)) made.Add(key);

            bool changed = false;
            changed |= Set(KindKey, "", "PDF Document");
            changed |= Set(KindKey + @"\DefaultIcon", "", icon);
            changed |= Set(KindKey + OpenCommand, "", Command(program));
            changed |= Set(OfferKey, Kind, "");
            changed |= Set(ProgramKey, "FriendlyAppName", AppInfo.Name);
            changed |= Set(ProgramKey + @"\SupportedTypes", ".pdf", "");
            changed |= Set(ProgramKey + OpenCommand, "", Command(program));
            changed |= Set(CapabilitiesKey, "ApplicationName", AppInfo.Name);
            changed |= Set(CapabilitiesKey, "ApplicationDescription", SetupWork.ShortcutDescription);
            changed |= Set(CapabilitiesKey, "ApplicationIcon", icon);
            changed |= Set(CapabilitiesKey + @"\FileAssociations", ".pdf", Kind);
            changed |= Set(RegisteredKey, AppInfo.Name, CapabilitiesKey);
            using (RegistryKey own = Registry.CurrentUser.CreateSubKey(OwnKey))
                own.SetValue(MadeValue, made.ToArray(), RegistryValueKind.MultiString);
            if (changed) TellWindows();
        }

        // Take away what Register wrote for the installation in a folder.
        public static void Unregister(string folder)
        {
            string command = Command(Path.Combine(folder, AppInfo.LauncherFile));
            List<string> made = Made();
            bool changed = false;
            DeleteIfItOpens(ProgramKey, command, ref changed);
            if (DeleteIfItOpens(KindKey, command, ref changed))
            {
                // Everything that names the kind of file goes with it, and so does the note about the keys.
                changed |= DeleteValue(OfferKey, Kind);
                changed |= DeleteValue(RegisteredKey, AppInfo.Name);
                if (Exists(CapabilitiesKey))
                {
                    Registry.CurrentUser.DeleteSubKeyTree(CapabilitiesKey, false);
                    changed = true;
                }
                foreach (string key in Shared)
                    if (made.Contains(key)) DeleteIfEmpty(key);
                DeleteValue(OwnKey, MadeValue);
                DeleteIfEmpty(OwnKey);
            }
            if (changed) TellWindows();
        }

        // The command Windows runs to open a file: the program, then the file's name in the place of %1.
        static string Command(string program)
        {
            return "\"" + program + "\" \"%1\"";
        }

        // Delete a key that says how a file is opened, with everything in it, unless its command is another
        // one: then something else wrote it since, such as Windows for a copy of MarkZeroPDF in another
        // folder that the person picked by hand. True when the key is not there afterwards.
        static bool DeleteIfItOpens(string path, string command, ref bool changed)
        {
            if (!Exists(path)) return true;
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(path + OpenCommand))
            {
                string found = key == null ? null : key.GetValue("") as string;
                if (found != null && !String.Equals(found, command, StringComparison.OrdinalIgnoreCase)) return false;
            }
            Registry.CurrentUser.DeleteSubKeyTree(path, false);
            changed = true;
            return true;
        }

        static bool Exists(string path)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(path)) return key != null;
        }

        // The shared keys that an earlier Setup made.
        static List<string> Made()
        {
            List<string> made = new List<string>();
            using (RegistryKey own = Registry.CurrentUser.OpenSubKey(OwnKey))
            {
                string[] noted = own == null ? null : own.GetValue(MadeValue) as string[];
                if (noted == null) return made;
                // Only the keys this file knows are ever looked at, whatever the note says.
                foreach (string key in Shared)
                    if (Array.IndexOf(noted, key) >= 0) made.Add(key);
            }
            return made;
        }

        // Write one text value. An empty name is the key's own value. False when it was there already.
        static bool Set(string path, string name, string value)
        {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(path))
            {
                if (value.Equals(key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames) as string)) return false;
                key.SetValue(name, value, RegistryValueKind.String);
                return true;
            }
        }

        // False when there was nothing to delete.
        static bool DeleteValue(string path, string name)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(path, true))
            {
                if (key == null || key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames) == null) return false;
                key.DeleteValue(name, false);
                return true;
            }
        }

        static void DeleteIfEmpty(string path)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(path))
                if (key == null || key.SubKeyCount > 0 || key.ValueCount > 0) return;
            Registry.CurrentUser.DeleteSubKey(path, false);
        }

        [DllImport("shell32.dll")]
        static extern void SHChangeNotify(int what, uint how, IntPtr first, IntPtr second);

        // Windows remembers which programs open which files. This tells it that the list has changed, so that
        // "Open with" shows MarkZeroPDF, or stops showing it, without the person signing out first.
        static void TellWindows()
        {
            const int AssociationsChanged = 0x08000000;         // SHCNE_ASSOCCHANGED
            SHChangeNotify(AssociationsChanged, 0, IntPtr.Zero, IntPtr.Zero);
        }
    }
}
