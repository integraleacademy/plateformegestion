"""Pièces imprimables du dossier SSIAP. Aucune écriture dans le planning d'origine."""
from datetime import date
from functools import lru_cache
from pathlib import Path
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageOps, ImageStat
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

WIDTH, HEIGHT = A4
INK = colors.HexColor("#1a2934")
MUTED = colors.HexColor("#445662")
GOLD = colors.HexColor("#dca13a")
LINE = colors.HexColor("#d2dbe0")
MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
DAYS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()


def french(iso, weekday=False):
    d = date.fromisoformat(iso)
    prefix = DAYS[d.weekday()] + " " if weekday else ""
    return f"{prefix}{'1er' if d.day == 1 else d.day} {MONTHS[d.month-1]} {d.year}"


def validated_image(raw):
    """Limit input size, strip metadata and accept only bitmap artwork."""
    try:
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG"]) as img:
            if img.width * img.height > 8_000_000 or min(img.size) < 10:
                raise ValueError
            rgba = ImageOps.exif_transpose(img).convert("RGBA")
            page = Image.new("RGB", rgba.size, "white")
            page.paste(rgba, mask=rgba.getchannel("A"))
            if ImageStat.Stat(page.convert("L")).stddev[0] < 2:
                raise ValueError
            page.thumbnail((2200, 1300), Image.Resampling.LANCZOS)
            stream = BytesIO()
            page.save(stream, format="PNG")
            return stream.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("Image vide ou illisible. Utilisez un PNG ou JPEG de moins de 3 Mo.") from exc


def draw(c, x, y, value, size=10, *, bold=False, right=False, color=INK):
    c.setFillColor(color)
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    (c.drawRightString if right else c.drawString)(x, y, value)


def paragraph(c, y, html, size=10.4, width=WIDTH-108, x=54, gap=10):
    p = Paragraph(html, ParagraphStyle("letter", fontName="Helvetica", fontSize=size,
                                      leading=size*1.29, textColor=INK))
    _, h = p.wrap(width, HEIGHT)
    p.drawOn(c, x, y-h)
    return y-h-gap


def rule(c, y, color=LINE, weight=0.7):
    c.setStrokeColor(color)
    c.setLineWidth(weight)
    c.line(54, y, WIDTH-54, y)


def sheet(title):
    stream = BytesIO()
    c = Canvas(stream, pagesize=A4)
    c.setTitle(title)
    c.setAuthor("Intégrale Academy")
    return stream, c


def put_image(c, img, x, y, width, height):
    c.drawImage(img, x, y, width=width, height=height, preserveAspectRatio=True,
                mask="auto", anchor="c")


def engagement(info, fields, signature=None, heading=None, footer=None):
    stream, c = sheet("Engagement de présence – " + info["level"])
    name = escape(fields["juror"]) or "........................................................................"
    position = ", " + escape(fields["position"]) if fields["position"] else ""
    role = "membre du jury titulaire du SSIAP 3" if fields["role"] == "member" else "président du jury"
    if heading:
        put_image(c, heading, 54, 728, WIDTH-108, 80)
    else:
        draw(c, 54, 773, "JURY D’EXAMEN", 10, bold=True, color=MUTED)
        draw(c, WIDTH-54, 773, info["level"], 11, bold=True, right=True)
        rule(c, 755, GOLD, 1.6)
    draw(c, 54, 687, "Engagement de présence", 23, bold=True)
    y = paragraph(c, 633, f"Je soussigné, <b>{name}</b>{position}, atteste être disponible pour participer "
                  f"à l’examen <b>{info['level']}</b> en qualité de <b>{role}</b>.", 12, gap=27)
    y = paragraph(c, y, f"<b>Date :</b> {french(info['exam'], True)}<br/>"
                  f"<b>Horaires :</b> de {fields['time'].replace(':',' h ')} à {fields['until'].replace(':',' h ')}<br/>"
                  f"<b>Lieu :</b> {escape(fields['venue'])}", 11.5, gap=26)
    y = paragraph(c, y, "Fait pour servir et valoir ce que de droit.", 11.5, gap=34)
    if y < 298:
        raise ValueError("Raccourcissez le nom, la fonction ou le lieu de l’examen.")
    y = min(y, 370)
    draw(c, 54, y, "Fait à " + fields["city"] + ", le " + french(fields["signed_on"]), 11)
    y = paragraph(c, y-44, f"<b>{name}</b>", 11, 236, WIDTH-290, gap=9)
    if not signature:
        draw(c, WIDTH-290, y-6, "Signature et cachet éventuel", 9, color=MUTED)
    if signature:
        put_image(c, signature, WIDTH-287, y-119, 195, 100)
    if footer:
        put_image(c, footer, 54, 32, WIDTH-108, 43)
    else:
        rule(c, 62)
        draw(c, 54, 43, "Intégrale Academy   •   " + info["level"] + "   •   Examen du " + french(info["exam"]), 9, color=MUTED)
    c.save()
    return stream.getvalue()


def read_pdf(raw, *, limit=80):
    try:
        if not raw.startswith(b"%PDF-") or len(raw) > 15 * 1024 * 1024:
            raise ValueError
        pdf = PdfReader(BytesIO(raw))
        if pdf.is_encrypted or not 1 <= len(pdf.pages) <= limit:
            raise ValueError
        for page in pdf.pages:
            if not all(50 < float(v) < 4000 for v in (page.cropbox.width, page.cropbox.height)):
                raise ValueError
        return pdf
    except Exception as exc:
        raise ValueError(f"PDF illisible, protégé ou trop volumineux. Maximum {limit} pages et 15 Mo par pièce.") from exc


def finish(writer, title):
    stream = BytesIO()
    writer.add_metadata({"/Title": title, "/Author": "Intégrale Academy"})
    writer.write(stream)
    return stream.getvalue()


def add_a4(writer, source, footer=0):
    """Importer uniquement la page imprimable, sans annotations, scripts ou actions."""
    page = writer.add_blank_page(width=WIDTH, height=HEIGHT)
    if source.rotation:
        source.transfer_rotation_to_content()
    rect = source.cropbox
    w, h = float(rect.width), float(rect.height)
    scale = min(WIDTH/w, (HEIGHT-footer)/h)
    t = Transformation().translate(-float(rect.left), -float(rect.bottom)).scale(scale)
    t = t.translate((WIDTH-w*scale)/2, footer+(HEIGHT-footer-h*scale)/2)
    for k in ("/Annots", "/AA"):
        source.pop(k, None)
    page.merge_transformed_page(source, t, expand=False)
    return page


@lru_cache(maxsize=1)
def register_fonts():
    folder = Path(__file__).with_name("ssiap_fonts")
    for name in ("Texte", "Gras", "Titre", "Italique", "Paraphe"):
        pdfmetrics.registerFont(TTFont("IA" + name, str(folder / (name + ".ttf"))))
    pdfmetrics.registerFontFamily("IATexte", normal="IATexte", bold="IAGras")


def initials(trainer):
    words = [word[0].upper() for word in trainer.split() if word[0].isalpha()]
    return "".join(words if len(words) < 3 else (words[0], words[-1]))


def final_signature_y(source):
    # Le récapitulatif interne a une hauteur variable. Se placer après les
    # mentions légales et au-dessus du pied de page, qui occupe 44 points.
    positions = []

    def collect(text, cm, tm, font, size):
        if text.strip() and tm[5] > 44:
            positions.append(tm[5])

    source.extract_text(visitor_text=collect)
    return min(310, min(positions, default=0) - 109)


def planning(raw, trainer, *, generated=False, full_signature=None):
    pdf = read_pdf(raw)
    writer = PdfWriter()
    register_fonts()
    for i, source in enumerate(pdf.pages):
        last = i == len(pdf.pages)-1
        stream, c = sheet("Signature du formateur" if last else "Paraphe du formateur")
        if last:
            y = final_signature_y(source) if generated else 0
            # Pour un PDF importé ou une synthèse dense, réserver une bande
            # séparée plutôt que de couvrir la fin du document.
            footer = 0 if y >= 52 else 112
            if footer:
                y = 20
            c.setStrokeColor(LINE)
            c.roundRect(36, y, WIDTH-72, 81, 6, stroke=1, fill=0)
            draw(c, 48, y+56, "Signature du formateur", 9.5, bold=True)
            paragraph(c, y+47, escape(trainer), 10, 290, 48, gap=0)
            if full_signature:
                put_image(c, full_signature, WIDTH-222, y+6, 164, 69)
        else:
            footer = 0 if generated else 62
            y = 52 if generated else 15
            draw(c, WIDTH-240, y+20, "Paraphe du formateur", 7.7, bold=True, color=MUTED)
            paragraph(c, y+17, escape(trainer), 7.5, 135, WIDTH-240, gap=0)
            if full_signature:
                c.saveState()
                c.translate(WIDTH-74, y+6)
                c.rotate(7)
                c.setFont("IAParaphe", 30)
                c.setFillColor(colors.HexColor("#18376d"))
                c.drawCentredString(0, 0, initials(trainer))
                c.restoreState()
            else:
                c.setStrokeColor(LINE)
                c.line(WIDTH-100, y, WIDTH-38, y)
        page = add_a4(writer, source, footer=footer)
        c.save()
        page.merge_page(PdfReader(stream).pages[0])
    return finish(writer, "Planning détaillé – " + trainer)


def combine(docs, title, cover):
    writer = PdfWriter()
    sections = [(label, read_pdf(raw)) for label, raw in docs]
    index, start = [], 2
    for label, pdf in sections:
        end = start + len(pdf.pages) - 1
        index.append((label, start, end))
        start = end + 1
    sections.insert(0, ("Couverture", read_pdf(cover(index))))
    for label, pdf in sections:
        start = len(writer.pages)
        for source in pdf.pages:
            add_a4(writer, source)
        writer.add_outline_item(label, start)
    return finish(writer, title)
