using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Contracts;
using KSPAssistantBridge.Core;

namespace KSPAssistantBridge.Plugin
{
    internal static class Collectors
    {
        static double Parse(string text, double fallback = 0) { double n; return double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out n) ? n : fallback; }
        public static object Vector(Vector3d v) { return Data.Map("x", Data.Number(v.x), "y", Data.Number(v.y), "z", Data.Number(v.z)); }
        public static string TechnologyState(string id)
        {
            if (HighLogic.CurrentGame == null) return "unknown";
            if (HighLogic.CurrentGame.Mode == Game.Modes.SANDBOX) return "Available";
            if (ResearchAndDevelopment.Instance == null) return "unknown";
            return ResearchAndDevelopment.GetTechnologyState(id ?? "").ToString();
        }
        static object Purchased(AvailablePart part)
        {
            if (HighLogic.CurrentGame == null) return null;
            if (HighLogic.CurrentGame.Mode == Game.Modes.SANDBOX) return true;
            if (ResearchAndDevelopment.Instance == null) return null;
            return ResearchAndDevelopment.PartModelPurchased(part);
        }
        public static Dictionary<string, object> Status()
        {
            return Data.Map("game_version", Versioning.GetVersionString(), "scene", HighLogic.LoadedScene.ToString(),
                "game_loaded", HighLogic.CurrentGame != null, "game_mode", HighLogic.CurrentGame == null ? null : HighLogic.CurrentGame.Mode.ToString(),
                "paused", R.Scalar(R.Get(typeof(PauseMenu), "isOpen")), "timewarp_rate", R.Scalar(R.Get(typeof(TimeWarp), "CurrentRate")), "read_only", true,
                "units", Data.Map("mass", "kg", "force", "N", "distance", "m", "speed", "m/s", "pressure", "Pa", "time", "s", "specific_impulse", "s", "resource_amount", "KSP resource units"));
        }
        public static Dictionary<string, object> Career()
        {
            var confidence = R.Instance("RP0.Confidence");
            var currency = R.Instance("RP0.UnlockCreditHandler");
            return Data.Map("funds", Funding.Instance == null ? null : Data.Number(Funding.Instance.Funds),
                "science", ResearchAndDevelopment.Instance == null ? null : Data.Number(ResearchAndDevelopment.Instance.Science),
                "reputation", Reputation.Instance == null ? null : Data.Number(Reputation.Instance.reputation),
                "confidence", R.Fields(confidence, "CurrentConfidence", "Confidence", "confidence"),
                "unlock_credit", R.Fields(currency, "TotalCredit"),
                "rp1_available", R.Type("RP0.LaunchComplex") != null,
                "warnings", new List<object> { "RP-1 adapter fields are version-dependent; absent values remain unknown, not zero." });
        }
        public static Dictionary<string, object> Capabilities()
        {
            var mods = new List<object>();
            foreach (var assembly in AssemblyLoader.loadedAssemblies)
                mods.Add(Data.Map("name", assembly.name, "version", assembly.assembly.GetName().Version.ToString()));
            return Data.Map("api_version", 1, "plugin_version", "0.1.1", "read_only", true, "transport", "http-json",
                "mods", mods, "adapters", Data.Map("stock", true, "real_fuels", R.Type("RealFuels.ModuleEngineConfigs") != null,
                    "rp1", R.Type("RP0.LaunchComplex") != null, "contract_configurator", R.Type("ContractConfigurator.ConfiguredContract") != null),
                "documents", new List<object> { "status", "career", "technologies", "contracts", "launch-complexes", "tooling", "editor", "telemetry", "catalog/parts", "catalog/engines", "catalog/tanks", "resources", "performance" });
        }
        public static IEnumerator<object> Technologies(Action<object, string> complete)
        {
            var items = new List<object>(); var ids = new HashSet<string>(); var trees = GameDatabase.Instance.GetConfigNodes("TechTree");
            foreach (var tree in trees)
                foreach (var node in tree.GetNodes("RDNode"))
                {
                    string id = node.GetValue("id"); if (id == null || !ids.Add(id)) continue;
                    var parents = new List<object>(); foreach (var parent in node.GetNodes("Parent")) parents.Add(parent.GetValue("parentID"));
                    string state = TechnologyState(id);
                    items.Add(Data.Map("id", id, "title", node.GetValue("title"), "science_cost", Data.Number(Parse(node.GetValue("cost"))),
                        "state", state, "available", state == "Available", "parents", parents, "any_parent_to_unlock", node.GetValue("anyToUnlock")));
                    yield return null;
                }
            complete(Data.Map("items", items, "tree_count", trees.Length), trees.Length > 1 ? "Multiple TechTree configs found; IDs are deduplicated. Active-tree selection must be verified." : null);
        }
        public static IEnumerator<object> Contracts(Action<object, string> complete)
        {
            var items = new List<object>();
            if (ContractSystem.Instance == null) { complete(Data.Map("items", items), "ContractSystem not loaded in this scene"); yield break; }
            foreach (var contract in ContractSystem.Instance.Contracts.ToArray())
            {
                var parameters = new List<object>();
                for (int i = 0; i < contract.ParameterCount; i++) parameters.Add(Parameter(contract.GetParameter(i), 0));
                items.Add(Data.Map("id", contract.ContractGuid.ToString(), "title", contract.Title, "state", contract.ContractState.ToString(),
                    "deadline_ut_s", Data.Number(contract.DateDeadline), "type", contract.GetType().FullName,
                    "contract_type", Data.Text(R.Get(R.Get(contract, "contractType"), "name")), "parameters", parameters,
                    "rewards", R.Fields(contract, "FundsAdvance", "FundsCompletion", "FundsFailure", "ScienceCompletion", "ReputationCompletion")));
                yield return null;
            }
            complete(Data.Map("items", items), null);
        }
        static Dictionary<string, object> Parameter(ContractParameter p, int depth)
        {
            var children = new List<object>();
            if (depth < 12) for (int i = 0; i < p.ParameterCount; i++) children.Add(Parameter(p.GetParameter(i), depth + 1));
            return Data.Map("id", p.ID, "title", p.Title, "state", p.State.ToString(), "optional", p.Optional,
                "type", p.GetType().FullName, "children", children,
                "criteria", R.Fields(p, "minAltitude", "maxAltitude", "minSpeed", "maxSpeed", "minQuantity", "maxQuantity", "resource", "resourceName", "distance", "duration", "minCrew", "maxCrew", "targetBody", "situation"));
        }
        public static IEnumerator<object> Catalog(Action<string, object, string> complete)
        {
            var parts = new List<object>(); var engines = new List<object>(); var tanks = new List<object>();
            foreach (var part in PartLoader.LoadedPartsList.ToArray())
            {
                string state = TechnologyState(part.TechRequired);
                parts.Add(Data.Map("id", part.name, "name", part.name, "title", part.title, "category", part.category.ToString(),
                    "base_mass_kg", part.partPrefab == null ? null : Data.Number(part.partPrefab.mass * 1000d), "base_cost", Data.Number(part.cost),
                    "entry_cost", part.entryCost, "tech_required", part.TechRequired, "tech_state", state, "available", state == "Available", "purchased", Purchased(part)));
                if (part.partPrefab != null)
                    foreach (PartModule module in part.partPrefab.Modules)
                    {
                        if (module.moduleName == "ModuleEngineConfigs" || module.moduleName == "ModuleHybridEngine")
                            foreach (var config in R.Items(R.Get(module, "configs")))
                            {
                                var node = config as ConfigNode; if (node == null) continue;
                                var curve = node.GetNode("atmosphereCurve"); var propellants = new List<object>();
                                foreach (var prop in node.GetNodes("PROPELLANT")) propellants.Add(NodeValues(prop));
                                string tech = node.GetValue("techRequired") ?? part.TechRequired; string techState = TechnologyState(tech);
                                object unlocked = null;
                                var entryManager = R.Instance("RealFuels.EntryCostManager");
                                if (entryManager != null) unlocked = R.ReadStringMethod(entryManager, "ConfigUnlocked", node.GetValue("name"));
                                engines.Add(Data.Map("id", part.name + ":" + node.GetValue("name"), "part_name", part.name, "title", part.title,
                                    "configuration", node.GetValue("name"), "tech_required", tech, "tech_state", techState, "available", techState == "Available", "purchased", unlocked,
                                    "settings", NodeValues(node), "atmosphere_curve", curve == null ? null : NodeValues(curve), "propellants", propellants,
                                    "testflight", node.GetNode("TESTFLIGHT") == null ? null : NodeValues(node.GetNode("TESTFLIGHT"))));
                                yield return null;
                            }
                        if (module.moduleName == "ModuleFuelTanks") tanks.Add(Data.Map("id", part.name, "part_name", part.name, "title", part.title,
                            "available", state == "Available", "settings", R.Fields(module, "type", "volume", "utilization", "basemass", "mass", "highlyPressurized"), "types", PrimitiveItems(R.Get(module, "typesAvailable"))));
                    }
                yield return null;
            }
            complete("catalog/parts", Data.Map("items", parts), null);
            complete("catalog/engines", Data.Map("items", engines), "available means researched tech; spec-level restrictions and entry purchase may require additional RP-1 validation.");
            complete("catalog/tanks", Data.Map("items", tanks), "Procedural tank dry mass depends on configured dimensions; use editor snapshot for actual values.");
        }
        public static Dictionary<string, object> NodeValues(ConfigNode node)
        {
            var d = new Dictionary<string, object>(); foreach (ConfigNode.Value value in node.values)
            {
                object old;
                if (d.TryGetValue(value.name, out old)) { var values = old as List<object>; if (values == null) { values = new List<object> { old }; d[value.name] = values; } values.Add(value.value); }
                else d[value.name] = value.value;
            }
            return d;
        }
        static List<object> PrimitiveItems(object source) { var result = new List<object>(); foreach (var item in R.Items(source)) { var v = R.Scalar(item); if (v != null) result.Add(v); } return result; }
        public static object Resources()
        {
            var items = new List<object>(); foreach (var def in PartResourceLibrary.Instance.resourceDefinitions)
                items.Add(Data.Map("name", def.name, "density_kg_per_unit", Data.Number(def.density * 1000d), "unit_cost", Data.Number(def.unitCost), "flow_mode", def.resourceFlowMode.ToString()));
            return Data.Map("items", items);
        }
        public static IEnumerator<object> Craft(IList<Part> source, string name, Action<object, string> complete)
        {
            var items = new List<object>(); var parts = source.ToArray(); double dry = 0, fuel = 0;
            foreach (var p in parts)
            {
                var record = Part(p); items.Add(record); dry += Convert.ToDouble(record["dry_mass_kg"]); fuel += Convert.ToDouble(record["resource_mass_kg"]);
                yield return null;
            }
            complete(Data.Map("name", name, "root_part_id", parts.Length == 0 ? null : PartId(parts[0]), "part_count", parts.Length,
                "dry_mass_kg", dry, "resource_mass_kg", fuel, "wet_mass_kg", dry + fuel, "parts", items,
                "mass_source", "part.mass plus IPartMassModifier CURRENT plus actual resource amounts"), null);
        }
        public static string PartId(Part p) { return p == null ? null : (p.persistentId == 0 ? "instance:" + p.GetInstanceID() : p.persistentId.ToString(CultureInfo.InvariantCulture)); }
        public static Dictionary<string, object> Part(Part p)
        {
            double moduleMass = 0;
            foreach (var module in p.Modules) { var modifier = module as IPartMassModifier; if (modifier != null) moduleMass += modifier.GetModuleMass(p.mass, ModifierStagingSituation.CURRENT); }
            var resources = new List<object>(); double resourceMass = 0;
            foreach (PartResource resource in p.Resources)
            {
                double mass = resource.amount * resource.info.density * 1000d; resourceMass += mass;
                resources.Add(Data.Map("name", resource.resourceName, "amount", Data.Number(resource.amount), "capacity", Data.Number(resource.maxAmount),
                    "mass_kg", Data.Number(mass), "density_kg_per_unit", Data.Number(resource.info.density * 1000d), "flow_enabled", resource.flowState, "flow_mode", resource.info.resourceFlowMode.ToString()));
            }
            var engines = new List<object>(); var modules = new List<object>(); string tag = null;
            foreach (PartModule module in p.Modules)
            {
                var engine = module as ModuleEngines; if (engine != null) engines.Add(Engine(engine));
                var fields = R.Fields(module, "configuration", "techLevel", "type", "volume", "utilization", "mass", "highlyPressurized", "controllableMass", "massLimit", "ECPerTon", "armed", "staged", "decoupled", "fairingStaged", "expState", "status", "issue", "experiment_id", "flightData", "ratedBurnTime", "currentRunTime", "ignitionChance", "ignitions", "ullage", "pressureFed", "stagingEnabled", "explosiveNodeID", "crossfeedStatus");
                if (module.moduleName == "KOSNameTag") tag = Data.Text(R.Get(module, "nameTag"));
                if (fields.Count > 0 || engine != null) modules.Add(Data.Map("name", module.moduleName, "type_name", module.GetType().FullName, "fields", fields));
            }
            return Data.Map("id", PartId(p), "part_name", p.partInfo == null ? p.name : p.partInfo.name, "title", p.partInfo == null ? p.name : p.partInfo.title,
                "parent_id", PartId(p.parent), "stage", p.inverseStage, "tag", tag, "fuel_crossfeed", p.fuelCrossFeed,
                "base_mass_kg", Data.Number(p.mass * 1000d), "module_mass_kg", Data.Number(moduleMass * 1000d),
                "dry_mass_kg", Data.Number((p.mass + moduleMass) * 1000d), "resource_mass_kg", Data.Number(resourceMass), "resources", resources, "engines", engines, "modules", modules);
        }
        public static Dictionary<string, object> Engine(ModuleEngines e)
        {
            var props = new List<object>(); foreach (var p in e.propellants) props.Add(Data.Map("name", p.name, "ratio", Data.Number(p.ratio), "ignore_for_isp", p.ignoreForIsp));
            double ispVac = e.atmosphereCurve.Evaluate(0), ispSL = e.atmosphereCurve.Evaluate(1);
            return Data.Map("engine_id", e.engineID, "ignited", e.EngineIgnited, "flameout", e.flameout, "measured_thrust_n", Data.Number(e.finalThrust * 1000d),
                "rated_thrust_vac_n", Data.Number(e.maxThrust * 1000d), "rated_thrust_sl_n", ispVac <= 0 ? null : Data.Number(e.maxThrust * 1000d * ispSL / ispVac),
                "thrust_limiter", Data.Number(e.thrustPercentage / 100d), "isp_vac_s", Data.Number(ispVac), "isp_sl_s", Data.Number(ispSL), "propellants", props,
                "settings", R.Fields(e, "ignitions", "ullage", "pressureFed", "reignitable", "ullageOK", "ignitionsAvailable"));
        }
        public static object Telemetry(Vessel vessel, List<ModuleEngines> engines)
        {
            var engineRows = new List<object>(); foreach (var engine in engines) engineRows.Add(Data.Map("part_id", PartId(engine.part), "engine_id", engine.engineID,
                "thrust_n", Data.Number(engine.finalThrust * 1000d), "ignited", engine.EngineIgnited, "flameout", engine.flameout));
            return Data.Map("id", vessel.id.ToString(), "name", vessel.vesselName, "body", vessel.mainBody.bodyName,
                "situation", vessel.situation.ToString(), "met_s", Data.Number(vessel.missionTime), "altitude_asl_m", Data.Number(vessel.altitude),
                "apoapsis_m", Data.Number(vessel.orbit.ApA), "periapsis_m", Data.Number(vessel.orbit.PeA),
                "surface_speed_m_s", Data.Number(vessel.srfSpeed), "horizontal_surface_speed_m_s", Data.Number(vessel.horizontalSrfSpeed), "vertical_speed_m_s", Data.Number(vessel.verticalSpeed),
                "surface_velocity_m_s", Vector(vessel.srf_velocity), "orbital_velocity_m_s", Vector(vessel.obt_velocity),
                "dynamic_pressure_pa", Data.Number(vessel.dynamicPressurekPa * 1000d), "static_pressure_pa", Data.Number(vessel.staticPressurekPa * 1000d),
                "mass_kg", Data.Number(vessel.GetTotalMass() * 1000d), "latitude_deg", Data.Number(vessel.latitude), "longitude_deg", Data.Number(vessel.longitude),
                "stage", vessel.currentStage, "packed", vessel.packed, "engines", engineRows);
        }
    }
}
