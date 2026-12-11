// The app window of the standard build: a browser that is already on the computer shows MarkZeroPDF in a
// window of its own. The build uses this file when the WebView2 SDK files are not in packaging\vendor\webview2.
using System.Collections.Generic;

namespace MarkZeroPDF
{
    static class WindowFactory
    {
        // The kinds of window to try, in order. The settings are for kinds that remember something, such as a
        // window position; a browser remembers its own.
        public static List<IAppWindow> Candidates(AppPaths paths, Settings settings, Log log)
        {
            return AppWindows.WithABrowser(paths, log);
        }
    }
}
