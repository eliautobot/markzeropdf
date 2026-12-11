// The mailbox: how a copy of the launcher that was started later asks the running copy for one more window.
//
// Only one copy of the launcher runs MarkZeroPDF for a set of review records. When Windows starts another
// copy with a PDF to open, that copy opens the PDF in the running service itself, and then needs the running
// copy to show it, because the running copy is the one that keeps the windows. It leaves the address to show
// in this mailbox: a small piece of memory that every copy for the same records can open by name, with a
// lock so that two copies never write at the same moment.
//
// Windows starts one copy for each file a person selects, all at the same instant, perhaps while the first of
// them is still starting the service. No request gets lost, in whatever order things happen, because:
//   - The mailbox is there as long as any copy has it open, whoever opened it first. A copy that leaves a
//     request keeps the mailbox open, and stays, until the request has been taken out.
//   - The running copy takes a request out at the moment it shows the window, and takes none once it has
//     begun to stop.
//   - A copy whose request stays in the mailbox because the running copy ended becomes the running copy
//     itself (Program.cs), starts MarkZeroPDF and shows its file. Requests that other copies left stay in
//     the mailbox until it is ready, and it shows those too: a request names a PDF in the review records,
//     so it is as good for the next running copy as it was for the last.
//
// The mailbox also carries one word from the running copy: that it could not go on (it could not start the
// service, or the service ended by itself) and has told the person so. Copies that wait with a file then
// leave quietly, instead of each trying the same start and showing the same message again.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Text;
using System.Threading;

namespace MarkZeroPDF
{
    sealed class Mailbox : IDisposable
    {
        // Room for a few hundred requests. A request is one short line, such as /?pdf=c3076c91e79a4328.
        const int Size = 16 * 1024;
        const int Mark = 0x31505A4D;        // tells a mailbox that was written apart from memory that is still empty

        readonly MemoryMappedFile memory;
        readonly MemoryMappedViewAccessor view;
        readonly Mutex gate;
        readonly EventWaitHandle posted;

        // Everything in the mailbox. It is read and written as a whole, while the lock is held.
        sealed class Content
        {
            public bool Failed;
            public int LastTicket;
            public readonly List<int> Tickets = new List<int>();
            public readonly List<string> Requests = new List<string>();
        }

        public Mailbox(AppPaths paths)
        {
            memory = MemoryMappedFile.CreateOrOpen(paths.SharedName("mailbox"), Size);
            view = memory.CreateViewAccessor(0, Size);
            gate = new Mutex(false, paths.SharedName("mailbox-lock"));
            posted = new EventWaitHandle(false, EventResetMode.AutoReset, paths.SharedName("mailbox-posted"));
        }

        // Set whenever a request is put in. The running copy waits for it.
        public WaitHandle Posted { get { return posted; } }

        // The running copy's word that it could not go on. The next running copy takes it back when it starts.
        public bool Failed
        {
            get
            {
                Lock();
                try { return Read().Failed; }
                finally { gate.ReleaseMutex(); }
            }
            set
            {
                Lock();
                try
                {
                    Content content = Read();
                    content.Failed = value;
                    Write(content);
                }
                finally { gate.ReleaseMutex(); }
            }
        }

        // Leave a request. Returns its ticket, the number to ask about it later, or 0 when the mailbox is full
        // for the moment.
        public int Post(string request)
        {
            int ticket;
            Lock();
            try
            {
                Content content = Read();
                ticket = content.LastTicket == Int32.MaxValue ? 1 : content.LastTicket + 1;
                content.LastTicket = ticket;
                content.Tickets.Add(ticket);
                content.Requests.Add(request);
                if (!Write(content)) return 0;
            }
            finally { gate.ReleaseMutex(); }
            posted.Set();
            return ticket;
        }

        // Whether a request is still in the mailbox: the running copy has not taken it yet.
        public bool Holds(int ticket)
        {
            Lock();
            try { return Read().Tickets.Contains(ticket); }
            finally { gate.ReleaseMutex(); }
        }

        // Take a request back. For the copy that left it and will now show the file itself, or has given up.
        // False when it was no longer there: the running copy took it first, and shows it.
        public bool Withdraw(int ticket)
        {
            Lock();
            try
            {
                Content content = Read();
                int index = content.Tickets.IndexOf(ticket);
                if (index < 0) return false;
                content.Tickets.RemoveAt(index);
                content.Requests.RemoveAt(index);
                Write(content);
                return true;
            }
            finally { gate.ReleaseMutex(); }
        }

        // Take out the request that has waited longest. Null when the mailbox is empty. For the running copy.
        public string TakeFirst()
        {
            Lock();
            try
            {
                Content content = Read();
                if (content.Requests.Count == 0) return null;
                string request = content.Requests[0];
                content.Tickets.RemoveAt(0);
                content.Requests.RemoveAt(0);
                Write(content);
                return request;
            }
            finally { gate.ReleaseMutex(); }
        }

        void Lock()
        {
            try { gate.WaitOne(); }
            catch (AbandonedMutexException) { }      // a copy was ended while it held the lock; the lock is ours now
        }

        // Memory that no copy has written yet is all zeros and reads as an empty mailbox. So does memory that
        // makes no sense, which a copy ended by force in the middle of writing could leave behind.
        Content Read()
        {
            byte[] bytes = new byte[Size];
            view.ReadArray(0, bytes, 0, Size);
            Content content = new Content();
            using (BinaryReader reader = new BinaryReader(new MemoryStream(bytes)))
            {
                if (reader.ReadInt32() != Mark) return content;
                content.Failed = reader.ReadInt32() != 0;
                content.LastTicket = reader.ReadInt32();
                int count = reader.ReadInt32();
                for (int index = 0; index < count; index++)
                {
                    if (bytes.Length - reader.BaseStream.Position < 8) return new Content();
                    int ticket = reader.ReadInt32(), length = reader.ReadInt32();
                    if (length < 0 || length > bytes.Length - reader.BaseStream.Position) return new Content();
                    content.Tickets.Add(ticket);
                    content.Requests.Add(Encoding.UTF8.GetString(reader.ReadBytes(length)));
                }
            }
            return content;
        }

        // False when it does not fit; the mailbox is then left as it was.
        bool Write(Content content)
        {
            MemoryStream bytes = new MemoryStream();
            using (BinaryWriter writer = new BinaryWriter(bytes))
            {
                writer.Write(Mark);
                writer.Write(content.Failed ? 1 : 0);
                writer.Write(content.LastTicket);
                writer.Write(content.Tickets.Count);
                for (int index = 0; index < content.Tickets.Count; index++)
                {
                    byte[] request = Encoding.UTF8.GetBytes(content.Requests[index]);
                    writer.Write(content.Tickets[index]);
                    writer.Write(request.Length);
                    writer.Write(request);
                }
                writer.Flush();
                if (bytes.Length > Size) return false;
                view.WriteArray(0, bytes.GetBuffer(), 0, (int)bytes.Length);
            }
            return true;
        }

        public void Dispose()
        {
            view.Dispose();
            memory.Dispose();
            gate.Dispose();
            posted.Dispose();
        }
    }
}
