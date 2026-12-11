// Finds the browsers that can show MarkZeroPDF in a window of its own ("app mode").
using System;
using System.Collections.Generic;
using System.IO;
using Microsoft.Win32;

namespace MarkZeroPDF
{
    static class Browsers
    {
        // Microsoft Edge is part of Windows 10 and 11.
        public static string Edge()
        {
            return Find("msedge.exe", Path.Combine("Microsoft", "Edge", "Application"));
        }

        public static string Chrome()
        {
            return Find("chrome.exe", Path.Combine("Google", "Chrome", "Application"));
        }

        // A browser registers where it is under "App Paths". If that entry is missing, look in the folders
        // where it is normally installed.
        static string Find(string program, string usualFolder)
        {
            string key = @"Software\Microsoft\Windows\CurrentVersion\App Paths\" + program;
            List<string> candidates = new List<string>();
            candidates.Add(Registered(RegistryHive.CurrentUser, RegistryView.Default, key));
            candidates.Add(Registered(RegistryHive.LocalMachine, RegistryView.Registry64, key));
            candidates.Add(Registered(RegistryHive.LocalMachine, RegistryView.Registry32, key));
            foreach (string variable in new string[] { "ProgramFiles(x86)", "ProgramFiles", "ProgramW6432", "LOCALAPPDATA" })
            {
                string root = Environment.GetEnvironmentVariable(variable);
                if (!String.IsNullOrEmpty(root)) candidates.Add(Path.Combine(root, usualFolder, program));
            }
            foreach (string candidate in candidates)
                if (!String.IsNullOrEmpty(candidate) && File.Exists(candidate)) return candidate;
            return null;
        }

        static string Registered(RegistryHive hive, RegistryView view, string key)
        {
            try
            {
                using (RegistryKey root = RegistryKey.OpenBaseKey(hive, view))
                using (RegistryKey entry = root.OpenSubKey(key))
                {
                    string path = entry == null ? null : entry.GetValue(null) as string;
                    return path == null ? null : path.Trim().Trim('"');
                }
            }
            catch (System.Security.SecurityException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            catch (IOException) { return null; }
        }
    }
}
