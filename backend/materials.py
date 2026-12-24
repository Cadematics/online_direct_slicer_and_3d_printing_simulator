"""Filament material profiles and thermal/cooling G-code header generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

MaterialId = Literal["PLA", "PETG", "ASA", "PA_CF"]


@dataclass(frozen=True)
class MaterialProfile:
    """Thermomechanical and extrusion parameters for a 3D printing filament."""

    id: MaterialId
    name: str
    hotend_temp_c: int
    bed_temp_c: int
    fan_speed_pct: int
    density_g_cm3: float
    slope_flow_factor: float


MATERIAL_PROFILES: dict[str, MaterialProfile] = {
    "PLA": MaterialProfile(
        id="PLA",
        name="PLA",
        hotend_temp_c=210,
        bed_temp_c=60,
        fan_speed_pct=100,
        density_g_cm3=1.24,
        slope_flow_factor=1.00,
    ),
    "PETG": MaterialProfile(
        id="PETG",
        name="PETG",
        hotend_temp_c=240,
        bed_temp_c=80,
        fan_speed_pct=40,
        density_g_cm3=1.27,
        slope_flow_factor=1.03,
    ),
    "ASA": MaterialProfile(
        id="ASA",
        name="ASA",
        hotend_temp_c=260,
        bed_temp_c=100,
        fan_speed_pct=15,
        density_g_cm3=1.07,
        slope_flow_factor=0.98,
    ),
    "PA_CF": MaterialProfile(
        id="PA_CF",
        name="PA-CF (Nylon Carbon)",
        hotend_temp_c=290,
        bed_temp_c=90,
        fan_speed_pct=0,
        density_g_cm3=1.18,
        slope_flow_factor=1.05,
    ),
}


def get_material_profile(material_id: str) -> MaterialProfile:
    """Resolve a filament preset by ID, raising ValueError if unknown."""
    if material_id not in MATERIAL_PROFILES:
        valid = ", ".join(sorted(MATERIAL_PROFILES.keys()))
        raise ValueError(f"Unknown material {material_id!r}. Valid materials: {valid}")
    return MATERIAL_PROFILES[material_id]


def build_material_gcode_lines(profile: MaterialProfile) -> list[str]:
    """Emit standard Marlin/Klipper temperature and cooling commands for ``profile``."""
    fan_pwm = int(round(max(0, min(100, profile.fan_speed_pct)) * 2.55))
    fan_cmd = f"M106 S{fan_pwm} ; Part cooling fan {profile.fan_speed_pct}%" if fan_pwm > 0 else "M107 ; Part cooling fan off"
    return [
        f"; Material: {profile.name} (density {profile.density_g_cm3:.2f} g/cm3, slope flow x{profile.slope_flow_factor:.2f})",
        f"M140 S{profile.bed_temp_c} ; Set bed temperature",
        f"M104 S{profile.hotend_temp_c} ; Set hotend temperature",
        f"M190 S{profile.bed_temp_c} ; Wait for bed temperature",
        f"M109 S{profile.hotend_temp_c} ; Wait for hotend temperature",
        fan_cmd,
    ]
