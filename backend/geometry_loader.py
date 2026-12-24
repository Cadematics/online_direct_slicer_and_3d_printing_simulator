"""Bring-Your-Own-Geometry (BYOG) file upload loader and top-surface heightfield sampler.

Supports STL, 3MF, and STEP/IGES files with strict security validation:
- Strict file-extension allowlist (``.stl``, ``.3mf``, ``.step``, ``.iges``, ``.stp``, ``.igs``).
- Hard 25 MB upload size cap.
- Isolated ``/tmp/iga_uploads/<uuid>/`` storage so user-supplied filenames never touch the filesystem.
- Automatic meter-to-millimeter unit sanity check, XY bed centering, and resting ``min_z = 0``.
- TTL-based cleanup of expired temporary upload directories.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import shutil
import time
import uuid
import zipfile

import numpy as np
from scipy.interpolate import RegularGridInterpolator
import trimesh

UPLOAD_ROOT = Path("/tmp/iga_uploads")
ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".stl", ".3mf", ".step", ".iges", ".stp", ".igs"})
CAD_EXTENSIONS: frozenset[str] = frozenset({".step", ".iges", ".stp", ".igs"})
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
DEFAULT_UPLOAD_TTL_S = 3600.0


class GeometryUploadError(Exception):
    """Base error for geometry upload failures carrying an HTTP status code."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class LoadedGeometryInfo:
    """Metadata returned after validating and normalizing an uploaded 3D model."""

    upload_id: str
    filename: str
    format: str
    bbox_mm: list[float]
    triangle_count: int
    warnings: list[str]


def _validate_upload_id(upload_id: str) -> str:
    """Validate that ``upload_id`` is a strict UUID to prevent path traversal."""
    try:
        parsed = uuid.UUID(upload_id)
    except (ValueError, AttributeError) as exc:
        raise GeometryUploadError(f"Invalid upload_id format: {upload_id!r}", status_code=422) from exc
    return parsed.hex


def _to_trimesh(loaded: object) -> trimesh.Trimesh:
    """Convert a Trimesh or Scene into a single merged Trimesh."""
    if isinstance(loaded, trimesh.Trimesh):
        return loaded
    if isinstance(loaded, trimesh.Scene):
        meshes = [
            geom
            for geom in loaded.geometry.values()
            if isinstance(geom, trimesh.Trimesh) and len(geom.faces) > 0
        ]
        if not meshes:
            raise GeometryUploadError("Uploaded 3D file contains no triangle geometry.", status_code=422)
        if len(meshes) == 1:
            return meshes[0]
        return trimesh.util.concatenate(meshes)
    raise GeometryUploadError("Unsupported mesh object returned by geometry loader.", status_code=422)


def _load_cad_file(raw_path: Path, ext: str, work_dir: Path) -> trimesh.Trimesh:
    """Tessellate a STEP/IGES file using cadquery or gmsh if installed."""
    tess_stl = work_dir / "tessellated.stl"

    if ext in (".step", ".stp"):
        try:
            import cadquery as cq  # type: ignore[import-not-found]

            shape = cq.importers.importStep(str(raw_path))
            cq.exporters.export(shape, str(tess_stl), exportType="STL", tolerance=0.25)
            return _to_trimesh(trimesh.load(str(tess_stl), file_type="stl", force="mesh"))
        except ImportError:
            pass
        except Exception as exc:
            # Fall through to gmsh if cadquery fails on a particular file
            cadquery_err = str(exc)
        else:
            cadquery_err = ""
    else:
        cadquery_err = ""

    try:
        import gmsh  # type: ignore[import-not-found]

        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.open(str(raw_path))
            gmsh.model.mesh.generate(2)
            gmsh.write(str(tess_stl))
        finally:
            gmsh.finalize()
        return _to_trimesh(trimesh.load(str(tess_stl), file_type="stl", force="mesh"))
    except ImportError as exc:
        raise GeometryUploadError(
            "STEP/IGES support requires cadquery, pythonOCC, or gmsh to be installed in the backend environment.",
            status_code=422,
        ) from exc
    except Exception as exc:
        detail = f"Failed to tessellate {ext} geometry: {exc}"
        if cadquery_err:
            detail += f" (cadquery: {cadquery_err})"
        raise GeometryUploadError(detail, status_code=422) from exc


def _load_raw_mesh(raw_path: Path, ext: str, work_dir: Path) -> trimesh.Trimesh:
    """Load STL, 3MF, or STEP/IGES from ``raw_path`` into a single Trimesh."""
    if ext == ".stl":
        try:
            loaded = trimesh.load(str(raw_path), file_type="stl", force="mesh")
            return _to_trimesh(loaded)
        except Exception as exc:
            raise GeometryUploadError(f"Failed to parse STL file: {exc}", status_code=422) from exc

    if ext == ".3mf":
        if not zipfile.is_zipfile(raw_path):
            raise GeometryUploadError("Uploaded .3mf file is not a valid ZIP archive.", status_code=422)
        try:
            loaded = trimesh.load(str(raw_path), file_type="3mf", force="mesh")
            return _to_trimesh(loaded)
        except Exception as exc:
            raise GeometryUploadError(f"Failed to parse 3MF file: {exc}", status_code=422) from exc

    if ext in CAD_EXTENSIONS:
        return _load_cad_file(raw_path, ext, work_dir)

    raise GeometryUploadError(f"Unsupported geometry format: {ext}", status_code=415)


def cleanup_expired_uploads(
    ttl_seconds: float = DEFAULT_UPLOAD_TTL_S,
    upload_root: Path = UPLOAD_ROOT,
) -> int:
    """Remove temporary upload subdirectories older than ``ttl_seconds``."""
    if not upload_root.exists():
        return 0

    now = time.time()
    removed = 0
    for child in upload_root.iterdir():
        if not child.is_dir():
            continue
        try:
            age = now - child.stat().st_mtime
            if age > ttl_seconds:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def delete_upload(upload_id: str, upload_root: Path = UPLOAD_ROOT) -> bool:
    """Explicitly delete a single upload directory by ``upload_id``."""
    uid = _validate_upload_id(upload_id)
    target = upload_root / uid
    if target.exists() and target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
        return True
    return False


def save_and_normalize_upload(
    filename: str,
    content: bytes,
    upload_root: Path = UPLOAD_ROOT,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
) -> LoadedGeometryInfo:
    """Validate, store under UUID path, normalize (units/centering/min_z=0), and return metadata."""
    safe_display_name = Path(filename or "upload").name
    ext = Path(safe_display_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise GeometryUploadError(
            f"Disallowed file extension {ext or '(none)'!r}. Allowed formats: {allowed}.",
            status_code=415,
        )

    if len(content) == 0:
        raise GeometryUploadError("Uploaded file is empty.", status_code=400)
    if len(content) > max_upload_bytes:
        max_mb = max_upload_bytes / (1024 * 1024)
        raise GeometryUploadError(
            f"Uploaded file exceeds maximum allowed size of {max_mb:.0f} MB.",
            status_code=413,
        )

    cleanup_expired_uploads(upload_root=upload_root)

    upload_id = uuid.uuid4().hex
    job_dir = upload_root / upload_id
    job_dir.mkdir(parents=True, exist_ok=True)
    raw_path = job_dir / f"source{ext}"

    try:
        raw_path.write_bytes(content)
        mesh = _load_raw_mesh(raw_path, ext, job_dir)

        if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
            raise GeometryUploadError("Uploaded mesh contains zero triangles.", status_code=422)

        warnings: list[str] = []
        extents = np.asarray(mesh.extents, dtype=np.float64)
        max_extent = float(np.max(extents))
        if not math.isfinite(max_extent) or max_extent <= 1e-12:
            raise GeometryUploadError("Uploaded mesh has degenerate zero bounding box.", status_code=422)

        # Automatic unit sanity check: tiny models (< 1.0) are likely exported in meters
        if max_extent < 1.0:
            mesh.apply_scale(1000.0)
            warnings.append(
                f"Bounding box ({max_extent:.4f}) appeared to be in meters; scaled 1000x to mm."
            )
        elif max_extent > 1000.0:
            warnings.append(
                f"Bounding box ({max_extent:.1f} mm) exceeds 1000 mm; verify CAD export units."
            )

        # Center XY around (0, 0) and rest bottom on z = 0
        bounds = np.asarray(mesh.bounds, dtype=np.float64)
        center_xy = 0.5 * (bounds[0, :2] + bounds[1, :2])
        min_z = float(bounds[0, 2])
        mesh.apply_translation([-float(center_xy[0]), -float(center_xy[1]), -min_z])

        norm_extents = np.asarray(mesh.extents, dtype=np.float64)
        bbox_mm = [round(float(norm_extents[0]), 4), round(float(norm_extents[1]), 4), round(float(norm_extents[2]), 4)]
        triangle_count = int(len(mesh.faces))

        norm_stl_path = job_dir / "normalized.stl"
        mesh.export(str(norm_stl_path))

        meta = {
            "upload_id": upload_id,
            "filename": safe_display_name,
            "format": ext.lstrip("."),
            "bbox_mm": bbox_mm,
            "triangle_count": triangle_count,
            "warnings": warnings,
        }
        (job_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")

        return LoadedGeometryInfo(
            upload_id=upload_id,
            filename=safe_display_name,
            format=ext.lstrip("."),
            bbox_mm=bbox_mm,
            triangle_count=triangle_count,
            warnings=warnings,
        )
    except GeometryUploadError:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise GeometryUploadError(f"Failed to process uploaded geometry: {exc}", status_code=422) from exc


def get_normalized_mesh_path(upload_id: str, upload_root: Path = UPLOAD_ROOT) -> Path:
    """Return the validated filesystem path to ``normalized.stl`` for ``upload_id``."""
    uid = _validate_upload_id(upload_id)
    stl_path = upload_root / uid / "normalized.stl"
    if not stl_path.exists():
        raise GeometryUploadError(
            f"Uploaded geometry {upload_id!r} not found or expired.",
            status_code=404,
        )
    return stl_path


def load_normalized_mesh(upload_id: str, upload_root: Path = UPLOAD_ROOT) -> trimesh.Trimesh:
    """Load the normalized triangle mesh previously saved under ``upload_id``."""
    stl_path = get_normalized_mesh_path(upload_id, upload_root=upload_root)
    return _to_trimesh(trimesh.load(str(stl_path), file_type="stl", force="mesh"))


def rasterize_top_surface_heightfield(
    mesh: trimesh.Trimesh,
    grid_n: int = 33,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute a fast vectorized 2D top-surface heightfield ``Z(u, v)`` over the mesh XY bounds.

    Returns ``(u_axis, v_axis, z_grid)`` where ``u_axis`` and ``v_axis`` are in ``[0, 1]``
    and ``z_grid`` has shape ``(grid_n, grid_n)`` in millimeters.
    """
    bounds = np.asarray(mesh.bounds, dtype=np.float64)
    x_min, y_min = float(bounds[0, 0]), float(bounds[0, 1])
    x_max, y_max = float(bounds[1, 0]), float(bounds[1, 1])
    x_span = max(x_max - x_min, 1e-6)
    y_span = max(y_max - y_min, 1e-6)

    u_axis = np.linspace(0.0, 1.0, grid_n, dtype=np.float64)
    v_axis = np.linspace(0.0, 1.0, grid_n, dtype=np.float64)
    gx = x_min + u_axis * x_span
    gy = y_min + v_axis * y_span

    z_grid = np.full((grid_n, grid_n), -np.inf, dtype=np.float64)
    tris = np.asarray(mesh.triangles, dtype=np.float64)  # (T, 3, 3)

    # Filter out nearly vertical triangles (degenerate in XY projection)
    v0 = tris[:, 0, :]
    v1 = tris[:, 1, :]
    v2 = tris[:, 2, :]
    e1x = v1[:, 0] - v0[:, 0]
    e1y = v1[:, 1] - v0[:, 1]
    e2x = v2[:, 0] - v0[:, 0]
    e2y = v2[:, 1] - v0[:, 1]
    det = e1x * e2y - e1y * e2x
    valid = np.abs(det) > 1e-12

    v0 = v0[valid]
    v1 = v1[valid]
    v2 = v2[valid]
    e1x = e1x[valid]
    e1y = e1y[valid]
    e2x = e2x[valid]
    e2y = e2y[valid]
    inv_det = 1.0 / det[valid]

    inv_dx = (grid_n - 1) / x_span
    inv_dy = (grid_n - 1) / y_span

    for idx in range(len(v0)):
        tx0 = min(v0[idx, 0], v1[idx, 0], v2[idx, 0])
        tx1 = max(v0[idx, 0], v1[idx, 0], v2[idx, 0])
        ty0 = min(v0[idx, 1], v1[idx, 1], v2[idx, 1])
        ty1 = max(v0[idx, 1], v1[idx, 1], v2[idx, 1])

        ix0 = max(0, int(math.floor((tx0 - x_min) * inv_dx)))
        ix1 = min(grid_n - 1, int(math.ceil((tx1 - x_min) * inv_dx)))
        iy0 = max(0, int(math.floor((ty0 - y_min) * inv_dy)))
        iy1 = min(grid_n - 1, int(math.ceil((ty1 - y_min) * inv_dy)))
        if ix0 > ix1 or iy0 > iy1:
            continue

        px = gx[ix0 : ix1 + 1, None] - v0[idx, 0]
        py = gy[None, iy0 : iy1 + 1] - v0[idx, 1]

        a = (px * e2y[idx] - py * e2x[idx]) * inv_det[idx]
        b = (e1x[idx] * py - e1y[idx] * px) * inv_det[idx]
        inside = (a >= -1e-6) & (b >= -1e-6) & (a + b <= 1.0 + 1e-6)
        if not np.any(inside):
            continue

        z_tri = v0[idx, 2] + a * (v1[idx, 2] - v0[idx, 2]) + b * (v2[idx, 2] - v0[idx, 2])
        sub = z_grid[ix0 : ix1 + 1, iy0 : iy1 + 1]
        z_grid[ix0 : ix1 + 1, iy0 : iy1 + 1] = np.where(inside, np.maximum(sub, z_tri), sub)

    # Fill any grid cells outside the mesh silhouette cleanly with 0.0
    z_grid = np.where(np.isfinite(z_grid), z_grid, 0.0)
    return u_axis, v_axis, z_grid


def sample_uploaded_top_surface(
    upload_id: str,
    u: np.ndarray,
    v: np.ndarray,
    grid_n: int = 33,
    upload_root: Path = UPLOAD_ROOT,
) -> tuple[np.ndarray, list[float]]:
    """Sample the uploaded mesh's top-surface height ``z(u, v)`` at parametric coordinates ``(u, v) in [0, 1]^2``.

    Returns ``(z_values, bbox_mm)``.
    """
    mesh = load_normalized_mesh(upload_id, upload_root=upload_root)
    u_axis, v_axis, z_grid = rasterize_top_surface_heightfield(mesh, grid_n=grid_n)
    interp = RegularGridInterpolator(
        (u_axis, v_axis),
        z_grid,
        method="linear",
        bounds_error=False,
        fill_value=0.0,
    )
    u_arr = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    v_arr = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0)
    pts = np.stack((u_arr, v_arr), axis=-1)
    z_vals = np.asarray(interp(pts), dtype=np.float64)
    extents = np.asarray(mesh.extents, dtype=np.float64)
    bbox_mm = [float(extents[0]), float(extents[1]), float(extents[2])]
    return z_vals, bbox_mm
