using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using UnityEngine;
using KSP.UI.Screens;
using KSPAssistantBridge.Core;

namespace KSPAssistantBridge.Plugin
{
    [KSPAddon(KSPAddon.Startup.Instantly, true)]
    public sealed class BridgeAddon : MonoBehaviour
    {
        sealed class Job { public string Name; public IEnumerator<object> Steps; }
        static BridgeAddon instance;
        readonly Queue<Job> jobs = new Queue<Job>(); readonly HashSet<string> jobNames = new HashSet<string>();
        readonly Dictionary<string, object> staticData = new Dictionary<string, object>();
        readonly List<ModuleEngines> engines = new List<ModuleEngines>();
        readonly Dictionary<ModuleEngines, int> engineStates = new Dictionary<ModuleEngines, int>();
        DocumentStore store; EventBuffer events; HttpServer server; Options options;
        string scene = "", epoch, gameKey, serverError; Game game; Vessel activeVessel;
        long revision, editorGeneration, exportedEventSequence = -1; bool editorDirty = true, vesselDirty = true, catalogQueued;
        double nextTelemetry, nextSlow, editorDue, nextHealth, nextCatalogRefresh; bool showWindow;
        double lastFrameMs, maxFrameMs, maxJobStepMs; int failedJobs; Rect window = new Rect(20, 80, 480, 260);
        readonly Stopwatch watch = new Stopwatch();
        const string ButtonX = "KSPAssistantBridge.LoadingButtonX";
        const string ButtonY = "KSPAssistantBridge.LoadingButtonY";
        const float ButtonWidth = 110, ButtonHeight = 26;
        static readonly GUIContent LoadingButtonLabel = new GUIContent("KSP Bridge");
        Rect loadingButton = new Rect(0, 0, ButtonWidth, ButtonHeight);
        bool loadingButtonInitialized, buttonDragged;
        int loadingButtonControl;
        Vector2 buttonPress, buttonOrigin;
        ApplicationLauncherButton launcherButton;
        Texture2D launcherIcon;
        void Awake()
        {
            if (instance != null) { Destroy(this); return; } instance = this; DontDestroyOnLoad(gameObject);
            events = new EventBuffer();
            try { options = Options.Load(); store = new DocumentStore(options.ExportSnapshots ? System.IO.Path.Combine(KSPUtil.ApplicationRootPath, "GameData/KSPAssistantBridge/PluginData/snapshots") : null); server = new HttpServer(store, events, options.ListenAddress, options.Port, options.Token, options.AllowRemote); server.Start(); }
            catch (Exception ex) { if (store == null) store = new DocumentStore(); serverError = ex.GetType().Name + ": " + ex.Message; UnityEngine.Debug.LogError("[KSPAssistantBridge] HTTP startup failed: " + serverError); }
            GameEvents.onEditorShipModified.Add(EditorChanged); GameEvents.onVesselWasModified.Add(VesselModified);
            GameEvents.onVesselChange.Add(VesselChanged); GameEvents.onStageActivate.Add(StageActivated);
            GameEvents.OnTechnologyResearched.Add(TechnologyChanged); GameEvents.OnPartPurchased.Add(PartPurchased);
            GameEvents.onGUIApplicationLauncherReady.Add(CreateLauncherButton);
            GameEvents.onGUIApplicationLauncherDestroyed.Add(RemoveLauncherButton);
        }
        void Start() { CreateLauncherButton(); }
        void TechnologyChanged(GameEvents.HostTargetAction<RDTech, RDTech.OperationResult> change) { catalogQueued = false; nextSlow = 0; }
        void PartPurchased(AvailablePart part) { catalogQueued = false; }
        void EditorChanged(ShipConstruct ship) { editorGeneration++; editorDirty = true; editorDue = Time.realtimeSinceStartup + 0.3; }
        void VesselModified(Vessel vessel) { if (vessel == FlightGlobals.ActiveVessel) vesselDirty = true; }
        void VesselChanged(Vessel vessel) { vesselDirty = true; }
        void StageActivated(int stage) { if (events != null) events.Add(epoch, "stage_activated", Planetarium.GetUniversalTime(), Data.Map("stage", stage)); vesselDirty = true; }
        Capture Context()
        {
            return new Capture { Epoch = epoch, Scene = HighLogic.LoadedScene.ToString(), SaveId = gameKey,
                VesselId = activeVessel == null ? null : activeVessel.id.ToString(), UniversalTime = game == null ? double.NaN : Planetarium.GetUniversalTime() };
        }
        void Publish(string name, object data, string warning = null, bool available = true) { store.Offer(name, Context().Envelope(name, ++revision, data, available, warning)); }
        void CaptureNow(string name, Func<object> capture)
        {
            try { Publish(name, capture()); }
            catch (Exception ex)
            {
                failedJobs++; Publish(name, null, "capture_error: " + ex.GetType().Name, false);
                events.Add(epoch, "capture_error", game == null ? 0 : Planetarium.GetUniversalTime(), Data.Map("document", name, "error_type", ex.GetType().Name, "method", ex.TargetSite == null ? null : ex.TargetSite.Name));
            }
        }
        void Enqueue(string name, IEnumerator<object> steps)
        {
            if (!jobNames.Add(name)) { steps.Dispose(); return; } jobs.Enqueue(new Job { Name = name, Steps = steps });
        }
        void ResetContext()
        {
            foreach (var job in jobs) job.Steps.Dispose(); jobs.Clear(); jobNames.Clear();
            bool changedGame = !ReferenceEquals(game, HighLogic.CurrentGame);
            game = HighLogic.CurrentGame; scene = HighLogic.LoadedScene.ToString(); epoch = Guid.NewGuid().ToString("N");
            gameKey = game == null ? null : HighLogic.SaveFolder + ":" + game.Title; store.Reset(epoch); activeVessel = null; engines.Clear(); engineStates.Clear(); vesselDirty = true;
            editorGeneration++; editorDirty = true; editorDue = Time.realtimeSinceStartup + 0.5; nextSlow = 0; nextTelemetry = 0;
            if (changedGame) { staticData.Clear(); catalogQueued = false; }
            foreach (var p in staticData) Publish(p.Key, p.Value);
            CaptureNow("capabilities", Collectors.Capabilities);
            events.Add(epoch, "context_changed", Planetarium.GetUniversalTime(), Data.Map("scene", scene, "save_id", gameKey));
            if (!HighLogic.LoadedSceneIsEditor) Publish("editor", null, "VAB/SPH is not the active scene", false);
            if (!HighLogic.LoadedSceneIsFlight) Publish("telemetry", null, "Flight is not the active scene", false);
        }
        void RefreshVessel()
        {
            activeVessel = FlightGlobals.ActiveVessel; engines.Clear(); engineStates.Clear();
            if (activeVessel != null) foreach (var part in activeVessel.parts) foreach (PartModule module in part.Modules) { var engine = module as ModuleEngines; if (engine != null) engines.Add(engine); }
            vesselDirty = false;
        }
        void Update()
        {
            if (store == null || options == null) return;
            watch.Restart();
            double now = Time.realtimeSinceStartup;
            try
            {
                if (scene != HighLogic.LoadedScene.ToString() || !ReferenceEquals(game, HighLogic.CurrentGame) || (HighLogic.LoadedSceneIsFlight && activeVessel != FlightGlobals.ActiveVessel)) ResetContext();
                if (HighLogic.LoadedSceneIsFlight && (vesselDirty || activeVessel != FlightGlobals.ActiveVessel)) RefreshVessel();
                if (now >= nextTelemetry)
                {
                    CaptureNow("status", Collectors.Status);
                    if (HighLogic.LoadedSceneIsFlight && activeVessel != null) CaptureNow("telemetry", () => Collectors.Telemetry(activeVessel, engines));
                    nextTelemetry = now + 1d / options.TelemetryHz;
                }
                if (now >= nextSlow)
                {
                    if (game != null) CaptureNow("career", Collectors.Career);
                    if (game != null && GameDatabase.Instance != null)
                    {
                        Enqueue("contracts", Collectors.Contracts((d, w) => Publish("contracts", d, w)));
                        Enqueue("technologies", Collectors.Technologies((d, w) => Publish("technologies", d, w)));
                        Enqueue("rp1", RP1Collector.Capture((n, d, w) => Publish(n, d, w)));
                    }
                    nextSlow = now + options.SlowIntervalS;
                }
                if (game != null && !HighLogic.LoadedSceneIsFlight && now >= nextCatalogRefresh) { catalogQueued = false; nextCatalogRefresh = now + 60; }
                if (game != null && !catalogQueued && !jobNames.Contains("catalog") && PartLoader.LoadedPartsList != null && PartLoader.LoadedPartsList.Count > 0)
                {
                    catalogQueued = true;
                    Enqueue("catalog", Collectors.Catalog((n, d, w) => { staticData[n] = d; Publish(n, d, w); }));
                    if (PartResourceLibrary.Instance != null) { var resources = Collectors.Resources(); staticData["resources"] = resources; Publish("resources", resources); }
                }
                if (HighLogic.LoadedSceneIsEditor && editorDirty && now >= editorDue && EditorLogic.fetch != null && EditorLogic.fetch.ship != null && !jobNames.Contains("editor"))
                {
                    long generation = editorGeneration; var ship = EditorLogic.fetch.ship; editorDirty = false;
                    Enqueue("editor", Collectors.Craft(ship.parts, ship.shipName, (d, w) => {
                        if (generation != editorGeneration) { editorDirty = true; return; }
                        var data = (Dictionary<string, object>)d; data["editor_generation"] = generation;
                        float dryMass, resourceMass; ship.GetShipMass(out dryMass, out resourceMass);
                        data["calculated_parts_dry_mass_kg"] = data["dry_mass_kg"];
                        data["dry_mass_kg"] = dryMass * 1000d; data["resource_mass_kg"] = resourceMass * 1000d;
                        data["wet_mass_kg"] = (dryMass + resourceMass) * 1000d;
                        data["stock_total_mass_kg"] = ship.GetTotalMass() * 1000d;
                        data["mass_source"] = "KSP ShipConstruct.GetShipMass";
                        data["rp1_editor_costs"] = R.Fields(R.Type("RP0.SpaceCenterManagement"), "EditorToolingCosts", "EditorUnlockCosts", "EditorRolloutCost", "EditorReconditionCost");
                        data["dimensions_m"] = R.Vector(ship.shipSize);
                        Publish("editor", data, w);
                    }));
                }
                // Cooperative budget: one part/tech/contract per MoveNext. No network call can enqueue game work.
                while (jobs.Count > 0 && watch.Elapsed.TotalMilliseconds < options.MainThreadBudgetMs)
                {
                    var job = jobs.Dequeue(); var step = Stopwatch.StartNew(); bool more = false;
                    try { more = job.Steps.MoveNext(); }
                    catch (Exception ex) { failedJobs++; events.Add(epoch, "capture_error", Planetarium.GetUniversalTime(), Data.Map("document", job.Name, "error_type", ex.GetType().Name, "method", ex.TargetSite == null ? null : ex.TargetSite.Name)); if (job.Name == "catalog") catalogQueued = false; }
                    maxJobStepMs = Math.Max(maxJobStepMs, step.Elapsed.TotalMilliseconds);
                    if (more) jobs.Enqueue(job); else { jobNames.Remove(job.Name); job.Steps.Dispose(); }
                }
                if (events.LatestSequence != exportedEventSequence)
                {
                    exportedEventSequence = events.LatestSequence;
                    Publish("events", events.Since(0, 1000, epoch));
                }
                if (now >= nextHealth)
                {
                    Publish("performance", Data.Map("last_update_ms", lastFrameMs, "max_update_ms", maxFrameMs, "max_job_step_ms", maxJobStepMs,
                        "budget_ms", options.MainThreadBudgetMs, "pending_jobs", jobs.Count, "failed_jobs", failedJobs,
                        "editor_dirty", editorDirty, "editor_generation", editorGeneration, "cache", store.Metrics())); nextHealth = now + 2;
                }
            }
            catch (Exception ex) { failedJobs++; if (now >= nextHealth) { events.Add(epoch, "update_error", Planetarium.GetUniversalTime(), Data.Map("error_type", ex.GetType().Name, "method", ex.TargetSite == null ? null : ex.TargetSite.Name)); nextHealth = now + 2; } }
            lastFrameMs = watch.Elapsed.TotalMilliseconds; maxFrameMs = Math.Max(maxFrameMs, lastFrameMs);
        }
        void FixedUpdate()
        {
            if (store == null || !HighLogic.LoadedSceneIsFlight || activeVessel == null) return;
            foreach (var engine in engines)
            {
                if (engine == null) continue;
                int state = (engine.EngineIgnited ? 1 : 0) | (engine.flameout ? 2 : 0) | (engine.finalThrust <= engine.maxThrust * 0.01f ? 4 : 0);
                int old;
                if (!engineStates.TryGetValue(engine, out old) || old != state)
                {
                    engineStates[engine] = state;
                    events.Add(epoch, "engine_state_changed", Planetarium.GetUniversalTime(), Data.Map("part_id", Collectors.PartId(engine.part), "engine_id", engine.engineID,
                        "ignited", engine.EngineIgnited, "flameout", engine.flameout, "thrust_n", Data.Number(engine.finalThrust * 1000d), "met_s", Data.Number(activeVessel.missionTime)));
                }
            }
        }
        static bool InLoadingScene
        {
            get { return HighLogic.LoadedScene == GameScenes.LOADING || HighLogic.LoadedScene == GameScenes.LOADINGBUFFER; }
        }
        void CreateLauncherButton()
        {
            if (InLoadingScene || launcherButton != null || !ApplicationLauncher.Ready || ApplicationLauncher.Instance == null) return;
            if (launcherIcon == null)
            {
                const int size = 38;
                launcherIcon = new Texture2D(size, size, TextureFormat.RGBA32, false);
                var pixels = new Color32[size * size];
                var color = new Color32(142, 220, 247, 255);
                for (int y = 6; y < 32; y++)
                for (int x = 6; x < 32; x++)
                {
                    bool post = y < 29 && ((x >= 8 && x <= 11) || (x >= 26 && x <= 29));
                    bool deck = y >= 14 && y <= 17;
                    bool cable = y >= 18 && Math.Abs(y - (18 + Math.Abs(x - 19))) <= 1;
                    if (post || deck || cable) pixels[y * size + x] = color;
                }
                launcherIcon.SetPixels32(pixels);
                launcherIcon.Apply(false, true);
            }
            launcherButton = ApplicationLauncher.Instance.AddModApplication(
                () => showWindow = true, () => showWindow = false, null, null, null, null,
                ApplicationLauncher.AppScenes.ALWAYS, launcherIcon);
            if (showWindow && launcherButton != null) launcherButton.SetTrue(false);
        }
        void RemoveLauncherButton()
        {
            if (launcherButton != null && ApplicationLauncher.Instance != null)
                ApplicationLauncher.Instance.RemoveModApplication(launcherButton);
            launcherButton = null;
        }
        void ClampLoadingButton()
        {
            loadingButton.x = Mathf.Clamp(loadingButton.x, 0, Mathf.Max(0, Screen.width - ButtonWidth));
            loadingButton.y = Mathf.Clamp(loadingButton.y, 0, Mathf.Max(0, Screen.height - ButtonHeight));
        }
        void FinishLoadingButtonPress()
        {
            if (loadingButtonControl == 0) return;
            if (GUIUtility.hotControl == loadingButtonControl) GUIUtility.hotControl = 0;
            loadingButtonControl = 0;
            if (buttonDragged)
            {
                PlayerPrefs.SetFloat(ButtonX, loadingButton.x);
                PlayerPrefs.SetFloat(ButtonY, loadingButton.y);
                PlayerPrefs.Save();
            }
        }
        void DrawLoadingButton()
        {
            if (!loadingButtonInitialized)
            {
                loadingButton.x = PlayerPrefs.GetFloat(ButtonX, Screen.width - ButtonWidth - 8);
                loadingButton.y = PlayerPrefs.GetFloat(ButtonY, Screen.height - ButtonHeight - 8);
                loadingButtonInitialized = true;
            }
            ClampLoadingButton();
            int control = GUIUtility.GetControlID(FocusType.Passive);
            var input = Event.current;
            switch (input.GetTypeForControl(control))
            {
                case EventType.MouseDown:
                    if (input.button != 0 || !loadingButton.Contains(input.mousePosition) || GUIUtility.hotControl != 0) break;
                    GUIUtility.hotControl = loadingButtonControl = control;
                    buttonPress = input.mousePosition;
                    buttonOrigin = loadingButton.position;
                    buttonDragged = false;
                    input.Use();
                    break;
                case EventType.MouseDrag:
                    if (loadingButtonControl != control) break;
                    var offset = input.mousePosition - buttonPress;
                    if (buttonDragged || offset.sqrMagnitude >= 16)
                    {
                        buttonDragged = true;
                        loadingButton.position = buttonOrigin + offset;
                        ClampLoadingButton();
                    }
                    input.Use();
                    break;
                case EventType.MouseUp:
                    if (loadingButtonControl != control || input.button != 0) break;
                    if (!buttonDragged && loadingButton.Contains(input.mousePosition)) showWindow = !showWindow;
                    FinishLoadingButtonPress();
                    input.Use();
                    break;
                case EventType.Repaint:
                    GUI.skin.button.Draw(loadingButton, LoadingButtonLabel,
                        loadingButton.Contains(input.mousePosition), loadingButtonControl == control, false, false);
                    break;
            }
        }
        void OnGUI()
        {
            if (options == null) return;
            if (InLoadingScene) DrawLoadingButton();
            else FinishLoadingButtonPress();
            if (showWindow) window = GUILayout.Window(18712, window, DrawWindow, "KSP Assistant Bridge 0.1.2");
        }
        void DrawWindow(int id)
        {
            GUILayout.Label(serverError == null ? "Read-only HTTP server active" : "HTTP: " + serverError);
            GUILayout.Label("Shared-folder snapshot export: " + (options.ExportSnapshots ? "enabled" : "disabled (HTTP memory cache only)"));
            GUILayout.Label(options.ConnectionUrl + "/api/v1/");
            GUILayout.Label("Main thread: " + lastFrameMs.ToString("F2") + " ms; max step: " + maxJobStepMs.ToString("F2") + " ms");
            GUILayout.Label("Pending capture jobs: " + jobs.Count + "; failures: " + failedJobs);
            if (GUILayout.Button("Copy connection JSON (contains token)")) GUIUtility.systemCopyBuffer = System.Text.Encoding.UTF8.GetString(Data.Json(Data.Map("url", options.ConnectionUrl, "token", options.Token)));
            if (GUILayout.Button("Close"))
            {
                showWindow = false;
                if (launcherButton != null) launcherButton.SetFalse(false);
            }
            GUI.DragWindow();
        }
        void OnDestroy()
        {
            if (instance != this) return;
            GameEvents.onEditorShipModified.Remove(EditorChanged); GameEvents.onVesselWasModified.Remove(VesselModified);
            GameEvents.onVesselChange.Remove(VesselChanged); GameEvents.onStageActivate.Remove(StageActivated);
            GameEvents.OnTechnologyResearched.Remove(TechnologyChanged); GameEvents.OnPartPurchased.Remove(PartPurchased);
            GameEvents.onGUIApplicationLauncherReady.Remove(CreateLauncherButton);
            GameEvents.onGUIApplicationLauncherDestroyed.Remove(RemoveLauncherButton);
            RemoveLauncherButton();
            if (launcherIcon != null) Destroy(launcherIcon);
            foreach (var job in jobs) job.Steps.Dispose(); if (server != null) server.Dispose(); if (store != null) store.Dispose(); instance = null;
        }
    }
}
