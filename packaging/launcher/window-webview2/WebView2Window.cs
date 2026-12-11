// MarkZeroPDF in a window of its own, drawn by Microsoft Edge WebView2: the part of Windows that lets a program
// show web pages inside its own window. The window carries MarkZeroPDF's icon, has its own button on the
// taskbar, is named after what it shows, and remembers where it was on the screen.
//
// The build uses this file only when the WebView2 SDK files are in packaging\vendor\webview2 (packaging\README.md
// says which files). It uses these parts of the SDK:
//   Microsoft.Web.WebView2.WinForms.WebView2: EnsureCoreWebView2Async, CoreWebView2
//   Microsoft.Web.WebView2.Core.CoreWebView2Environment: GetAvailableBrowserVersionString, CreateAsync
//   Microsoft.Web.WebView2.Core.CoreWebView2: Navigate, Source, DocumentTitle, ExecuteScriptAsync, and the events
//     PermissionRequested, NewWindowRequested, SourceChanged, DocumentTitleChanged, ProcessFailed and
//     WindowCloseRequested
//
// What the window allows:
//   - MarkZeroPDF's own pages may use the microphone (dictation) and read the clipboard (pasting a picture)
//     without a question. Any other page is refused whatever it asks for.
//   - A link that opens one of MarkZeroPDF's own pages in a new window (a source document, the guide) gets a
//     second window of MarkZeroPDF. A link to another website opens in the person's default browser.
//   - Going to another website in the main window itself is allowed, because signing in to ChatGPT works that
//     way and has to come back to this window. While the window is on another site, a bar at the top says so
//     and offers the way back.
//   - Downloads are WebView2's own business: it saves them and shows its download list, as Edge does.
//
// A PDF that is opened from Windows gets a window of its own (PdfWindow, at the end of this file). Such a
// window counts as much as the main window: MarkZeroPDF stays open until the last of them all is closed.
// When the person closes the main window while PDFs are still open, the main window only goes out of sight,
// and closes for good together with the last PDF window. Starting MarkZeroPDF again brings it back.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace MarkZeroPDF
{
    sealed class WebView2Window : Form, IAppWindow
    {
        // The name under which app.json keeps the window's place.
        const string PlaceSetting = "window";

        // Asks the page what a browser asks when its window is closed: would work be lost? A page answers yes by
        // cancelling the "beforeunload" event, and MarkZeroPDF's page does that while something is unsaved.
        const string UnsavedWorkQuestion =
            "(function(){var question=document.createEvent('BeforeUnloadEvent');" +
            "question.initEvent('beforeunload',false,true);window.dispatchEvent(question);" +
            "return question.defaultPrevented||!!question.returnValue;})()";

        readonly AppPaths paths;
        readonly Settings settings;
        readonly Log log;
        readonly WebView2 view = new WebView2();
        readonly FlowLayoutPanel elsewhere = new FlowLayoutPanel();     // the bar shown while the window is on another site
        readonly Label elsewhereText = new Label();
        readonly List<Form> others = new List<Form>();                  // second windows that are open
        readonly List<PdfWindow> documents = new List<PdfWindow>();     // windows for PDFs that were opened on their own
        CoreWebView2Environment environment;       // WebView2 as started for MarkZeroPDF; all windows share it
        CoreWebView2 core;         // the page inside the main window, once WebView2 has started
        Uri home;                  // the address of MarkZeroPDF's own pages
        bool shown;                // the window has been on screen, so its place is worth remembering
        bool outOfSight;           // the person closed the main window while PDF windows were still open
        bool closing;              // the main window is closing for good, and every other window goes with it
        bool stopping;             // the launcher is closing the window
        bool asking;               // the page is being asked whether closing would lose work
        bool agreed;               // closing was agreed to, by the page or by the person
        bool broken;               // WebView2 itself has stopped; the page can no longer be reached
        Action opened, closed;
        Action<string> unavailable;

        // Written out in full because a Form already has an event named Closed, with another meaning.
        event Action IAppWindow.Opened { add { opened += value; } remove { opened -= value; } }
        event Action<string> IAppWindow.Unavailable { add { unavailable += value; } remove { unavailable -= value; } }
        event Action IAppWindow.Closed { add { closed += value; } remove { closed -= value; } }

        public WebView2Window(AppPaths paths, Settings settings, Log log)
        {
            this.paths = paths;
            this.settings = settings;
            this.log = log;
            Text = AppInfo.Name;
            Icon = Ui.AppIcon();
            Font = SystemFonts.MessageBoxFont;
            MinimumSize = new Size(640, 480);
            TakeRememberedPlace();

            view.Dock = DockStyle.Fill;
            Controls.Add(view);                  // added first, so it fills what the bar leaves free

            Button back = Ui.NewButton("Back to MarkZeroPDF", delegate { if (core != null && !broken) core.Navigate(home.AbsoluteUri); });
            back.Margin = new Padding(0, 0, 10, 0);
            elsewhereText.AutoSize = true;
            elsewhereText.Anchor = AnchorStyles.Left;        // centred on the height of the button beside it
            elsewhereText.UseMnemonic = false;
            elsewhere.Dock = DockStyle.Top;
            elsewhere.AutoSize = true;
            elsewhere.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            elsewhere.WrapContents = false;
            elsewhere.Padding = new Padding(8, 6, 8, 6);
            elsewhere.Visible = false;
            elsewhere.Controls.Add(back);
            elsewhere.Controls.Add(elsewhereText);
            Controls.Add(elsewhere);
        }

        public string Kind { get { return "own window (Microsoft Edge WebView2)"; } }

        public void Open(string url)
        {
            // The first page can be a PDF that was opened on its own. "Home" is MarkZeroPDF itself all the same.
            home = new Uri(new Uri(url).GetLeftPart(UriPartial.Authority));
            Start(url);
        }

        // Start WebView2 with a profile folder kept only for MarkZeroPDF, then show the window. If WebView2 cannot
        // be used on this computer the window never appears and the launcher goes on to the next kind of window.
        async void Start(string first)
        {
            string problem = null;
            try
            {
                string version = CoreWebView2Environment.GetAvailableBrowserVersionString(null);
                if (String.IsNullOrEmpty(version))
                {
                    problem = "The Microsoft Edge WebView2 Runtime is not installed.";
                }
                else
                {
                    Directory.CreateDirectory(paths.WindowProfile);
                    environment = await CoreWebView2Environment.CreateAsync(null, paths.WindowProfile, null);
                    await view.EnsureCoreWebView2Async(environment);
                    log.Write("launcher", "Microsoft Edge WebView2 Runtime " + version + ", with the profile in " + paths.WindowProfile);
                }
            }
            catch (Exception failure)
            {
                // Whatever keeps WebView2 from starting (no Runtime, a missing SDK file beside the launcher, a
                // profile folder that cannot be used), the answer is the same: use another kind of window.
                problem = failure.GetType().Name + ": " + failure.Message;
            }
            if (stopping || IsDisposed) return;
            if (problem != null)
            {
                if (unavailable != null) unavailable(problem);
                return;
            }
            core = view.CoreWebView2;
            core.PermissionRequested += OnPermissionRequested;
            core.NewWindowRequested += OnNewWindowRequested;
            core.SourceChanged += delegate { ShowWhereThePageIs(); };
            core.DocumentTitleChanged += delegate { Text = TitleOf(core); };
            core.ProcessFailed += OnProcessFailed;
            core.Navigate(first);
            Show();
            shown = true;
            if (opened != null) opened();
        }

        // True for an address of MarkZeroPDF's own pages: same scheme, same computer, same port.
        bool IsOwn(string address)
        {
            Uri page;
            return Uri.TryCreate(address, UriKind.Absolute, out page) && page.Scheme == home.Scheme && page.Port == home.Port
                && String.Equals(page.Host, home.Host, StringComparison.OrdinalIgnoreCase);
        }

        static bool IsWebAddress(string address, out Uri page)
        {
            return Uri.TryCreate(address, UriKind.Absolute, out page) && (page.Scheme == Uri.UriSchemeHttp || page.Scheme == Uri.UriSchemeHttps);
        }

        // What a window is called: what its page calls itself while that is one of MarkZeroPDF's own pages,
        // which name the PDF or review they show, so that several windows can be told apart on the taskbar.
        // A page that is still loading has no name yet and is called by its address; that is not shown.
        string TitleOf(CoreWebView2 page)
        {
            string title = page.DocumentTitle;
            bool named = IsOwn(page.Source) && !String.IsNullOrEmpty(title) && title.IndexOf(home.Authority, StringComparison.OrdinalIgnoreCase) < 0;
            return named ? title : AppInfo.Name;
        }

        // The same rule for every window.
        void OnPermissionRequested(object sender, CoreWebView2PermissionRequestedEventArgs e)
        {
            if (!IsOwn(e.Uri))
            {
                e.State = CoreWebView2PermissionState.Deny;
                return;
            }
            if (e.PermissionKind == CoreWebView2PermissionKind.Microphone || e.PermissionKind == CoreWebView2PermissionKind.ClipboardRead)
                e.State = CoreWebView2PermissionState.Allow;
            // Anything else MarkZeroPDF's own pages ask for is left to WebView2, which asks the person.
        }

        // A link that wants a new window. A link to another website belongs in the person's own browser.
        // Everything else, which in practice is one of MarkZeroPDF's own pages, gets a second window.
        void OnNewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            Uri target;
            if (IsWebAddress(e.Uri, out target) && !IsOwn(e.Uri))
            {
                e.Handled = true;
                if (!Ui.OpenWithWindows(target.AbsoluteUri))
                    log.Write("launcher", "Windows could not open a link to " + target.Host + " in a browser.");
                return;
            }
            OpenSecondWindow(e, e.GetDeferral());
        }

        // WebView2 waits with the link until the second window is ready to take it.
        async void OpenSecondWindow(CoreWebView2NewWindowRequestedEventArgs request, CoreWebView2Deferral waiting)
        {
            Form second = new Form();
            WebView2 page = new WebView2();
            second.Text = AppInfo.Name;
            second.Icon = Icon;
            second.MinimumSize = MinimumSize;
            second.Size = ComfortableSize();
            page.Dock = DockStyle.Fill;
            second.Controls.Add(page);
            string problem = null;
            try
            {
                await page.EnsureCoreWebView2Async(environment);
            }
            catch (Exception failure)
            {
                problem = failure.Message;
            }
            if (stopping || broken || IsDisposed)
            {
                second.Dispose();                // MarkZeroPDF was closed in the meantime
                return;
            }
            if (problem == null)
            {
                page.CoreWebView2.PermissionRequested += OnPermissionRequested;
                page.CoreWebView2.NewWindowRequested += OnNewWindowRequested;
                page.CoreWebView2.WindowCloseRequested += delegate { second.Close(); };      // the page closed itself
                request.NewWindow = page.CoreWebView2;
                request.Handled = true;
                others.Add(second);
                second.FormClosed += delegate { others.Remove(second); };
                second.Show();
            }
            else
            {
                // Left alone, the link still opens: WebView2 then makes a plain window of its own for it.
                log.Write("launcher", "A second window could not be made: " + problem);
                second.Dispose();
            }
            waiting.Complete();
        }

        void ShowWhereThePageIs()
        {
            Uri page;
            bool away = IsWebAddress(core.Source, out page) && !IsOwn(core.Source);
            if (away) elsewhereText.Text = "This page is on " + page.Host + ", outside MarkZeroPDF.";
            elsewhere.Visible = away;
            Text = TitleOf(core);
        }

        void OnProcessFailed(object sender, CoreWebView2ProcessFailedEventArgs e)
        {
            log.Write("launcher", "WebView2 reported a failed process: " + e.ProcessFailedKind + ".");
            if (e.ProcessFailedKind != CoreWebView2ProcessFailedKind.BrowserProcessExited || broken) return;
            // Without its browser process WebView2 can show nothing any more. Say so and close; closing stops
            // MarkZeroPDF, and the next start makes a fresh window. The message waits until WebView2 has
            // finished reporting.
            broken = true;
            BeginInvoke(new MethodInvoker(delegate
            {
                if (stopping || IsDisposed) return;
                MessageBox.Show(this, "The part of Windows that shows this window has stopped (Microsoft Edge WebView2).\r\n\r\n" +
                    "MarkZeroPDF will close. Everything you saved is still there. Start MarkZeroPDF again to continue.",
                    AppInfo.Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                Close();
            }));
        }

        // ---- closing ----------------------------------------------------------------------------------------

        // The person closes the window. A browser would first let the page say that work would be lost; WebView2
        // does not do that for a program's own window, so it is done here. A second click on the close button
        // while the page has not answered yet closes the window without waiting for it.
        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            bool byThePerson = !stopping && !broken && e.CloseReason == CloseReason.UserClosing;
            bool ownPage = core != null && !broken && IsOwn(core.Source);
            if (ownPage && byThePerson && !agreed && !asking)
            {
                e.Cancel = true;
                AskThePageThenClose();
            }
            base.OnFormClosing(e);
            if (e.Cancel) return;
            if (shown) RememberPlace();
            if (byThePerson && documents.Count > 0)
            {
                // PDFs are still open in windows of their own, so MarkZeroPDF goes on. The main window stays,
                // out of sight, and closes for good with the last of them (PdfWindowClosed).
                e.Cancel = true;
                agreed = false;
                outOfSight = true;
                Hide();
                return;
            }
            closing = true;
            foreach (Form other in others.ToArray()) other.Close();      // second windows go with the main window
            foreach (PdfWindow document in documents.ToArray()) document.Close();
        }

        async void AskThePageThenClose()
        {
            asking = true;
            bool unsaved = await HasUnsavedWork(core);
            asking = false;
            // A second click on the close button has closed the window, or taken it out of sight, in the meantime.
            if (stopping || IsDisposed || outOfSight) return;
            if (unsaved && !PersonAgrees(this, documents.Count > 0 ? "Close this window anyway?" : "Close MarkZeroPDF anyway?")) return;
            agreed = true;
            Close();
        }

        // Ask a window's page whether closing it would lose work.
        async Task<bool> HasUnsavedWork(CoreWebView2 page)
        {
            try
            {
                return await page.ExecuteScriptAsync(UnsavedWorkQuestion) == "true";
            }
            catch (Exception failure)
            {
                // A page that cannot answer cannot hold anything back either.
                log.Write("launcher", "The page could not be asked about unsaved work: " + failure.Message);
                return false;
            }
        }

        static bool PersonAgrees(Form window, string question)
        {
            DialogResult answer = MessageBox.Show(window,
                "Something you were working on is not saved yet, such as a comment or a markup you had started.\r\n\r\n" + question,
                AppInfo.Name, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2);
            return answer == DialogResult.Yes;
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            base.OnFormClosed(e);
            if (!stopping && closed != null) closed();
        }

        // ---- windows for PDFs that were opened on their own -----------------------------------------------

        bool IAppWindow.OpenAnother(string url)
        {
            // With WebView2 stopped, this window is about to say so and close; the launcher then opens a new one.
            if (stopping || broken || core == null || IsDisposed) return false;
            OpenPdfWindow(url);
            return true;
        }

        // A window of this kind is there the moment it is asked for, so none is ever left unshown.
        string[] IAppWindow.Unshown()
        {
            return new string[0];
        }

        async void OpenPdfWindow(string url)
        {
            PdfWindow document = new PdfWindow(this);
            documents.Add(document);         // counted at once, so that closing the main window meanwhile does not end MarkZeroPDF
            string problem = null;
            try
            {
                await document.View.EnsureCoreWebView2Async(environment);
            }
            catch (Exception failure)
            {
                problem = failure.Message;
            }
            if (stopping || broken || IsDisposed)
            {
                documents.Remove(document);
                document.Dispose();              // MarkZeroPDF was closed in the meantime
                return;
            }
            if (problem != null)
            {
                // Shown in the person's default browser instead, so that it is shown at all.
                log.Write("launcher", "A window for " + url + " could not be made: " + problem + " It opens in the default browser instead.");
                Ui.OpenWithWindows(url);
                document.Dispose();
                PdfWindowClosed(document);
                return;
            }
            CoreWebView2 page = document.View.CoreWebView2;
            page.PermissionRequested += OnPermissionRequested;
            page.NewWindowRequested += OnNewWindowRequested;
            page.WindowCloseRequested += delegate { document.Close(); };         // the page closed itself
            page.DocumentTitleChanged += delegate { document.Text = TitleOf(page); };
            page.Navigate(url);
            document.Show();
            document.Activate();
        }

        // One of the PDF windows is gone. When it was the last and the main window is out of sight, nothing of
        // MarkZeroPDF is on screen any more, and the main window closes for good.
        void PdfWindowClosed(PdfWindow document)
        {
            documents.Remove(document);
            if (documents.Count > 0 || !outOfSight || stopping || broken || IsDisposed) return;
            agreed = true;                   // the person agreed to that when they closed the main window
            Close();
        }

        bool IAppWindow.Activate()
        {
            if (outOfSight)
            {
                outOfSight = false;
                Show();
            }
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            return true;
        }

        void IAppWindow.Close()
        {
            stopping = true;
            Close();
        }

        // A window of its own for one PDF that was opened from Windows, with the same care about unsaved work
        // as the main window.
        sealed class PdfWindow : Form
        {
            readonly WebView2Window main;
            public readonly WebView2 View = new WebView2();
            bool asking, agreed;

            public PdfWindow(WebView2Window main)
            {
                this.main = main;
                Text = AppInfo.Name;
                Icon = main.Icon;
                Font = main.Font;
                MinimumSize = main.MinimumSize;
                Size = ComfortableSize();
                View.Dock = DockStyle.Fill;
                Controls.Add(View);
            }

            protected override void OnFormClosing(FormClosingEventArgs e)
            {
                // When MarkZeroPDF itself is closing, this window goes with it, and nothing is asked here.
                bool byThePerson = !main.stopping && !main.closing && !main.broken && e.CloseReason == CloseReason.UserClosing;
                bool ownPage = View.CoreWebView2 != null && main.IsOwn(View.CoreWebView2.Source);
                if (ownPage && byThePerson && !agreed && !asking)
                {
                    e.Cancel = true;
                    AskThePageThenClose();
                }
                base.OnFormClosing(e);
            }

            async void AskThePageThenClose()
            {
                asking = true;
                bool unsaved = await main.HasUnsavedWork(View.CoreWebView2);
                asking = false;
                if (main.stopping || IsDisposed) return;
                if (unsaved && !PersonAgrees(this, "Close this window anyway?")) return;
                agreed = true;
                Close();
            }

            protected override void OnFormClosed(FormClosedEventArgs e)
            {
                base.OnFormClosed(e);
                main.PdfWindowClosed(this);
            }
        }

        // ---- the window's place on the screen ----

        // Most of the main screen, but never more than all of it.
        static Size ComfortableSize()
        {
            Rectangle screen = Screen.PrimaryScreen.WorkingArea;
            return new Size(Math.Min(screen.Width, Math.Max(1000, screen.Width * 4 / 5)), Math.Min(screen.Height, Math.Max(700, screen.Height * 17 / 20)));
        }

        // Start where the window was last time, if that place can still be reached: a screen may have been
        // unplugged since. Otherwise start in the middle of the main screen.
        void TakeRememberedPlace()
        {
            Size = ComfortableSize();
            StartPosition = FormStartPosition.CenterScreen;

            Dictionary<string, object> place = settings.Get(PlaceSetting) as Dictionary<string, object>;
            int x, y, width, height;
            if (place == null || !Whole(place, "x", out x) || !Whole(place, "y", out y) || !Whole(place, "width", out width) || !Whole(place, "height", out height))
                return;
            Rectangle wanted = new Rectangle(x, y, Math.Max(width, MinimumSize.Width), Math.Max(height, MinimumSize.Height));
            Rectangle titleBar = new Rectangle(wanted.Left, wanted.Top, wanted.Width, 30);
            foreach (Screen candidate in Screen.AllScreens)
            {
                Rectangle reachable = Rectangle.Intersect(candidate.WorkingArea, titleBar);
                if (reachable.Width < 120 || reachable.Height < 20) continue;
                StartPosition = FormStartPosition.Manual;
                Bounds = wanted;
                break;
            }
            object maximized;
            if (place.TryGetValue("maximized", out maximized) && true.Equals(maximized)) WindowState = FormWindowState.Maximized;
        }

        static bool Whole(Dictionary<string, object> values, string name, out int number)
        {
            object value;
            bool found = values.TryGetValue(name, out value) && value is int;
            number = found ? (int)value : 0;
            return found;
        }

        void RememberPlace()
        {
            // A maximized or minimized window is remembered by the place it returns to.
            Rectangle place = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            Dictionary<string, object> values = new Dictionary<string, object>();
            values["x"] = place.X;
            values["y"] = place.Y;
            values["width"] = place.Width;
            values["height"] = place.Height;
            values["maximized"] = WindowState == FormWindowState.Maximized;
            settings.Set(PlaceSetting, values);
            string problem = settings.Save();
            if (problem != null) log.Write("launcher", "The window's place could not be saved in " + paths.SettingsFile + ": " + problem);
        }
    }
}
