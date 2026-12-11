// The app window of the WebView2 build: MarkZeroPDF's own window first. If WebView2 cannot be used on a
// computer, the launcher goes on to the same browser windows as the standard build. The build uses this file
// when the WebView2 SDK files are in packaging\vendor\webview2.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.CompilerServices;

namespace MarkZeroPDF
{
    static class WindowFactory
    {
        // The kinds of window to try, in order. The settings are where the own window remembers its place.
        public static List<IAppWindow> Candidates(AppPaths paths, Settings settings, Log log)
        {
            List<IAppWindow> kinds = new List<IAppWindow>();
            try
            {
                kinds.Add(OwnWindow(paths, settings, log));
            }
            // The WebView2 files that belong beside MarkZeroPDF.exe are missing or damaged. Windows reports that
            // the moment the code that uses them is first needed, which is the call above.
            catch (IOException problem) { log.Write("launcher", "No own window: " + problem.Message); }
            catch (BadImageFormatException problem) { log.Write("launcher", "No own window: " + problem.Message); }
            catch (TypeLoadException problem) { log.Write("launcher", "No own window: " + problem.Message); }
            kinds.AddRange(AppWindows.WithABrowser(paths, log));
            return kinds;
        }

        // Kept as a separate step on purpose: this is the first code that needs the WebView2 files, so a missing
        // file is reported here, inside the "try" above, and not earlier where nothing could catch it.
        [MethodImpl(MethodImplOptions.NoInlining)]
        static IAppWindow OwnWindow(AppPaths paths, Settings settings, Log log)
        {
            return new WebView2Window(paths, settings, log);
        }
    }
}
