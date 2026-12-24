"""Subscription plan tier quotas and server-side entitlement enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

try:
    from .geometry_loader import CAD_EXTENSIONS
    from .schemas import SliceRequest
except ImportError:
    from geometry_loader import CAD_EXTENSIONS
    from schemas import SliceRequest

TierName = Literal["free", "maker", "pro", "lab"]


class TierLimitError(Exception):
    """Raised when a user request exceeds their subscription tier quota (HTTP 403)."""

    def __init__(self, message: str, required_tier: str = "pro") -> None:
        super().__init__(message)
        self.status_code = 403
        self.required_tier = required_tier


@dataclass(frozen=True)
class TierQuota:
    """Feature gates and numerical limits for a SaaS subscription tier."""

    tier: TierName
    max_iga_elements: int
    allow_stl_3mf_upload: bool
    allow_step_upload: bool
    allow_3mf_export: bool
    allow_pdf_export: bool
    allow_api_access: bool


TIER_QUOTAS: dict[TierName, TierQuota] = {
    "free": TierQuota(
        tier="free",
        max_iga_elements=10,
        allow_stl_3mf_upload=True,
        allow_step_upload=False,
        allow_3mf_export=True,
        allow_pdf_export=False,
        allow_api_access=False,
    ),
    "maker": TierQuota(
        tier="maker",
        max_iga_elements=16,
        allow_stl_3mf_upload=True,
        allow_step_upload=False,
        allow_3mf_export=True,
        allow_pdf_export=False,
        allow_api_access=False,
    ),
    "pro": TierQuota(
        tier="pro",
        max_iga_elements=24,
        allow_stl_3mf_upload=True,
        allow_step_upload=True,
        allow_3mf_export=True,
        allow_pdf_export=True,
        allow_api_access=True,
    ),
    "lab": TierQuota(
        tier="lab",
        max_iga_elements=24,
        allow_stl_3mf_upload=True,
        allow_step_upload=True,
        allow_3mf_export=True,
        allow_pdf_export=True,
        allow_api_access=True,
    ),
}


def get_tier_quota(tier: str) -> TierQuota:
    """Resolve quota definition for ``tier`` (defaults unknown tiers to ``free``)."""
    if tier in TIER_QUOTAS:
        return TIER_QUOTAS[tier]  # type: ignore[index]
    return TIER_QUOTAS["free"]


def enforce_slice_quota(req: SliceRequest, tier: str) -> None:
    """Enforce server-side IGA element limits for ``tier``."""
    quota = get_tier_quota(tier)
    if req.mode not in ("parametric_wave", "planar_standard") and req.iga_elements > quota.max_iga_elements:
        needed = "maker" if req.iga_elements <= 16 else "pro"
        raise TierLimitError(
            f"Tier '{quota.tier}' allows up to {quota.max_iga_elements} IGA elements per axis "
            f"(requested {req.iga_elements}). Upgrade to '{needed}' for higher resolution.",
            required_tier=needed,
        )


def enforce_upload_quota(ext: str, tier: str) -> None:
    """Enforce file format upload entitlements for ``tier``."""
    quota = get_tier_quota(tier)
    ext_lower = ext.lower()
    if ext_lower in CAD_EXTENSIONS and not quota.allow_step_upload:
        raise TierLimitError(
            f"STEP/IGES CAD upload requires a 'pro' or 'lab' plan (current tier: '{quota.tier}').",
            required_tier="pro",
        )
    if not quota.allow_stl_3mf_upload:
        raise TierLimitError(
            f"Geometry upload is not enabled for tier '{quota.tier}'.",
            required_tier="maker",
        )


def enforce_export_quota(kind: Literal["3mf", "pdf"], tier: str) -> None:
    """Enforce commercial export entitlements for ``tier``."""
    quota = get_tier_quota(tier)
    if kind == "3mf" and not quota.allow_3mf_export:
        raise TierLimitError(
            f".3mf export requires a 'maker' or higher plan (current tier: '{quota.tier}').",
            required_tier="maker",
        )
    if kind == "pdf" and not quota.allow_pdf_export:
        raise TierLimitError(
            f"PDF Print-Readiness Report export requires a 'pro' or 'lab' plan (current tier: '{quota.tier}').",
            required_tier="pro",
        )
