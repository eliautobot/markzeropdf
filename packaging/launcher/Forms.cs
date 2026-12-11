// The launcher's own small windows: the one that says what is being waited for, the message when starting
// fails, and the stand-in for an app window on a computer where neither Edge nor Chrome can open one.
using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    // Shown while the person waits: "Starting MarkZeroPDF…" while the service starts, "Opening plans.pdf…" while
    // a PDF is being opened.
    sealed class WaitingForm : Form
    {
        public const string Starting = "Starting MarkZeroPDF…";

        readonly Label label;

        public WaitingForm(string text)
        {
            Ui.Prepare(this, AppInfo.Name);
            TableLayoutPanel column = Ui.NewColumn(this);
            label = Ui.NewLabel(text, 400, true);
            column.Controls.Add(label);
            ProgressBar progress = new ProgressBar();
            progress.Style = ProgressBarStyle.Marquee;
            progress.MarqueeAnimationSpeed = 30;
            progress.Size = new Size(320, 14);
            progress.Margin = new Padding(0, 4, 0, 4);
            column.Controls.Add(progress);
        }

        // What to say while a PDF is being opened. The name is the file's own, without its folder.
        public static string Opening(string name)
        {
            return "Opening " + name + "…";
        }

        public void Say(string text)
        {
            if (label.Text != text) label.Text = text;
        }
    }

    // Shown when MarkZeroPDF cannot start, or stops by itself: what happened, the end of the log, and where the log is.
    sealed class FailureForm : Form
    {
        public FailureForm(string heading, string explanation, string logTail, string logFile)
        {
            Ui.Prepare(this, AppInfo.Name);
            TableLayoutPanel column = Ui.NewColumn(this);
            column.Controls.Add(Ui.NewLabel(heading, 600, true));
            column.Controls.Add(Ui.NewLabel(explanation, 600, false));
            column.Controls.Add(Ui.NewLabel("The end of the log:", 600, false));
            TextBox log = new TextBox();
            log.Multiline = true;
            log.ReadOnly = true;
            log.ScrollBars = ScrollBars.Vertical;      // long lines wrap, so nothing is hidden off to the side
            log.Font = new Font(FontFamily.GenericMonospace, SystemFonts.MessageBoxFont.Size);
            log.Size = new Size(600, 200);
            log.Text = logTail;
            log.Margin = new Padding(0, 0, 0, 10);
            column.Controls.Add(log);
            column.Controls.Add(Ui.NewLabel("The whole log is in:\r\n" + logFile, 600, false));
            Button close = Ui.NewButton("Close", delegate { Close(); });
            Button folder = Ui.NewButton("Open log folder", delegate { Ui.OpenWithWindows(Path.GetDirectoryName(logFile)); });
            column.Controls.Add(Ui.ButtonRow(folder, close));
            AcceptButton = close;
            CancelButton = close;
            Shown += delegate { log.Select(log.TextLength, 0); log.ScrollToCaret(); close.Select(); };
        }
    }

    // The stand-in when no browser can show an app window: MarkZeroPDF opens as a normal page in the default
    // browser, and this small window is what keeps it running. Closing it stops MarkZeroPDF.
    sealed class StatusWindow : Form, IAppWindow
    {
        string url;
        bool stopping;
        Action opened, closed;

        // Written out in full because a Form already has an event named Closed, with another meaning.
        event Action IAppWindow.Opened { add { opened += value; } remove { opened -= value; } }
        event Action<string> IAppWindow.Unavailable { add { } remove { } }      // this kind is always available
        event Action IAppWindow.Closed { add { closed += value; } remove { closed -= value; } }

        public StatusWindow()
        {
            Ui.Prepare(this, AppInfo.Name);
        }

        public string Kind { get { return "default browser with a status window"; } }

        public void Open(string address)
        {
            // The window names MarkZeroPDF's own address, and its button opens the start screen, also when the
            // first page to show is a PDF that was opened on its own.
            url = new Uri(address).GetLeftPart(UriPartial.Authority);
            TableLayoutPanel column = Ui.NewColumn(this);
            column.Controls.Add(Ui.NewLabel("MarkZeroPDF is running", 420, true));
            column.Controls.Add(Ui.NewLabel("It opens as a page in your browser:\r\n" + url, 420, false));
            column.Controls.Add(Ui.NewLabel("Keep this window open while you work. Quit stops MarkZeroPDF. Everything you saved stays saved.", 420, false));
            Button open = Ui.NewButton("Open MarkZeroPDF", delegate { ShowPage(); });
            Button quit = Ui.NewButton("Quit", delegate { Close(); });
            column.Controls.Add(Ui.ButtonRow(open, quit));
            AcceptButton = open;
            FormClosed += delegate { if (!stopping && closed != null) closed(); };
            Show();
            ShowPage(address);
            if (opened != null) opened();
        }

        void ShowPage()
        {
            ShowPage(url);
        }

        void ShowPage(string address)
        {
            if (!Ui.OpenWithWindows(address))
                MessageBox.Show(this, "Windows could not open a browser. Open this address in a browser yourself:\r\n\r\n" + address,
                    AppInfo.Name, MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        // One more page in the default browser. Whether it becomes a window or a tab there is the browser's choice.
        bool IAppWindow.OpenAnother(string address)
        {
            ShowPage(address);
            return true;
        }

        string[] IAppWindow.Unshown()
        {
            return new string[0];
        }

        bool IAppWindow.Activate()
        {
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            return true;
        }

        void IAppWindow.Close()
        {
            stopping = true;
            Close();
        }
    }
}
