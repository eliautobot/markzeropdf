// The window in which a person uses MarkZeroPDF. There are several kinds; the launcher tries them in order
// until one opens. All calls and events happen on the launcher's main thread.
using System;
using System.Collections.Generic;
using System.IO;

namespace MarkZeroPDF
{
    static class AppWindows
    {
        // The kinds of window that need nothing but a browser, best first: Microsoft Edge in app mode, Google
        // Chrome in app mode, and last the default browser with a small status window, which always works.
        // Each browser gets a profile folder of its own, because two browsers cannot share one.
        public static List<IAppWindow> WithABrowser(AppPaths paths, Log log)
        {
            List<IAppWindow> kinds = new List<IAppWindow>();
            kinds.Add(new BrowserAppWindow("Microsoft Edge", Browsers.Edge(), paths.WindowProfile, log));
            kinds.Add(new BrowserAppWindow("Google Chrome", Browsers.Chrome(), Path.Combine(paths.WindowProfile, "chrome"), log));
            kinds.Add(new StatusWindow());
            return kinds;
        }
    }

    interface IAppWindow : IDisposable
    {
        // Short name for the log, such as "Microsoft Edge app window".
        string Kind { get; }

        // Start opening the window on the service's address. Exactly one of Opened or Unavailable follows.
        void Open(string url);

        event Action Opened;                 // the window is on screen
        event Action<string> Unavailable;    // this kind of window cannot be used here; the text says why
        event Action Closed;                 // the person closed the window, or the last one when there were several

        // Show one more window, on this address, beside what is open. Windows that are open are left exactly as
        // they are: the person may be in the middle of something there. Only used after Opened. False when
        // there is nothing to add a window to: the person closed the last window a moment ago and Closed is
        // about to follow.
        bool OpenAnother(string url);

        // The addresses OpenAnother accepted whose windows never came, because the last window was closed in
        // the same moment. The launcher asks when Closed is raised, and gives them a new window.
        string[] Unshown();

        // Bring the window to the front. False when there is nothing to bring: the person closed the window a
        // moment ago and Closed is about to follow.
        bool Activate();

        // Close the window because MarkZeroPDF is stopping. Closed is not raised for this.
        void Close();
    }
}
