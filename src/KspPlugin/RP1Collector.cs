using System;
using System.Collections;
using System.Collections.Generic;
using KSPAssistantBridge.Core;

namespace KSPAssistantBridge.Plugin
{
    internal static class RP1Collector
    {
        public static IEnumerator<object> Capture(Action<string, object, string> complete)
        {
            var management = R.Instance("RP0.SpaceCenterManagement"); var complexes = new List<object>();
            foreach (var center in R.Items(R.Get(management, "KSCs")))
                foreach (var lc in R.Items(R.Get(center, "LaunchComplexes")))
                {
                    var resources = new Dictionary<string, object>();
                    foreach (var entry in R.Items(R.Get(lc, "ResourcesHandled"))) { string key = Data.Text(R.Get(entry, "Key")); if (key != null) resources[key] = R.Scalar(R.Get(entry, "Value")); }
                    object maxMass = R.Get(lc, "MassMax"), minMass = R.Get(lc, "MassMin");
                    complexes.Add(Data.Map("id", Data.Text(R.Get(lc, "ID")), "name", Data.Text(R.Get(lc, "Name")), "space_center", Data.Text(R.Get(center, "KSCName")),
                        "mass_max_kg", maxMass == null ? null : Data.Number(Convert.ToDouble(maxMass) * 1000), "mass_min_kg", minMass == null ? null : Data.Number(Convert.ToDouble(minMass) * 1000),
                        "size_max_m", R.Vector(R.Get(lc, "SizeMax")), "resources_handled", resources,
                        "status", R.Fields(lc, "IsOperational", "LCType", "IsHumanRated", "Engineers", "MaxEngineers", "Efficiency", "Rate", "IsRushing")));
                    yield return null;
                }
            complete("launch-complexes", Data.Map("items", complexes, "personnel", R.Fields(management, "Researchers", "TotalEngineers", "Applicants")), management == null ? "RP-1 SpaceCenterManagement not loaded; no live LC data" : null);
            var research = new List<object>(); foreach (var tech in R.Items(R.Get(management, "TechList"))) { research.Add(R.Fields(tech, "techID", "techName", "scienceCost", "progress", "BuildRate", "TimeLeft")); yield return null; }
            complete("research-queue", Data.Map("items", research), management == null ? "RP-1 research queue not loaded" : null);
            var handler = R.Instance("RP0.Programs.ProgramHandler") ?? R.Instance("RP0.ProgramHandler"); var programs = new List<object>();
            foreach (var p in R.Items(R.Get(handler, "ActivePrograms")))
            {
                programs.Add(R.Fields(p, "name", "title", "acceptedUT", "deadlineUT", "totalFunding", "fundsPaidOut", "DurationYears", "ElapsedYears", "RemainingDurationYears", "ProgramSpeed", "slots")); yield return null;
            }
            complete("programs", Data.Map("items", programs, "slots", R.Fields(handler, "MaxProgramSlots", "ActiveProgramSlots")), handler == null ? "RP-1 ProgramHandler not loaded" : null);
            var tooling = R.Get(R.Type("RP0.ToolingDatabase"), "toolings") as IDictionary; var toolRows = new List<object>();
            if (tooling != null) foreach (DictionaryEntry entry in tooling)
            {
                int remaining = 2000; var nodes = new List<object>(); foreach (var node in R.Items(entry.Value)) { if (remaining <= 0) break; nodes.Add(ToolingNode(node, 0, ref remaining)); }
                toolRows.Add(Data.Map("type", Data.Text(entry.Key), "entries", nodes, "truncated", remaining <= 0)); yield return null;
            }
            complete("tooling", Data.Map("items", toolRows, "generation", R.Scalar(R.Get(R.Type("RP0.ToolingDatabase"), "Generation"))), tooling == null ? "RP-1 tooling database not loaded" : null);
        }
        static object ToolingNode(object source, int depth, ref int remaining)
        {
            remaining--; var children = new List<object>();
            if (depth < 8) foreach (var child in R.Items(R.Get(source, "Children"))) { if (remaining <= 0) break; children.Add(ToolingNode(child, depth + 1, ref remaining)); }
            return Data.Map("value", R.Scalar(R.Get(source, "Value")), "children", children);
        }
    }
}
