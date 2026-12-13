import io
import types

import pytest
from pptx import Presentation

import report_header
import importlib.util
import os

# test_rbac.py stubs `export_manager` in sys.modules at import time; load the real file by path.
_spec = importlib.util.spec_from_file_location(
    "export_manager_real", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "export_manager.py"))
_em = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_em)
ExportManager = _em.ExportManager

PROFILE = {
    "company_name": "Acme & Sons Ltd", "address": "12 Market Street\nSuite 4", "city": "Lagos",
    "postal_code": "100001", "country": "Nigeria", "phone": "+234 800 000 0000",
    "contact_email": "hello@acme.test", "website": "acme.test", "registration_number": "RC 123456",
    "report_footer": "Confidential - internal use", "industry": "Retail", "region": "West Africa",
}


class FakeOrg:
    id = 7
    name = "acme-org"
    email = "owner@acme.test"

    def get_branding(self):
        return {"org_name": "Acme", "tagline": "Analytics Portal", "primary_color": "#0a7a5a", "logo_url": ""}


def test_header_collects_profile_and_branding():
    h = report_header.build_company_header(FakeOrg(), prepared_by="Jane", profile=PROFILE)
    assert h["name"] == "Acme & Sons Ltd"
    assert h["address_lines"] == ["12 Market Street", "Suite 4", "100001 Lagos", "Nigeria"]
    assert h["contact_lines"] == ["Tel: +234 800 000 0000", "Email: hello@acme.test", "Web: acme.test"]
    assert h["registration"] == "RC 123456" and h["color"] == "#0a7a5a"
    assert h["tagline"] == ""                       # stock "Analytics Portal" default is not printed
    assert h["prepared_by"] == "Jane" and h["footer"] == "Confidential - internal use"


def test_header_falls_back_without_profile():
    h = report_header.build_company_header(FakeOrg(), profile={})
    assert h["name"] == "Acme"
    assert h["contact_lines"] == ["Email: owner@acme.test"]
    assert h["address_lines"] == [] and h["footer"] == "Confidential"


def test_header_works_for_dict_org_and_bad_color():
    org = {"id": 1, "name": "Desk Co", "email": None}
    h = report_header.build_company_header(org, profile={"company_name": ""})
    assert h["name"] == "Desk Co" and h["color"] == "#2563eb"


@pytest.mark.parametrize("url", ["/uploads/../../etc/passwd", "http://evil.test/x.png", "../x.png", ""])
def test_logo_path_rejects_traversal_and_remote(url):
    assert report_header._logo_path(url) is None


def test_pdf_has_letterhead_before_analysis():
    pypdf = pytest.importorskip("pypdf")
    h = report_header.build_company_header(FakeOrg(), prepared_by="Jane", profile=PROFILE)
    buf = ExportManager().generate_pdf("Why did sales dip <last week> & more?", "Sales fell 12%.\nReturns rose.", None, company=h)
    text = pypdf.PdfReader(buf).pages[0].extract_text()
    assert buf.getvalue()[:4] == b"%PDF"
    for needle in ("Acme & Sons Ltd", "12 Market Street", "RC 123456", "hello@acme.test", "Prepared by: Jane"):
        assert needle in text, needle
    assert text.index("Acme & Sons Ltd") < text.index("Analysis") < text.index("Sales fell 12%")


def test_pdf_still_works_without_company_and_with_markup_in_text():
    buf = ExportManager().generate_pdf("a < b & c", "x <b>y</b> & z")
    assert buf.getvalue()[:4] == b"%PDF"


def test_pptx_cover_slide_carries_company_details():
    h = report_header.build_company_header(FakeOrg(), prepared_by="Jane", profile=PROFILE)
    buf = ExportManager().generate_pptx("Why did sales dip?", "Para one.\n" * 200, None, company=h)
    prs = Presentation(buf)
    cover = " ".join(sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame)
    for needle in ("Acme & Sons Ltd", "12 Market Street", "RC 123456", "hello@acme.test", "Analysis Report"):
        assert needle in cover, needle
    assert len(prs.slides) > 2                       # long analysis continues on more slides


def test_pptx_without_company():
    prs = Presentation(ExportManager().generate_pptx("q", "answer"))
    assert len(prs.slides) == 2


def test_frontend_export_payload_is_valid_for_the_api():
    from schemas import QueryResponse
    QueryResponse(query="q", response="answer", status="success", visualization=None)
    QueryResponse(query="q", response="answer", status="success",
                  visualization={"type": "table", "data": [{"a": 1}], "columns": ["a"]})


def test_pdf_and_pptx_include_table_and_chart_from_app_shapes():
    pypdf = pytest.importorskip("pypdf")
    h = report_header.build_company_header(FakeOrg(), profile=PROFILE)
    table = {"type": "table", "columns": ["region", "sales"],
             "data": [{"region": "North", "sales": 120}, {"region": "South", "sales": 95}]}
    chart = {"type": "bar", "labels": ["W1", "W2"], "datasets": [{"label": "Sales", "data": [3, 5]},
                                                                  {"label": "Returns", "data": [1, 2]}]}
    em = ExportManager()
    assert "North" in "".join(p.extract_text() for p in pypdf.PdfReader(em.generate_pdf("q", "a", table, company=h)).pages)
    assert em._render_chart(chart) is not None
    assert em._render_chart(table) is None
    prs = Presentation(em.generate_pptx("q", "a", table, company=h))
    assert any(sh.has_table for sl in prs.slides for sh in sl.shapes)
    assert len(Presentation(em.generate_pptx("q", "a", chart, company=h)).slides) == 3   # cover, analysis, chart
