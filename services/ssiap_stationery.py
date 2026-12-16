"""Couverture et courrier des dossiers d'examen SSIAP."""
from datetime import date
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from services.session_location import DEFAULT_TRAINING_LOCATION
from services.ssiap_documents import HEIGHT, WIDTH, french, put_image, register_fonts, sheet

LEFT, RIGHT = 46, WIDTH - 46
SPAN = RIGHT - LEFT
NAVY = colors.HexColor("#16253f")
GREY = colors.HexColor("#485e79")
TEAL = colors.HexColor("#007d6c")
SEA = colors.HexColor("#ebf5f2")
HAIR = colors.HexColor("#cfdde5")
WHITE = colors.white
BODY, BOLD, TITLE, ITALIC = "IATexte", "IAGras", "IATitre", "IAItalique"


def period(start, end):
    d1, d2 = date.fromisoformat(start), date.fromisoformat(end)
    if d1 == d2:
        return "le " + french(start)
    first = french(start)
    if d1.year == d2.year:
        first = first.rsplit(" ", 1)[0]
        if d1.month == d2.month:
            first = first.split()[0]
    return f"du {first} au {french(end)}"


def venue(fields):
    if fields["venue"] == DEFAULT_TRAINING_LOCATION:
        return "Intégrale Sécurité Formations, 54 chemin du Carreou, 83480 Puget-sur-Argens"
    return fields["venue"]


def text(c, x, y, value, font=BODY, size=11, color=NAVY, *, right=False, tracking=0):
    c.setFillColor(color)
    if right:
        x -= c.stringWidth(value, font, size) + max(0, len(value)-1)*tracking
    line = c.beginText(x, y)
    line.setFont(font, size)
    line.setCharSpace(tracking)
    line.textOut(value)
    line.setCharSpace(0)
    c.drawText(line)


def box(c, x, y, w, h, color):
    c.setFillColor(color)
    c.rect(x, y, w, h, fill=1, stroke=0)


def para(c, y, value, size, *, x=LEFT, width=SPAN, leading=1.28, justify=False):
    style = ParagraphStyle("corps", fontName=BODY, fontSize=size, leading=size*leading,
                           textColor=NAVY, alignment=TA_JUSTIFY if justify else TA_LEFT)
    p = Paragraph(value, style)
    _, h = p.wrap(width, HEIGHT)
    p.drawOn(c, x, y-h)
    return y-h


def masthead(c, services, header):
    if header:
        w, h = header.getSize()
        if 6.9 <= w/h <= 7.7:
            put_image(c, header, 0, HEIGHT-81, WIDTH, 81)
            return
    # Ancien modèle de faible largeur et centres sans bandeau configuré.
    box(c, 0, HEIGHT-81, WIDTH, 81, colors.HexColor("#eff2f7"))
    palette = ("118fb8", "098b79", "7063aa", "dc5d55", "ad722b", "187c8d", "416ab6")
    for n, shade in enumerate(palette):
        box(c, n*WIDTH/7, HEIGHT-5, WIDTH/7+.1, 5, colors.HexColor("#"+shade))
    put_image(c, services.aps_pdf_logo_path(), LEFT, HEIGHT-64, 42, 42)
    text(c, 101, HEIGHT-40, "INTÉGRALE ACADEMY", BOLD, 13)
    text(c, 101, HEIGHT-54, "Intégrale Sécurité Formations", BODY, 10.5, GREY)
    text(c, 101, HEIGHT-67, "54 chemin du Carreou · 83480 Puget-sur-Argens · 04 22 47 07 68", BODY, 8, GREY)
    box(c, RIGHT-132, HEIGHT-66, 132, 45, WHITE)
    box(c, RIGHT-132, HEIGHT-23, 132, 2.5, TEAL)
    text(c, RIGHT-108, HEIGHT-45, "CENTRE CÔTE D’AZUR", BOLD, 7.5, TEAL, tracking=.55)
    text(c, RIGHT-108, HEIGHT-59, "Puget-sur-Argens", BOLD, 11)


def footer(c, right):
    box(c, LEFT, 42, SPAN, .65, HAIR)
    text(c, LEFT, 26, "Intégrale Sécurité Formations", BOLD, 8, GREY)
    text(c, LEFT + c.stringWidth("Intégrale Sécurité Formations", BOLD, 8) + 6, 26, "·   SIRET 840 899 884 00026   ·   Agrément SSIAP n° 8323", BODY, 8, GREY)
    text(c, RIGHT, 26, right, BOLD, 8.5, right=True)


def member_description(fields):
    name = fields["juror"].replace("'", "’")
    if not name:
        return "L’engagement du membre du jury titulaire du SSIAP 3 figure en annexe."
    if "’" in name:
        prefix, suffix = name.rsplit("’", 1)
        if suffix.isupper():
            name = prefix + "’" + suffix.capitalize()
    position = fields["position"]
    if " à " in position and "SSIAP 3" in position:
        company = escape(position.split(" à ", 1)[1])
        return (f"Monsieur {escape(name)}, titulaire de la qualification SSIAP 3 et exerçant au sein "
                f"de {company}, participera au jury d’examen en qualité de membre SSIAP 3.")
    job = f", {escape(position)}," if position else ""
    return f"{escape(name)}{job} participera au jury d’examen en qualité de membre SSIAP 3."


def letter_body(info, fields):
    level = info["level"]
    dates = period(info["start"], info["end"])
    time = fields["time"].replace(":", "h")
    count = int(fields["count"])
    opening = ("Dans le cadre de l’organisation d’une session de formation au diplôme de Service de sécurité "
               f"incendie et d’assistance à personnes de niveau {level[-1]} – {level} organisée {dates}, ")
    if fields["role"] == "member":
        opening += ("nous sollicitons la désignation d’un représentant du Service départemental d’incendie "
                    "et de secours afin d’assurer la présidence du jury d’examen.")
        mention = member_description(fields)
        confirmation = ("Nous vous remercions de bien vouloir nous confirmer la disponibilité et la désignation "
                        "du représentant du SDIS qui assurera la présidence de ce jury.")
        signatory = "du membre de jury"
    else:
        opening += "nous vous demandons de bien vouloir confirmer la présidence du jury d’examen."
        mention = f"Présidence du jury proposée : {escape(fields['juror'])}."
        confirmation = "Nous vous remercions de bien vouloir nous confirmer la disponibilité du président du jury."
        signatory = "du président de jury"
    return (
        "<b>Madame, Monsieur,</b>",
        opening,
        "L’examen est programmé selon les modalités suivantes :",
        (f"<b>Date :</b> {french(info['exam'], True).capitalize()} à {time}<br/>"
         f"<b>Lieu :</b> {escape(venue(fields))}<br/>"
         f"<b>Nombre prévisionnel de candidats :</b> {count} candidat{'s' if count > 1 else ''}"),
        mention,
        ("Notre établissement mettra à la disposition du jury l’ensemble des locaux, équipements, installations "
         "techniques et documents nécessaires au bon déroulement des épreuves théoriques et pratiques, "
         "conformément à la réglementation applicable aux formations SSIAP."),
        confirmation,
        (f"Nous vous prions de bien vouloir trouver en pièces-jointes : l’attestation d’engagement {signatory}, "
         "le planning de formation détaillé paraphé par le formateur et signé et tamponné par le centre "
         "de formation ainsi que les documents du formateur figurant sur l’arrêté préfectoral."),
        ("Dans l’attente de votre retour, nous vous prions d’agréer, Monsieur le Directeur départemental, "
         "l’expression de notre considération distinguée."),
    )


def exam_box(c, y, value, size):
    p = Paragraph(value, ParagraphStyle("examen", fontName=BODY, fontSize=size, leading=1.32*size, textColor=NAVY))
    _, h = p.wrap(SPAN-23, HEIGHT)
    bottom = y - h - 15
    box(c, LEFT, bottom, SPAN, y-bottom, SEA)
    box(c, LEFT, bottom, 2.5, y-bottom, TEAL)
    p.drawOn(c, LEFT+12, bottom+8)
    return bottom


def letter(services, info, fields, heading=None):
    register_fonts()
    level = info["level"]
    exam = french(info["exam"])
    subject = ("Demande de présidence de jury" if fields["role"] == "member"
               else "Confirmation de la présidence du jury")
    stamp = services.find_center_image("tampon", "cachet", "stamp")
    signature = services.find_center_image("signature", "sign")
    if not stamp or not signature or not services.aps_pdf_logo_path():
        raise ValueError("Le logo, la signature ou le tampon du centre manque.")
    content = letter_body(info, fields)
    # Conserver le texte intégral, y compris si le destinataire occupe six lignes.
    for size, gap in ((11.6, 8.5), (11.4, 7.5), (11.2, 7), (11, 6), (10.7, 5.5), (10.4, 5), (10, 4), (9.5, 4)):
        stream, c = sheet(f"{subject} {level} {exam}")
        masthead(c, services, heading)
        text(c, LEFT, 735, "RÉFÉRENCE DU DOSSIER", BOLD, 8.1, TEAL, tracking=.8)
        text(c, LEFT, 720, f"{level}  ·  " + date.fromisoformat(info["exam"]).strftime("%d/%m/%Y"), BOLD, 11.1)
        text(c, LEFT, 706, "Agrément SSIAP 8323", BOLD, 10.8)
        text(c, LEFT, 689, "Contact", BODY, 9.6, GREY)
        text(c, LEFT, 676, "04 22 47 07 68", BOLD, 10.6)
        y = 745
        for n, line in enumerate(fields["recipient"].splitlines()):
            value = escape(line)
            y = para(c, y, f"<b>{value}</b>" if n == 0 else value, 11.5 if n == 0 else 10.4,
                     x=317, width=RIGHT-317, leading=1.24)
        y = min(655, y-18)
        text(c, RIGHT, y, "Puget sur Argens, le " + french(fields["day"], True) + ",", BODY, 10.5, GREY, right=True)
        text(c, LEFT, y-17, "Objet :", BOLD, 10, TEAL, tracking=.5)
        text(c, LEFT, y-42, f"{subject} {level}", TITLE, 21.5)
        text(c, LEFT, y-62, exam, ITALIC, 16, TEAL)
        y -= 78
        for n, value in enumerate(content):
            if n == 3:
                y = exam_box(c, y, value, size) - gap
            else:
                y = para(c, y, value, size, justify=n not in (0, 2)) - gap
        if y >= 117:
            break
    else:
        raise ValueError("Le courrier dépasse une page. Raccourcissez le destinataire, le lieu ou la fonction du juré.")
    y = min(y-19, 122)
    text(c, LEFT, y, "Monsieur Clément VAILLANT", BOLD, 11.5)
    text(c, LEFT, y-14, "Directeur général CFA Intégrale Academy – Intégrale Sécurité Formations", BODY, 9.9)
    text(c, LEFT, y-28, "04 22 47 07 68 - ecole@integraleacademy.com", BODY, 9.9, GREY)
    put_image(c, stamp, RIGHT-189, y-40, 119, 49)
    put_image(c, signature, RIGHT-72, y-43, 74, 52)
    footer(c, f"{level}   /   {exam}")
    c.save()
    return stream.getvalue()


def cover_art(c, bottom, top):
    """Motif de flammes en tracés vectoriels, limité à la droite du bandeau."""
    c.saveState()
    clip = c.beginPath()
    clip.rect(0, bottom, WIDTH, top-bottom)
    c.clipPath(clip, stroke=0)
    box(c, 0, bottom, WIDTH, top-bottom, NAVY)
    c.translate(WIDTH, bottom)
    for i in range(25):
        t = i / 24
        path = c.beginPath()
        path.moveTo(-182 + 184*t, -36)
        path.curveTo(-233 + 60*t, 120, -38 + 110*t, 142, -88 + 75*t, 315)
        path.curveTo(-19 + 79*t, 251, -22 + 41*t, 174, 72, 136)
        c.setStrokeColor(colors.Color(.10+.06*t, .28+.33*t, .35+.22*t))
        c.setLineWidth(.9)
        c.drawPath(path)
    c.setLineWidth(1.3)
    c.setStrokeColor(colors.HexColor("#d6b273"))
    c.bezier(-144, -20, -262, 145, -45, 205, -92, 317)
    c.bezier(-29, -26, -76, 80, 52, 124, 7, 247)
    c.restoreState()


def cover(services, info, fields, heading, index):
    register_fonts()
    level = info["level"]
    exam = french(info["exam"], True).capitalize()
    stream, c = sheet(f"Dossier préfecture – {level} – {exam}")
    masthead(c, services, heading)
    cover_art(c, 489, HEIGHT-81)
    text(c, LEFT, 705, "DOSSIER PRÉFECTURE", BOLD, 10.5, colors.HexColor("#91dbce"), tracking=2.3)
    text(c, LEFT-3, 612, level, TITLE, 76, WHITE)
    title = ("Demande de présidence de jury" if fields["role"] == "member"
             else "Confirmation de la présidence du jury")
    text(c, LEFT, 568, title, ITALIC, 21 if fields["role"] == "member" else 18.5, WHITE)
    box(c, LEFT, 532, 54, 2.4, colors.HexColor("#ddb873"))

    time = fields["time"].replace(":", "h")
    text(c, LEFT, 449, "EXAMEN", BOLD, 9.5, TEAL, tracking=1.3)
    text(c, LEFT, 419, f"{exam} à {time}", TITLE, 21.5)
    y = para(c, 405, escape(venue(fields)), 12, leading=1.2)
    y = min(y-28, 352)
    text(c, LEFT, y, "FORMATION", BOLD, 9.3, TEAL, tracking=1.1)
    text(c, LEFT, y-20, period(info["start"], info["end"]).capitalize(), BOLD, 13.8)
    text(c, 357, y, "EFFECTIF PRÉVISIONNEL", BOLD, 9.3, TEAL, tracking=1.1)
    count = int(fields["count"])
    text(c, 357, y-20, f"{count} candidat{'s' if count > 1 else ''}", BOLD, 13.8)
    text(c, LEFT, 250, "Pièces du dossier", TITLE, 17)
    box(c, LEFT, 234, SPAN, 1, TEAL)
    for i, (label, start, end) in enumerate(index):
        y = 206 - i*41
        text(c, LEFT, y, f"{i+1:02d}", ITALIC, 14, TEAL)
        text(c, LEFT+39, y, label, BOLD, 12.5)
        pages = f"p. {start}" if start == end else f"p. {start} à {end}"
        text(c, RIGHT, y, pages, BODY, 11, GREY, right=True)
        box(c, LEFT, y-13, SPAN, .65, HAIR)
    text(c, LEFT, 64, "04 22 47 07 68   ·   ecole@integraleacademy.com", BODY, 10.4, GREY)
    footer(c, f"1 / {index[-1][2]}")
    c.save()
    return stream.getvalue()
