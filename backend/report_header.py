"""
report_header.py — the company details that head an exported PDF / PPTX.

Pulls the organization's name, tagline, logo and brand colour (Branding) and its
address, contact details and registration number (Business Profile) into one
plain dict that ExportManager renders before the analysis.  Never raises: a
missing profile just produces a smaller header.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_STATIC_UPLOADS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "uploads")
_DEFAULT_COLOR = "#2563eb"

# Business-profile keys that make up the "company details" block
COMPANY_FIELDS = [
    "company_name", "address", "city", "postal_code", "country",
    "phone", "contact_email", "website", "registration_number", "report_footer",
]


def _get(org: Any, key: str, default: Any = None) -> Any:
    if isinstance(org, dict):
        return org.get(key, default)
    return getattr(org, key, default)


def _logo_path(logo_url: Optional[str]) -> Optional[str]:
    """Resolve an uploaded logo (/uploads/...) to a local file; ignore anything else."""
    if not logo_url or not logo_url.startswith("/uploads/"):
        return None
    candidate = os.path.realpath(os.path.join(_STATIC_UPLOADS, logo_url[len("/uploads/"):]))
    root = os.path.realpath(_STATIC_UPLOADS)
    if candidate.startswith(root + os.sep) and os.path.isfile(candidate):
        return candidate
    return None


def _valid_color(value: Optional[str]) -> str:
    v = (value or "").strip()
    if len(v) in (4, 7) and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:]):
        return v
    return _DEFAULT_COLOR


def _load_profile(org_id: int) -> Dict[str, Any]:
    try:
        from sqlalchemy.orm import Session
        from models import admin_engine
        from routers.business_profile import OrgBusinessProfile, _ensure_table
        _ensure_table(admin_engine)
        with Session(admin_engine) as db:
            rec = db.query(OrgBusinessProfile).filter(OrgBusinessProfile.org_id == org_id).first()
            return json.loads(rec.profile_json or "{}") if rec else {}
    except Exception as exc:  # report must still export without a profile
        logger.warning("Report header: business profile unavailable: %s", exc)
        return {}


def _clean(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


def build_company_header(org: Any, prepared_by: Optional[str] = None,
                        profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return the header dict used by ExportManager (all values are plain text)."""
    try:
        branding = org.get_branding() if hasattr(org, "get_branding") else (_get(org, "branding") or {})
        if isinstance(branding, str):
            branding = json.loads(branding or "{}")
    except Exception:
        branding = {}
    org_id = _get(org, "id")
    if profile is None:
        profile = _load_profile(org_id) if org_id is not None else {}

    name = (_clean(profile.get("company_name")) or _clean(branding.get("org_name"))
            or _clean(_get(org, "name")) or "Organization")

    address_lines: List[str] = [ln.strip() for ln in _clean(profile.get("address")).splitlines() if ln.strip()]
    city_line = " ".join(p for p in (_clean(profile.get("postal_code")), _clean(profile.get("city"))) if p)
    if city_line:
        address_lines.append(city_line)
    if _clean(profile.get("country")):
        address_lines.append(_clean(profile.get("country")))

    contact_lines: List[str] = []
    if _clean(profile.get("phone")):
        contact_lines.append(f"Tel: {_clean(profile.get('phone'))}")
    email = _clean(profile.get("contact_email")) or _clean(_get(org, "email"))
    if email:
        contact_lines.append(f"Email: {email}")
    if _clean(profile.get("website")):
        contact_lines.append(f"Web: {_clean(profile.get('website'))}")

    tagline = _clean(branding.get("tagline"))
    if tagline.lower() == "analytics portal":      # the stock default is not worth printing
        tagline = ""

    return {
        "name": name,
        "tagline": tagline,
        "color": _valid_color(branding.get("primary_color")),
        "logo_path": _logo_path(branding.get("logo_url")),
        "address_lines": address_lines,
        "contact_lines": contact_lines,
        "registration": _clean(profile.get("registration_number")),
        "industry": _clean(profile.get("industry")),
        "region": _clean(profile.get("region")),
        "footer": _clean(profile.get("report_footer")) or "Confidential",
        "prepared_by": _clean(prepared_by),
    }
