// The two windows of Setup: one to install or update, one to confirm removing.
using System;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    // One window with three views, shown one at a time: choose, working, done.
    sealed class InstallForm : Form
    {
        const int TextWidth = 500;

        readonly SetupOptions options;
        readonly object gate = new object();
        readonly TableLayoutPanel choosing, working, done;
        readonly TextBox folderBox = new TextBox();
        readonly CheckBox desktopBox = new CheckBox();
        readonly Label workingStatus, doneHeading, doneDetails;
        readonly ProgressBar progress = new ProgressBar();
        readonly Button startButton;
        bool cancelled, copying;        // read and changed only inside lock (gate): the window and the worker both use them
        string installedFolder;

        public int ExitCode = SetupOptions.Cancelled;

        public InstallForm(SetupOptions options)
        {
            this.options = options;
            Ui.Prepare(this, AppInfo.Name + " Setup");
            TableLayoutPanel views = Ui.NewColumn(this);

            // View 1: what this is, where it goes, and the one choice.
            choosing = NewView(views);
            choosing.Controls.Add(Ui.NewLabel(AppInfo.Name + " " + BuildInfo.Version, TextWidth, true));
            choosing.Controls.Add(Ui.NewLabel("Review plan sets, mark up PDFs and measure, on your own computer. " +
                "Setup installs MarkZeroPDF for you alone. It needs no administrator rights.", TextWidth, false));
            string listedFolder = options.NoRegister ? null : Installation.RegisteredFolder();
            string listedVersion = options.NoRegister ? null : Installation.RegisteredVersion();
            if (listedFolder != null)
                choosing.Controls.Add(Ui.NewLabel("Version " + (listedVersion ?? "unknown") + " is installed. Setup replaces it with this version. " +
                    "Your review records are not changed.", TextWidth, false));
            Label where = Ui.NewLabel("Install in this folder:", TextWidth, false);
            where.Margin = new Padding(0, 6, 0, 4);
            choosing.Controls.Add(where);
            FlowLayoutPanel folderRow = new FlowLayoutPanel();
            folderRow.AutoSize = true;
            folderRow.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            folderRow.WrapContents = false;
            folderRow.Margin = new Padding(0, 0, 0, 10);
            folderBox.Width = TextWidth - 110;
            folderBox.Margin = new Padding(0, 3, 0, 0);
            folderBox.Text = options.Folder ?? listedFolder ?? Installation.DefaultFolder();
            folderRow.Controls.Add(folderBox);
            folderRow.Controls.Add(Ui.NewButton("Browse…", delegate { Browse(); }));
            choosing.Controls.Add(folderRow);
            desktopBox.Text = "Desktop shortcut";
            desktopBox.AutoSize = true;
            desktopBox.Checked = !options.NoShortcuts && !options.NoDesktop;
            desktopBox.Enabled = !options.NoShortcuts;
            desktopBox.Margin = new Padding(0, 0, 0, 12);
            choosing.Controls.Add(desktopBox);
            Label notice = Ui.NewLabel("MarkZeroPDF is open source under the MIT License. It comes with other open-source components, " +
                "each under its own license; the PDF engine PyMuPDF is under the GNU Affero General Public License version 3. " +
                "After installing, all license texts are in the \"licenses\" folder of the program.", TextWidth, false);
            notice.ForeColor = SystemColors.GrayText;
            choosing.Controls.Add(notice);
            Button install = Ui.NewButton(listedFolder != null ? "Update" : "Install", delegate { Begin(); });
            Button cancel = Ui.NewButton("Cancel", delegate { Close(); });
            choosing.Controls.Add(Ui.ButtonRow(install, cancel));
            AcceptButton = install;
            CancelButton = cancel;

            // View 2: progress.
            working = NewView(views);
            working.Controls.Add(Ui.NewLabel("Installing MarkZeroPDF…", TextWidth, true));
            workingStatus = Ui.NewLabel("Checking that MarkZeroPDF is not running…", TextWidth, false);
            workingStatus.MinimumSize = new Size(TextWidth, 0);
            working.Controls.Add(workingStatus);
            progress.Size = new Size(TextWidth, 16);
            progress.Margin = new Padding(0, 4, 0, 8);
            working.Controls.Add(progress);

            // View 3: how it went.
            done = NewView(views);
            doneHeading = Ui.NewLabel("", TextWidth, true);
            doneDetails = Ui.NewLabel("", TextWidth, false);
            doneDetails.MinimumSize = new Size(TextWidth, 0);
            done.Controls.Add(doneHeading);
            done.Controls.Add(doneDetails);
            startButton = Ui.NewButton("Start MarkZeroPDF", delegate { StartApp(); });
            done.Controls.Add(Ui.ButtonRow(startButton, Ui.NewButton("Close", delegate { Close(); })));

            ShowView(choosing);
            FormClosing += delegate(object sender, FormClosingEventArgs closing)
            {
                // While files are being written, closing would leave half a program behind.
                lock (gate)
                {
                    if (copying) closing.Cancel = true;
                    else cancelled = true;
                }
            };
        }

        static TableLayoutPanel NewView(TableLayoutPanel views)
        {
            TableLayoutPanel view = new TableLayoutPanel();
            view.ColumnCount = 1;
            view.AutoSize = true;
            view.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            view.Margin = new Padding(0);
            views.Controls.Add(view);
            return view;
        }

        void ShowView(TableLayoutPanel view)
        {
            choosing.Visible = view == choosing;
            working.Visible = view == working;
            done.Visible = view == done;
        }

        void Browse()
        {
            using (FolderBrowserDialog dialog = new FolderBrowserDialog())
            {
                dialog.Description = "Choose the folder to hold the MarkZeroPDF folder.";
                dialog.ShowNewFolderButton = true;
                if (dialog.ShowDialog(this) == DialogResult.OK) folderBox.Text = Path.Combine(dialog.SelectedPath, AppInfo.Name);
            }
        }

        void Begin()
        {
            string problem = SetupWork.FolderProblem(folderBox.Text.Trim());
            if (problem != null)
            {
                MessageBox.Show(this, problem, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            SetupWork.Plan plan = new SetupWork.Plan();
            plan.Folder = Installation.Normalize(folderBox.Text.Trim());
            plan.StartMenuShortcut = !options.NoShortcuts;
            plan.DesktopShortcut = !options.NoShortcuts && desktopBox.Checked;
            plan.Register = !options.NoRegister;
            string newer = SetupWork.NewerVersionInPlace(plan);
            if (newer != null && MessageBox.Show(this, "Version " + newer + " is installed, which is newer than this one (" + BuildInfo.Version + ").\r\n\r\n" +
                    "Replace it with the older version? Records made with the newer version may not open in the older one.",
                    Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            ShowView(working);
            ThreadPool.QueueUserWorkItem(delegate { Work(plan); });
        }

        // Runs on a worker thread, so the window stays alive while files are copied.
        void Work(SetupWork.Plan plan)
        {
            string failure = null;
            try
            {
                // MarkZeroPDF is never closed for the person. Setup says so and waits.
                bool said = false;
                while (SetupWork.RunningPrograms(plan).Count > 0)
                {
                    lock (gate) { if (cancelled) return; }
                    if (!said) Tell(delegate { workingStatus.Text = "MarkZeroPDF is running. Close its window, and Setup continues by itself."; });
                    said = true;
                    Thread.Sleep(1000);
                }
                lock (gate)
                {
                    if (cancelled) return;
                    copying = true;
                }
                Tell(delegate { workingStatus.Text = "Copying the program…"; });
                SetupWork.Install(plan, delegate(int percent) { Tell(delegate { progress.Value = percent; }); });
            }
            catch (Exception problem)
            {
                if (!(problem is IOException || problem is UnauthorizedAccessException || problem is InvalidDataException)) throw;
                failure = problem.Message;
            }
            Tell(delegate { Finished(plan, failure); });
        }

        void Tell(MethodInvoker change)
        {
            try { BeginInvoke(change); }
            catch (InvalidOperationException) { }        // the window is gone
        }

        void Finished(SetupWork.Plan plan, string failure)
        {
            lock (gate) { copying = false; }
            if (failure == null)
            {
                ExitCode = SetupOptions.Done;
                installedFolder = plan.Folder;
                doneHeading.Text = "MarkZeroPDF is installed.";
                doneDetails.Text = (plan.StartMenuShortcut ? "You find it in the Start menu" + (plan.DesktopShortcut ? " and on the desktop." : ".") + "\r\n\r\n" : "") +
                    "Your review records are kept in your own folder:\r\n" + AppInfo.DefaultRecordsFolder() + "\r\n" +
                    "Updating or removing the program does not change them.";
            }
            else
            {
                ExitCode = SetupOptions.Failed;
                doneHeading.Text = "Setup could not finish.";
                doneDetails.Text = failure + "\r\n\r\nYour review records were not touched. Close MarkZeroPDF if it is running, then run Setup again.";
                startButton.Visible = false;
            }
            ShowView(done);
        }

        void StartApp()
        {
            if (Ui.OpenWithWindows(Path.Combine(installedFolder, AppInfo.LauncherFile))) Close();
            else MessageBox.Show(this, "MarkZeroPDF could not be started from here. Start it from the Start menu.", Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
    }

    // Asks before removing, and says plainly what happens to the review records.
    sealed class UninstallForm : Form
    {
        readonly CheckBox recordsBox = new CheckBox();

        public bool RecordsToo { get { return recordsBox.Checked; } }

        public UninstallForm(string folder, bool listedInWindows)
        {
            const int TextWidth = 500;
            Ui.Prepare(this, "Remove " + AppInfo.Name);
            TableLayoutPanel column = Ui.NewColumn(this);
            column.Controls.Add(Ui.NewLabel("Remove MarkZeroPDF from this computer?", TextWidth, true));
            column.Controls.Add(Ui.NewLabel("This removes the program in:\r\n" + folder +
                (listedInWindows ? "\r\nwith its shortcuts and its entry in the list of installed apps." : ""), TextWidth, false));
            if (listedInWindows)
            {
                column.Controls.Add(Ui.NewLabel("Your review records (projects, documents, comments and saved connections) are kept. They are in:\r\n" +
                    AppInfo.UserFolder() + "\r\nInstall MarkZeroPDF again later and you continue where you stopped.", TextWidth, false));
                recordsBox.Text = "Also delete my review records and settings. This cannot be undone.";
                recordsBox.AutoSize = true;
                recordsBox.Margin = new Padding(0, 2, 0, 10);
                column.Controls.Add(recordsBox);
            }
            else
            {
                column.Controls.Add(Ui.NewLabel("Review records are not touched.", TextWidth, false));
            }
            Button remove = Ui.NewButton("Remove", delegate { Confirm(); });
            Button cancel = Ui.NewButton("Cancel", delegate { DialogResult = DialogResult.Cancel; });
            column.Controls.Add(Ui.ButtonRow(remove, cancel));
            CancelButton = cancel;
            Shown += delegate { cancel.Select(); };
        }

        void Confirm()
        {
            if (recordsBox.Checked && MessageBox.Show(this, "Delete all your review records and settings in\r\n" + AppInfo.UserFolder() + " ?\r\n\r\nThey cannot be brought back.",
                    Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            DialogResult = DialogResult.OK;
        }
    }
}
