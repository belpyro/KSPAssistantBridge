using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace KSPAssistantBridge.Core
{
    public static class Data
    {
        public static Dictionary<string, object> Map(params object[] pairs)
        {
            var d = new Dictionary<string, object>(StringComparer.Ordinal);
            for (int i = 0; i < pairs.Length; i += 2) d[(string)pairs[i]] = pairs[i + 1];
            return d;
        }
        public static object Number(double n) { return double.IsNaN(n) || double.IsInfinity(n) ? null : (object)n; }
        public static string Text(object value) { return value == null ? null : Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture); }
        // Primitive-only encoder: no CLR type metadata, reflection or dependency DLLs.
        // Encoding runs on the serializer/network workers, never on Unity's thread.
        public static byte[] Json(object value)
        {
            var text = new StringBuilder(4096); int nodes = 0; WriteJson(text, value, 0, ref nodes);
            return Encoding.UTF8.GetBytes(text.ToString());
        }
        static void WriteJson(StringBuilder text, object value, int depth, ref int nodes)
        {
            if (depth > 48 || ++nodes > 2000000) throw new InvalidOperationException("JSON complexity limit exceeded");
            if (value == null) { text.Append("null"); return; }
            var str = value as string; if (str != null) { WriteString(text, str); return; }
            if (value is bool) { text.Append((bool)value ? "true" : "false"); return; }
            var map = value as IDictionary<string, object>;
            if (map != null)
            {
                text.Append('{'); bool first = true;
                foreach (var entry in map) { if (!first) text.Append(','); first = false; WriteString(text, entry.Key); text.Append(':'); WriteJson(text, entry.Value, depth + 1, ref nodes); }
                text.Append('}'); return;
            }
            var list = value as IEnumerable;
            if (list != null)
            {
                text.Append('['); bool first = true;
                foreach (var item in list) { if (!first) text.Append(','); first = false; WriteJson(text, item, depth + 1, ref nodes); }
                text.Append(']'); return;
            }
            if (value is double || value is float || value is decimal)
            {
                double n = Convert.ToDouble(value); text.Append(double.IsNaN(n) || double.IsInfinity(n) ? "null" : Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture)); return;
            }
            if (value is int || value is long || value is short || value is byte || value is uint || value is ulong || value is ushort)
            { text.Append(Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture)); return; }
            throw new InvalidOperationException("Non-primitive object in snapshot: " + value.GetType().FullName);
        }
        static void WriteString(StringBuilder text, string value)
        {
            text.Append('"');
            foreach (char ch in value)
            {
                if (ch == '"' || ch == '\\') { text.Append('\\'); text.Append(ch); }
                else if (ch < 32 || char.IsSurrogate(ch)) { text.Append("\\u"); text.Append(((int)ch).ToString("x4")); }
                else text.Append(ch);
            }
            text.Append('"');
        }
        public static Dictionary<string, object> Error(string code, string message) { return Map("error", code, "message", message); }
    }
    public sealed class Capture
    {
        public string Epoch, Scene, SaveId, VesselId;
        public double UniversalTime;
        public Dictionary<string, object> Envelope(string name, long revision, object data, bool available, string warning)
        {
            return Data.Map("schema_version", 1, "document", name, "epoch", Epoch, "revision", revision,
                "scene", Scene, "save_id", SaveId, "vessel_id", VesselId, "captured_ut_s", Data.Number(UniversalTime),
                "captured_utc", DateTime.UtcNow.ToString("o"), "available", available,
                "warnings", new List<object>(warning == null ? new object[0] : new object[] { warning }), "data", data);
        }
    }
    public sealed class PublishedDocument
    {
        public readonly Dictionary<string, object> Envelope;
        public readonly byte[] Bytes;
        public readonly string ETag;
        public PublishedDocument(Dictionary<string, object> envelope)
        {
            Envelope = envelope; Bytes = Data.Json(envelope);
            ETag = "\"" + envelope["epoch"] + "-" + envelope["document"] + "-" + envelope["revision"] + "\"";
        }
    }
}
