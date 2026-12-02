using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;

namespace KSPAssistantBridge.Core
{
    // Ownership transfer: producers must never mutate an envelope after Offer().
    // One pending value per document, one serializer thread; requests never enter the game thread.
    public sealed class DocumentStore : IDisposable
    {
        readonly object gate = new object();
        readonly Dictionary<string, Dictionary<string, object>> pending = new Dictionary<string, Dictionary<string, object>>();
        Dictionary<string, PublishedDocument> published = new Dictionary<string, PublishedDocument>();
        readonly AutoResetEvent signal = new AutoResetEvent(false);
        readonly Thread worker;
        volatile bool stopping;
        string epoch = "starting";
        long replaced, serialized, serializationErrors, exportErrors;
        readonly string exportDirectory;
        string exportEpoch;
        readonly Dictionary<string, object> exported = new Dictionary<string, object>();
        double serializeMs;
        public event Action<string> SerializationFailed;
        public DocumentStore(string exportDirectory = null)
        {
            this.exportDirectory = exportDirectory;
            worker = new Thread(Work) { IsBackground = true, Name = "KSPAssistantBridge JSON" }; worker.Start();
        }
        public string Epoch { get { lock (gate) return epoch; } }
        public void Reset(string nextEpoch)
        {
            lock (gate) { epoch = nextEpoch; pending.Clear(); Volatile.Write(ref published, new Dictionary<string, PublishedDocument>()); }
        }
        public void Offer(string name, Dictionary<string, object> envelope)
        {
            lock (gate)
            {
                if (stopping || (string)envelope["epoch"] != epoch) return;
                if (pending.ContainsKey(name)) Interlocked.Increment(ref replaced);
                pending[name] = envelope;
            }
            signal.Set();
        }
        public Dictionary<string, PublishedDocument> Read() { return Volatile.Read(ref published); }
        public Dictionary<string, object> Metrics()
        {
            lock (gate) return Data.Map("pending_documents", pending.Count, "coalesced_updates", Interlocked.Read(ref replaced),
                "serialized_documents", Interlocked.Read(ref serialized), "serialization_errors", Interlocked.Read(ref serializationErrors), "export_errors", Interlocked.Read(ref exportErrors), "last_serialization_ms", serializeMs);
        }
        void Work()
        {
            while (!stopping)
            {
                signal.WaitOne(250);
                while (!stopping)
                {
                    string name = null; Dictionary<string, object> envelope = null;
                    lock (gate)
                    {
                        foreach (var p in pending) { name = p.Key; envelope = p.Value; break; }
                        if (name != null) pending.Remove(name);
                    }
                    if (name == null) break;
                    try
                    {
                        var watch = Stopwatch.StartNew(); var doc = new PublishedDocument(envelope); watch.Stop();
                        lock (gate)
                        {
                            if ((string)envelope["epoch"] != epoch) continue;
                            // Discard completed serialization if a newer revision is already pending.
                            Dictionary<string, object> newer;
                            if (pending.TryGetValue(name, out newer) && Convert.ToInt64(newer["revision"]) > Convert.ToInt64(envelope["revision"])) continue;
                            var copy = new Dictionary<string, PublishedDocument>(published); copy[name] = doc;
                            Volatile.Write(ref published, copy); serializeMs = watch.Elapsed.TotalMilliseconds;
                            Interlocked.Increment(ref serialized);
                        }
                        if (exportDirectory != null)
                        {
                            try { Export(name, doc); } catch (IOException) { Interlocked.Increment(ref exportErrors); } catch (UnauthorizedAccessException) { Interlocked.Increment(ref exportErrors); }
                        }
                    }
                    catch (Exception ex) { Interlocked.Increment(ref serializationErrors); var handler = SerializationFailed; if (handler != null) handler(ex.GetType().Name); }
                }
            }
        }
        void Export(string name, PublishedDocument doc)
        {
            string docEpoch = (string)doc.Envelope["epoch"];
            if (docEpoch != Epoch) return;
            string folder = Path.Combine(exportDirectory, docEpoch); Directory.CreateDirectory(folder);
            string filename = name.Replace('/', '_') + ".json";
            AtomicWrite(Path.Combine(folder, filename), doc.Bytes);
            if (docEpoch != Epoch) return;
            if (exportEpoch != docEpoch) { exported.Clear(); exportEpoch = docEpoch; }
            exported[name] = Data.Map("path", docEpoch + "/" + filename, "revision", doc.Envelope["revision"], "etag", doc.ETag);
            AtomicWrite(Path.Combine(exportDirectory, "manifest.json"), Data.Json(Data.Map("schema_version", 1, "epoch", docEpoch,
                "exported_utc", DateTime.UtcNow.ToString("o"), "documents", new Dictionary<string, object>(exported))));
            // The files are an ephemeral cache, not a flight log. Bound storage to three contexts.
            if (exported.Count == 1)
            {
                var folders = Directory.GetDirectories(exportDirectory).Where(x => { Guid id; return Guid.TryParseExact(Path.GetFileName(x), "N", out id); }).OrderByDescending(Directory.GetCreationTimeUtc).ToArray();
                foreach (var old in folders.Skip(3)) if (old != folder) { try { Directory.Delete(old, true); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
            }
        }
        static void AtomicWrite(string path, byte[] bytes)
        {
            string temporary = path + ".tmp";
            using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None)) stream.Write(bytes, 0, bytes.Length);
            if (File.Exists(path)) File.Replace(temporary, path, null); else File.Move(temporary, path);
        }
        public void Dispose() { stopping = true; signal.Set(); if (worker.Join(2000)) signal.Dispose(); }
    }
    public sealed class EventBuffer
    {
        readonly object gate = new object(); readonly Queue<Dictionary<string, object>> events = new Queue<Dictionary<string, object>>();
        readonly int capacity; long sequence;
        public long LatestSequence { get { lock (gate) return sequence; } }
        public EventBuffer(int capacity = 1000) { this.capacity = capacity; }
        public void Add(string epoch, string type, double ut, object detail)
        {
            lock (gate) { events.Enqueue(Data.Map("sequence", ++sequence, "epoch", epoch, "type", type, "ut_s", Data.Number(ut), "detail", detail)); while (events.Count > capacity) events.Dequeue(); }
        }
        public Dictionary<string, object> Since(long after, int limit, string epoch)
        {
            lock (gate)
            {
                var list = new List<object>(); long oldest = events.Count == 0 ? sequence + 1 : Convert.ToInt64(events.Peek()["sequence"]);
                foreach (var e in events) if (Convert.ToInt64(e["sequence"]) > after && (string)e["epoch"] == epoch && list.Count < limit) list.Add(e);
                return Data.Map("epoch", epoch, "latest_sequence", sequence, "oldest_retained_sequence", oldest, "gap", after > 0 && after < oldest - 1, "items", list);
            }
        }
    }
}
