"""3D printed bead mesh reconstruction and multi-format export (.stl, .obj, .glb, .step).

Sweeps a clean low-poly flattened oval cross-section along every non-travel toolpath
segment using ``(p0, p1, normal, width, height)`` via vectorized NumPy operations,
attaches Matplotlib Viridis vertex colors mapped to ``field_val`` (and warm tan for
support beads), and exports to STL, Wavefront OBJ, Binary glTF (.glb), or STEP.
"""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Literal, Sequence

import numpy as np
import trimesh

try:
    from .schemas import Segment
except ImportError:
    from schemas import Segment

ModelExportFormat = Literal["stl", "obj", "glb", "step"]

# 11-stop perceptually uniform Matplotlib Viridis control points (sRGB in [0, 1])
_VIRIDIS_STOPS = np.array(
    [
        [0.267004, 0.004874, 0.329415],
        [0.282623, 0.140926, 0.457517],
        [0.253935, 0.265254, 0.529983],
        [0.206756, 0.371758, 0.553117],
        [0.163625, 0.471133, 0.558148],
        [0.127568, 0.566949, 0.550556],
        [0.134692, 0.658636, 0.517649],
        [0.266941, 0.748751, 0.440573],
        [0.477504, 0.821444, 0.318195],
        [0.741388, 0.873449, 0.149561],
        [0.993248, 0.906157, 0.143936],
    ],
    dtype=np.float64,
)

# Warm breakaway support RGBA (#b48a5a) matching ToolpathRenderer.tsx
_SUPPORT_RGBA = np.array([180, 138, 90, 255], dtype=np.uint8)

# 6-vertex low-poly flattened oval / stadium cross-section in normalized (width, height) coords
# Ordered CCW in (B, U) so side triangles (a0, b0, b1) / (a0, b1, a1) have outward normals
_PROFILE_BU = np.array(
    [
        [0.50, 0.00],
        [0.32, 0.50],
        [-0.32, 0.50],
        [-0.50, 0.00],
        [-0.32, -0.50],
        [0.32, -0.50],
    ],
    dtype=np.float64,
)
_PROFILE_K = len(_PROFILE_BU)  # 6 vertices per ring -> 12 verts and 20 tris per bead


class StepExportUnavailableError(RuntimeError):
    """Raised when .step export is requested without OpenCASCADE / CadQuery installed."""


def _sample_viridis_rgba(field_vals: np.ndarray) -> np.ndarray:
    """Vectorized Matplotlib Viridis lookup returning (N, 4) uint8 RGBA colors."""
    t = np.clip(np.asarray(field_vals, dtype=np.float64), 0.0, 1.0)
    n_stops = len(_VIRIDIS_STOPS)
    scaled = t * (n_stops - 1)
    idx0 = np.minimum(np.floor(scaled).astype(np.int64), n_stops - 2)
    frac = (scaled - idx0)[:, None]
    rgb = _VIRIDIS_STOPS[idx0] * (1.0 - frac) + _VIRIDIS_STOPS[idx0 + 1] * frac
    rgb_u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    alpha = np.full((len(t), 1), 255, dtype=np.uint8)
    return np.hstack((rgb_u8, alpha))


def _build_local_bead_faces(k: int) -> np.ndarray:
    """Build local triangle indices (2*k side tris + 2*(k-2) end-cap tris) for one swept bead."""
    faces: list[tuple[int, int, int]] = []
    # Side quads connecting ring 0 (0..k-1) to ring 1 (k..2k-1)
    for i in range(k):
        inext = (i + 1) % k
        a0 = i
        a1 = inext
        b0 = k + i
        b1 = k + inext
        faces.append((a0, b0, b1))
        faces.append((a0, b1, a1))
    # Start cap at ring 0 (outward normal -T)
    for i in range(1, k - 1):
        faces.append((0, i, i + 1))
    # End cap at ring 1 (outward normal +T)
    for i in range(1, k - 1):
        faces.append((k, k + i + 1, k + i))
    return np.asarray(faces, dtype=np.int64)


_LOCAL_BEAD_FACES = _build_local_bead_faces(_PROFILE_K)


def build_printed_mesh(
    segments: Sequence[Segment],
    include_supports: bool = True,
) -> trimesh.Trimesh:
    """Sweep a flattened oval cross-section along all non-travel segments into a single Trimesh."""
    filtered = [
        seg
        for seg in segments
        if (not seg.is_travel) and (include_supports or not seg.is_support)
    ]
    if not filtered:
        raise ValueError("No printable toolpath segments available to build 3D mesh.")

    p0 = np.asarray([s.p0 for s in filtered], dtype=np.float64)
    p1 = np.asarray([s.p1 for s in filtered], dtype=np.float64)
    n_raw = np.asarray([s.normal for s in filtered], dtype=np.float64)
    widths = np.maximum(np.asarray([s.width for s in filtered], dtype=np.float64), 0.08)
    heights = np.maximum(np.asarray([s.height for s in filtered], dtype=np.float64), 0.04)
    field_vals = np.asarray([s.field_val for s in filtered], dtype=np.float64)
    is_support = np.asarray([bool(s.is_support) for s in filtered], dtype=bool)

    delta = p1 - p0
    lengths = np.linalg.norm(delta, axis=1)
    valid = lengths > 1e-6
    if not np.any(valid):
        raise ValueError("All toolpath segments have zero length; cannot build 3D mesh.")

    p0 = p0[valid]
    p1 = p1[valid]
    n_raw = n_raw[valid]
    widths = widths[valid]
    heights = heights[valid]
    field_vals = field_vals[valid]
    is_support = is_support[valid]
    delta = delta[valid]
    lengths = lengths[valid]

    m = len(p0)
    # Tangent T along bead direction
    t_vec = delta / lengths[:, None]

    # Normalize raw surface normal with +Z fallback
    n_norm = np.linalg.norm(n_raw, axis=1, keepdims=True)
    n_unit = np.where(n_norm > 1e-8, n_raw / np.where(n_norm > 1e-8, n_norm, 1.0), np.array([0.0, 0.0, 1.0]))

    # Binormal B = T x N (width axis), with safe fallback if T || N
    b_vec = np.cross(t_vec, n_unit)
    b_norm = np.linalg.norm(b_vec, axis=1, keepdims=True)
    deg_b = b_norm[:, 0] <= 1e-6
    if np.any(deg_b):
        alt = np.where(
            np.abs(t_vec[deg_b, 0:1]) < 0.9,
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 1.0, 0.0]),
        )
        b_vec[deg_b] = np.cross(t_vec[deg_b], alt)
        b_norm = np.linalg.norm(b_vec, axis=1, keepdims=True)
    b_vec = b_vec / np.where(b_norm > 1e-12, b_norm, 1.0)

    # Orthogonalized height axis U = B x T (right-handed frame: B x T = U)
    u_vec = np.cross(b_vec, t_vec)
    u_norm = np.linalg.norm(u_vec, axis=1, keepdims=True)
    u_vec = u_vec / np.where(u_norm > 1e-12, u_norm, 1.0)

    # Slight endpoint overlap welds adjacent beads cleanly around corners
    overlap = (0.08 * widths)[:, None] * t_vec
    p0_ext = p0 - overlap
    p1_ext = p1 + overlap

    # Cross-section offsets for every segment and every profile vertex: (M, K, 3)
    prof_b = _PROFILE_BU[:, 0][None, :, None]  # (1, K, 1)
    prof_u = _PROFILE_BU[:, 1][None, :, None]  # (1, K, 1)
    offsets = (
        prof_b * (widths[:, None, None] * b_vec[:, None, :])
        + prof_u * (heights[:, None, None] * u_vec[:, None, :])
    )

    ring0 = p0_ext[:, None, :] + offsets  # (M, K, 3)
    ring1 = p1_ext[:, None, :] + offsets  # (M, K, 3)

    verts_per_bead = 2 * _PROFILE_K
    vertices = np.concatenate((ring0, ring1), axis=1).reshape(m * verts_per_bead, 3)

    # Broadcast local bead faces across all M beads
    bead_offsets = (np.arange(m, dtype=np.int64) * verts_per_bead)[:, None, None]
    faces = (_LOCAL_BEAD_FACES[None, :, :] + bead_offsets).reshape(-1, 3)

    # Vertex colors: Viridis mapped to field_val, warm tan for supports
    seg_rgba = _sample_viridis_rgba(field_vals)
    if np.any(is_support):
        seg_rgba[is_support] = _SUPPORT_RGBA
    vertex_colors = np.repeat(seg_rgba, verts_per_bead, axis=0)

    mesh = trimesh.Trimesh(
        vertices=vertices,
        faces=faces,
        vertex_colors=vertex_colors,
        process=False,
    )
    return mesh


def export_stl(mesh: trimesh.Trimesh) -> bytes:
    """Export the printed bead mesh as binary STL bytes."""
    data = mesh.export(file_type="stl")
    return data if isinstance(data, bytes) else str(data).encode("utf-8")


def export_obj(mesh: trimesh.Trimesh) -> bytes:
    """Export the printed bead mesh as Wavefront OBJ bytes (opens cleanly in Blender)."""
    data = mesh.export(file_type="obj")
    return data if isinstance(data, bytes) else str(data).encode("utf-8")


def export_glb(mesh: trimesh.Trimesh) -> bytes:
    """Export the printed bead mesh as Binary glTF (.glb) preserving Viridis vertex colors."""
    data = mesh.export(file_type="glb")
    return data if isinstance(data, bytes) else bytes(data)


def export_step(mesh: trimesh.Trimesh) -> bytes:
    """Export the part bounding/base solid as STEP (.step) if CadQuery/OpenCASCADE is available."""
    try:
        import cadquery as cq  # type: ignore[import-not-found]
    except ImportError as exc:
        raise StepExportUnavailableError(
            "STEP (.step) export requires OpenCASCADE / CadQuery in the backend environment. "
            "For Blender and 3D workflows, please export as .glb (with Viridis vertex colors), .obj, or .stl."
        ) from exc

    bounds = np.asarray(mesh.bounds, dtype=np.float64)
    extents = np.maximum(bounds[1] - bounds[0], 0.1)
    center = 0.5 * (bounds[0] + bounds[1])

    solid = (
        cq.Workplane("XY")
        .box(float(extents[0]), float(extents[1]), float(extents[2]))
        .translate((float(center[0]), float(center[1]), float(center[2])))
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_path = Path(tmp_dir) / "printed_model.step"
        cq.exporters.export(solid, str(out_path), exportType="STEP")
        return out_path.read_bytes()


def export_printed_model(
    segments: Sequence[Segment],
    export_format: ModelExportFormat = "glb",
    include_supports: bool = True,
) -> tuple[bytes, str]:
    """Build printed bead mesh and serialize to ``export_format``. Returns ``(payload, media_type)``."""
    mesh = build_printed_mesh(segments, include_supports=include_supports)

    if export_format == "stl":
        return export_stl(mesh), "model/stl"
    if export_format == "obj":
        return export_obj(mesh), "text/plain; charset=utf-8"
    if export_format == "glb":
        return export_glb(mesh), "model/gltf-binary"
    if export_format == "step":
        return export_step(mesh), "application/step"

    raise ValueError(f"Unsupported model export format: {export_format!r}")
