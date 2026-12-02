from __future__ import annotations

import math
from collections import defaultdict
from typing import Any as AnyValue

G0 = 9.80665


def ideal_delta_v(wet_mass_kg: float, dry_mass_kg: float, isp_s: float) -> float:
    if not all(math.isfinite(v) for v in (wet_mass_kg, dry_mass_kg, isp_s)):
        raise ValueError("Inputs must be finite")
    if dry_mass_kg <= 0 or wet_mass_kg < dry_mass_kg or isp_s <= 0:
        raise ValueError("Require wet >= dry > 0 and Isp > 0")
    return isp_s * G0 * math.log(wet_mass_kg / dry_mass_kg)


def compare_variants(variants: list[dict[str, AnyValue]]) -> dict:
    if not 1 <= len(variants) <= 30:
        raise ValueError("Provide 1..30 variants")
    rows = []
    for variant in variants:
        wet, dry, isp = (float(variant[k]) for k in ("wet_mass_kg", "dry_mass_kg", "isp_s"))
        dv = ideal_delta_v(wet, dry, isp)
        thrust = variant.get("thrust_n")
        if thrust is not None and (not math.isfinite(float(thrust)) or float(thrust) < 0):
            raise ValueError("Thrust must be finite and nonnegative")
        rows.append({"name": str(variant.get("name", "variant"))[:120], "wet_mass_kg": wet, "dry_mass_kg": dry,
                     "ideal_delta_v_m_s": round(dv, 2), "dry_fraction": round(dry / wet, 5),
                     "initial_twr_g0": None if thrust is None else round(float(thrust) / (wet * G0), 3)})
    rows.sort(key=lambda row: row["ideal_delta_v_m_s"], reverse=True)
    return {"model": "Tsiolkovsky, constant supplied Isp, no drag/gravity/steering losses", "variants": rows}


def summarize_craft(craft: dict, include_parts: bool = False) -> dict:
    parts = craft.get("parts", [])
    stages: dict[int, dict] = {}
    resources: dict[str, float] = defaultdict(float)
    for part in parts:
        stage = int(part["stage"])
        row = stages.setdefault(stage, {"stage": stage, "engine_parts": [], "module_names": []})
        if part.get("engines"):
            row["engine_parts"].append({"id": part["id"], "part_name": part["part_name"], "tag": part.get("tag"), "engines": part["engines"]})
        row["module_names"].extend(m["name"] for m in part.get("modules", []))
        for resource in part.get("resources", []):
            resources[resource["name"]] += resource.get("amount", 0)
    summary = {k: v for k, v in craft.items() if k != "parts"}
    summary["stage_events"] = sorted(stages.values(), key=lambda x: x["stage"], reverse=True)
    summary["resource_amounts"] = dict(resources)
    if include_parts:
        summary["parts"] = parts
    return summary


def analyze_craft(craft: dict, complexes: list[dict] | None = None) -> dict:
    mass = float(craft.get("wet_mass_kg", 0))
    if not math.isfinite(mass) or mass <= 0:
        raise ValueError("Craft has no valid mass")
    parts = craft.get("parts", [])
    engine_parts = [p for p in parts if p.get("engines") and p.get("stage", -1) >= 0]
    warnings = []
    checks = []
    launch_stage = max((p["stage"] for p in engine_parts), default=None)
    launch_engines = [e for p in engine_parts if p["stage"] == launch_stage for e in p["engines"]]
    thrust = sum((e.get("rated_thrust_sl_n") or 0) * e.get("thrust_limiter", 1) for e in launch_engines)
    twr = thrust / (mass * G0) if launch_engines else None
    if twr is not None:
        checks.append({"check": "initial_twr_at_earth_sea_level", "value": round(twr, 3), "passed": twr > 1})
        if twr <= 1:
            warnings.append("Initial sea-level TWR <=1; the selected highest-stage engines cannot lift this craft.")
    else:
        warnings.append("No staged engines found; launch TWR is unknown.")
    ids = [p["id"] for p in parts]
    if len(set(ids)) != len(ids):
        warnings.append("Duplicate part IDs; do not infer the staging topology from this snapshot.")
    # Resource budgets are known; staging fuel access and burn scheduling require a richer solver.
    # Never label grouped inverseStage masses as flight-stage delta-v.
    warnings.append("Per-stage delta-v is not guessed from inverseStage. Crossfeed, decoupler graph and simultaneous burns need explicit modeling.")
    launch_complexes = []
    for lc in complexes or []:
        low, high = lc.get("mass_min_kg"), lc.get("mass_max_kg")
        compatible = None if low is None or high is None else low <= mass <= high
        launch_complexes.append({"id": lc.get("id"), "name": lc.get("name"), "mass_compatible": compatible,
                                 "size_and_gse_compatible": None, "note": "Dimensions and resource handling require explicit checks; mass compatibility alone is insufficient."})
    return {"craft": summarize_craft(craft), "launch_engine_stage": launch_stage, "launch_thrust_sl_n": thrust,
            "initial_twr_g0": twr, "checks": checks, "launch_complexes": launch_complexes, "warnings": warnings,
            "model": "Static snapshot analysis; sea-level thrust inferred from selected engine pressure curves."}
