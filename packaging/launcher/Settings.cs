// The small settings file app.json: the port the service uses, and whatever the app window wants remembered.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;

namespace MarkZeroPDF
{
    sealed class Settings
    {
        readonly string file;
        readonly Dictionary<string, object> values;

        Settings(string file, Dictionary<string, object> values)
        {
            this.file = file;
            this.values = values;
        }

        // A missing or unreadable file gives empty settings. It is written afresh the next time something is saved.
        public static Settings Load(string file)
        {
            Dictionary<string, object> values = null;
            try
            {
                if (File.Exists(file))
                    values = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(file, Encoding.UTF8));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (ArgumentException) { }
            catch (InvalidOperationException) { }
            return new Settings(file, values ?? new Dictionary<string, object>());
        }

        public object Get(string name)
        {
            object value;
            return values.TryGetValue(name, out value) ? value : null;
        }

        public void Set(string name, object value)
        {
            values[name] = value;
        }

        // The port the service used last time. The app's sign-in cookie and the ChatGPT sign-in address both
        // carry the port, so it has to stay the same from one start to the next.
        public int? Port
        {
            get
            {
                object value = Get("port");
                if (value is int && (int)value >= 1 && (int)value <= 65535) return (int)value;
                return null;
            }
            set { Set("port", value.Value); }
        }

        // Returns null when saved, or the reason it could not be.
        public string Save()
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                string partial = file + ".new";
                File.WriteAllText(partial, new JavaScriptSerializer().Serialize(values), new UTF8Encoding(false));
                if (File.Exists(file)) File.Replace(partial, file, null);
                else File.Move(partial, file);
                return null;
            }
            catch (IOException problem) { return problem.Message; }
            catch (UnauthorizedAccessException problem) { return problem.Message; }
        }
    }
}
