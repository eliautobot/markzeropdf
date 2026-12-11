// What was asked for on the command line.
using System;
using System.Collections.Generic;
using System.Globalization;

namespace MarkZeroPDF
{
    sealed class Options
    {
        public bool NoWindow;       // run the service without opening a window, until stopped
        public bool Quit;           // stop the copy that is running for the same records
        public bool Help;
        public int? Port;           // use exactly this port, this time only
        public string Data;         // keep the review records in this folder
        public string UrlFile;      // write the address of the service into this file
        public string Error;        // set when the command line cannot be understood

        // The PDFs to open, as they were written. Windows starts the program this way when a person chooses
        // MarkZeroPDF under "Open with": the file's whole path is the only argument.
        public readonly List<string> Files = new List<string>();

        public const string Usage =
            "MarkZeroPDF.exe [<PDF file> ...] [--no-window] [--port N] [--data <folder>] [--url-file <file>] [--quit]\r\n\r\n" +
            "  (nothing)           Start MarkZeroPDF and open its window. Closing its last window stops it.\r\n" +
            "  <PDF file>          Open this PDF on its own, outside any project, in a window of its own. When\r\n" +
            "                      MarkZeroPDF is running already, the running copy shows it in one more window.\r\n" +
            "  --no-window         Start the service without a window and keep it running until this program\r\n" +
            "                      is stopped. The address is written to standard output, when that is\r\n" +
            "                      redirected, and to the file named with --url-file. With a PDF file: the PDF\r\n" +
            "                      is opened in the service, and the address that shows it is written on the\r\n" +
            "                      next line (an empty line when it could not be opened).\r\n" +
            "  --port N            Use port N this time, instead of the remembered one.\r\n" +
            "  --data <folder>     Keep the review records in this folder.\r\n" +
            "  --url-file <file>   Write the address of the running service into this file.\r\n" +
            "  --quit              Stop the copy of MarkZeroPDF that is running for the same records.\r\n" +
            "  --help              Show this text.";

        public static Options Parse(string[] arguments)
        {
            Options options = new Options();
            // Looked for first, so that a mistake elsewhere on the command line is reported without a message window.
            foreach (string argument in arguments)
                if (String.Equals(argument, "--no-window", StringComparison.OrdinalIgnoreCase)) options.NoWindow = true;
            for (int index = 0; index < arguments.Length; index++)
            {
                string name = arguments[index], value = null;
                // Whatever does not begin with a dash is a file. Windows hands over whole paths, which never do;
                // a file whose own name begins with a dash can be written with its folder, as in .\-plan.pdf.
                if (name.Length > 0 && name[0] != '-' && name != "/?")
                {
                    options.Files.Add(name);
                    continue;
                }
                int equals = name.IndexOf('=');
                if (name.StartsWith("--", StringComparison.Ordinal) && equals > 0)
                {
                    value = name.Substring(equals + 1);
                    name = name.Substring(0, equals);
                }
                switch (name.ToLowerInvariant())
                {
                    case "--no-window": options.NoWindow = true; break;
                    case "--quit": options.Quit = true; break;
                    case "--help": case "-h": case "/?": options.Help = true; break;
                    case "--port":
                    case "--data":
                    case "--url-file":
                        if (value == null && index + 1 < arguments.Length) value = arguments[++index];
                        if (String.IsNullOrEmpty(value)) { options.Error = name + " needs a value."; return options; }
                        if (name.ToLowerInvariant() == "--data") options.Data = value;
                        else if (name.ToLowerInvariant() == "--url-file") options.UrlFile = value;
                        else
                        {
                            int port;
                            if (!Int32.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out port) || port < 1 || port > 65535)
                            {
                                options.Error = "--port needs a number from 1 to 65535, not \"" + value + "\".";
                                return options;
                            }
                            options.Port = port;
                        }
                        break;
                    case "":
                        options.Error = "An empty file name was given.";
                        return options;
                    default:
                        options.Error = "Unknown switch: " + arguments[index];
                        return options;
                }
            }
            if (options.Quit && options.Files.Count > 0) options.Error = "--quit stops MarkZeroPDF, so it cannot be given together with a file to open.";
            return options;
        }
    }
}
