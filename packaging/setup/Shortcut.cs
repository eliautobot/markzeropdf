// Windows shortcuts (.lnk files), made and read through the Windows shell.
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace MarkZeroPDF
{
    static class Shortcut
    {
        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        class ShellLink { }

        // The shell's interface to one shortcut. The methods must stay in exactly this order.
        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
        interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, IntPtr findData, uint flags);
            void GetIDList(out IntPtr list);
            void SetIDList(IntPtr list);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int size);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder folder, int size);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string folder);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder arguments, int size);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string arguments);
            void GetHotkey(out short hotkey);
            void SetHotkey(short hotkey);
            void GetShowCmd(out int show);
            void SetShowCmd(int show);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string file, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
            void Resolve(IntPtr window, uint flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
        }

        const uint SLGP_RAWPATH = 4;      // the path as it was stored, without looking for the file

        public static void Create(string shortcutFile, string program, string description)
        {
            IShellLinkW link = (IShellLinkW)new ShellLink();
            try
            {
                link.SetPath(program);
                link.SetWorkingDirectory(System.IO.Path.GetDirectoryName(program));
                link.SetDescription(description);
                ((IPersistFile)link).Save(shortcutFile, true);
            }
            finally
            {
                Marshal.ReleaseComObject(link);
            }
        }

        // The program a shortcut starts, or null when the file is not a readable shortcut.
        public static string Target(string shortcutFile)
        {
            IShellLinkW link = (IShellLinkW)new ShellLink();
            try
            {
                ((IPersistFile)link).Load(shortcutFile, 0);
                StringBuilder program = new StringBuilder(1024);
                link.GetPath(program, program.Capacity, IntPtr.Zero, SLGP_RAWPATH);
                return program.Length > 0 ? program.ToString() : null;
            }
            catch (COMException) { return null; }
            catch (System.IO.IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            finally
            {
                Marshal.ReleaseComObject(link);
            }
        }
    }
}
