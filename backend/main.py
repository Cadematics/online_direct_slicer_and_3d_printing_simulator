"""FastAPI application for the IGA Non-Planar 3D Print Simulator backend."""

from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware

try:
    from .auth import UserContext, get_current_user
    from .config import get_settings
    from .exporter import build_3mf_package, build_pdf_report
    from .geometry_loader import (
        GeometryUploadError,
        get_normalized_mesh_path,
        save_and_normalize_upload,
    )
    from .iga_slicer import slice_conformal_toolpath
    from .jobs import JobStatusResponse, JobSubmitResponse, get_job_manager
    from .mesh_exporter import (
        ModelExportFormat,
        StepExportUnavailableError,
        export_printed_model,
    )
    from .printers import list_printer_presets
    from .schemas import PrinterPreset, SliceRequest, SliceResponse, UploadResponse
    from .tiers import (
        TierLimitError,
        enforce_export_quota,
        enforce_slice_quota,
        enforce_upload_quota,
    )
except ImportError:
    from auth import UserContext, get_current_user
    from config import get_settings
    from exporter import build_3mf_package, build_pdf_report
    from geometry_loader import (
        GeometryUploadError,
        get_normalized_mesh_path,
        save_and_normalize_upload,
    )
    from iga_slicer import slice_conformal_toolpath
    from jobs import JobStatusResponse, JobSubmitResponse, get_job_manager
    from mesh_exporter import (
        ModelExportFormat,
        StepExportUnavailableError,
        export_printed_model,
    )
    from printers import list_printer_presets
    from schemas import PrinterPreset, SliceRequest, SliceResponse, UploadResponse
    from tiers import (
        TierLimitError,
        enforce_export_quota,
        enforce_slice_quota,
        enforce_upload_quota,
    )

settings = get_settings()

app = FastAPI(
    title="IGA Non-Planar 3D Print Simulator API",
    version="0.2.0",
    description="Non-planar conformal B-spline IGA toolpath slicer, collision checker, and CoreXY/Cartesian G-code generator.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok", "service": "iga-print-simulator"}


@app.get("/health/live")
def health_live() -> dict[str, str]:
    """Container liveness probe confirming the API process is running."""
    cfg = get_settings()
    return {"status": "alive", "env": cfg.ENV}


@app.get("/health/ready")
def health_ready() -> dict[str, object]:
    """Readiness probe verifying configuration and async job queue connectivity."""
    cfg = get_settings()
    ready, queue_info = get_job_manager().check_readiness()
    if not ready:
        raise HTTPException(
            status_code=503,
            detail={"status": "not_ready", "env": cfg.ENV, "queue": queue_info},
        )
    return {
        "status": "ready",
        "env": cfg.ENV,
        "allow_anon_sandbox": cfg.ALLOW_ANON_SANDBOX,
        "queue": queue_info,
    }


@app.get("/api/printers", response_model=dict[str, PrinterPreset])
def get_printers() -> dict[str, PrinterPreset]:
    """Return the registry of supported printer hardware presets and clearance envelopes."""
    return list_printer_presets()


@app.post("/api/upload", response_model=UploadResponse)
async def upload_geometry(
    file: UploadFile = File(...),
    user: UserContext = Depends(get_current_user),
) -> UploadResponse:
    """Validate, store under an isolated UUID path, normalize, and inspect an uploaded 3D model."""
    cfg = get_settings()
    filename = file.filename or "upload"
    ext = Path(filename).suffix.lower()

    try:
        enforce_upload_quota(ext, user.tier)
        content = await file.read()
        info = save_and_normalize_upload(
            filename,
            content,
            max_upload_bytes=cfg.max_upload_bytes,
        )
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return UploadResponse(
        upload_id=info.upload_id,
        filename=info.filename,
        format=info.format,
        bbox_mm=info.bbox_mm,
        triangle_count=info.triangle_count,
        warnings=info.warnings,
    )


@app.get("/api/upload/{upload_id}/mesh")
def get_uploaded_mesh(
    upload_id: str,
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Serve the normalized binary STL mesh for 3D preview in Prepare / Slice mode."""
    _ = user
    try:
        stl_path = get_normalized_mesh_path(upload_id)
        payload = stl_path.read_bytes()
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return Response(
        content=payload,
        media_type="model/stl",
        headers={"Cache-Control": "private, max-age=600"},
    )


@app.post("/api/slice", response_model=SliceResponse)
def slice_toolpath(
    request: SliceRequest,
    user: UserContext = Depends(get_current_user),
) -> SliceResponse:
    """Generate a non-planar conformal toolpath, segment stream, and relative-extrusion G-code."""
    try:
        enforce_slice_quota(request, user.tier)
        return slice_conformal_toolpath(request)
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/jobs/slice", response_model=JobSubmitResponse)
def submit_slice_job(
    request: SliceRequest,
    user: UserContext = Depends(get_current_user),
) -> JobSubmitResponse:
    """Enqueue an asynchronous slicing job on the worker queue and return its job_id."""
    try:
        enforce_slice_quota(request, user.tier)
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return get_job_manager().enqueue_slice(request)


@app.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
def get_slice_job(
    job_id: str,
    user: UserContext = Depends(get_current_user),
) -> JobStatusResponse:
    """Poll asynchronous slicing job status, progress, and completed SliceResponse result."""
    _ = user
    job = get_job_manager().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id!r} not found.")
    return job


@app.post("/api/export/3mf")
def export_3mf(
    request: SliceRequest,
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Package sliced G-code and IGA slicing profile into a downloadable .3mf ZIP archive."""
    try:
        enforce_slice_quota(request, user.tier)
        enforce_export_quota("3mf", user.tier)
        slice_res = slice_conformal_toolpath(request)
        payload = build_3mf_package(request, slice_res)
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filename = f"iga_{request.mode}_{request.material.lower()}.3mf"
    return Response(
        content=payload,
        media_type="application/vnd.ms-package.3dmanufacturing-3dmodel+xml",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/export/pdf")
def export_pdf(
    request: SliceRequest,
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Generate a downloadable 1-page PDF Print-Readiness Report for the current slice."""
    try:
        enforce_slice_quota(request, user.tier)
        enforce_export_quota("pdf", user.tier)
        slice_res = slice_conformal_toolpath(request)
        payload = build_pdf_report(request, slice_res)
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filename = f"iga_readiness_{request.mode}_{request.material.lower()}.pdf"
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/export/model")
def export_model(
    request: SliceRequest,
    format: Literal["stl", "obj", "glb", "step"] = Query(default="glb"),
    include_supports: bool = Query(default=True),
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Export the swept printed bead mesh as .stl, .obj, .glb (Viridis vertex colors), or .step."""
    export_fmt: ModelExportFormat = format
    try:
        enforce_slice_quota(request, user.tier)
        slice_res = slice_conformal_toolpath(request)
        payload, media_type = export_printed_model(
            slice_res.segments,
            export_format=export_fmt,
            include_supports=include_supports,
        )
    except StepExportUnavailableError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except TierLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except GeometryUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filename = f"iga_{request.mode}_{request.material.lower()}.{export_fmt}"
    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
