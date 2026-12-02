import math
import pytest
from ksp_assistant.analysis import ideal_delta_v, compare_variants, analyze_craft


def test_rocket_equation_and_dry_mass_optimization():
    base = ideal_delta_v(559.5, 181.1, 231)
    lighter = ideal_delta_v(539.5, 161.1, 231)
    assert base == pytest.approx(2555.29, abs=0.1)
    assert lighter - base == pytest.approx(183, abs=1)


@pytest.mark.parametrize("wet,dry,isp", [(1, 2, 230), (1, 0, 230), (1, 1, 0), (math.nan, 1, 230)])
def test_invalid_design_rejected(wet, dry, isp):
    with pytest.raises(ValueError):
        ideal_delta_v(wet, dry, isp)


def test_analysis_does_not_fire_all_stages_or_invent_delta_v():
    engine = lambda thrust: {"rated_thrust_sl_n": thrust, "thrust_limiter": 1}
    craft = {"wet_mass_kg": 14500, "parts": [
        {"id": "1", "part_name": "booster", "stage": 3, "engines": [engine(263000)]},
        {"id": "2", "part_name": "upper", "stage": 1, "engines": [engine(21280)]},
    ]}
    result = analyze_craft(craft, [{"id": "LC-1", "mass_min_kg": 1000, "mass_max_kg": 15000}])
    assert result["launch_thrust_sl_n"] == 263000
    assert result["initial_twr_g0"] == pytest.approx(1.84956, abs=0.001)
    assert result["launch_complexes"][0]["mass_compatible"] is True
    assert "stage_delta_v" not in result


def test_variant_ranking():
    rows = compare_variants([{"name": "base", "wet_mass_kg": 1000, "dry_mass_kg": 200, "isp_s": 250},
                             {"name": "lighter", "wet_mass_kg": 980, "dry_mass_kg": 180, "isp_s": 250}])["variants"]
    assert rows[0]["name"] == "lighter"
