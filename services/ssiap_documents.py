"""Pièces imprimables du dossier SSIAP. Aucune écriture dans le planning d'origine."""
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageOps, ImageStat
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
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


def letter(services, info, fields, heading=None):
    level = info["level"]
    exam = french(info["exam"], True)
    source = (services.aps_pdf_logo_path(), services.find_center_image("signature", "sign"),
              services.find_center_image("tampon", "cachet", "stamp"))
    if not all(source):
        raise ValueError("Le logo, la signature ou le tampon du centre manque.")
    f = {k: escape(str(v)) for k, v in fields.items()}
    member = f["role"] == "member"
    subject = "Demande de présidence de jury" if member else "Confirmation de la présidence du jury"
    person = f["juror"]
    affiliation = " (" + f["position"] + ")" if f["position"] else ""
    if member:
        request = ("nous sollicitons la désignation d’un représentant du Service départemental "
                   "d’incendie et de secours pour assurer la présidence du jury d’examen.")
        mention = (f"<b>{person}</b>{affiliation} participera à l’examen en qualité de membre du jury SSIAP 3."
                   if person else "L’engagement du membre du jury titulaire du SSIAP 3 figure en annexe.")
    else:
        request = "nous vous demandons de bien vouloir confirmer la présidence du jury d’examen."
        mention = f"Présidence du jury proposée : <b>{person}</b>{affiliation}."
    period = f"du {french(info['start'])} au {french(info['end'])}"
    if info.get("standard") and info["standard"] != info["start"]:
        period += f", dont le module {level} à partir du {french(info['standard'])}"
    period += "."
    for size in (10.5, 10, 9.5, 9):
        stream, c = sheet(f"{subject} – {level}")
        if heading:
            put_image(c, heading, 25, 725, 323, 97)
        else:
            put_image(c, source[0], 54, 735, 65, 65)
            draw(c, 132, 784, "INTÉGRALE SÉCURITÉ FORMATIONS", 10.1, bold=True)
            for i, line in enumerate(("CFA Intégrale Academy", "54 chemin du Carreou", "83480 Puget-sur-Argens",
                                      "04 22 47 07 68  •  ecole@integraleacademy.com")):
                draw(c, 132, 769-i*11, line, 8.7, color=MUTED)
        rule(c, 723, GOLD, 1.5)
        recipient = f["recipient"].splitlines()
        y = 706
        for i, line in enumerate(recipient):
            y = paragraph(c, y, f"<b>{line}</b>" if i < 2 else line, 10, 217, WIDTH-271, gap=0)
        y = min(y-15, 628)
        draw(c, WIDTH-54, y, "Puget-sur-Argens, le " + french(fields["day"]), 10, right=True)
        y = paragraph(c, y-18, f"<b>Objet : {subject} – {level} du {french(info['exam'])}</b>", size+.6, gap=15)
        y = paragraph(c, y, "Madame, Monsieur,", size)
        y = paragraph(c, y, f"Nous organisons une formation au diplôme de service de sécurité incendie "
                      f"et d’assistance à personnes de niveau {level[-1]} ({level}) {period} {request[0].upper() + request[1:]}", size)
        count = int(fields["count"])
        y = paragraph(c, y, f"<b>Examen :</b> {exam} de {fields['time'].replace(':',' h ')} à {fields['until'].replace(':',' h ')}"
                      f"<br/><b>Lieu :</b> {f['venue']}<br/><b>Effectif prévisionnel :</b> {count} candidat{'s' if count > 1 else ''}", size)
        for text in (mention, "Nous mettrons à la disposition du jury les locaux, les équipements, les installations "
                     "techniques et les documents nécessaires aux épreuves théoriques et pratiques.",
                     "Vous trouverez ci-joints le planning détaillé de la formation et la lettre d’engagement de présence.",
                     "Nous vous remercions de bien vouloir nous confirmer la disponibilité du représentant du SDIS.",
                     "Nous vous prions d’agréer, Madame, Monsieur, l’expression de notre considération distinguée."):
            y = paragraph(c, y, text, size, gap=9)
        if y >= 167:
            break
    else:
        raise ValueError("Le courrier dépasse une page. Raccourcissez le destinataire, le lieu ou la fonction du juré.")
    y = min(y-23, 232)
    draw(c, 54, y, "Clément VAILLANT", 10.3, bold=True)
    draw(c, 54, y-14, "Directeur général • CFA Intégrale Academy – Intégrale Sécurité Formations", 9.5)
    put_image(c, source[2], 54, y-79, 156, 55)
    put_image(c, source[1], 222, y-79, 102, 55)
    rule(c, 58)
    draw(c, 54, 44, "CFA Intégrale Academy – Intégrale Sécurité Formations   •   54 chemin du Carreou   •   83480 Puget-sur-Argens", 8.1, bold=True)
    draw(c, 54, 31, "SIRET 840 899 884 00026   •   Déclaration d’activité n° 93830600283 auprès du préfet de la région Sud", 8.1, color=MUTED)
    c.save()
    return stream.getvalue()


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


def planning(raw, trainer, signature=None, *, generated=False, full_signature=None):
    pdf = read_pdf(raw)
    writer = PdfWriter()
    for i, source in enumerate(pdf.pages):
        # Le modèle interne réserve la bande au-dessus des mentions légales.
        # Réserver une marge distincte sur les plannings issus d'un autre modèle.
        page = add_a4(writer, source, footer=0 if generated else 58)
        stream, c = sheet("Visa du formateur")
        last = i == len(pdf.pages)-1
        label = "Visa du formateur" if last else "Paraphe du formateur"
        y = 51 if generated else 14
        draw(c, WIDTH-304, y+20, label, 7.7, bold=True, color=MUTED)
        paragraph(c, y+17, escape(trainer), 7.5, 150, WIDTH-304, gap=0)
        mark = full_signature if last and full_signature else signature
        if mark:
            put_image(c, mark, WIDTH-138, y, 97, 37)
        else:
            c.setStrokeColor(LINE)
            c.line(WIDTH-138, y, WIDTH-38, y)
        c.save()
        page.merge_page(PdfReader(stream).pages[0])
    return finish(writer, "Planning détaillé – " + trainer)


def combine(docs, title):
    writer = PdfWriter()
    for label, raw in docs:
        pdf = read_pdf(raw)
        start = len(writer.pages)
        for source in pdf.pages:
            add_a4(writer, source)
        writer.add_outline_item(label, start)
    return finish(writer, title)
