import io
import json
import logging
from typing import Dict, Any, Optional, List
import matplotlib.pyplot as plt
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.units import inch
from pptx import Presentation
from pptx.util import Inches, Pt

from logging_config import get_logger

logger = get_logger(__name__)

class ExportManager:
    """
    Manages the export of analysis results to different formats (PDF, PPTX).
    """

    def __init__(self):
        # Initialize styles for PDF
        self.styles = getSampleStyleSheet()
        if 'Code' not in self.styles:
            self.styles.add(ParagraphStyle(name='Code', fontSize=8, fontName='Courier'))

    @staticmethod
    def _normalize_viz(viz: Optional[Dict[str, Any]]):
        """
        Accepts the shapes the app produces and returns one of
          ("chart", chart_type, labels, [(series_label, [numbers])], title)
          ("table", columns, rows, title)   or None.
        Supported inputs: {labels, datasets:[{label,data}]}, {type, data:{labels, values}},
        and tables {type:"table", data:[{...}], columns:[...]}.
        """
        if not isinstance(viz, dict):
            return None
        title = viz.get("title") or ""
        ctype = (viz.get("type") or "bar").lower()

        def _nums(seq):
            out = []
            for v in seq or []:
                try:
                    out.append(float(v))
                except (TypeError, ValueError):
                    out.append(0.0)
            return out

        if isinstance(viz.get("labels"), list) and isinstance(viz.get("datasets"), list) and viz["datasets"]:
            series = [(str(d.get("label") or f"Series {i + 1}"), _nums(d.get("data")))
                      for i, d in enumerate(viz["datasets"]) if isinstance(d, dict)]
            return ("chart", ctype, [str(x) for x in viz["labels"]], series, title)
        data = viz.get("data")
        if isinstance(data, dict) and isinstance(data.get("labels"), list) and isinstance(data.get("values"), list):
            return ("chart", ctype, [str(x) for x in data["labels"]], [(title or "Value", _nums(data["values"]))], title)
        if isinstance(data, list) and data and isinstance(data[0], dict):
            columns = [str(c) for c in (viz.get("columns") or list(data[0].keys()))]
            rows = [[r.get(c, "") for c in columns] for r in data if isinstance(r, dict)]
            return ("table", columns, rows, title)
        return None

    def _render_chart(self, viz_data: Dict[str, Any]) -> Optional[io.BytesIO]:
        """Render a chart (bar/line/area/pie/scatter) with matplotlib; None if not chartable."""
        norm = self._normalize_viz(viz_data)
        if not norm or norm[0] != "chart":
            return None
        _, chart_type, labels, series, title = norm
        try:
            plt.switch_backend("Agg")
            fig, ax = plt.subplots(figsize=(8, 5))
            n = len(series)
            if chart_type == "pie":
                ax.pie(series[0][1], labels=labels, autopct="%1.1f%%")
            elif chart_type == "line":
                for name, vals in series:
                    ax.plot(labels, vals, marker="o", label=name)
            elif chart_type == "scatter":
                for name, vals in series:
                    ax.scatter(labels, vals, label=name)
            elif chart_type == "area":
                ax.stackplot(labels, *[v for _, v in series], labels=[nm for nm, _ in series])
            elif chart_type in ("bar", "column", "histogram"):
                width = 0.8 / max(n, 1)
                xs = list(range(len(labels)))
                for i, (name, vals) in enumerate(series):
                    ax.bar([x + i * width for x in xs], vals, width=width, label=name)
                ax.set_xticks([x + width * (n - 1) / 2 for x in xs])
                ax.set_xticklabels(labels)
            else:
                logger.warning(f"Unsupported chart type for rendering: {chart_type}")
                plt.close(fig)
                return None
            if n > 1 and chart_type != "pie":
                ax.legend()
            if len(labels) > 6 and chart_type != "pie":
                plt.setp(ax.get_xticklabels(), rotation=35, ha="right")
            ax.set_title(title or "Analysis Chart")
            fig.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=100)
            plt.close(fig)
            buf.seek(0)
            return buf
        except Exception as e:
            logger.error(f"Error rendering chart: {e}", exc_info=True)
            plt.close("all")
            return None

    # ── shared helpers ───────────────────────────────────────────────────────
    @staticmethod
    def _esc(text: Any) -> str:
        from xml.sax.saxutils import escape
        return escape(str(text if text is not None else ""))

    @staticmethod
    def _today() -> str:
        from datetime import datetime, timezone
        d = datetime.now(timezone.utc)
        return f"{d.day} {d.strftime('%B %Y')}"

    @staticmethod
    def _hex(color: str):
        from reportlab.lib.colors import HexColor
        try:
            return HexColor(color)
        except Exception:
            return HexColor("#2563eb")

    def generate_pdf(self, query: str, response: str, viz_data: Optional[Dict[str, Any]] = None,
                     company: Optional[Dict[str, Any]] = None) -> io.BytesIO:
        """
        Generate a PDF report.  With *company* (see report_header.build_company_header) the
        first page opens with the organization's letterhead — logo, name, address, contact
        and registration details — followed by the report title, then the analysis.
        """
        logger.info("Generating PDF report")
        esc = self._esc
        buffer = io.BytesIO()
        brand = self._hex(company["color"]) if company else colors.HexColor("#2563eb")
        footer_name = company["name"] if company else ""
        footer_note = company["footer"] if company else ""

        def _footer(canvas, doc_):
            canvas.saveState()
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(colors.HexColor("#6b7280"))
            left = " · ".join(p for p in (footer_name, footer_note) if p)
            if left:
                canvas.drawString(0.75 * inch, 0.5 * inch, left[:110])
            canvas.drawRightString(letter[0] - 0.75 * inch, 0.5 * inch, f"Page {doc_.page}")
            canvas.restoreState()

        doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                                topMargin=0.75 * inch, bottomMargin=0.8 * inch,
                                title="Analysis Report", author=footer_name or "Vela")
        story: list = []

        small = ParagraphStyle("hdr_small", parent=self.styles["Normal"], fontSize=9,
                               textColor=colors.HexColor("#4b5563"), leading=12)
        label = ParagraphStyle("hdr_label", parent=small, fontSize=7.5, textColor=colors.HexColor("#6b7280"),
                               fontName="Helvetica-Bold", spaceAfter=2)
        name_style = ParagraphStyle("hdr_name", parent=self.styles["Title"], alignment=0, fontSize=22,
                                    leading=26, textColor=brand, spaceAfter=2)
        tag_style = ParagraphStyle("hdr_tag", parent=small, fontSize=10, textColor=colors.HexColor("#374151"))

        if company:
            # Letterhead: logo (optional) + name/tagline
            head_cells = []
            if company.get("logo_path"):
                try:
                    from reportlab.lib.utils import ImageReader
                    iw, ih = ImageReader(company["logo_path"]).getSize()
                    h = 0.7 * inch
                    w = min(h * iw / ih, 1.8 * inch)
                    head_cells.append(RLImage(company["logo_path"], width=w, height=w * ih / iw))
                except Exception as exc:
                    logger.warning("Logo not usable in PDF: %s", exc)
            title_block = [Paragraph(esc(company["name"]), name_style)]
            if company.get("tagline"):
                title_block.append(Paragraph(esc(company["tagline"]), tag_style))
            if head_cells:
                head = Table([[head_cells[0], title_block]], colWidths=[2.0 * inch, 4.9 * inch])
            else:
                head = Table([[title_block]], colWidths=[6.9 * inch])
            head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                      ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
            story.append(head)
            story.append(Spacer(1, 6))

            # Details grid: address | contact | registration
            def _col(title, lines):
                if not lines:
                    return ""
                return [Paragraph(title, label)] + [Paragraph(esc(ln), small) for ln in lines]
            cols = [_col("ADDRESS", company["address_lines"]),
                    _col("CONTACT", company["contact_lines"]),
                    _col("REGISTRATION", [company["registration"]] if company["registration"] else [])]
            extra = [x for x in (company.get("industry"), company.get("region")) if x]
            if extra:
                cols.append(_col("BUSINESS", extra))
            cols = [c for c in cols if c]
            if cols:
                width = 6.9 * inch / len(cols)
                grid = Table([cols], colWidths=[width] * len(cols))
                grid.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEABOVE", (0, 0), (-1, 0), 1.5, brand),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#d1d5db")),
                    ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ]))
                story.append(grid)
            story.append(Spacer(1, 18))

        # Report title + meta
        story.append(Paragraph("Analysis Report", self.styles["Title"] if not company else
                               ParagraphStyle("rep_title", parent=self.styles["Title"], alignment=0, fontSize=20)))
        meta = [f"Date: {self._today()}"]
        if company and company.get("prepared_by"):
            meta.append(f"Prepared by: {esc(company['prepared_by'])}")
        story.append(Paragraph(" &nbsp;·&nbsp; ".join(meta), small))
        story.append(Spacer(1, 14))

        # Query Section
        story.append(Paragraph("Query", self.styles["Heading2"]))
        story.append(Paragraph(esc(query), self.styles["Normal"]))
        story.append(Spacer(1, 12))

        # Response Section
        story.append(Paragraph("Analysis", self.styles["Heading2"]))
        for line in response.split("\n"):
            if line.strip():
                story.append(Paragraph(esc(line), self.styles["Normal"]))
                story.append(Spacer(1, 6))
        story.append(Spacer(1, 12))

        # Results table (when the answer is tabular)
        norm = self._normalize_viz(viz_data)
        if norm and norm[0] == "table":
            _, columns, rows, ttl = norm
            columns, shown = columns[:8], rows[:25]
            cell = ParagraphStyle("cell", parent=small, fontSize=8, leading=10)
            head = ParagraphStyle("cellh", parent=cell, fontName="Helvetica-Bold", textColor=colors.white)
            data_rows = [[Paragraph(esc(c), head) for c in columns]] + [
                [Paragraph(esc(str(v)[:60]), cell) for v in list(r)[:8]] for r in shown]
            tbl = Table(data_rows, colWidths=[6.9 * inch / len(columns)] * len(columns), repeatRows=1)
            tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), brand),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f4f6")]),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story.append(Paragraph("Results", self.styles["Heading2"]))
            story.append(tbl)
            if len(rows) > len(shown):
                story.append(Paragraph(f"Showing the first {len(shown)} of {len(rows)} rows.", small))
            story.append(Spacer(1, 12))

        # Visualization Section
        if viz_data:
            chart_img_buf = self._render_chart(viz_data)
            if chart_img_buf:
                from reportlab.platypus import KeepTogether
                block = [Paragraph("Visualization", self.styles["Heading2"]),
                         RLImage(chart_img_buf, width=6 * inch, height=4 * inch)]
                if viz_data.get("title"):
                    block.append(Paragraph(f"Figure: {esc(viz_data.get('title'))}", self.styles["Italic"]))
                story.append(KeepTogether(block))

        try:
            doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
        except Exception as e:
            logger.error(f"Error building PDF: {e}", exc_info=True)
            raise

        buffer.seek(0)
        return buffer

    def generate_pptx(self, query: str, response: str, viz_data: Optional[Dict[str, Any]] = None,
                      company: Optional[Dict[str, Any]] = None) -> io.BytesIO:
        """
        Generate a PowerPoint presentation.  With *company*, slide 1 is a cover carrying the
        organization's name, logo, address, contact and registration details; the analysis
        follows on the next slides.
        """
        logger.info("Generating PPTX report")
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN

        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
        blank = prs.slide_layouts[6]

        def _rgb(hex_color: str) -> "RGBColor":
            h = hex_color.lstrip("#")
            if len(h) == 3:
                h = "".join(c * 2 for c in h)
            try:
                return RGBColor.from_string(h.upper())
            except Exception:
                return RGBColor(0x25, 0x63, 0xEB)

        brand = _rgb(company["color"]) if company else RGBColor(0x25, 0x63, 0xEB)
        dark, grey = RGBColor(0x11, 0x18, 0x27), RGBColor(0x4B, 0x55, 0x63)

        def _text(slide, left, top, width, height, lines, size, color, bold=False, align=None):
            tb = slide.shapes.add_textbox(left, top, width, height)
            tf = tb.text_frame
            tf.word_wrap = True
            for i, ln in enumerate(lines):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = ln
                p.font.size, p.font.bold, p.font.color.rgb = Pt(size), bold, color
                if align:
                    p.alignment = align
            return tb

        def _footer(slide):
            if company:
                note = " · ".join(x for x in (company["name"], company["footer"]) if x)
                _text(slide, Inches(0.6), Inches(7.0), Inches(9), Inches(0.35), [note], 10, grey)

        # ── Slide 1: cover with company details ──────────────────────────────
        slide = prs.slides.add_slide(blank)
        band = slide.shapes.add_shape(1, 0, 0, prs.slide_width, Inches(0.35))
        band.fill.solid(); band.fill.fore_color.rgb = brand; band.line.fill.background()
        y = Inches(1.0)
        if company and company.get("logo_path"):
            try:
                slide.shapes.add_picture(company["logo_path"], Inches(0.8), Inches(0.7), height=Inches(0.8))
                y = Inches(1.65)
            except Exception as exc:
                logger.warning("Logo not usable in PPTX: %s", exc)
        if company:
            _text(slide, Inches(0.8), y, Inches(11.5), Inches(0.9), [company["name"]], 36, brand, bold=True)
            y += Inches(0.85)
            if company.get("tagline"):
                _text(slide, Inches(0.8), y, Inches(11.5), Inches(0.5), [company["tagline"]], 18, grey)
                y += Inches(0.55)
            y += Inches(0.2)
        _text(slide, Inches(0.8), y, Inches(11.5), Inches(0.8), ["Analysis Report"], 30, dark, bold=True)
        y += Inches(0.75)
        meta = [f"Date: {self._today()}"]
        if company and company.get("prepared_by"):
            meta.append(f"Prepared by: {company['prepared_by']}")
        _text(slide, Inches(0.8), y, Inches(11.5), Inches(0.4), ["   ·   ".join(meta)], 13, grey)
        y += Inches(0.5)
        q = query if len(query) <= 110 else query[:107] + "…"
        _text(slide, Inches(0.8), y, Inches(11.5), Inches(0.7), [f"Question: {q}"], 13, dark)

        if company:
            blocks = [("ADDRESS", company["address_lines"]), ("CONTACT", company["contact_lines"]),
                      ("REGISTRATION", [company["registration"]] if company["registration"] else [])]
            blocks = [b for b in blocks if b[1]]
            if blocks:
                col_w = Inches(11.5) / len(blocks)
                for i, (title, lines) in enumerate(blocks):
                    left = Inches(0.8) + int(col_w * i)
                    _text(slide, left, Inches(5.55), int(col_w) - Inches(0.2), Inches(0.3), [title], 10, grey, bold=True)
                    _text(slide, left, Inches(5.85), int(col_w) - Inches(0.2), Inches(1.1), lines, 12, dark)
        _footer(slide)

        # ── Analysis slides (long text continues on further slides) ───────────
        chunks, cur = [], ""
        for para in [p for p in response.split("\n") if p.strip()]:
            if len(cur) + len(para) > 1100 and cur:
                chunks.append(cur)
                cur = ""
            cur += ("\n" if cur else "") + para
        if cur:
            chunks.append(cur)
        for i, chunk in enumerate(chunks or [response or "—"]):
            slide = prs.slides.add_slide(blank)
            title = "Analysis Results" if i == 0 else f"Analysis Results ({i + 1})"
            _text(slide, Inches(0.6), Inches(0.4), Inches(12), Inches(0.8), [title], 28, brand, bold=True)
            _text(slide, Inches(0.6), Inches(1.4), Inches(12.1), Inches(5.4), chunk.split("\n"), 16, dark)
            _footer(slide)

        # ── Results table slide ──────────────────────────────────────────────
        norm = self._normalize_viz(viz_data)
        if norm and norm[0] == "table":
            _, columns, rows, ttl = norm
            columns, shown = columns[:7], rows[:12]
            slide = prs.slides.add_slide(blank)
            _text(slide, Inches(0.6), Inches(0.4), Inches(12), Inches(0.8), [ttl or "Results"], 28, brand, bold=True)
            gt = slide.shapes.add_table(len(shown) + 1, len(columns), Inches(0.6), Inches(1.4),
                                        Inches(12.1), Inches(0.4) * (len(shown) + 1)).table
            for ci, c in enumerate(columns):
                cell = gt.cell(0, ci)
                cell.text = str(c)
                cell.fill.solid(); cell.fill.fore_color.rgb = brand
                for p in cell.text_frame.paragraphs:
                    p.font.size, p.font.bold, p.font.color.rgb = Pt(12), True, RGBColor(0xFF, 0xFF, 0xFF)
            for ri, r in enumerate(shown, start=1):
                for ci in range(len(columns)):
                    cell = gt.cell(ri, ci)
                    cell.text = str(list(r)[ci])[:40] if ci < len(r) else ""
                    for p in cell.text_frame.paragraphs:
                        p.font.size = Pt(11)
            if len(rows) > len(shown):
                _text(slide, Inches(0.6), Inches(6.6), Inches(12), Inches(0.4),
                      [f"Showing the first {len(shown)} of {len(rows)} rows."], 11, grey)
            _footer(slide)

        # ── Visualization slide ──────────────────────────────────────────────
        if viz_data:
            chart_img_buf = self._render_chart(viz_data)
            if chart_img_buf:
                slide = prs.slides.add_slide(blank)
                _text(slide, Inches(0.6), Inches(0.4), Inches(12), Inches(0.8),
                      [viz_data.get("title") or "Visualization"], 28, brand, bold=True)
                slide.shapes.add_picture(chart_img_buf, Inches(2.2), Inches(1.3), height=Inches(5.5))
                _footer(slide)

        buffer = io.BytesIO()
        prs.save(buffer)
        buffer.seek(0)
        return buffer
