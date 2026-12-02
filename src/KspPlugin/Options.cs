using System;
using System.IO;
using System.Globalization;
using System.Security.Cryptography;

namespace KSPAssistantBridge.Plugin
{
    internal sealed class Options
    {
        public string ListenAddress = "127.0.0.1", ConnectionHost, Token;
        public string ConnectionUrl
        {
            get
            {
                string host = ConnectionHost;
                if (string.IsNullOrEmpty(host))
                    host = string.Equals(ListenAddress, "lan", StringComparison.OrdinalIgnoreCase)
                        ? Environment.MachineName.ToLowerInvariant() + ".local" : ListenAddress;
                if (host.IndexOf(':') >= 0 && !host.StartsWith("[", StringComparison.Ordinal)) host = "[" + host + "]";
                return "http://" + host + ":" + Port;
            }
        }
        public int Port = 18712, TelemetryHz = 5;
        public double MainThreadBudgetMs = 2, SlowIntervalS = 5;
        public bool AllowRemote, ExportSnapshots;
        public string FilePath;
        public static Options Load()
        {
            var o = new Options(); o.FilePath = Path.Combine(KSPUtil.ApplicationRootPath, "GameData/KSPAssistantBridge/PluginData/settings.cfg");
            var loaded = File.Exists(o.FilePath) ? ConfigNode.Load(o.FilePath) : null;
            var n = loaded == null ? null : (loaded.GetNode("KSPAssistantBridge") ?? loaded);
            if (n != null)
            {
                o.ListenAddress = n.GetValue("listenAddress") ?? o.ListenAddress;
                o.ConnectionHost = n.GetValue("connectionHost");
                o.Token = n.GetValue("token");
                int value; double number; bool flag;
                if (int.TryParse(n.GetValue("port"), out value)) o.Port = value;
                if (int.TryParse(n.GetValue("telemetryHz"), out value)) o.TelemetryHz = Math.Max(1, Math.Min(20, value));
                if (double.TryParse(n.GetValue("mainThreadBudgetMs"), NumberStyles.Float, CultureInfo.InvariantCulture, out number)) o.MainThreadBudgetMs = Math.Max(0.25, Math.Min(5, number));
                if (double.TryParse(n.GetValue("slowIntervalS"), NumberStyles.Float, CultureInfo.InvariantCulture, out number)) o.SlowIntervalS = Math.Max(2, Math.Min(60, number));
                if (bool.TryParse(n.GetValue("allowRemote"), out flag)) o.AllowRemote = flag;
                if (bool.TryParse(n.GetValue("exportSnapshots"), out flag)) o.ExportSnapshots = flag;
            }
            if (string.IsNullOrEmpty(o.Token))
            {
                var bytes = new byte[32]; using (var random = RandomNumberGenerator.Create()) random.GetBytes(bytes);
                o.Token = BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
                var save = new ConfigNode("KSPAssistantBridge"); save.AddValue("listenAddress", o.ListenAddress); save.AddValue("port", o.Port); save.AddValue("allowRemote", o.AllowRemote);
                if (!string.IsNullOrEmpty(o.ConnectionHost)) save.AddValue("connectionHost", o.ConnectionHost);
                save.AddValue("exportSnapshots", o.ExportSnapshots); save.AddValue("telemetryHz", o.TelemetryHz); save.AddValue("mainThreadBudgetMs", o.MainThreadBudgetMs.ToString(CultureInfo.InvariantCulture)); save.AddValue("slowIntervalS", o.SlowIntervalS.ToString(CultureInfo.InvariantCulture)); save.AddValue("token", o.Token);
                Directory.CreateDirectory(Path.GetDirectoryName(o.FilePath)); save.Save(o.FilePath);
            }
            return o;
        }
    }
}
