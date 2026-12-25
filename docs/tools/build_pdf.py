"""FurnAI IoT mimari belgesini PDF olarak üretir. Kod alıntıları depodaki dosyalardan okunur."""
from __future__ import annotations

import datetime
import pathlib
import re
import sys
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, KeepTogether, PageBreak, PageTemplate,
                                Paragraph, Preformatted, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

ROOT = pathlib.Path(sys.argv[1])          # iot/ klasörü
OUT = pathlib.Path(sys.argv[2])

# ------------------------------------------------------------------ yazı tipleri
SUP = "/System/Library/Fonts/Supplemental/"
pdfmetrics.registerFont(TTFont("Sans", SUP + "Arial.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Bold", SUP + "Arial Bold.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Italic", SUP + "Arial Italic.ttf"))
pdfmetrics.registerFont(TTFont("Sans-BoldItalic", SUP + "Arial Bold Italic.ttf"))
pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans-Italic", boldItalic="Sans-BoldItalic")
try:
    pdfmetrics.registerFont(TTFont("Mono", "/System/Library/Fonts/Menlo.ttc", subfontIndex=0))
except Exception:
    pdfmetrics.registerFont(TTFont("Mono", SUP + "Courier New.ttf"))

# ------------------------------------------------------------------ renkler ve stiller
INK = colors.HexColor("#1B2430")
NAVY = colors.HexColor("#1F3A5F")
TEAL = colors.HexColor("#2A7F84")
MUTED = colors.HexColor("#5B6878")
RULE = colors.HexColor("#C9D3DE")
PANEL = colors.HexColor("#F2F5F9")
CODEBG = colors.HexColor("#F6F7F9")
WARN_BG = colors.HexColor("#FFF5E1")
WARN_LINE = colors.HexColor("#E0A53A")
NOTE_BG = colors.HexColor("#EAF4F4")
BOX_FILL = colors.HexColor("#EEF3F8")
BOX_LINE = colors.HexColor("#8EA4BC")

BASE = ParagraphStyle("base", fontName="Sans", fontSize=9.6, leading=13.6, textColor=INK, spaceAfter=5)
S = {
    "body": BASE,
    "small": ParagraphStyle("small", parent=BASE, fontSize=8.4, leading=11.2, spaceAfter=0),
    "cell": ParagraphStyle("cell", parent=BASE, fontSize=8.3, leading=10.8, spaceAfter=0),
    "cellb": ParagraphStyle("cellb", parent=BASE, fontName="Sans-Bold", fontSize=8.3, leading=10.8, spaceAfter=0,
                            textColor=colors.white),
    "h1": ParagraphStyle("h1", parent=BASE, fontName="Sans-Bold", fontSize=17, leading=21, textColor=NAVY,
                         spaceBefore=16, spaceAfter=10),
    "h2": ParagraphStyle("h2", parent=BASE, fontName="Sans-Bold", fontSize=12.4, leading=16, textColor=NAVY,
                         spaceBefore=12, spaceAfter=5),
    "h3": ParagraphStyle("h3", parent=BASE, fontName="Sans-Bold", fontSize=10.2, leading=13.5, textColor=TEAL,
                         spaceBefore=8, spaceAfter=3),
    "bullet": ParagraphStyle("bullet", parent=BASE, leftIndent=13, bulletIndent=3, spaceAfter=2.5),
    "caption": ParagraphStyle("caption", parent=BASE, fontSize=8, leading=10.5, textColor=MUTED, alignment=TA_LEFT,
                              spaceBefore=2, spaceAfter=8),
    "code": ParagraphStyle("code", fontName="Mono", fontSize=7.0, leading=8.9, textColor=INK),
    "path": ParagraphStyle("path", parent=BASE, fontName="Mono", fontSize=7.6, leading=9.5, textColor=TEAL,
                           spaceBefore=4, spaceAfter=1.5),
    "toc1": ParagraphStyle("toc1", parent=BASE, fontName="Sans-Bold", fontSize=10, leading=15, leftIndent=0),
    "toc2": ParagraphStyle("toc2", parent=BASE, fontSize=9, leading=12.5, leftIndent=14, textColor=MUTED),
}
FRAME_W = A4[0] - 2 * 20 * mm


def C(text: str) -> str:
    """Satır içi kod."""
    return f'<font name="Mono" size="8.3" color="#1F5C60">{escape(text)}</font>'


def P(text: str, style: str = "body") -> Paragraph:
    return Paragraph(text, S[style])


def bullets(items: list[str]) -> list:
    return [Paragraph(item, S["bullet"], bulletText="•") for item in items]


def table(rows: list[list], widths: list[float], header: bool = True, zebra: bool = True, font: str = "cell") -> Table:
    data = []
    for index, row in enumerate(rows):
        style = "cellb" if header and index == 0 else font
        data.append([cell if not isinstance(cell, str) else Paragraph(cell, S[style]) for cell in row])
    t = Table(data, colWidths=[w * FRAME_W for w in widths], repeatRows=1 if header else 0, hAlign="LEFT")
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4.5), ("RIGHTPADDING", (0, 0), (-1, -1), 4.5),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
    ]
    if header:
        commands += [("BACKGROUND", (0, 0), (-1, 0), NAVY)]
    if zebra:
        for r in range(1 if header else 0, len(rows)):
            if r % 2 == 0:
                commands.append(("BACKGROUND", (0, r), (-1, r), PANEL))
    t.setStyle(TableStyle(commands))
    return t


def callout(text: str, kind: str = "warn") -> Table:
    bg, line = (WARN_BG, WARN_LINE) if kind == "warn" else (NOTE_BG, TEAL)
    t = Table([[Paragraph(text, S["small"])]], colWidths=[FRAME_W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, line),
                           ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    return t


def wrap_code(text: str, width: int = 112) -> str:
    out = []
    for line in text.splitlines():
        while len(line) > width:
            cut = line.rfind(" ", 0, width)
            cut = cut if cut > width * 0.6 else width
            out.append(line[:cut])
            line = "    " + line[cut:].lstrip()
        out.append(line)
    return "\n".join(out)


def code(text: str, title: str | None = None, max_lines: int = 60) -> list:
    lines = text.rstrip("\n").splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"    … ({len(text.splitlines()) - max_lines} satır daha — dosyanın tamamına bakın)"]
    wrapped = wrap_code("\n".join(lines)).splitlines()
    chunks = [wrapped[i:i + 34] for i in range(0, len(wrapped), 34)]       # tablo hücresi bölünemez → parçala
    tables = []
    for index, chunk in enumerate(chunks):
        t = Table([[Preformatted("\n".join(chunk), S["code"])]], colWidths=[FRAME_W])
        edges = [("LINEBEFORE", (0, 0), (0, -1), 0.4, RULE), ("LINEAFTER", (-1, 0), (-1, -1), 0.4, RULE)]
        if index == 0:
            edges.append(("LINEABOVE", (0, 0), (-1, 0), 0.4, RULE))
        if index == len(chunks) - 1:
            edges.append(("LINEBELOW", (0, -1), (-1, -1), 0.4, RULE))
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CODEBG), *edges,
                               ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                               ("TOPPADDING", (0, 0), (-1, -1), 5 if index == 0 else 1),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 5 if index == len(chunks) - 1 else 1)]))
        tables.append(t)
    head = [Paragraph(escape(title), S["path"])] if title else []
    return [KeepTogether(head + tables[:1])] + tables[1:]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def block(rel: str, signature: str, max_lines: int = 60, title: str | None = None) -> list:
    """Dosyadan bir fonksiyon/sınıf bloğunu (ve hemen üstündeki dekoratörleri) alır."""
    lines = read(rel).splitlines()
    start = next(i for i, line in enumerate(lines) if signature in line)
    indent = len(lines[start]) - len(lines[start].lstrip())
    while start > 0 and lines[start - 1].strip().startswith("@"):
        start -= 1
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() and (len(line) - len(line.lstrip())) <= indent and not line.lstrip().startswith((")", "]", "}")):
            break
        end += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return code("\n".join(line[indent:] if line.startswith(" " * indent) else line for line in lines[start:end]),
                title or f"{rel}  ·  satır {start + 1}–{end}", max_lines)


def span(rel: str, first: str, last: str | None = None, max_lines: int = 60) -> list:
    lines = read(rel).splitlines()
    start = next(i for i, line in enumerate(lines) if first in line)
    end = next(i for i, line in enumerate(lines) if i > start and last in line) + 1 if last else len(lines)
    return code("\n".join(lines[start:end]), f"{rel}  ·  satır {start + 1}–{end}", max_lines)


# ------------------------------------------------------------------ diyagramlar
def arrow(d: Drawing, x1, y1, x2, y2, color=TEAL, label: str | None = None, dashed=False, lx=0, ly=0):
    line = Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1.1)
    if dashed:
        line.strokeDashArray = [3, 2]
    d.add(line)
    import math
    angle = math.atan2(y2 - y1, x2 - x1)
    size = 5
    p1 = (x2 - size * math.cos(angle - 0.4), y2 - size * math.sin(angle - 0.4))
    p2 = (x2 - size * math.cos(angle + 0.4), y2 - size * math.sin(angle + 0.4))
    d.add(Polygon([x2, y2, *p1, *p2], fillColor=color, strokeColor=color, strokeWidth=0.5))
    if label:
        d.add(String((x1 + x2) / 2 + lx, (y1 + y2) / 2 + ly, label, fontName="Sans", fontSize=6.6, fillColor=MUTED,
                     textAnchor="middle"))


def box(d: Drawing, x, y, w, h, title: str, lines: list[str] = (), fill=BOX_FILL, stroke=BOX_LINE, title_color=NAVY):
    d.add(Rect(x, y, w, h, rx=4, ry=4, fillColor=fill, strokeColor=stroke, strokeWidth=0.8))
    d.add(String(x + 6, y + h - 11, title, fontName="Sans-Bold", fontSize=7.8, fillColor=title_color))
    for i, text in enumerate(lines):
        d.add(String(x + 6, y + h - 22 - i * 9.2, text, fontName="Sans", fontSize=6.7, fillColor=INK))


def zone(d: Drawing, x, y, w, h, label: str):
    r = Rect(x, y, w, h, rx=6, ry=6, fillColor=None, strokeColor=RULE, strokeWidth=1)
    r.strokeDashArray = [4, 3]
    d.add(r)
    d.add(String(x + 8, y + h - 12, label, fontName="Sans-Bold", fontSize=7.4, fillColor=MUTED))


def label(d: Drawing, x, y, text: str, anchor="middle"):
    d.add(Rect(x - (len(text) * 1.75 if anchor == "middle" else 1), y - 2, len(text) * 3.5 + 2, 9, fillColor=colors.white,
               strokeColor=None))
    d.add(String(x, y, text, fontName="Sans", fontSize=6.6, fillColor=MUTED, textAnchor=anchor))


def architecture_diagram() -> Drawing:
    W, H = FRAME_W, 345
    d = Drawing(W, H)
    zone(d, 0, 0, 250, H, "ATÖLYE (müşteri sahası)")
    zone(d, 260, 0, W - 260, H, "SUNUCU (FurnAI IoT)")
    L1, L2, LW = 8, 127, 115
    box(d, L1, 262, LW, 62, "CNC PC (Windows)", ["Mach3 COM / Mach4 Lua", "cnc_pc_agent.py", "dosya SHA-256 + HMAC"])
    box(d, L2, 262, LW, 62, "SINUMERIK", ["OPC UA sunucusu", "salt okunur kullanıcı", "takım, yük, blok, alarm"])
    box(d, L1, 172, 234, 66, "Raspberry Pi 5 — furnai-edge", ["anlık görüntü 10 Hz → 1 sn pencere · durum makinesi",
                                                              "rölanti gücü → net kesim gücü · segment (iş × takım), J/mm",
                                                              "uçta anomali (takım tabanı) · SQLite outbox"],
        fill=colors.HexColor("#E3EFEF"), stroke=TEAL, title_color=TEAL)
    box(d, L1, 98, LW, 56, "Sürücü + enerji ölçer", ["SINAMICS V20 (Modbus)", "SDM630 / PAC2200", "yalıtımlı RS-485"])
    box(d, L2, 98, LW, 56, "Sensörler", ["IEPE titreşim (MCC 172)", "PT100, DS18B20", "24 V DI, 4–20 mA"])
    box(d, L1, 10, LW, 70, "Konveyör + Pico", ["foto sensör, enkoder", "µs tetik + LED flaş", "GS kamera (IMX296)"])
    box(d, L2, 10, LW, 70, "Pi 5 — furnai-vision", ["QR → beklenen ölçü", "ölçü, kırık, delik", "anomali (Hailo AI HAT+)",
                                                    "kanıt spool + yükleme"], fill=colors.HexColor("#E3EFEF"),
        stroke=TEAL, title_color=TEAL)
    arrow(d, L1 + LW / 2, 262, L1 + LW / 2, 238)
    arrow(d, L2 + LW / 2, 262, L2 + LW / 2, 238)
    label(d, L1 + LW / 2 + 4, 247, "UDP + HMAC", anchor="start")
    label(d, L2 + LW / 2 + 4, 247, "OPC UA", anchor="start")
    arrow(d, L1 + LW / 2, 154, L1 + LW / 2, 172)
    arrow(d, L2 + LW / 2, 154, L2 + LW / 2, 172)
    label(d, L1 + LW / 2 + 4, 160, "Modbus RTU", anchor="start")
    arrow(d, L1 + LW, 45, L2, 45)

    R1, R2, RW = 268, 384, W - 384 - 4
    LW1 = 98
    box(d, R1, 262, LW1, 62, "Mosquitto (MQTT 5)", ["TLS + istemci sertifikası", "ACL: cihaz = CN", "QoS1, LWT"])
    box(d, R2, 262, RW, 62, "ingest.py", ["$share abonelik", "dedupe: cihaz, epoch,", "seq · müşteri DB'den"])
    box(d, R1, 172, LW1, 66, "api.py (FastAPI)", ["Caddy mTLS arkasında", "/manifests  /gcode", "/uploads/presign", "/machines/{id}/health"])
    box(d, R2, 172, RW, 66, "TimescaleDB", ["telemetry (hypertable)", "telemetry_1m, segments", "events, tool_health", "alerts, vision"])
    box(d, R1, 98, LW1, 56, "FurnAI Worker", ["makine sağlığı ekranı", "takım değişimi, karar", "Bearer + müşteri"])
    box(d, R2, 98, RW, 56, "analytics/", ["tool_wear.py → RUL", "maintenance.py", "Grafana (iç izleme)"])
    box(d, R1, 10, W - R1 - 4, 70, "Nesne deposu (S3 uyumlu)", ["MinIO / AWS S3 / R2 · presigned PUT (15 dk)",
                                                                "anahtar: müşteri/makine/yyyy/aa/gg/muayene/dosya",
                                                                "tam kare JPEG, kırpıntı PNG, ısı haritası, meta.json"])
    arrow(d, R1 + LW1, 293, R2, 293)
    arrow(d, R2 + RW / 2, 262, R2 + RW / 2, 238)
    arrow(d, R1 + LW1, 205, R2, 205)
    arrow(d, R2, 205, R1 + LW1, 205)
    arrow(d, R1 + LW1 / 2, 154, R1 + LW1 / 2, 172)
    arrow(d, R2 + RW / 2, 154, R2 + RW / 2, 172)

    arrow(d, 242, 225, R1, 280)
    label(d, 238, 250, "MQTT/TLS", anchor="start")
    arrow(d, R1, 190, 242, 190, dashed=True)
    label(d, 251, 182, "manifest")
    arrow(d, 242, 62, R1, 268, dashed=True)
    arrow(d, 242, 30, R1, 30)
    label(d, 255, 22, "HTTPS PUT")
    return d


def pipeline_diagram() -> Drawing:
    W, H = FRAME_W, 120
    d = Drawing(W, H)
    steps = [("Adaptörler", ["Modbus, OPC UA,", "UDP, sensörler"]), ("StateStore", ["son değer + zaman", "3 sn bayatlık"]),
             ("Segmenter", ["durum makinesi", "rölanti, net güç"]), ("ToolBaseline", ["medyan/MAD", "z-skoru, kırık"]),
             ("Outbox", ["SQLite WAL", "epoch + seq"]), ("Uplink", ["MQTT/TLS QoS1", "PUBACK → sil"])]
    w, gap = (W - 5 * 12) / 6, 12
    for i, (title, lines) in enumerate(steps):
        x = i * (w + gap)
        box(d, x, 52, w, 50, title, lines)
        if i:
            arrow(d, x - gap, 77, x, 77)
    box(d, (w + gap) * 2, 4, w * 2 + gap, 34, "SecondWindow → telemetry",
        ["1 sn pencere, 10 sn'lik paket"], fill=PANEL)
    arrow(d, (w + gap) * 1 + w / 2, 52, (w + gap) * 2 + 14, 38)
    arrow(d, (w + gap) * 4 - gap, 21, (w + gap) * 4 + w / 2, 52)
    return d


def vision_diagram() -> Drawing:
    W, H = FRAME_W, 150
    d = Drawing(W, H)
    top = [("Foto sensör", ["parça ön kenarı"]), ("Pico", ["enkoder + ofset", "tetik + flaş"]), ("GS kamera", ["dış tetik", "pozlama = darbe"]),
           ("Düzeltme", ["undistort", "homografi mm"]), ("Maske + QR", ["Otsu, kontur", "FAI1 → beklenen"])]
    bottom = [("Ölçü", ["fitLine, köşe", "paralaks (H−t)/H"]), ("Kenar kırığı", ["doğrudan içeri", "sapma > 0,6 mm"]),
              ("Delik", ["koyu daire", "A/B sayısı"]), ("Anomali", ["karolar → ısı", "Hailo / ONNX"]), ("Karar", ["OK / NOK /", "REVIEW"])]
    w, gap = (W - 4 * 14) / 5, 14
    for row, (items, y) in enumerate(((top, 92), (bottom, 14))):
        for i, (title, lines) in enumerate(items):
            x = i * (w + gap)
            box(d, x, y, w, 44, title, lines, fill=BOX_FILL if row == 0 else colors.HexColor("#E3EFEF"),
                stroke=BOX_LINE if row == 0 else TEAL)
            if i:
                arrow(d, x - gap, y + 22, x, y + 22)
    arrow(d, 4 * (w + gap) + w / 2, 92, w / 2, 58, color=MUTED)
    return d


def segment_timeline() -> Drawing:
    W, H = FRAME_W, 120
    d = Drawing(W, H)
    x0, y0, gw, gh = 36, 22, W - 50, 80
    d.add(Line(x0, y0, x0 + gw, y0, strokeColor=MUTED, strokeWidth=0.7))
    d.add(Line(x0, y0, x0, y0 + gh, strokeColor=MUTED, strokeWidth=0.7))
    d.add(String(4, y0 + gh - 4, "Güç (W)", fontName="Sans", fontSize=6.6, fillColor=MUTED))
    d.add(String(x0 + gw - 30, y0 - 12, "zaman", fontName="Sans", fontSize=6.6, fillColor=MUTED))
    pts = [(0, 5), (0.08, 5), (0.1, 35), (0.22, 35), (0.24, 70), (0.5, 72), (0.52, 38), (0.56, 38), (0.58, 76), (0.78, 80),
           (0.8, 35), (0.86, 35), (0.88, 5), (1, 5)]
    for (a, b), (c, e) in zip(pts, pts[1:]):
        d.add(Line(x0 + a * gw, y0 + b * gh / 100, x0 + c * gw, y0 + e * gh / 100, strokeColor=NAVY, strokeWidth=1.3))
    idle = Line(x0, y0 + 35 * gh / 100, x0 + gw, y0 + 35 * gh / 100, strokeColor=TEAL, strokeWidth=0.8)
    idle.strokeDashArray = [3, 2]
    d.add(idle)
    d.add(String(x0 + gw - 4, y0 + 35 * gh / 100 - 9, "rölanti gücü @ devir (öğrenilen)", fontName="Sans", fontSize=6.4,
                 fillColor=TEAL, textAnchor="end"))
    labels = [(0.04, "IDLE"), (0.16, "SPINDLE_IDLE"), (0.37, "CUTTING (T1)"), (0.54, "AIR"), (0.68, "CUTTING (T1)"),
              (0.83, "SP_IDLE"), (0.94, "IDLE")]
    for a, text in labels:
        d.add(String(x0 + a * gw, y0 + gh + 4, text, fontName="Sans", fontSize=6.2, fillColor=MUTED, textAnchor="middle"))
    d.add(Rect(x0 + 0.24 * gw, y0 + 35 * gh / 100, 0.26 * gw, 36 * gh / 100, fillColor=colors.HexColor("#2A7F84"),
               fillOpacity=0.12, strokeColor=None))
    d.add(String(x0 + 0.37 * gw, y0 + 47 * gh / 100, "net kesim gücü", fontName="Sans-Bold", fontSize=6.6, fillColor=TEAL,
                 textAnchor="middle"))
    return d


# ------------------------------------------------------------------ belge şablonu
class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm,
                         bottomMargin=18 * mm, title="FurnAI IoT ve Vision Mimarisi", author="FurnAI",
                         subject="CNC veri toplama, uç işleme, takım ömrü, bakım ve parça muayenesi")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate("cover", [frame], onPage=self.cover_page),
                               PageTemplate("body", [frame], onPage=self.body_page)])
        self.heading_no = 0

    def cover_page(self, canvas, doc):
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, A4[1] - 92 * mm, A4[0], 92 * mm, stroke=0, fill=1)
        canvas.setFillColor(TEAL)
        canvas.rect(0, A4[1] - 95 * mm, A4[0], 3 * mm, stroke=0, fill=1)
        canvas.restoreState()

    def body_page(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Sans", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(20 * mm, A4[1] - 12 * mm, "FurnAI IoT ve Vision Mimarisi")
        canvas.drawRightString(A4[0] - 20 * mm, A4[1] - 12 * mm, "feature/iot dalı · iot/")
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(0.5)
        canvas.line(20 * mm, A4[1] - 14 * mm, A4[0] - 20 * mm, A4[1] - 14 * mm)
        canvas.drawCentredString(A4[0] / 2, 10 * mm, str(doc.page))
        canvas.restoreState()

    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph) and flowable.style.name in ("h1", "h2"):
            level = 0 if flowable.style.name == "h1" else 1
            text = flowable.getPlainText()
            key = f"h{id(flowable)}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text, key, level=level, closed=level > 0)
            self.notify("TOCEntry", (level, text, self.page, key))


def H1(text, need=60):
    return [CondPageBreak(need * mm), Paragraph(text, S["h1"])]


def H2(text):
    return [CondPageBreak(30 * mm), Paragraph(text, S["h2"])]


def H3(text):
    return [CondPageBreak(22 * mm), Paragraph(text, S["h3"])]


# ------------------------------------------------------------------ içerik
def file_inventory() -> list[list]:
    groups = [
        ("Belgeler", ["README.md", "docs/DONANIM.md", "docs/VISION.md"]),
        ("Edge ajanı", ["edge/requirements.txt", "edge/config.example.yaml", "edge/registers/siemens-v20.yaml",
                        "edge/registers/eastron-sdm630.yaml", "edge/furnai_edge/main.py", "edge/furnai_edge/model.py",
                        "edge/furnai_edge/config.py", "edge/furnai_edge/logjson.py", "edge/furnai_edge/buffer.py",
                        "edge/furnai_edge/uplink.py", "edge/furnai_edge/jobs.py", "edge/furnai_edge/adapters/modbus.py",
                        "edge/furnai_edge/adapters/sinumerik.py", "edge/furnai_edge/adapters/mach_udp.py",
                        "edge/furnai_edge/adapters/sensors.py", "edge/furnai_edge/adapters/vibration.py",
                        "edge/furnai_edge/processing/features.py", "edge/furnai_edge/processing/segmenter.py",
                        "edge/furnai_edge/processing/anomaly.py"]),
        ("CNC PC", ["controllers/cnc_pc_agent.py", "controllers/mach4/FurnaiTelemetry.lua"]),
        ("Vision", ["vision/requirements.txt", "vision/config.example.yaml", "vision/furnai_vision/main.py",
                    "vision/furnai_vision/camera.py", "vision/furnai_vision/trigger.py", "vision/furnai_vision/calibrate.py",
                    "vision/furnai_vision/inspect.py", "vision/furnai_vision/model.py", "vision/furnai_vision/evidence.py",
                    "vision/furnai_vision/partqr.py", "vision/pico/main.py"]),
        ("Sunucu", ["server/docker-compose.yml", "server/.env.example", "server/mosquitto/mosquitto.conf",
                    "server/mosquitto/acl", "server/caddy/Caddyfile", "server/sql/001_schema.sql",
                    "server/ingest/ingest.py", "server/ingest/api.py", "server/ingest/manifest.py",
                    "server/ingest/logjson.py", "server/ingest/Dockerfile", "server/ingest/requirements.txt",
                    "server/analytics/tool_wear.py", "server/analytics/maintenance.py", "server/analytics/requirements.txt"]),
        ("Dağıtım", ["deploy/furnai-edge.service", "deploy/furnai-vision.service", "deploy/provision.sh"]),
        ("Testler", ["tests/test_core.py", "tests/test_vision.py"]),
    ]
    rows = [["Grup", "Dosya", "Satır"]]
    total = 0
    for group, files in groups:
        for i, rel in enumerate(files):
            count = len(read(rel).splitlines())
            total += count
            rows.append([group if i == 0 else "", C(rel), str(count)])
    rows.append(["", "<b>Toplam</b>", f"<b>{total}</b>"])
    return rows


def build() -> None:
    story: list = []
    today = datetime.date.today().strftime("%d.%m.%Y")

    # -------- kapak
    story += [Spacer(1, 22 * mm),
              Paragraph("FurnAI IoT ve Vision Mimarisi", ParagraphStyle("t", parent=BASE, fontName="Sans-Bold", fontSize=26,
                                                                         leading=31, textColor=colors.white)),
              Spacer(1, 4 * mm),
              Paragraph("CNC router veri toplama, uç işleme, takım ömrü ve bakım tahmini, kusurlu parça muayenesi",
                        ParagraphStyle("st", parent=BASE, fontSize=12.5, leading=17, textColor=colors.HexColor("#D5E2EE"))),
              Spacer(1, 3 * mm),
              Paragraph(f"Teknik tasarım ve kod açıklaması · {today}",
                        ParagraphStyle("d", parent=BASE, fontSize=9.5, textColor=colors.HexColor("#B9CBDD"))),
              Spacer(1, 48 * mm)]
    summary = [
        ["Ne", "Nasıl"],
        ["Veri kaynakları", "Siemens sürücü (Modbus RTU), enerji ölçer, SINUMERIK OPC UA, Mach3 COM / Mach4 Lua, titreşim, sıcaklık, dijital girişler"],
        ["Uç cihaz", "Raspberry Pi 5 · Python 3.11 asyncio · durum makinesi, net kesim gücü, segment, uçta anomali, depola-ilet kuyruğu"],
        ["İletim", "MQTT 5 + TLS istemci sertifikası (cihaz başına) · görseller presigned HTTPS PUT ile nesne deposuna"],
        ["Sunucu", "Mosquitto · ingest (asyncpg) · TimescaleDB · FastAPI (Caddy mTLS) · S3 uyumlu depo · Grafana"],
        ["Analitik", "Özgül kesme enerjisi (J/mm) → aşınma indeksi → Theil–Sen ile kalan ömür; açıklanabilir bakım kuralları"],
        ["Vision", "Global shutter kamera · Pico tetik/flaş · QR'dan beklenen ölçü · ölçü/diklik/kırık/delik · anomali (Hailo)"],
        ["Durum", "Tasarım + çalışır iskelet; 12 donanımsız test geçti; sahada doğrulanacak noktalar §13'te"],
    ]
    story += [table(summary, [0.2, 0.8]), Spacer(1, 6 * mm),
              P("Bu belge, depodaki <b>iot/</b> klasörünün (feature/iot dalı) tamamını açıklar: mimari kararlar ve "
                "gerekçeleri, donanım ve devreler, her modülün ne yaptığı, önemli kod parçaları, veri modeli, algoritmalar, "
                "güvenlik, test sonuçları ve sahada doğrulanması gereken noktalar.", "small")]
    from reportlab.platypus.doctemplate import NextPageTemplate
    story += [NextPageTemplate("body"), PageBreak()]

    # -------- içindekiler
    toc = TableOfContents()
    toc.levelStyles = [S["toc1"], S["toc2"]]
    toc.dotsMinLevel = 0
    story += [Paragraph("İçindekiler", ParagraphStyle("tocTitle", parent=S["h1"])), toc, PageBreak()]

    # -------- 1
    story += H1("1. Amaç, kapsam ve temel ilkeler")
    story += [P("Hedef; müşterilere ait CNC router'lardan (örnek: Siemens sürücülü, otomatik takım değiştirmeli makine) "
                "anlık güç, takım, ilerleme, sıcaklık, titreşim, çalışma süresi ve iş bilgisini toplamak, bir kısmını "
                "Raspberry Pi 5 üzerinde işleyerek sunucuya aktarmak, müşteri ve makine bazında saklamak ve bu veriden "
                "<b>takım ömrü</b> ile <b>bakım ihtiyacı</b> çıkarmaktır. İkinci hedef, global shutter kamera ile hattaki "
                "parçaları denetleyip kusurlu/hasarlı parçayı görselleriyle birlikte sunucuya bildirmektir."),
              P("Tasarım boyunca uygulanan ilkeler:")]
    story += bullets([
        "<b>Salt okuma.</b> Edge hiçbir koşulda makineyi sürmez, parametre değiştirmez, G-code göndermez. Modbus "
        "modülünde yazma fonksiyonu yoktur; MQTT komut kanalı yalnız ajanın kendi davranışını değiştiren dört komutu kabul eder. "
        "Bu, FurnAI'deki “native katman G-code üretmez/değiştirmez” kuralının IoT karşılığıdır.",
        "<b>Makinede olmayan veri tahmin edilmez, iş bilgisinden alınır.</b> Malzeme kalınlığı ve takım tipi sensörden "
        "okunamaz; FurnAI'nin ürettiği iş manifestosundan gelir. İş, G-code dosyasının SHA-256 özetiyle tanınır.",
        "<b>Ham veri değil, anlamlı birim.</b> Veri madenciliğinin asıl birimi “segment”tir: bir işin bir takımla yapılan "
        "kesimi. Ham 1 sn telemetri 90 gün tutulur; segmentler süresizdir.",
        "<b>Kesintiye dayanıklılık.</b> Her mesaj önce Pi'deki SQLite kuyruğuna yazılır, sunucu onaylayınca silinir; "
        "sunucu tekrarları (cihaz, epoch, seq) ile ayıklar.",
        "<b>Kimlik sertifikadan gelir.</b> Cihaz kendi müşterisini “söyleyemez”; MQTT ACL cihazın yalnız kendi konusuna "
        "yazmasına izin verir, müşteri/makine eşlemesi sunucudaki kayıttadır.",
        "<b>Klasik ölçüm önce, yapay zekâ dar alanda.</b> Vision'da ölçü, diklik, kenar kırığı ve delik sayısı deterministik "
        "geometridir; model yalnız yüzey kusurunda kullanılır ve parçanın ne olması gerektiğini QR'dan okur.",
    ])
    story += [callout("<b>FurnAI ile ilişki.</b> iot/ klasörü FurnAI web/masaüstü koduna dokunmaz ve ayrı dağıtılır. "
                      "FurnAI'ye bağlanan adımlar (manifest üretimi, makine sağlığı ekranı, takım değişim nedeni, vision "
                      "kararı) CLAUDE.md gereği ayrı ADR ve iş paketi gerektirir (§14).", "note")]

    # -------- 2
    story += H1("2. Hangi veri nereden gelir?")
    story += [P("İstenen verilerin bir kısmı makineden <b>ölçülür</b>, bir kısmı kontrol yazılımından <b>okunur</b>, bir "
                "kısmı ise makinenin hiçbir yerinde yoktur ve <b>iş bilgisinden</b> gelir. Bu ayrım bütün mimarinin temelidir.")]
    rows = [["Veri", "Kaynak", "Yöntem", "Not"],
            ["Şebeke gücü, akım, gerilim, cosφ, kWh", "Enerji analizörü (SDM630MCT, PAC2200)", "Modbus RTU/TCP",
             "Ana beslemeye elektrikçi takar; Pi şebekeye dokunmaz"],
            ["İş mili gücü, akım, tork, frekans, DC bara", "Sürücü (SINAMICS V20/G120/V90)",
             "V20/V90: Modbus RTU · G120/S120: PROFINET → OPC UA / S7 / ağ geçidi", "RS-485'te tek master kuralı (§2.1)"],
            ["Sürücü modeli, firmware, nominal güç", "Sürücü parametreleri (r0018, r0206, r0964)", "Açılışta bir kez → identity", ""],
            ["Takılı takım (T no)", "Kontrolcü", "OPC UA actTNumber · Mach4 mcToolGetCurrent · Mach3 GetCurrentTool",
             "Kapalı kontrolcüde ATC sinyali + manifest"],
            ["Takımın ne olduğu (tip, Ø, ağız, PCD/karbür)", "Hiçbir makinede yok", "FurnAI takım kütüphanesi (müşteri, makine, T no)",
             "Sahada bir kez eşlenir"],
            ["Kontrol yazılımı ve sürümü", "Kontrolcü ajanı", "Ajan kendini ve sürümünü bildirir", "Mach3, Mach4, SINUMERIK…"],
            ["Programlanan/gerçek ilerleme, override", "Kontrolcü", "OPC UA / Lua / COM", "Yoksa eksen konumunun türevi"],
            ["G-code satırı, program, dosya SHA-256", "Kontrolcü + CNC PC ajanı", "Ajan hash'i hesaplar", "İşin kimliği"],
            ["Malzeme, kalınlık, parça listesi, beklenen süre", "Makinede yok", "FurnAI iş manifestosu", "FurnAI dışı G-code'da en derin Z"],
            ["Sıcaklık", "Sürücü soğutucusu, PT100, DS18B20", "Modbus, SPI, 1-Wire", ""],
            ["Titreşim", "IEPE ivmeölçer", "MCC 172, 25,6 kS/s", "Rulman ve takım için en değerli sensör"],
            ["Vakum, hava, kapı, acil stop, ATC", "4–20 mA / 24 V DI", "ADS1115 + şönt / optokuplör", "Yalnız dinlenir"],
            ["Baud rate, parite, adres", "Ölçülen veri değil", "Yapılandırmadan identity'ye", "İletişim hata oranı ayrıca"],
            ["Çalışma süresi", "Sürücü sayacı + edge", "Açık kalma / iş mili / kesim ayrı", "Bakım için kesim süresi önemli"],
            ["Alarm/hata kodları", "Sürücü r0947, kontrolcü", "Olay olarak", ""]]
    story += [table(rows, [0.22, 0.22, 0.31, 0.25])]
    story += H2("2.1 RS-485 tek master kuralı")
    story += [P("Modbus RTU hattında yalnız bir master bulunur. Pilot makinede önce şu soruya cevap aranmalıdır: "
                "sürücü nasıl sürülüyor?")]
    story += bullets([
        "<b>Analog (0–10 V) + dijital girişle</b> (Çin menşeli ATC router'ların çoğu): RS-485 boştur, Pi master olur. En iyi senaryo.",
        "<b>Kontrolcü sürücüyü Modbus ile sürüyorsa</b>: Pi asla ikinci master olmaz; çarpışma iş milini durdurabilir. "
        "Seçenekler: hattı yüksek empedanslı yalıtımlı alıcıyla <i>pasif dinlemek</i> (master'ın sorduğu register'ları "
        "cevaplarıyla çözmek), Modbus ağ geçidi veya veriyi kontrolcüden okumak.",
    ])
    story += H2("2.2 Kontrolcüye göre okuma yolu")
    story += [table([["Kontrolcü", "Yol", "Zorluk"],
                     ["SINUMERIK 828D / 840D sl / ONE", "OPC UA sunucusu (Access MyMachine / OPC UA opsiyonu) → asyncua", "Kolay, en zengin veri"],
                     ["SINUMERIK 808D", "OPC UA yok", "Sürücü + enerji + sensör"],
                     ["Mach4", "Lua PLC betiği → localhost UDP → CNC PC ajanı → Pi", "Orta"],
                     ["Mach3", "COM nesnesi (tarihî adı “Mach4.Document”) → CNC PC ajanı", "Orta; DRO numaraları doğrulanır"],
                     ["Syntec", "Remote API / yeni sürümlerde MQTT", "Orta"],
                     ["Weihong NcStudio, Richauto DSP", "Dış API yok", "Sürücü + enerji + sensör + ATC + manifest"],
                     ["S7-1200/1500 PLC'li makine", "python-snap7 (PUT/GET açık)", "Kolay"]], [0.3, 0.5, 0.2])]

    # -------- 3
    story += H1("3. Genel mimari", need=150)
    story += [architecture_diagram(),
              P("Şekil 1 — Atölyede iki Pi 5 (makine verisi ve vision), sunucuda MQTT, ingest, TimescaleDB, API, nesne "
                "deposu ve analitik. Kesikli oklar düşük hacimli olay/manifest trafiğidir.", "caption")]
    story += H2("3.1 Teknoloji seçimleri ve gerekçeleri")
    story += [table([["Karar", "Seçim", "Gerekçe"],
                     ["Uç dil", "Python 3.11+ asyncio", "pymodbus, asyncua, picamera2, OpenCV, Hailo, daqhats birinci sınıf Python desteğine sahip; "
                      "darboğaz olursa yalnız ilgili adaptör Rust/Go'ya taşınır"],
                     ["İletim", "MQTT 5 + TLS + istemci sertifikası", "Kesintili sahada QoS1, LWT ile çevrimiçi durumu, cihaz başına ACL"],
                     ["Görseller", "Presigned HTTPS PUT", "Broker'ı büyük yükten korur; MQTT'de yalnız olay + nesne anahtarı + SHA-256"],
                     ["Veritabanı", "PostgreSQL + TimescaleDB", "Zaman serisi ile müşteri/makine/takım ilişkisel modeli aynı yerde; sıkıştırma "
                      "ve sürekli toplama yerleşik; uzun vadeli .NET/PostgreSQL hedefiyle uyumlu. D1 yüksek frekanslı seri için uygun değil"],
                     ["Broker", "Mosquitto 2", "Sertifika CN'ini kullanıcı adı yapar, %u kalıplı ACL; ölçek büyürse EMQX/HiveMQ"],
                     ["API önü", "Caddy", "Cihaz uçlarında istemci sertifikası zorunlu, FurnAI uçlarında Bearer token"],
                     ["Analitik", "pandas + numpy (+ LightGBM sonra)", "Az veriyle çalışan açıklanabilir yöntem önce, etiket birikince denetimli model"]],
                    [0.14, 0.26, 0.6])]

    # -------- 4 donanım
    story += H1("4. Donanım ve devreler")
    story += [callout("Şebeke gerilimi (230/400 V) ile yapılan her bağlantı <b>yetkili elektrikçi</b> işidir. Pi ve sensör "
                      "devreleri yalnız 24 V DC ve altında çalışır. Makinenin güvenlik devrelerine (acil stop, kapı kilidi) "
                      "bağlanılmaz; yalnız ayrı yardımcı kontaktan optokuplörle dinlenir.")]
    story += H2("4.1 CNC veri kutusu malzeme listesi (makine başına)")
    story += [table([["Parça", "Örnek", "Neden"],
                     ["Raspberry Pi 5, 8 GB + aktif soğutucu", "—", "Edge ajanı; soğutucu olmadan sürekli yükte kısıtlanır"],
                     ["IP54 DIN ray kutu, filtreli fan", "—", "Atölye tozu, 40 °C üstü pano"],
                     ["24 V DIN güç kaynağı 60 W", "Mean Well HDR-60-24", "Pano 24 V'u yoksa"],
                     ["24 V → 5 V 5 A DIN buck", "Mean Well DDR-30G-5", "Pi 5 tam USB akımı için 5 A ister"],
                     ["USB SSD 128 GB+", "—", "Outbox ve log; SD kart yazmada yıpranır"],
                     ["ML-2020 RTC pili", "—", "Kesintiden sonra doğru zaman damgası"],
                     ["Yalıtımlı USB–RS485", "Waveshare USB TO RS485 (B), Moxa UPort 1150I", "Sürücü gürültüsünden koruma"],
                     ["Enerji analizörü + 3 akım trafosu", "Eastron SDM630MCT V2 / Siemens PAC2200", "Toplam güç, cosφ, kWh"],
                     ["IEPE ivmeölçer 100 mV/g", "Endüstriyel IEPE, mıknatıslı taban", "Rulman ve takım titreşimi"],
                     ["MCC 172 DAQ HAT", "2 kanal IEPE, 51,2 kS/s, 24 bit", "IEPE beslemesi dahili, daqhats kütüphanesi"],
                     ["PT100 (3 telli) + MAX31865", "Adafruit MAX31865", "İş mili gövde sıcaklığı"],
                     ["DS18B20 ×2", "—", "Pano ve ortam sıcaklığı"],
                     ["4 kanal 24 V dijital giriş", "ISO1212 kartı / PC817 modülü", "ATC, hava, kapı, acil stop dinleme"],
                     ["ADS1115 + 150 Ω şönt", "—", "4–20 mA vakum/hava basıncı"],
                     ["Ekranlı bükümlü çift, 120 Ω, ferrit, TVS, sigorta", "SMBJ26A", "EMC ve koruma"]], [0.33, 0.33, 0.34])]
    story += H2("4.2 Vision istasyonu malzeme listesi (hat başına)")
    story += [table([["Parça", "Örnek", "Neden"],
                     ["Raspberry Pi 5 + Raspberry Pi AI HAT+ (Hailo-8, 26 TOPS)", "—", "Gerçek zamanlı anomali; PCIe'yi kullanır → depolama USB SSD"],
                     ["Raspberry Pi Global Shutter Camera", "IMX296, 1456×1088, C/CS", "Hareketli parçada bulanıklıksız görüntü"],
                     ["(Gerekirse) USB3 GS kamera 5 MP", "IMX264/IMX250 tabanlı", "0,2 mm/piksel ve geniş alan"],
                     ["C-mount düşük bozulmalı lens", "6 / 8 / 12 mm", "Çalışma mesafesine göre (§10.2)"],
                     ["Pi 5 için 22→15 pin CSI kablo", "—", "Pi 5 mini CSI konnektörü"],
                     ["Raspberry Pi Pico (RP2040)", "—", "µs hassas tetik, flaş, enkoder sayımı"],
                     ["Foto sensör 24 V PNP, enkoder 1000 p/r", "—", "Parçanın gelişi, konumu ve hızı"],
                     ["24 V LED bar ×2 (düşük açı) + difüzörlü üst ışık", "—", "Çizik/kırık için yatay, renk için yaygın ışık"],
                     ["Lojik seviyeli MOSFET (IRLB8721) veya strobe kontrolcü", "—", "Kısa pozlamada yeterli ışık"],
                     ["6N137 ×2, PC817 ×1, ışık kalkanı, profil", "—", "Yalıtım ve tekrarlanabilir görüntü"]], [0.38, 0.27, 0.35])]
    story += H2("4.3 Güç dağıtımı")
    story += code(
        "Pano 24 V DC ──F1 1A──┬──TVS SMBJ26A──GND\n"
        "                      ├──► 24V→5V 5A buck ──► Pi 5 USB-C (veya 5V GPIO pin 2/4 + GND)\n"
        "                      ├──► Dijital giriş kartı (saha tarafı)\n"
        "                      ├──► Foto sensör, enkoder\n"
        "                      └──► LED ışık (flaş MOSFET üzerinden)", "Şema — güç")
    story += [P(f"Pi 5 GPIO pininden besleniyorsa {C('/boot/firmware/config.txt')} içine {C('usb_max_current_enable=1')} "
                "eklenir (yalnız kaynak gerçekten 5 A veriyorsa). USB SSD + Hailo ile toplam tüketim yaklaşık 12–15 W.")]
    story += H2("4.4 RS-485 hattı")
    story += code(
        " Pi (USB-RS485, yalıtımlı)      Enerji ölçer (ID 2)         Sürücü V20 (ID 1, hattın sonu)\n"
        "   A(+) ─────────────────────────── A ─────────────────────────── P+\n"
        "   B(−) ─────────────────────────── B ─────────────────────────── N−\n"
        "   GND(yalıtımlı) ───────────────── GND ───────────────────────── 0V\n"
        " [120 Ω]                                                        [120 Ω]\n"
        " Ekran: yalnız Pi tarafında toprağa (tek nokta)", "Şema — RS-485 papatya zinciri")
    story += bullets([
        "Papatya zinciri, yıldız bağlantı yok; iki uçta 120 Ω sonlandırma; bias çoğu yalıtımlı dönüştürücüde dahilidir.",
        "A/B adlandırması üreticiler arasında terstir; haberleşme yoksa önce A/B çaprazlanır.",
        f"V20 Modbus ayarı kılavuzdan doğrulanır ({C('P2010')} baud, {C('P2021')} adres, {C('P2014')} telegram kesme). "
        "Sürücü analog girişten sürülüyorsa komut/setpoint kaynağı değiştirilmez; okuma için Modbus erişimi yeterlidir.",
        "Aynı hattaki bütün cihazlar aynı baud/pariteyi kullanır; kod bunu açılışta denetler.",
    ])
    story += H2("4.5 24 V dijital giriş (dinleme)")
    story += code(
        " Saha sinyali 24V ──R1 4k7──┬──► PC817 anot (1)          Pi 3V3\n"
        "                            │                             │\n"
        "                     D1 1N4148 (ters, koruma)            R2 10k\n"
        "                            │                             │\n"
        " Saha 0V ───────────────────┴──► PC817 katot (2)   PC817 kolektör (4) ──┬──► GPIO (örn. 17)\n"
        "                                                   PC817 emiter (3) ──── Pi GND", "Şema — optokuplörlü giriş (kanal başına)")
    story += [P(f"LED akımı ≈ (24 − 1,2) / 4700 ≈ 4,9 mA. Sinyal varken GPIO LOW olur (ters lojik); yazılım "
                f"{C('DigitalInputDevice(pin, pull_up=True)')} ile aktif-düşük okur. IEC 61131-2 uyumlu ISO1212 kartı tercih edilir.")]
    story += H2("4.6 Sıcaklık, 4–20 mA ve titreşim")
    story += bullets([
        f"DS18B20: veri → GPIO4, 4,7 kΩ pull-up; {C('dtoverlay=w1-gpio,gpiopin=4')}.",
        "MAX31865 (PT100, 3 telli, referans 430 Ω): SPI0 — SCLK GPIO11, MOSI GPIO10, MISO GPIO9, CS GPIO5.",
        "4–20 mA: 150 Ω %0,1 şönt → 4 mA = 0,60 V, 20 mA = 3,00 V; ADS1115 3V3 ile beslenir; 0,6 V altı “kablo kopuk”.",
        "IEPE sensör iş mili gövdesine, rulmana yakın, radyal yönde; mümkünse M6 saplama veya yapışkan ped. Her gün aynı "
        "devirde (örn. 18000 dev/dk) 10 sn kesimsiz çalıştırma rulman trendinin referansıdır.",
    ])
    story += H2("4.7 Vision tetik ve flaş devresi")
    story += code(
        " Foto sensör 24V PNP ── 6N137/PC817 ──► Pico GP2 (giriş, kesme)\n"
        " Enkoder A/B (HTL 24V) ── 6N137 ×2 ──► Pico GP4, GP5\n"
        " Pico GP15 ── R 1k ──┬──► GS kamera XTR pedi (1,8 V lojik, aktif düşük)\n"
        "                     R 1k2\n"
        "                     └── GND          → 3,3 V × 1,2/2,2 ≈ 1,8 V\n"
        " Pico GP14 ── R 47 Ω ──► MOSFET kapısı (IRLB8721), kapı–GND 10 kΩ\n"
        "                          Drain ── LED bar (−);  LED bar (+) ── 24 V;  Source ── GND\n"
        " Pico USB ── Pi 5 USB (seri: \"TRIG <seq> <us> <mm/s> <parça> <kare>\")", "Şema — tetik ve flaş")
    story += bullets([
        "GS kamerada dış tetik için XTR pedine tel lehimlenir, Raspberry Pi belgesinde belirtilen direnç sökülür, "
        f"{C('imx296')} sürücüsünün {C('trigger_mode')} parametresi açılır; pozlama darbe genişliğiyle belirlenir. "
        "Kart değişikliği garanti dışı bırakabilir; güncel belgeyle doğrulanmalıdır.",
        "Flaş tetikten ~20 µs önce başlar, pozlamadan ~20 µs sonra biter.",
        "Bulanıklık sınırı: hız × pozlama ≤ 0,5 × piksel boyu. 0,5 m/s ve 0,4 mm/piksel → pozlama ≤ 400 µs; bunun için "
        "kısa süreli aşırı sürülen flaş gerekir.",
    ])
    story += H2("4.8 EMC ve yerleşim")
    story += bullets(["Pi kutusu sürücüden ve motor kablolarından en az 30 cm uzakta; sinyal ve güç ayrı kanalda.",
                      "Bütün saha arayüzleri yalıtımlı; Pi GND'si saha 0V'una doğrudan bağlanmaz; ekranlar tek noktadan topraklanır."])

    # -------- 5 edge
    story += H1("5. Edge ajanı (Raspberry Pi 5)")
    story += [P(f"Paket {C('edge/furnai_edge')}; çalıştırma {C('python -m furnai_edge.main /etc/furnai/edge.yaml')}. "
                "Adaptörler örnekleri bir asyncio kuyruğuna koyar; tek bir ardışık düzen (pipeline) 10 Hz'de anlık görüntü "
                "alır, pencereleri, segmentleri ve anomaliyi hesaplar, sonuçları outbox'a yazar; uplink outbox'ı MQTT'ye boşaltır."),
              pipeline_diagram(), P("Şekil 2 — Edge veri akışı.", "caption")]
    story += H2("5.1 Modül haritası")
    story += [table([["Modül", "Sorumluluk"],
                     [C("model.py"), "Kanonik değer adları (CANONICAL), ayrık büyüklükler (DISCRETE), Sample, StateStore (son değer + bayatlık)"],
                     [C("config.py"), "YAML yükleme; 4xxxx/3xxxx register numarasını protokol adresine çevirir; doğrulanmamış haritada uyarır"],
                     [C("logjson.py"), "ECS uyumlu tek satır JSON log (sunucudaki gözlemlenebilirlik ile aynı alanlar)"],
                     [C("buffer.py"), "Outbox: SQLite WAL, AUTOINCREMENT seq, epoch, kota aşımında öncelikli silme"],
                     [C("uplink.py"), "MQTT/TLS bağlantısı, LWT, outbox boşaltma, izinli komutlar"],
                     [C("jobs.py"), "G-code SHA-256 → manifest; disk önbelleği; arka planda indirme; 60 sn yeniden deneme"],
                     [C("adapters/modbus.py"), "Salt okunur Modbus RTU; port başına kilit; blok planlama; identity (model, firmware, baud)"],
                     [C("adapters/sinumerik.py"), "OPC UA (asyncua) ile NCK değişkenleri; güvenlik dizgesi; yeniden bağlanma"],
                     [C("adapters/mach_udp.py"), "CNC PC ajanından HMAC imzalı UDP; kaynak IP izin listesi"],
                     [C("adapters/sensors.py"), "DS18B20, PT100 (MAX31865), optokuplörlü dijital girişler"],
                     [C("adapters/vibration.py"), "MCC 172 ile periyodik 1 sn ölçüm → özellikler"],
                     [C("processing/features.py"), "1 sn pencere özeti; titreşim RMS, crest, basıklık, hız RMS, HF bant, 1×/2×"],
                     [C("processing/segmenter.py"), "Durum makinesi, rölanti gücü öğrenme, (iş × takım) segment özeti, J/mm"],
                     [C("processing/anomaly.py"), "Takım tabanı (medyan/MAD), aşınma ve kırık şüphesi olayları"],
                     [C("main.py"), "Adaptörleri kurar, pipeline'ı ve uplink'i çalıştırır, identity yayınlar, komutları bağlar"]],
                    [0.28, 0.72])]
    story += H2("5.2 Kanonik değerler ve durum deposu")
    story += [P("Her adaptör kendi verisini ortak adlara eşler (örn. sürücüdeki r0032 → spindle_power_kw). Segmentleyici "
                "ve sunucu yalnız bu adları tanır; yeni bir sürücü markası eklemek yalnız yeni bir register haritası yazmaktır. "
                "StateStore her ad için son değeri ve zamanını tutar; 3 saniyeden eski değer anlık görüntüye girmez, böylece "
                "kopan bir cihazın son değeri sonsuza dek “geçerli” görünmez.")]
    story += block("edge/furnai_edge/model.py", "class StateStore")
    story += H2("5.3 Modbus adaptörü ve register haritaları")
    story += [P("Register haritaları YAML'dır; her nokta tablo (holding/input), adres, tip (u16, s16, u32, s32, f32), "
                "ölçek ve kaynak parametre numarasını taşır. Yakın register'lar tek istekte okunur (blok planlama) — "
                "hat süresi kısalır. V20 desteklenmeyen register içeren blok okumayı reddedebileceği için onun haritasında "
                f"{C('max_gap: 0')} vardır.")]
    story += block("edge/furnai_edge/adapters/modbus.py", "def plan_blocks")
    story += block("edge/furnai_edge/adapters/modbus.py", "async def read(self", title="edge/furnai_edge/adapters/modbus.py  ·  ModbusBus.read")
    story += span("edge/registers/eastron-sdm630.yaml", "device:", None)
    story += [callout(f"<b>Doğrulanmamış:</b> {C('siemens-v20.yaml')} içindeki register numaraları ve ölçekler hafızadan "
                      "yazılmıştır ve dosyada <b>verified: false</b> olarak işaretlidir. Ajan her açılışta uyarı yazar ve identity'ye "
                      "map_verified=false ekler. Sürücünüzün firmware sürümüne ait “Modbus register mapping” tablosuyla tek tek "
                      "kontrol edilmelidir. SDM630 adresleri üreticinin yayımladığı standart tablodur.")]
    story += H2("5.4 SINUMERIK (OPC UA)")
    story += [P(f"Ön koşul: Access MyMachine / OPC UA opsiyonu, HMI'da OPC UA etkin ve yalnız okuma yetkili kullanıcı. "
                f"Düğümler {C('ns=2;s=/Channel/...')} biçiminde NCK değişken adlarıdır; 5 Hz'de {C('read_values')} ile toplu okunur. "
                "Düğüm adları sürüme göre değişebileceği için kurulumda UaExpert ile göz atılıp tablo doğrulanmalıdır.")]
    story += span("edge/furnai_edge/adapters/sinumerik.py", "NODES = {", "}")
    story += H2("5.5 CNC PC ajanından gelen veri (Mach3/Mach4)")
    story += [P("Paket biçimi <i>hex HMAC-SHA256</i> + nokta + JSON'dur. Anahtar CNC PC ile Pi arasında paylaşılır; aynı LAN'daki "
                "başka bir cihazın sahte takım/satır göndermesi engellenir. Zaman damgası Pi'nin alış anıdır, çünkü CNC PC'nin "
                "saati senkron olmayabilir.")]
    story += block("edge/furnai_edge/adapters/mach_udp.py", "def handle(self")
    story += H2("5.6 Titreşim özellikleri")
    story += [P("Ham dalga gönderilmez. Her 10 saniyede 1 saniyelik 25,6 kS/s ölçümden şu özellikler çıkar:")]
    story += [table([["Özellik", "Anlamı"],
                     ["vib_rms_g, vib_peak_g, vib_crest", "Genel titreşim seviyesi; crest faktörü darbe içerikli hasarda yükselir"],
                     ["vib_kurtosis", "Normal dağılımda ≈ 3; rulmanda erken çukurlaşmayla artar"],
                     ["vib_vrms_mm_s", "10–1000 Hz hız RMS'i (ISO 20816 değerlendirme bandı yaklaşımı); ivme spektrumu 2πf'ye bölünür"],
                     ["vib_hf_g", "5–12 kHz ivme RMS'i — rulman hasarının en erken izi"],
                     ["vib_1x_g, vib_2x_g", "Devir frekansı ve ikinci harmonik — dengesizlik, salgı, kırık ağız, pens/somun sorunu"]],
                    [0.3, 0.7])]
    story += [P("Bant RMS'leri pencerelenmiş FFT üzerinde Parseval bağıntısıyla hesaplanır, böylece Hann penceresinin enerji "
                "kaybı düzeltilir. Test: 100 Hz, 1 g genlikli sinüste RMS 0,7071 g, hız RMS 11,04 mm/s ve 1× genliği 1,0 g çıkar.")]
    story += block("edge/furnai_edge/processing/features.py", "def vibration_features", max_lines=48)
    story += H2("5.7 Durum makinesi, rölanti gücü ve segment")
    story += [P("Takım aşınmasının asıl sinyali <b>net kesim gücüdür</b>. İş mili dönerken eksenler dururken (SPINDLE_IDLE) "
                "1000 dev/dk'lık kovalar için rölanti gücü EWMA ile öğrenilir. Hareket varken net güç = toplam güç − o devirdeki "
                "rölanti gücüdür; eşik üstündeyse CUTTING, değilse AIR_CUT (havada hareket) sayılır."),
              segment_timeline(), P("Şekil 3 — Durumlar ve net kesim gücü. Segment yalnız CUTTING/AIR_CUT sürelerini toplar; takım "
                                    "veya iş değişince, alarm olunca veya 30 sn sessizlikte kapanır.", "caption")]
    story += block("edge/furnai_edge/processing/segmenter.py", "def classify(self")
    story += [P("Kapanan segment şu özeti üretir: başlangıç/bitiş, satır aralığı, kesim ve hava süresi, yol uzunluğu, toplam ve net "
                "enerji, ortalama net güç, en yüksek güç, <b>özgül kesme enerjisi (J/mm)</b>, manifestten beklenen süre ve "
                "gerçek/beklenen oranı, takım tipi ve çapı, malzeme, kalınlık, derinlik ve ortalama ilerleme, override, devir, "
                "titreşim, sıcaklık değerleri. Net güç geçerli örneklerin oranı %80'in altındaysa J/mm hesaplanmaz.")]
    story += block("edge/furnai_edge/processing/segmenter.py", "def close(self", max_lines=40)
    story += H2("5.8 Uçta anomali: takım tabanı")
    story += [P("Asıl ömür modeli sunucudadır; uçtaki amaç bağlantı yokken bile kırık veya aşırı aşınmış takımı dakikalar içinde "
                "yakalamaktır. Taban anahtarı (takım, malzeme, kalınlık, devir kovası)'dır; ilk 5 segment medyan ve MAD'i verir. "
                "Üst üste 3 segment z &gt; 4 ise <b>tool_wear_suspect</b>; J/mm tabanın %40'ının altına inerse (takım kesmeyi "
                "bırakmış) <b>tool_break_suspect</b>. Operatör takımı değiştirdiğinde sunucu reset_tool_baseline komutu gönderir.")]
    story += block("edge/furnai_edge/processing/anomaly.py", "def observe(self")
    story += H2("5.9 Outbox ve uplink")
    story += [P("Her mesaj önce SQLite'a yazılır; MQTT PUBACK gelince silinir. AUTOINCREMENT sayesinde seq hiçbir zaman "
                "yeniden kullanılmaz; veritabanı dosyası kaybolursa yeni bir epoch üretilir. Kota aşılınca önce telemetri, "
                "sonra ham pencereler silinir; olay, segment ve vision kayıtları en son gider.")]
    story += block("edge/furnai_edge/buffer.py", "def _trim(self")
    story += block("edge/furnai_edge/uplink.py", "async def run(self", max_lines=40)
    story += [table([["Konu", "Yön", "İçerik"],
                     [C("furnai/v1/<cihaz>/telemetry"), "cihaz → sunucu", "10 sn'lik paket: 1 sn satırları + rölanti gücü haritası"],
                     [C("…/segment"), "cihaz → sunucu", "Kapanan (iş × takım) segment özeti"],
                     [C("…/event"), "cihaz → sunucu", "alarm, tool_change, job_loaded, tool_wear_suspect, tool_break_suspect, pong"],
                     [C("…/raw"), "cihaz → sunucu", "Önemli olayda son 60 sn'lik 10 Hz ham veri"],
                     [C("…/identity"), "cihaz → sunucu", "Bileşenler: model, firmware, haberleşme ayarları, kontrolcü uygulaması"],
                     [C("…/status"), "cihaz → sunucu", "Çevrimiçi (retained) + LWT ile çevrimdışı"],
                     [C("…/vision, …/vision_evidence"), "cihaz → sunucu", "Muayene sonucu; yüklenen görsellerin anahtarları"],
                     [C("…/cmd"), "sunucu → cihaz", "Yalnız reset_tool_baseline, reload_manifest, send_identity, ping"]],
                    [0.36, 0.17, 0.47])]
    story += H2("5.10 İş manifestosu ve ana döngü")
    story += [P("Manifest, G-code satır aralığı başına takım, tip, çap, ilerleme, devir, derinlik, kesim yolu, beklenen süre ve "
                "parça kimliklerini taşır. Önbellekte yoksa indirme arka planda başlar ve ana döngü beklemez; sunucuya "
                "ulaşılamazsa 60 sn sonra yeniden denenir.")]
    story += block("edge/furnai_edge/main.py", "async def pipeline", max_lines=50)

    # -------- 6 CNC PC
    story += H1("6. CNC PC ajanları")
    story += [P("Dosya hash'i (işin kimliği), HMAC ve yeniden bağlanma mantığı Lua/VBScript'te kırılgan olduğu için Mach'in kendi "
                "süreci içinde mümkün olan en az kod çalıştırılır; geri kalanı Windows'ta küçük bir Python ajanındadır.")]
    story += H2("6.1 Mach4 Lua modülü")
    story += bullets(["PLC betiğinden her döngüde çağrılır, 5 Hz'e kısılır.",
                      "Her API çağrısı pcall içindedir; bir hata PLC betiğini durdurmaz.",
                      "UDP engellemesizdir (settimeout(0)); ağ sorunu Mach4'ü yavaşlatmaz.",
                      "Hiçbir mc.*Set*, mcCntlGcodeExecute veya mcCntlCycleStart çağrısı yoktur.",
                      "API adları Mach4 sürümüne göre farklılık gösterebilir; mcLua belgesinden doğrulanmalıdır."])
    story += span("controllers/mach4/FurnaiTelemetry.lua", "function M.tick()", "pcall(function() udp:sendto", max_lines=45)
    story += H2("6.2 cnc_pc_agent.py")
    story += [P("İki kipte çalışır: <b>mach3</b> kipinde COM nesnesinden okur, <b>mach4</b> kipinde Lua modülünün localhost'a "
                "gönderdiği paketi alır. Her iki kipte yüklü G-code dosyasının SHA-256'sını (yol, boyut, mtime değişmedikçe "
                "yeniden hesaplamadan) ekler, tam dosya yolunu (kullanıcı adı içerebilir) göndermez, paketi imzalayıp Pi'ye iletir. "
                "Mach3 COM nesnesi yalnız Mach3 ile aynı kullanıcı oturumunda erişilebilir; bu yüzden Görev Zamanlayıcı "
                "“oturum açıldığında” ile çalıştırılır.")]
    story += block("controllers/cnc_pc_agent.py", "class Mach3Source")
    story += [callout("Mach3 OEM DRO numaraları (konum 800–802, ilerleme 818, satır 816) ekran setine ve sürüme göre değişebilir; "
                      "kurulumda Mach3 OEM kod listesinden doğrulanmalıdır.")]

    # -------- 7 FurnAI bağı
    story += H1("7. İş bilgisi: FurnAI ile bağ")
    story += [P("FurnAI G-code'u kendisi ürettiği için her satırda hangi takımın, hangi ilerlemeyle, hangi kalınlıkta hangi parçayı "
                f"kestiğini bilir ({C('gcode-engine.js')} satır bazlı takım/hareket olayları çıkarır; parça kaydı "
                f"{C('FAI1;…;d=<en>x<boy>x<kal>;m=<malzeme>…')} taşır)."),
              P("<b>Önerilen bağ G-code dosyasının SHA-256'sıdır.</b> G-code'a iş kimliği yorumu eklemek golden .nc çıktılarını "
                "byte düzeyinde değiştirir; hash ise formatı değiştirmeden işi tanır.")]
    story += code("FurnAI dışa aktarım ─► manifest { sha256, proje, malzeme, kalınlık,\n"
                  "                                  segments:[{line_from, line_to, tool, tool_type, diameter, feed, rpm,\n"
                  "                                             depth, cut_length_mm, expected_s, part_uids}] } ─► POST /v1/jobs\n"
                  "CNC PC ajanı: yüklü dosyanın SHA-256'sı ─► Pi: GET /v1/manifests/{sha256} ─► satır → segment eşlemesi\n"
                  "FurnAI dışı G-code: POST /v1/gcode ─► server/ingest/manifest.py ile yaklaşık manifest", "Akış — manifest")
    story += [P("Yedek manifest çıkarıcı; G0/G1/G2/G3, G90/G91, G20/G21, T…M6, S ve F kelimelerini izler; yayları I/J ile gerçek "
                "uzunlukta hesaplar, segment başına kesim yolu, beklenen süre ve en derin Z'yi çıkarır. Kalınlık bilinmez; "
                "Z0 tabla yüzeyiyse en derin kesim yaklaşık kalınlık + tabla payıdır.")]
    story += span("server/ingest/manifest.py", "        if state[\"mode\"] in (2, 3)", "current[\"depth\"] = min", max_lines=20)

    # -------- 8 sunucu
    story += H1("8. Sunucu")
    story += H2("8.1 Docker Compose yığını")
    story += [table([["Servis", "İmaj", "Görev"],
                     ["db", "timescale/timescaledb:2.17.2-pg16", "Zaman serisi + ilişkisel model"],
                     ["mqtt", "eclipse-mosquitto:2.0.20", "TLS 8883, istemci sertifikası zorunlu, CN = kullanıcı adı, ACL"],
                     ["ingest (×2)", "python:3.12-slim", "Paylaşılan abonelikle MQTT → DB"],
                     ["api", "aynı imaj, uvicorn", "Manifest, G-code, presign, sağlık, takım değişimi, vision kararı"],
                     ["caddy", "caddy:2.8.4", "HTTPS; cihaz uçlarında istemci sertifikası zorunlu"],
                     ["objects", "minio/minio (sürüm doğrulanmalı)", "S3 uyumlu depo; yerine AWS S3 / R2 / Garage"],
                     ["grafana", "grafana/grafana-oss:11.4.0", "İç izleme, yalnız SSH tüneliyle"]], [0.16, 0.36, 0.48])]
    story += H2("8.2 MQTT erişim denetimi")
    story += [P(f"{C('use_identity_as_username true')} ile sertifika CN'i kullanıcı adı olur; {C('%u')} kalıplı kurallar her cihazı "
                "yalnız kendi konularına kilitler. Ingest bütün cihaz konularını okur, yalnız cmd konularına yazar.")]
    story += span("server/mosquitto/acl", "# Ingest", None)
    story += H2("8.3 Veri modeli")
    story += [table([["Tablo", "İçerik", "Saklama"],
                     ["customers, sites, machines", "Müşteri (FurnAI tenant, bayi ilişkisi), saha, makine (tip, marka, kontrolcü, bakım planı)", "Süresiz"],
                     ["machine_components", "Sürücü, ölçer, kontrolcü: model, firmware, haberleşme (baud, parite, adres); değişince yeni satır", "Süresiz"],
                     ["devices", "Sertifika CN'i → makine; durum, çevrimiçi, parmak izi", "Süresiz"],
                     ["tools, machine_tool_slots", "Müşteri takım kütüphanesi; makinedeki T no → takım tanımı", "Süresiz"],
                     ["tool_instances", "Fiziksel takımın bir ömrü; söküm nedeni = <b>etiket</b>; kümülatif kesim yolu/süresi", "Süresiz"],
                     ["jobs", "G-code SHA-256 → manifest, malzeme, kalınlık, FurnAI proje kimliği", "Süresiz"],
                     ["telemetry (hypertable)", "1 sn satırlar; 7 günden sonra sıkıştırma", "90 gün"],
                     ["telemetry_1m (sürekli toplama)", "Dakikalık ort/maks, kesim/iş mili/açık saniyeleri", "3 yıl"],
                     ["idle_power", "Saatlik rölanti gücü haritası (rulman/yağlama trendi)", "Süresiz"],
                     ["events, raw_windows", "Olaylar (hypertable) ve anomali anındaki ham pencereler", "Süresiz"],
                     ["segments", "Veri madenciliğinin asıl birimi; (cihaz, epoch, seq) tekil", "Süresiz"],
                     ["tool_health", "Aşınma indeksi, override ve süre eğilimleri, RUL ve aralığı", "Süresiz"],
                     ["maintenance_alerts, maintenance_log", "Kural uyarıları (açık/kapalı) ve insan girişi bakım kayıtları", "Süresiz"],
                     ["vision_inspections, vision_defects", "Muayene sonucu, ölçüler, skor, model sürümü, görsel anahtarları, operatör kararı", "Süresiz"]],
                    [0.27, 0.58, 0.15])]
    story += span("server/sql/001_schema.sql", "CREATE TABLE telemetry (", "SELECT add_retention_policy('telemetry'", max_lines=44)
    story += H2("8.4 Ingest servisi")
    story += [P("Paylaşılan abonelik ($share/ingest/…) ile yatay ölçeklenir. Cihaz kimliği konudan alınır — broker ACL'i cihazın "
                "yalnız kendi konusuna yazmasına izin verdiği için bu kimlik sertifikayla doğrulanmıştır. Kayıtsız veya iptal "
                "edilmiş cihazın mesajı reddedilir. Segment geldiğinde makinedeki T numarası için aktif takım örneği bulunur "
                "(yoksa ömrü bilinmeyen bir örnek açılır) ve kümülatif kesim yolu/süresi güncellenir.")]
    story += block("server/ingest/ingest.py", "async def on_segment", max_lines=40)
    story += H2("8.5 HTTP API")
    story += [table([["Uç", "Çağıran", "Ne yapar"],
                     [C("GET /v1/manifests/{sha256}"), "Cihaz (mTLS)", "Yalnız cihazın müşterisine ait (veya genel) manifesti döner"],
                     [C("POST /v1/gcode"), "Cihaz (mTLS)", "FurnAI dışı G-code'dan yaklaşık manifest üretir (≤ 20 MB)"],
                     [C("POST /v1/uploads/presign"), "Cihaz (mTLS)", "Ad/tip/boyut denetimi; müşteri/makine/gün/muayene anahtarıyla 15 dk'lık PUT URL'leri"],
                     [C("POST /v1/jobs"), "FurnAI (Bearer)", "Deterministik motorun manifesti"],
                     [C("GET /v1/machines/{id}/health"), "FurnAI (Bearer)", "Aktif takımlar + son aşınma/RUL, açık uyarılar, son 24 saat kullanım"],
                     [C("POST /v1/machines/{id}/tools/{n}/replace"), "FurnAI (Bearer)", "Eski ömrü nedeniyle kapatır (etiket), yenisini açar, edge tabanını sıfırlar"],
                     [C("POST /v1/vision/{id}/verdict"), "FurnAI (Bearer)", "Operatörün OK/NOK kararı (etiket)"]], [0.36, 0.16, 0.48])]
    story += [P("Bütün FurnAI çağrıları X-Customer-Id ile süzülür; bayi, customers.dealer_id üzerinden müşterisinin makinelerini "
                "görür. Caddy, cihaz uçlarında sertifikasız isteği 401 ile reddeder ve diğer uçlarda X-Client-Subject başlığını "
                "siler; böylece başlık taklit edilemez.")]
    story += block("server/ingest/api.py", "async def replace_tool", max_lines=30)

    # -------- 9 analitik
    story += H1("9. Takım ömrü ve bakım analitiği")
    story += H2("9.1 Hangi belirti neyi gösterir?")
    story += [table([["Belirti", "Fizik", "Ölçü", "Sonuç"],
                     ["Net kesim gücü ↑ (aynı koşul)", "Körelen ağız daha çok kuvvet ister", "J/mm", "Aşınma indeksi"],
                     ["Override ↓, kesim süresi ↑", "Kötü yüzey/yanık nedeniyle yavaşlatma", "override ort., gerçek/beklenen", "Aşınmanın insan tarafındaki izi"],
                     ["Titreşim 1×/2× ↑", "Dengesizlik, salgı, kırık ağız", "harmonik genlik", "Takım/pens/somun sorunu"],
                     ["Ani güç düşüşü", "Kırılma; takım kesmiyor", "uç z-skoru / oran", "Anında olay"],
                     ["Rölanti gücü yavaş ↑", "Rulman sürtünmesi, yağlama", "W @ devir", "İş mili bakımı"],
                     ["HF bant ↑, basıklık ↑", "Rulman hasarı başlangıcı", "5–12 kHz", "Rulman uyarısı"],
                     ["Soğutucu − ortam ΔT ↑", "Fan/filtre tozlanması", "ΔT trendi", "Pano temizliği"],
                     ["Kesim saatleri", "Üretici planı", "sayaç", "Planlı yağlama"]], [0.25, 0.27, 0.22, 0.26])]
    story += H2("9.2 Aşınma indeksi ve kalan ömür")
    story += [P("<b>Yöntem bilerek açıklanabilir ve az veriyle çalışır:</b>")]
    story += bullets([
        "Segmentler koşul kovalarına ayrılır: (malzeme, kalınlık, devir/2000). Farklı koşullardaki J/mm doğrudan karşılaştırılamaz.",
        "Kova başına referans = bu takım örneğinin o kovadaki ilk 5 segmentinin medyanı (taze takım). Kovada 5 segment yoksa "
        "filo referansı kullanılır: aynı (takım tipi, Ø, kova) için bütün takım örneklerinin taze medyanı.",
        "aşınma oranı = J/mm ÷ referans; 5'li hareketli medyan → <b>aşınma indeksi</b> (1,0 = taze).",
        "Son 40 noktada indeks ~ kümülatif kesim yolu (m) için <b>Theil–Sen eğimi</b> (bütün nokta çiftlerinin eğimlerinin medyanı; "
        "aykırı değerlere dayanıklı).",
        "RUL = (eşik − indeks) ÷ eğim; eşik varsayılan 1,35. İkili eğimlerin %25 ve %75 yüzdelikleri kalan ömür aralığını verir.",
        "Override ve gerçek/beklenen süre oranının eğilimleri de raporlanır.",
    ])
    story += block("server/analytics/tool_wear.py", "def analyse", max_lines=48)
    story += [callout("<b>Etiket en değerli veridir.</b> Operatör takımı söktüğünde nedeni (aşınma, kırılma, planlı, bileme) FurnAI'de "
                      f"seçer → {C('tool_instances.removal_reason')}. Birkaç yüz etiketten sonra {C('tool_wear.py --export')} ile "
                      "özellik tablosu üretilir ve LightGBM ile denetimli model kurulur.", "note")]
    story += H2("9.3 Bakım kuralları")
    story += [table([["Kural", "Bileşen", "Mantık (varsayılan)", "Önem"],
                     ["vib_zone_d / vib_growth", "İş mili rulmanı", "Referans devirde günlük medyan hız RMS: ≥ 4,5 mm/s alarm; ≥ 2,8 mm/s veya ilk 14 gün tabanının 1,5 katı uyarı", "alarm / uyarı"],
                     ["hf_band_growth", "İş mili rulmanı", "HF bant tabanın 2 katı", "uyarı"],
                     ["idle_power_<devir>", "İş mili", "Aynı devirde rölanti gücü ilk 24 kayda göre %15 artış", "uyarı"],
                     ["delta_t_growth", "Sürücü soğutması", "Kesimde (soğutucu − ortam) farkı tabana göre +8 °C", "uyarı"],
                     ["over_temperature", "İş mili", "Son 24 saatte iş mili gövdesi ≥ 60 °C", "alarm"],
                     ["cut_hours", "Yağlama", "Son yağlama kaydından bu yana ≥ 40 kesim saati", "bilgi"],
                     ["alarm_rate", "Kontrolcü", "Son hafta alarm sayısı ≥ 3 ve önceki 4 hafta ortalamasının 3 katı", "uyarı"]],
                    [0.2, 0.15, 0.5, 0.15])]
    story += [P(f"Eşikler makine başına {C('machines.maintenance_plan')} ile ezilebilir. Kural artık tetiklenmiyorsa açık uyarı "
                "kendiliğinden kapanır. ISO 20816 sınırları makine sınıfına bağlıdır; varsayılanlar küçük makineler için "
                "başlangıç değeridir ve sahada doğrulanmalıdır.")]

    # -------- 10 vision
    story += H1("10. Vision — kusurlu/hasarlı parça muayenesi", need=90)
    story += [vision_diagram(), P("Şekil 4 — Vision akışı: tetikten karara.", "caption")]
    story += H2("10.1 Ne denetleniyor?")
    story += [table([["Kontrol", "Yöntem", "Beklenen değer"],
                     ["En × boy", "Kenar başına doğru uydurma, köşe kesişimleri, paralaks düzeltmesi", C("QR d=<en>x<boy>x<kal>")],
                     ["Diklik", "Kenar doğruları arası açı", "90° ± 0,3°"],
                     ["Kenar kırığı / çentik", "Kontur noktalarının kenar doğrusundan içeri sapması (mm) ve uzunluğu", "Düz kenar"],
                     ["Delik sayısı (bilgi)", "Koyu dairesel blok; 5/8/15/35 mm", C("QR h=A<n>B<n>E<n>")],
                     ["Kenar bandı", "Üst kamerada sınırlı; yan kamera önerilir", C("QR e=<maske>")],
                     ["Yüzey kusuru", "Anomali modeli (yalnız iyi parçayla eğitilir)", "Model"],
                     ["Dekor", "Renk histogramı ↔ dekor referansı", C("QR c=<dekor>")]], [0.2, 0.5, 0.3])]
    story += [P("Önemli karar: FurnAI her parçanın kimliğini, ölçüsünü, bant maskesini ve delik sayısını QR'da zaten taşıyor. "
                "Vision “bu parça ne olmalıydı?” sorusunu tahmin etmez; QR'dan okur ve yalnız sapmayı ölçer. QR ayrıştırıcı "
                f"({C('partqr.py')}) FurnAI'deki {C('parseQrPayload')} ile birebir aynı anlamdadır.")]
    story += H2("10.2 Optik hesap ve paralaks")
    story += code("mm/piksel = görüş alanı genişliği (mm) / yatay piksel\n"
                  "lens odak (mm) ≈ sensör genişliği (mm) × çalışma mesafesi (mm) / görüş alanı (mm)\n"
                  "IMX296: 1456 px × 3,45 µm = 5,02 mm sensör genişliği", "Formüller")
    story += [table([["Görüş alanı", "IMX296 mm/px", "1 m mesafede lens", "Uygun"],
                     ["400 mm", "0,27", "12,5 mm", "Küçük parça, çekmece elemanı"],
                     ["600 mm", "0,41", "8,4 mm", "Kapak, yan"],
                     ["1000 mm", "0,69", "5 mm", "Yalnız kaba ölçü ve büyük kusur"]], [0.2, 0.2, 0.25, 0.35])]
    story += [callout("<b>Paralaks atlanırsa bütün ölçüler yanlış çıkar.</b> Kalibrasyon bant düzleminde yapılır; parçanın üst yüzü "
                      "kameraya kalınlık kadar yakındır. Ölçülen boyut (H − t) / H ile düzeltilir. 1000 mm mesafede 18 mm plakada "
                      "bu %1,8'lik bir hatadır: 400 mm'lik parçada ≈ 7,3 mm. Kod kalınlığı QR'dan alır.")]
    story += H2("10.3 Işık")
    story += bullets(["Düşük açılı (10–20°) iki karşılıklı LED bar: çizik, ezik ve kenar kırığı gölge verir.",
                      "Difüzörlü üst/kubbe ışık: renk, dekor ve leke.",
                      "İki ayrı kare (düşük açı + yaygın) aynı tetikte art arda çekilebilir.",
                      "Dış ışık kalkanı şarttır; aksi halde gün içi ışık değişimi anomali modelini bozar."])
    story += H2("10.4 Ölçü ve kenar kırığı algoritması")
    story += [P("Kontur, en küçük alanlı dikdörtgenin dört kenarına en yakınlığa göre paylaştırılır. Köşe yarıçapı/pah bölgesi "
                "(varsayılan 8 mm) dışarıda bırakılarak her kenara Huber kayıplı doğru uydurulur; komşu doğruların kesişimi "
                "köşeleri, köşeler arası uzaklık kenar uzunluklarını verir. Her kenar noktasının doğruya göre içe doğru işaretli "
                "uzaklığı hesaplanır; 0,6 mm'den derin ve en az 1 mm süren bölgeler kırıktır (1,5 mm ve üstü NOK).")]
    story += block("vision/furnai_vision/inspect.py", "def measure_edges", max_lines=56)
    story += H2("10.5 Yüzey anomali modeli")
    story += bullets([
        "Görüntü 256×256 karolara bölünür (224 adım); karonun yarısından azı parçaysa atlanır; karo haritalarının maksimumu "
        "birleştirilir ve eğitimden gelen min/maks ile [0, 1]'e normalize edilir.",
        "<b>Hailo arka ucu:</b> tamamen evrişimli EfficientAD (anomalib) sorunsuz derlenir. PatchCore'un kNN bellek bankası "
        "Hailo'da çalışmaz — yalnız omurga Hailo'da, kNN CPU'da yapılabilir.",
        "<b>ONNX arka ucu:</b> CPU'da karo başına ~0,1–0,5 sn; Hailo'ya uymayan modeller için.",
        "Isı haritasındaki bağlı bileşenler mm² alanlı kusurlara dönüşür; skor ≥ 0,75 NOK, 0,5–0,75 REVIEW.",
    ])
    story += [callout("<b>Lisans:</b> Ultralytics YOLO AGPL-3.0'dır; kapalı kaynaklı ticari üründe ticari lisans gerekir. "
                      "anomalib Apache-2.0'dır.")]
    story += H2("10.6 Kanıt, yükleme ve Pico")
    story += [P("NOK/REVIEW olan her muayenede tam kare (JPEG q92), kusur kırpıntıları (PNG), ısı haritası bindirmesi ve meta.json "
                "spool klasörüne yazılır; OK'lerin %1'i yeniden eğitim ve veri kayması için örneklenir. Yükleyici sırayla presigned "
                "URL alır, PUT eder, ardından vision_evidence olayını gönderir. Kota aşılırsa önce yüklenmişler, sonra OK örnekleri "
                "silinir; NOK kanıtı en son gider.")]
    story += block("vision/furnai_vision/evidence.py", "async def upload(self", max_lines=24)
    story += [P("Pico, enkoder sayımıyla parçanın kamera eksenine geldiği anı hesaplar ve uzun parçada her 450 mm'de bir yeni kare "
                "tetikler. Tetik sırası, kamera kareleriyle FIFO eşlenir.")]
    story += block("vision/pico/main.py", "def fire(part)")
    story += H2("10.7 Kalibrasyon ve model yaşam döngüsü")
    story += bullets([
        "ChArUco tahta (A3, 7×5, kare 40 mm): 15–25 kareyle iç parametreler (yeniden izdüşüm hatası ≤ 0,5 px hedef), düz bantta "
        "tek kareyle düzlem homografisi → calibration.npz.",
        "Gölge modu: ilk 2–4 hafta karar hatta bildirilmez, yalnız kaydedilir.",
        "Etiketleme: CVAT veya Label Studio; sınıflar chip, scratch, dent, burn, tearout, edge_band_missing, stain, dimension.",
        "Eğitim GPU sunucuda; ONNX → Hailo Dataflow Compiler (x86 Linux) → .hef; her muayene model_version taşır.",
        "İzleme: operatör kararı ↔ model kararı karışıklık matrisi haftalık; skor dağılımı kayarsa yeniden eğitim.",
    ])

    # -------- 11 güvenlik
    story += H1("11. Güvenlik ve işletme")
    story += [table([["Konu", "Uygulama"],
                     ["Cihaz kimliği", "Anahtar cihazda üretilir (EC P-256), dışarı çıkmaz; CSR sunucu CA'sıyla imzalanır (provision.sh). "
                      "MQTT ve HTTPS aynı sertifika. İptal: CRL + devices.status='revoked'."],
                     ["Ağ ayrımı", "Pi'nin makine tarafı (eth0, OPC UA) ile internet tarafı arasında yönlendirme yok; OPC UA salt okunur kullanıcı."],
                     ["LAN taklidi", "CNC PC → Pi paketleri HMAC imzalı; kaynak IP izin listesi."],
                     ["Komut kanalı", "Yalnız ajanın kendi davranışı için dört komut; makineyi süren komut yok."],
                     ["İşletim sistemi", "Raspberry Pi OS Lite 64-bit, salt okunur kök (overlayfs), veri USB SSD'de, donanım watchdog, chrony, RTC pili."],
                     ["systemd", "Ayrı kullanıcı, ProtectSystem=strict, NoNewPrivileges, yalnız /var/lib/furnai yazılabilir."],
                     ["Güncelleme", "İmzalı paket/konteyner ile OTA; model dosyaları sürümlü."],
                     ["Kişisel veri (KVKK)", "Telemetri kişisel veri içermez; tam dosya yolu gönderilmez; kamera yalnız konveyörü görür."],
                     ["Loglar", "ECS uyumlu JSON; düz print yok (CNC PC ajanı hariç, o da JSON satırı)."]], [0.2, 0.8])]

    # -------- 12 testler
    story += H1("12. Testler ve doğrulama sonuçları")
    story += [P("Donanım gerektirmeyen iki test dosyası yazıldı ve yerelde (Python 3.9, numpy 2.0, pymodbus 3.6.9, OpenCV 4.10) "
                "çalıştırıldı. 12 testin tamamı geçti.")]
    story += [table([["Test", "Neyi doğrular", "Sonuç"],
                     ["test_vibration_features_sine", "100 Hz 1 g sinüs: RMS, hız RMS (11,04 mm/s), 1× genlik, crest", "Geçti"],
                     ["test_segmenter_net_power_and_specific_energy", "800 W rölanti öğrenilir; 60 sn 1800 W, 6000 mm/dk → net 60 kJ, 6000 mm, 10 J/mm", "Geçti"],
                     ["test_segmenter_air_cut_is_not_cutting", "Rölantiye yakın güçte hareket AIR_CUT sayılır", "Geçti"],
                     ["test_second_window", "Ortalama, maksimum ve ayrık son değer", "Geçti"],
                     ["test_tool_baseline_wear_and_break", "3 ardışık z > 4 → aşınma; oran &lt; 0,4 → kırık; sıfırlama", "Geçti"],
                     ["test_manifest_from_gcode", "Takım segmentleri, doğrusal + yay uzunluğu, en derin Z, SHA-256", "Geçti"],
                     ["test_part_qr_matches_furnai_format", "FAI1 QR: ölçü, kenar maskesi, delikler, rota", "Geçti"],
                     ["test_outbox_survives_and_dedupes_keys", "Yeniden açılışta epoch korunur, seq yeniden kullanılmaz", "Geçti"],
                     ["test_modbus_decode_and_blocks", "float32/s16 çözümleme, blok planlama", "Geçti"],
                     ["test_good_part_measures_within_tolerance", "Sentetik 400×300 mm parça + 18 mm paralaks: hata +0,10 / +0,26 mm, OK", "Geçti"],
                     ["test_wrong_size_is_nok", "Parça 402 mm, QR 400 mm → +2,23 mm, NOK", "Geçti"],
                     ["test_edge_chip_detected", "6 × 3 mm çentik → 6,4 mm uzunluk, 3,2 mm derinlik, NOK", "Geçti"]],
                    [0.37, 0.5, 0.13])]
    story += [callout("Bu testler hesaplama mantığını doğrular. Gerçek sürücü, enerji ölçer, OPC UA sunucusu, Mach3/Mach4, MQTT broker, "
                      "TimescaleDB, kamera ve Hailo ile <b>hiçbir uçtan uca deneme yapılmadı</b>. Sentetik görüntü gerçek ışık, "
                      "doku ve lens bozulmasını içermez.", "note")]

    # -------- 13 riskler
    story += H1("13. Sahada doğrulanacak noktalar ve riskler")
    story += [table([["Konu", "Durum", "Ne yapılmalı"],
                     ["V20 register haritası", "Hafızadan, verified: false", "Kılavuz tablosuyla tek tek doğrulama; identity'de firmware okunduğunu görmek"],
                     ["RS-485 master durumu", "Bilinmiyor", "Sürücünün analog mu Modbus mu sürüldüğünü pilot makinede tespit"],
                     ["Mach3 DRO / Mach4 API adları", "Sürüme bağlı", "Mach3 OEM kod listesi ve mcLua belgesiyle doğrulama"],
                     ["SINUMERIK düğüm adları", "Sürüme bağlı", "UaExpert ile göz atma"],
                     ["GS kamera dış tetik", "Kart değişikliği ister", "Güncel Raspberry Pi belgesi; garanti etkisi"],
                     ["Kamera çözünürlüğü", "1,6 MP", "0,2 mm kusur veya 2800 mm parça için 5 MP+ kamera ya da çoklu kare"],
                     ["MinIO imaj sürümü", "Doğrulanmadı", "Yerine yönetilen S3/R2 veya Garage değerlendirilebilir"],
                     ["Uzun parçada birleştirme", "Yok", "Her kare ayrı denetleniyor; parça bazında birleştirme sonraki iş"],
                     ["Bakım eşikleri", "Başlangıç değerleri", "Makine sınıfına göre ayar; ilk aylarda yalnız bilgi seviyesi"],
                     ["Ölçü hassasiyeti", "Sentetikte ≈ 0,26 mm", "Alt piksel kenar iyileştirme; referans parçayla açılış doğrulaması"]],
                    [0.24, 0.24, 0.52])]

    # -------- 14 yol haritası
    story += H1("14. Yol haritası ve FurnAI entegrasyonu")
    story += [table([["Faz", "İş", "Çıkış ölçütü"],
                     ["0", "Pilot makinede envanter: kontrolcü/sürüm, sürücü, RS-485 boş mu, OPC UA lisansı", "Doldurulmuş config.yaml, doğrulanmış register haritası"],
                     ["1", "Edge MVP + ingest + TimescaleDB + Grafana", "7 gün kesintisiz veri, kesintide kayıp yok"],
                     ["2", "FurnAI manifest bağı, takım kütüphanesi eşleme, takım değişim nedeni", "Segmentlerin ≥ %95'i manifestle eşleşir"],
                     ["3", "Aşınma indeksi, bakım kuralları, alarmlar, FurnAI'de makine sağlığı", "İlk 30 etiketli değişimde indeks ↔ neden tutarlılığı"],
                     ["4", "Vision gölge modu 2–4 hafta, etiketleme, eğitim, eşikler", "Kaçırma &lt; %2, yanlış alarm &lt; %5 hedefi"],
                     ["5", "Vision aktif mod, LightGBM RUL, filo karşılaştırması, OTA", "—"]], [0.06, 0.56, 0.38])]
    story += H2("14.1 FurnAI tarafında gerekecek işler (ADR + iş paketi)")
    story += bullets([
        "Dışa aktarılan her .nc için manifest üretimi — saf domain fonksiyonu, gcode-engine olaylarından; golden çıktıya dokunmadan; "
        "sunucuya gönderim platform() portu üzerinden.",
        "Makine sağlığı / takım ömrü / vision kusur ekranı; veri Worker → IoT API (sunucudan sunucuya token).",
        "Takım değişim nedeni ve muayene kararı girişi — modellerin etiket kaynağı.",
        "Abonelikte zaten bulunan vision bayrağının IoT API'de kapı olarak kullanılması.",
        "Yeni Türkçe metinlerin İngilizce çevirileri (i18n kuralı).",
    ])

    # -------- ekler
    story += H1("Ek A. Dosya envanteri")
    story += [table(file_inventory(), [0.14, 0.72, 0.14])]
    story += H1("Ek B. Kurulum komutları")
    story += code("# Sunucu\n"
                  "cd server && cp .env.example .env && docker compose up -d\n"
                  "psql \"$DATABASE_URL\" -f sql/001_schema.sql\n\n"
                  "# Edge (Pi 5)\n"
                  "sudo apt install -y python3-venv python3-picamera2 python3-opencv\n"
                  "python3 -m venv --system-site-packages /opt/furnai/venv\n"
                  "/opt/furnai/venv/bin/pip install -r edge/requirements.txt\n"
                  "sudo deploy/provision.sh edge-0001          # anahtar + CSR + HMAC anahtarı\n"
                  "sudo cp edge/config.example.yaml /etc/furnai/edge.yaml   # düzenle\n"
                  "sudo cp deploy/furnai-edge.service /etc/systemd/system/\n"
                  "sudo systemctl enable --now furnai-edge\n\n"
                  "# CNC PC (Windows)\n"
                  "python cnc_pc_agent.py --mode mach4 --pi 192.168.10.50 --key C:\\furnai\\agent.key\n\n"
                  "# Vision (ayrı Pi 5)\n"
                  "python -m furnai_vision.calibrate intrinsics 'kareler/*.png'\n"
                  "python -m furnai_vision.calibrate plane duz_bant.png --camera-height 1000 --px-per-mm 2.5\n"
                  "sudo cp deploy/furnai-vision.service /etc/systemd/system/ && sudo systemctl enable --now furnai-vision\n\n"
                  "# Analitik (cron / systemd timer)\n"
                  "python server/analytics/tool_wear.py      # her 15 dk\n"
                  "python server/analytics/maintenance.py    # günde birkaç kez\n\n"
                  "# Donanımsız testler\n"
                  "pip install numpy pyyaml pymodbus==3.6.9 opencv-contrib-python-headless\n"
                  "python tests/test_core.py && python tests/test_vision.py", "Komutlar")
    story += H1("Ek C. Edge yapılandırma örneği")
    story += code(read("edge/config.example.yaml"), "edge/config.example.yaml", max_lines=90)

    doc = Doc(OUT)
    doc.multiBuild(story)


if __name__ == "__main__":
    build()
    print("PDF:", OUT)
