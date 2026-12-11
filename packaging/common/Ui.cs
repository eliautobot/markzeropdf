// Building blocks for the small windows of the launcher and of Setup, so they all look and behave alike.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace MarkZeroPDF
{
    static class Ui
    {
        // The icon of the program that is running. The build stores the icon file in the program as plain data,
        // with every size it was made in, so each place a window shows it (title bar, taskbar, Alt+Tab) gets the
        // picture made for that size. The icon Windows hands out for a program file is one size, stretched to fit.
        public static Icon AppIcon()
        {
            try
            {
                using (Stream stored = typeof(Ui).Assembly.GetManifestResourceStream("Icon"))
                {
                    if (stored != null) return new Icon(stored);
                }
            }
            catch (ArgumentException) { }
            try { return Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
            catch (ArgumentException) { return SystemIcons.Application; }
            catch (IOException) { return SystemIcons.Application; }
        }

        // Settings every window shares: the system font, the app icon, and a fixed frame that fits its content.
        public static void Prepare(Form form, string title)
        {
            form.Text = title;
            form.Icon = AppIcon();
            form.Font = SystemFonts.MessageBoxFont;
            form.AutoScaleMode = AutoScaleMode.Font;
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = false;
            form.StartPosition = FormStartPosition.CenterScreen;
            form.AutoSize = true;
            form.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            form.Padding = new Padding(18);
        }

        // A column that stacks its controls and grows to fit them.
        public static TableLayoutPanel NewColumn(Control parent)
        {
            TableLayoutPanel column = new TableLayoutPanel();
            column.ColumnCount = 1;
            column.AutoSize = true;
            column.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            column.Location = new Point(parent.Padding.Left, parent.Padding.Top);
            column.Margin = new Padding(0);
            parent.Controls.Add(column);
            return column;
        }

        // Text that wraps at the given width. A heading is set a little larger.
        public static Label NewLabel(string text, int width, bool heading)
        {
            Label label = new Label();
            label.Text = text;
            label.AutoSize = true;
            label.MaximumSize = new Size(width, 0);
            label.Margin = new Padding(0, 0, 0, 10);
            label.UseMnemonic = false;
            if (heading) label.Font = new Font(SystemFonts.MessageBoxFont.FontFamily, SystemFonts.MessageBoxFont.Size + 3F);
            return label;
        }

        public static Button NewButton(string text, EventHandler click)
        {
            Button button = new Button();
            button.Text = text;
            button.AutoSize = true;
            button.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            button.Padding = new Padding(10, 3, 10, 3);
            button.Margin = new Padding(8, 0, 0, 0);
            button.Click += click;
            return button;
        }

        // A row of buttons at the right edge, in the order given.
        public static FlowLayoutPanel ButtonRow(params Button[] buttons)
        {
            FlowLayoutPanel row = new FlowLayoutPanel();
            row.FlowDirection = FlowDirection.RightToLeft;
            row.AutoSize = true;
            row.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            row.Anchor = AnchorStyles.Right;
            row.Margin = new Padding(0, 8, 0, 0);
            for (int index = buttons.Length - 1; index >= 0; index--) row.Controls.Add(buttons[index]);
            return row;
        }

        // Open a folder, a file or a web address with whatever Windows uses for it. False when nothing could open it.
        public static bool OpenWithWindows(string target)
        {
            try
            {
                using (Process.Start(target)) { }
                return true;
            }
            catch (Win32Exception) { return false; }
            catch (InvalidOperationException) { return false; }
            catch (FileNotFoundException) { return false; }
        }
    }
}
