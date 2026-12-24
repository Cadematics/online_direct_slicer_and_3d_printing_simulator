"""Commercial export package generators (.3mf archive and 1-page PDF print-readiness report)."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import zipfile

try:
    from .materials import get_material_profile
    from .printers import get_printer_preset
    from .schemas import SliceRequest, SliceResponse
except ImportError:
    from materials import get_material_profile
    from printers import get_printer_preset
    from schemas import SliceRequest, SliceResponse

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
  <Default Extension="gcode" ContentType="text/x.gcode"/>
  <Default Extension="json" ContentType="application/json"/>
</Types>
"""

RELS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def _build_minimal_3dmodel_xml(slice_req: SliceRequest, slice_res: SliceResponse) -> str:
    """Create a minimal valid 3MF model document representing the sliced part bounding prism."""
    print_pts = [p for seg in slice_res.segments if not seg.is_travel for p in (seg.p0, seg.p1)]
    if print_pts:
        xs = [p[0] for p in print_pts]
        ys = [p[1] for p in print_pts]
        zs = [p[2] for p in print_pts]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        z0, z1 = min(zs), max(zs)
    else:
        c = 0.5 * slice_req.bed_size_xy
        r = slice_req.print_radius
        x0, x1 = c - r, c + r
        y0, y1 = c - r, c + r
        z0, z1 = 0.0, max(slice_req.layer_count * slice_req.layer_height, 1.0)

    if abs(z1 - z0) < 1e-3:
        z1 = z0 + max(slice_req.layer_height, 0.25)

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <metadata name="Application">IGA Non-Planar Print Simulator</metadata>
  <metadata name="Mode">{slice_req.mode}</metadata>
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="{x0:.3f}" y="{y0:.3f}" z="{z0:.3f}"/>
          <vertex x="{x1:.3f}" y="{y0:.3f}" z="{z0:.3f}"/>
          <vertex x="{x1:.3f}" y="{y1:.3f}" z="{z0:.3f}"/>
          <vertex x="{x0:.3f}" y="{y1:.3f}" z="{z0:.3f}"/>
          <vertex x="{x0:.3f}" y="{y0:.3f}" z="{z1:.3f}"/>
          <vertex x="{x1:.3f}" y="{y0:.3f}" z="{z1:.3f}"/>
          <vertex x="{x1:.3f}" y="{y1:.3f}" z="{z1:.3f}"/>
          <vertex x="{x0:.3f}" y="{y1:.3f}" z="{z1:.3f}"/>
        </vertices>
        <triangles>
          <triangle v1="0" v2="2" v3="1"/>
          <triangle v1="0" v2="3" v3="2"/>
          <triangle v1="4" v2="5" v3="6"/>
          <triangle v1="4" v2="6" v3="7"/>
          <triangle v1="0" v2="1" v3="5"/>
          <triangle v1="0" v2="5" v3="4"/>
          <triangle v1="1" v2="2" v3="6"/>
          <triangle v1="1" v2="6" v3="5"/>
          <triangle v1="2" v2="3" v3="7"/>
          <triangle v1="2" v2="7" v3="6"/>
          <triangle v1="3" v2="0" v3="4"/>
          <triangle v1="3" v2="4" v3="7"/>
        </triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1"/>
  </build>
</model>
"""


def build_3mf_package(slice_req: SliceRequest, slice_res: SliceResponse) -> bytes:
    """Build an in-memory .3mf ZIP archive containing G-code, IGA slicing profile, and 3MF manifests."""
    preset = get_printer_preset(slice_req.printer_preset)
    material = get_material_profile(slice_req.material)

    profile_payload = {
        "schema_version": "1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "request": slice_req.model_dump(),
        "metadata": slice_res.metadata.model_dump(),
        "printer": preset.model_dump(),
        "material": {
            "id": material.id,
            "name": material.name,
            "hotend_temp_c": material.hotend_temp_c,
            "bed_temp_c": material.bed_temp_c,
            "fan_speed_pct": material.fan_speed_pct,
            "density_g_cm3": material.density_g_cm3,
            "slope_flow_factor": material.slope_flow_factor,
        },
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", RELS_XML)
        zf.writestr("3D/3dmodel.model", _build_minimal_3dmodel_xml(slice_req, slice_res))
        zf.writestr("Metadata/plate_1.gcode", slice_res.gcode.encode("utf-8"))
        zf.writestr(
            "Metadata/iga_profile.json",
            json.dumps(profile_payload, indent=2).encode("utf-8"),
        )

    return buf.getvalue()


def _format_duration(seconds: float) -> str:
    if seconds < 60.0:
        return f"{seconds:.1f} s"
    mins = int(seconds // 60)
    rem = seconds % 60.0
    return f"{mins}m {rem:.1f}s"


def _build_fallback_pdf(lines: list[str]) -> bytes:
    """Minimal valid single-page PDF fallback if reportlab is unavailable."""
    escaped = [
        line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        for line in lines[:45]
    ]
    stream_cmds = ["BT", "/F1 10 Tf", "50 750 Td", "14 TL"]
    for idx, text in enumerate(escaped):
        if idx == 0:
            stream_cmds.append(f"({text}) Tj")
        else:
            stream_cmds.append(f"T* ({text}) Tj")
    stream_cmds.append("ET")
    stream = "\n".join(stream_cmds).encode("latin-1", errors="replace")

    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def build_pdf_report(slice_req: SliceRequest, slice_res: SliceResponse) -> bytes:
    """Generate a 1-page PDF Print-Readiness Report using ReportLab (with pure-PDF fallback)."""
    preset = get_printer_preset(slice_req.printer_preset)
    envelope = slice_req.nozzle_envelope or preset.nozzle_envelope
    material = get_material_profile(slice_req.material)
    meta = slice_res.metadata
    comp = meta.comparison
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.units import inch
        from reportlab.pdfgen import canvas
        from reportlab.platypus import Table, TableStyle
    except ImportError:
        fallback_lines = [
            "IGA Non-Planar Print-Readiness Report",
            f"Generated: {timestamp}",
            f"Mode: {slice_req.mode} | Printer: {preset.name} ({preset.kinematics})",
            f"Material: {material.name} (Hotend {material.hotend_temp_c}C / Bed {material.bed_temp_c}C)",
            f"Collisions: {meta.collision_count} | Min Clearance: {meta.min_clearance_mm:.2f} mm",
            f"Segments: {meta.total_segments} | Supports: {meta.support_count}",
        ]
        if comp:
            fallback_lines.append(
                f"IGA vs Planar Time: {comp.iga_time_s:.1f}s vs {comp.planar_time_s:.1f}s | "
                f"Stair-Step Cut: {comp.stair_step_reduction_pct:.1f}%"
            )
        return _build_fallback_pdf(fallback_lines)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    page_w, page_h = letter
    margin = 0.6 * inch
    content_w = page_w - 2.0 * margin

    # Top dark engineering header banner
    header_h = 0.9 * inch
    c.setFillColor(colors.HexColor("#0f172a"))
    c.rect(0, page_h - header_h, page_w, header_h, fill=1, stroke=0)

    c.setFillColor(colors.HexColor("#38bdf8"))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin, page_h - 0.42 * inch, "IGA Non-Planar Print-Readiness Report")

    c.setFillColor(colors.HexColor("#cbd5e1"))
    c.setFont("Helvetica", 9.5)
    c.drawString(
        margin,
        page_h - 0.68 * inch,
        f"Mode: {meta.mode or slice_req.mode}   |   Printer: {preset.name}   |   Generated: {timestamp}",
    )

    # Collision readiness status banner
    y_cursor = page_h - header_h - 0.52 * inch
    has_collisions = meta.collision_count > 0
    banner_bg = colors.HexColor("#fef2f2") if has_collisions else colors.HexColor("#ecfdf5")
    banner_border = colors.HexColor("#ef4444") if has_collisions else colors.HexColor("#10b981")
    banner_fg = colors.HexColor("#991b1b") if has_collisions else colors.HexColor("#065f46")

    c.setFillColor(banner_bg)
    c.setStrokeColor(banner_border)
    c.setLineWidth(1.2)
    c.roundRect(margin, y_cursor, content_w, 0.38 * inch, 6, fill=1, stroke=1)

    c.setFillColor(banner_fg)
    c.setFont("Helvetica-Bold", 10.5)
    status_text = (
        f"COLLISION WARNING: {meta.collision_count} colliding segments detected "
        f"(min clearance {meta.min_clearance_mm:.2f} mm)"
        if has_collisions
        else f"CLEAR FOR PRINT: 0 nozzle/shroud collisions detected (min clearance {meta.min_clearance_mm:.2f} mm)"
    )
    c.drawString(margin + 12, y_cursor + 0.13 * inch, status_text)

    def draw_section_table(title: str, rows: list[list[str]], col_widths: list[float], top_y: float) -> float:
        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 10.5)
        c.drawString(margin, top_y, title)

        table = Table(rows, colWidths=col_widths)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 7),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        _, th = table.wrapOn(c, content_w, page_h)
        table.drawOn(c, margin, top_y - 8 - th)
        return top_y - 8 - th - 18

    y_cursor -= 22

    # Section 1: Part & IGA Slicing Summary
    solve_str = f"{meta.solve_time_ms:.2f} ms" if meta.solve_time_ms is not None else "N/A"
    slicing_rows = [
        ["Parameter", "Value", "Parameter", "Value"],
        [
            "Slicing Mode",
            str(meta.mode or slice_req.mode),
            "IGA Grid / Degree",
            f"{slice_req.iga_elements}x{slice_req.iga_elements} (p={slice_req.spline_degree})",
        ],
        [
            "Layers / Height",
            f"{slice_req.layer_count} x {slice_req.layer_height:.2f} mm",
            "Nozzle / Step Size",
            f"{slice_req.nozzle_diameter:.2f} mm / {slice_req.step_size:.2f} mm",
        ],
        [
            "Total Segments",
            f"{meta.total_segments:,}",
            "Solver Time",
            solve_str,
        ],
        [
            "Support Strategy",
            f"{slice_req.support_type} ({meta.support_count} segs)",
            "Field Scale",
            f"{meta.field_label or 'Field'} [{meta.field_range[0]:.2f}, {meta.field_range[1]:.2f}]",
        ],
    ]
    y_cursor = draw_section_table(
        "1. Part & IGA Slicing Summary",
        slicing_rows,
        [content_w * 0.22, content_w * 0.28, content_w * 0.22, content_w * 0.28],
        y_cursor,
    )

    # Section 2: Printer Hardware & Nozzle Clearance Envelope
    printer_rows = [
        ["Printer Property", "Value", "Clearance Envelope", "Value"],
        [
            "Preset",
            preset.name,
            "Nozzle Stickout",
            f"{envelope.nozzle_stickout_mm:.2f} mm",
        ],
        [
            "Kinematics",
            preset.kinematics.upper(),
            "Nozzle Cone Angle",
            f"{envelope.nozzle_cone_angle_deg:.1f} deg",
        ],
        [
            "Build Volume",
            f"{preset.bed_size_xy:.0f} x {preset.bed_size_xy:.0f} x {preset.max_z:.0f} mm",
            "Shroud Radius / Z Clear",
            f"{envelope.shroud_radius_mm:.1f} mm / {envelope.shroud_clearance_z_mm:.2f} mm",
        ],
    ]
    y_cursor = draw_section_table(
        "2. Printer Hardware & Clearance Envelope",
        printer_rows,
        [content_w * 0.22, content_w * 0.28, content_w * 0.22, content_w * 0.28],
        y_cursor,
    )

    # Section 3: Material & Thermal Settings
    mat_rows = [
        ["Material", "Hotend Temp", "Bed Temp", "Cooling Fan", "Density", "Slope Flow"],
        [
            material.name,
            f"{material.hotend_temp_c} C",
            f"{material.bed_temp_c} C",
            f"{material.fan_speed_pct}%",
            f"{material.density_g_cm3:.2f} g/cm3",
            f"{material.slope_flow_factor:.2f}x",
        ],
    ]
    y_cursor = draw_section_table(
        "3. Material & Thermal Profile",
        mat_rows,
        [content_w * 0.24, content_w * 0.16, content_w * 0.14, content_w * 0.15, content_w * 0.16, content_w * 0.15],
        y_cursor,
    )

    # Section 4: Planar vs. IGA Comparison
    if comp:
        comp_rows = [
            ["Metric", "IGA Non-Planar", "Planar Baseline", "Notes"],
            [
                "Estimated Print Time",
                _format_duration(comp.iga_time_s),
                _format_duration(comp.planar_time_s),
                f"Delta: {comp.planar_time_s - comp.iga_time_s:+.1f} s saved",
            ],
            [
                "Filament Weight",
                f"{comp.iga_filament_g:.3f} g",
                f"{comp.planar_filament_g:.3f} g",
                f"Material: {material.id}",
            ],
            [
                "Max Surface Overhang",
                f"{comp.max_overhang_deg:.1f} deg",
                f"{comp.max_overhang_deg:.1f} deg",
                f"Support threshold: {slice_req.overhang_threshold_deg:.0f} deg",
            ],
            [
                "Stair-Step Reduction",
                f"{comp.stair_step_reduction_pct:.1f}%",
                "0.0% (baseline)",
                "Conformal tangent-aligned deposition",
            ],
        ]
        draw_section_table(
            "4. Planar vs. IGA Performance Comparison",
            comp_rows,
            [content_w * 0.26, content_w * 0.22, content_w * 0.22, content_w * 0.30],
            y_cursor,
        )

    # Footer
    c.setStrokeColor(colors.HexColor("#cbd5e1"))
    c.setLineWidth(0.5)
    c.line(margin, 0.55 * inch, page_w - margin, 0.55 * inch)
    c.setFillColor(colors.HexColor("#64748b"))
    c.setFont("Helvetica", 8)
    c.drawString(
        margin,
        0.38 * inch,
        "Generated by IGA Non-Planar 3D Print Simulator  |  Verify mechanical clearances before executing on hardware.",
    )

    c.showPage()
    c.save()
    return buf.getvalue()
