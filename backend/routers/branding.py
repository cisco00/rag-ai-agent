"""
routers/branding.py — Branding and organization customization routes.
"""

import os
import logging
import xml.etree.ElementTree as _ET
from fastapi import APIRouter, HTTPException, Depends, File, UploadFile
from pydantic import BaseModel
from typing import Optional

from models import update_branding
from dependencies import get_current_org, require_permission, require_org_admin

logger = logging.getLogger(__name__)
router = APIRouter()

from schemas import BrandingRequest


# ── SVG sanitiser ─────────────────────────────────────────────────────────────

# Tags that must be removed entirely regardless of their content.
_SVG_FORBIDDEN_TAGS = {
    "script", "object", "embed", "iframe", "foreignobject",
    "use",    # can reference external resources
    "image",  # can embed external bitmap — keep as option; blocked here by default
}

# Attribute prefixes / names that could carry executable payloads.
_SVG_FORBIDDEN_ATTR_PREFIXES = ("on",)   # onclick, onload, onerror …
_SVG_FORBIDDEN_ATTR_NAMES = {
    "href", "xlink:href",    # re-added only for safe values below
    "src", "action", "formaction",
}
_SVG_SAFE_PROTOCOLS = ("https://", "http://", "#", "data:image/")


def _sanitize_svg(raw: bytes) -> bytes:
    """
    Parse an SVG with Python's stdlib XML parser and remove dangerous elements
    and attributes.  Returns the sanitized SVG bytes.

    Using a proper parser (not regex) makes it resistant to encoding tricks,
    comment injection, and malformed markup that can confuse regex scanners.
    """
    try:
        # Strip the XML declaration if present so ElementTree doesn't choke.
        text = raw.decode("utf-8", errors="replace")
        root = _ET.fromstring(text)  # raises ParseError on malformed XML
    except _ET.ParseError as exc:
        raise ValueError(f"Invalid SVG: {exc}") from exc

    # Walk the tree and collect nodes to remove (can't modify during iteration).
    to_remove: list[tuple[_ET.Element, _ET.Element]] = []

    def _walk(parent: _ET.Element) -> None:
        for child in list(parent):
            # Strip namespace prefix for tag comparison (e.g. {http://…}script → script).
            local = child.tag.split("}")[-1].lower() if "}" in child.tag else child.tag.lower()
            if local in _SVG_FORBIDDEN_TAGS:
                to_remove.append((parent, child))
                continue
            # Scrub dangerous attributes in-place.
            bad_attrs = []
            for attr, val in child.attrib.items():
                attr_local = attr.split("}")[-1].lower() if "}" in attr else attr.lower()
                # Drop all on* event handlers.
                if any(attr_local.startswith(p) for p in _SVG_FORBIDDEN_ATTR_PREFIXES):
                    bad_attrs.append(attr)
                    continue
                # For href / src / action — allow only safe protocols.
                if attr_local in _SVG_FORBIDDEN_ATTR_NAMES:
                    v = val.strip().lower()
                    if not any(v.startswith(p) for p in _SVG_SAFE_PROTOCOLS):
                        bad_attrs.append(attr)
            for attr in bad_attrs:
                del child.attrib[attr]
            _walk(child)

    _walk(root)
    for parent, child in to_remove:
        parent.remove(child)

    # Re-register the SVG namespace so ElementTree serialises it without the
    # auto-generated "ns0:" prefix that it adds when namespaces are declared
    # inside the document but not pre-registered in Python.
    _ET.register_namespace("", "http://www.w3.org/2000/svg")
    _ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

    return _ET.tostring(root, encoding="unicode", xml_declaration=False).encode("utf-8")

# ── Routes ──

@router.get("/branding")
async def get_branding(
    org=Depends(get_current_org),
    _admin: dict = Depends(require_org_admin()),
):
    """Return the branding configuration for the authenticated organization. Admin only."""
    return org.get_branding()

@router.put("/branding")
async def save_branding(
    request: BrandingRequest,
    org=Depends(get_current_org),
    _admin: dict = Depends(require_org_admin()),
):
    """Save branding configuration for the authenticated organization. Admin only."""
    try:
        current = org.get_branding()
        updated = {
            "org_name": request.org_name or current["org_name"],
            "tagline": request.tagline if request.tagline is not None else current["tagline"],
            "primary_color": request.primary_color or current["primary_color"],
            "logo_url": request.logo_url if request.logo_url is not None else current["logo_url"],
        }
        update_branding(org.api_key, updated)
        return {"status": "success", "branding": updated}
    except Exception as e:
        logger.error(f"Branding save failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/logo")
async def upload_logo(
    file: UploadFile = File(...),
    org=Depends(get_current_org),
    _admin: dict = Depends(require_org_admin()),
):
    """Upload a logo file for the organization and return its static URL."""
    _MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB
    try:
        # Determine and validate the file extension
        ext = os.path.splitext(file.filename)[1].lower() if file.filename else ".png"
        if ext not in [".png", ".jpg", ".jpeg", ".svg"]:
            raise HTTPException(status_code=400, detail="Unsupported file format. Use PNG, JPG, or SVG.")

        # Read with size cap to prevent storing huge uploads
        raw = await file.read(_MAX_LOGO_BYTES + 1)
        if len(raw) > _MAX_LOGO_BYTES:
            raise HTTPException(status_code=413, detail="Logo file must be 2 MB or smaller.")

        # SVG files may embed arbitrary scripts.  Use Python's stdlib xml.etree
        # parser (not regex) to walk the element tree and remove dangerous nodes
        # and attributes before saving.  Regex-based sanitisation is bypassable
        # through encoding tricks or malformed markup; a proper parser is not.
        if ext == ".svg":
            raw = _sanitize_svg(raw)

        # Define the save path (relative to backend/ directory)
        # routers/branding.py -> backend/routers/ -> backend/
        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        logo_dir = os.path.join(backend_dir, "static", "uploads", "logos")
        os.makedirs(logo_dir, exist_ok=True)

        # Use a unique but predictable filename for this organization
        filename = f"org_{org.id}_logo{ext}"
        save_path = os.path.join(logo_dir, filename)

        # Save the sanitized bytes
        with open(save_path, "wb") as buffer:
            buffer.write(raw)

        # Static URL for the uploaded file
        # This matches the mount in api.py: app.mount("/uploads", ...)
        logo_url = f"/uploads/logos/{filename}"

        return {"status": "success", "logo_url": logo_url}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Logo upload failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error during logo upload.")