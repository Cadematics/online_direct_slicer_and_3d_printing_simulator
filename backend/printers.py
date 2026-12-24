"""Printer hardware preset registry and nozzle/shroud clearance envelopes."""

from __future__ import annotations

try:
    from .schemas import NozzleEnvelope, PrinterPreset
except ImportError:
    from schemas import NozzleEnvelope, PrinterPreset


PRINTER_PRESETS: dict[str, PrinterPreset] = {
    "corexy_generic": PrinterPreset(
        id="corexy_generic",
        name="CoreXY Generic (250mm)",
        bed_size_xy=250.0,
        max_z=250.0,
        kinematics="corexy",
        nozzle_envelope=NozzleEnvelope(
            nozzle_stickout_mm=4.5,
            nozzle_cone_angle_deg=45.0,
            shroud_radius_mm=22.0,
            shroud_clearance_z_mm=3.5,
        ),
    ),
    "bambu_x1c": PrinterPreset(
        id="bambu_x1c",
        name="Bambu Lab X1C",
        bed_size_xy=256.0,
        max_z=256.0,
        kinematics="corexy",
        nozzle_envelope=NozzleEnvelope(
            nozzle_stickout_mm=4.0,
            nozzle_cone_angle_deg=42.0,
            shroud_radius_mm=24.0,
            shroud_clearance_z_mm=3.0,
        ),
    ),
    "prusa_mk4": PrinterPreset(
        id="prusa_mk4",
        name="Prusa MK4",
        bed_size_xy=250.0,
        max_z=220.0,
        kinematics="cartesian",
        nozzle_envelope=NozzleEnvelope(
            nozzle_stickout_mm=5.0,
            nozzle_cone_angle_deg=45.0,
            shroud_radius_mm=21.0,
            shroud_clearance_z_mm=3.8,
        ),
    ),
    "voron_24": PrinterPreset(
        id="voron_24",
        name="Voron 2.4 (300mm)",
        bed_size_xy=300.0,
        max_z=300.0,
        kinematics="corexy",
        nozzle_envelope=NozzleEnvelope(
            nozzle_stickout_mm=5.5,
            nozzle_cone_angle_deg=40.0,
            shroud_radius_mm=23.0,
            shroud_clearance_z_mm=4.0,
        ),
    ),
    "ender3_v3": PrinterPreset(
        id="ender3_v3",
        name="Creality Ender-3 V3",
        bed_size_xy=220.0,
        max_z=250.0,
        kinematics="cartesian",
        nozzle_envelope=NozzleEnvelope(
            nozzle_stickout_mm=4.2,
            nozzle_cone_angle_deg=48.0,
            shroud_radius_mm=25.0,
            shroud_clearance_z_mm=3.2,
        ),
    ),
}


def get_printer_preset(preset_id: str) -> PrinterPreset:
    """Look up a printer preset by ID, raising ValueError if unknown."""
    if preset_id not in PRINTER_PRESETS:
        valid = ", ".join(sorted(PRINTER_PRESETS.keys()))
        raise ValueError(f"Unknown printer_preset {preset_id!r}. Valid presets: {valid}")
    return PRINTER_PRESETS[preset_id]


def list_printer_presets() -> dict[str, PrinterPreset]:
    """Return a copy of the printer preset registry."""
    return dict(PRINTER_PRESETS)
