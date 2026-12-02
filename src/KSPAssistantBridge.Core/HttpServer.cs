using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace KSPAssistantBridge.Core
{
    public sealed class HttpServer : IDisposable
    {
        static readonly HashSet<string> KnownDocuments = new HashSet<string> { "status", "capabilities", "career", "technologies", "contracts", "launch-complexes", "tooling", "research-queue", "programs", "editor", "telemetry", "catalog/parts", "catalog/engines", "catalog/tanks", "resources", "performance" };
        readonly HttpListener listener = new HttpListener(); readonly DocumentStore store; readonly EventBuffer events;
        readonly SemaphoreSlim slots; readonly string token; volatile bool stopping; Thread acceptThread;
        readonly object rateGate = new object(); double allowance = 40; DateTime lastRequest = DateTime.UtcNow;
        long requests, rejected;
        public long RequestCount { get { return Interlocked.Read(ref requests); } }
        public long RejectedCount { get { return Interlocked.Read(ref rejected); } }
        public HttpServer(DocumentStore store, EventBuffer events, string address, int port, string token, bool allowRemote, int maxRequests = 4)
        {
            bool lan = string.Equals(address, "lan", StringComparison.OrdinalIgnoreCase);
            IPAddress ip = null;
            if (!lan && !IPAddress.TryParse(address, out ip)) throw new ArgumentException("ListenAddress must be 'lan' or an IP address");
            if ((lan || !IPAddress.IsLoopback(ip)) && !allowRemote) throw new ArgumentException("AllowRemote must be true for a LAN listener");
            if (token == null || token.Length < 32 || token.Length > 128) throw new ArgumentException("Token must contain 32..128 characters");
            if (port < 1024 || port > 65535) throw new ArgumentException("Port must be 1024..65535");
            this.store = store; this.events = events; this.token = token; slots = new SemaphoreSlim(maxRequests, maxRequests);
            string host = lan ? "*" : (ip.AddressFamily == System.Net.Sockets.AddressFamily.InterNetworkV6 ? "[" + ip + "]" : ip.ToString());
            // A wildcard API prefix survives a DHCP address change. The installer scopes the firewall to LocalSubnet.
            listener.Prefixes.Add("http://" + host + ":" + port + (lan ? "/api/v1/" : "/"));
            listener.IgnoreWriteExceptions = true;
        }
        public void Start() { listener.Start(); acceptThread = new Thread(Accept) { IsBackground = true, Name = "KSPAssistantBridge HTTP" }; acceptThread.Start(); }
        void Accept()
        {
            while (!stopping)
            {
                HttpListenerContext context;
                try { context = listener.GetContext(); } catch (HttpListenerException) { break; } catch (ObjectDisposedException) { break; }
                if (!slots.Wait(0)) { Interlocked.Increment(ref rejected); Reply(context, 503, Data.Json(Data.Error("busy", "Concurrent request limit reached"))); continue; }
                Task.Run(() => { try { Handle(context); } catch (IOException) { } catch (HttpListenerException) { } catch { try { Reply(context, 500, Data.Json(Data.Error("internal_error", "Request failed"))); } catch { } } finally { try { context.Response.Close(); } catch { } slots.Release(); } });
            }
        }
        public static bool TokenMatches(string expected, string supplied)
        {
            if (supplied == null || supplied.Length > 256) return false;
            int difference = expected.Length ^ supplied.Length;
            for (int i = 0; i < expected.Length; i++) difference |= expected[i] ^ (i < supplied.Length ? supplied[i] : 0);
            return difference == 0;
        }
        bool RateAllowed()
        {
            lock (rateGate) { var now = DateTime.UtcNow; allowance = Math.Min(40, allowance + Math.Max(0, (now - lastRequest).TotalSeconds) * 20); lastRequest = now; if (allowance < 1) return false; allowance--; return true; }
        }
        void Handle(HttpListenerContext c)
        {
            Interlocked.Increment(ref requests);
            string auth = c.Request.Headers["Authorization"];
            if (auth == null || !auth.StartsWith("Bearer ", StringComparison.Ordinal) || !TokenMatches(token, auth.Substring(7))) { Reply(c, 401, Data.Json(Data.Error("unauthorized", "A valid bearer token is required"))); return; }
            if (!RateAllowed()) { Reply(c, 429, Data.Json(Data.Error("rate_limited", "Reduce request frequency"))); return; }
            if (c.Request.HttpMethod != "GET") { c.Response.Headers["Allow"] = "GET"; Reply(c, 405, Data.Json(Data.Error("read_only", "Only GET is supported"))); return; }
            if (c.Request.RawUrl.Length > 4096) { Reply(c, 414, Data.Json(Data.Error("query_too_long", "Query exceeds 4096 characters"))); return; }
            string route = c.Request.Url.AbsolutePath;
            if (!route.StartsWith("/api/v1/", StringComparison.Ordinal)) { Reply(c, 404, Data.Json(Data.Error("not_found", "Unknown API route"))); return; }
            string name = route.Substring(8).TrimEnd('/');
            var view = store.Read();
            if (name == "health") { Reply(c, 200, Data.Json(Data.Map("api_version", 1, "epoch", store.Epoch, "read_only", true, "documents", view.Count, "requests", RequestCount, "rejected", RejectedCount, "cache", store.Metrics()))); return; }
            if (name == "events") { Reply(c, 200, Data.Json(events.Since(Long(c.Request.QueryString["after"], 0), Limit(c.Request.QueryString["limit"]), store.Epoch))); return; }
            if (name == "snapshot")
            {
                var names = (c.Request.QueryString["include"] ?? "status,career,contracts,editor,telemetry").Split(',');
                var documents = new Dictionary<string, object>(); string epoch = null;
                foreach (var item in names)
                {
                    PublishedDocument doc;
                    if (!view.TryGetValue(item, out doc)) continue;
                    epoch = (string)doc.Envelope["epoch"]; documents[item] = doc.Envelope;
                }
                Reply(c, 200, Data.Json(Data.Map("schema_version", 1, "epoch", epoch ?? store.Epoch, "documents", documents))); return;
            }
            if (!KnownDocuments.Contains(name)) { Reply(c, 404, Data.Json(Data.Error("not_found", "Unknown API document"))); return; }
            PublishedDocument document;
            if (!view.TryGetValue(name, out document)) { Reply(c, 503, Data.Json(Data.Error("not_ready", "Document unavailable in this scene or still being captured: " + name))); return; }
            // Catalogs are filtered/paged off-thread from frozen primitive records.
            if (name == "catalog/parts" || name == "catalog/engines" || name == "catalog/tanks" || name == "technologies")
            {
                var data = document.Envelope["data"] as Dictionary<string, object>; object raw;
                var rows = data != null && data.TryGetValue("items", out raw) ? raw as List<object> : null;
                if (rows != null)
                {
                    string search = (c.Request.QueryString["search"] ?? "").Trim(); bool onlyAvailable = c.Request.QueryString["available"] == "true";
                    int offset = (int)Math.Min(100000, Math.Max(0, Long(c.Request.QueryString["offset"], 0))), limit = Limit(c.Request.QueryString["limit"]), total = 0;
                    var page = new List<object>();
                    foreach (var row in rows)
                    {
                        var r = row as Dictionary<string, object>; if (r == null) continue;
                        if (search.Length > 0 && !Contains(r, search)) continue;
                        object available;
                        if (onlyAvailable && (!r.TryGetValue("available", out available) || !(available is bool) || !(bool)available)) continue;
                        if (total++ >= offset && page.Count < limit) page.Add(row);
                    }
                    var envelope = new Dictionary<string, object>(document.Envelope); envelope["data"] = Data.Map("items", page, "total", total, "offset", offset, "limit", limit);
                    Reply(c, 200, Data.Json(envelope)); return;
                }
            }
            if (c.Request.Headers["If-None-Match"] == document.ETag) { c.Response.StatusCode = 304; c.Response.Close(); return; }
            c.Response.Headers["ETag"] = document.ETag; Reply(c, 200, document.Bytes);
        }
        static bool Contains(Dictionary<string, object> r, string term)
        {
            foreach (string key in new[] { "id", "name", "title", "part_name", "configuration" }) { object v; if (r.TryGetValue(key, out v) && v is string && ((string)v).IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0) return true; }
            return false;
        }
        static long Long(string s, long fallback) { long value; return long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out value) ? value : fallback; }
        static int Limit(string s) { return (int)Math.Min(100, Math.Max(1, Long(s, 50))); }
        static void Reply(HttpListenerContext c, int status, byte[] bytes)
        {
            c.Response.StatusCode = status; c.Response.ContentType = "application/json; charset=utf-8"; c.Response.Headers["Cache-Control"] = "no-store";
            c.Response.Headers["X-Content-Type-Options"] = "nosniff"; c.Response.KeepAlive = false; c.Response.ContentLength64 = bytes.Length;
            c.Response.OutputStream.Write(bytes, 0, bytes.Length); c.Response.Close();
        }
        public void Dispose() { stopping = true; listener.Close(); if (acceptThread != null) acceptThread.Join(1000); }
    }
}
