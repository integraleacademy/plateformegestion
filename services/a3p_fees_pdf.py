"""Printable mission sheet and expense receipts. Banking details stay separate."""
from contextlib import closing
from functools import lru_cache
from io import BytesIO
from math import isfinite
from pathlib import Path
from textwrap import wrap
from threading import Lock

import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

INK = "#12233B"
MUTED = "#53657A"
LINE = "#CDD8E3"
GOLD = "#F5C568"
_pdf_lock = Lock()  # PDFium calls must not run concurrently in one process.


class InvalidReceipt(ValueError):
    pass


def _receipt_pages(mime, data, remaining):
    """Render the visible PDF pages only, never copy actions or attachments."""
    if mime == "image/jpeg":
        yield data, 1, 1
        return
    with _pdf_lock, pdfium.PdfDocument(data) as document:
        pages = len(document)
        if not pages:
            raise InvalidReceipt("Un justificatif PDF est vide.")
        if pages > remaining:
            raise InvalidReceipt("Trop de pages de justificatifs. Déposez les missions séparément.")
        document.init_forms()
        for index in range(pages):
            with closing(document[index]) as page:
                w, h = page.get_size()
                if not (isfinite(w) and isfinite(h) and min(w, h) > 0):
                    raise InvalidReceipt("Format de page invalide dans un justificatif.")
                # Bound each bitmap independently of the media box or scanner DPI.
                with closing(page.render(scale=1800/max(w, h), draw_annots=True)) as bitmap:
                    buf = BytesIO()
                    bitmap.to_pil().convert("RGB").save(buf, "JPEG", quality=90)
            yield buf.getvalue(), index + 1, pages


@lru_cache(maxsize=1)
def _logo():
    with Image.open(Path(__file__).resolve().parents[1] / "static" / "img" / "logo-integrale.png") as original:
        original.thumbnail((180, 180))
        return ImageReader(original.convert("RGB"))


def sheet(space, claim=None, trips=None, receipts=()):
    from .a3p_fees import frday, amount, km, STATUSES
    dest = BytesIO()
    c = Canvas(dest, pagesize=A4, pageCompression=1)
    c.setTitle("Fiche de remboursement des missions A3P")
    c.setAuthor("Intégrale Academy")
    width, height = A4
    left, right = 32, width - 32

    def rect(x, top, w, h, color, radius=0):
        c.setFillColor(HexColor(color))
        c.roundRect(x, height-top-h, w, h, radius, stroke=0, fill=1)

    def label(x, y, value, size=9, bold=False, color=INK, align="left", limit=None):
        value = str(value).replace("\u202f", " ").replace("\xa0", " ")
        face = "Helvetica-Bold" if bold else "Helvetica"
        if limit and c.stringWidth(value, face, size) > limit:
            size = max(6, size * limit / c.stringWidth(value, face, size))
            if c.stringWidth(value, face, size) > limit:
                while c.stringWidth(value + "...", face, size) > limit:
                    value = value[:-1]
                value += "..."
        c.setFont(face, size)
        c.setFillColor(HexColor(color))
        (c.drawString if align == "left" else c.drawRightString)(x, height-y, value)

    def line(x1, y1, x2, y2):
        c.setLineWidth(.55)
        c.setStrokeColor(HexColor(LINE))
        c.line(x1, height-y1, x2, height-y2)

    def money(value):
        return amount(value) + " €"

    rate = (claim or space)["rate"]
    chunks = [trips[i:i+6] for i in range(0,len(trips),6)] if trips else [[]]
    for page, chunk in enumerate(chunks, 1):
        rect(0,0,width,99,INK)
        rect(0,99,width,3,GOLD)
        c.drawImage(_logo(), left, height-76, 52, 52)
        label(99,32,"INTÉGRALE ACADEMY    /    A3P",9,True,GOLD)
        label(99,57,"Fiche de remboursement",19,True,"#FFFFFF")
        label(99,77,"Déplacements en véhicule personnel dans le cadre des missions A3P",10,False,"#D6E4F6")
        label(right,39,("N° " + claim["id"]) if claim else "À COMPLÉTER",10,True,"#FFFFFF","right")
        label(right,60,STATUSES[claim["status"]] if claim else "Fiche vierge",10,True,GOLD,"right")
        label(left,128,"Session du " + frday(space["start"]) + " au " + frday(space["end"]),11,True)
        label(right,128,money(rate) + " / km   •   Carburant compris",10,True,INK,"right")
        for x, y, w, title, value in [
            (left,153,252,"Conducteur", (claim["firstname"]+" "+claim["lastname"]) if claim else ""),
            (310,153,253,"Immatriculation",claim["plate"] if claim else ""),
            (left,194,327,"Adresse e-mail",claim["email"] if claim else ""),
            (382,194,181,"Date de dépôt",frday(claim["created"]) if claim else ""),
        ]:
            label(x,y,title,8,True,MUTED)
            label(x,y+15,value,10,limit=w-2)
            line(x,y+20,x+w,y+20)
        cols = [left,88,232,316,365,417,467,518,right]
        rect(left,232,right-left,29,INK,4)
        for i,col in enumerate(("Date","Départ et destination","Compteur (km)","Km","Indemnité","Péages","Parking","Total")):
            label(cols[i]+5,250,col,8,True,"#FFFFFF")
        rows = len(chunk) if claim else 7
        pitch = 55 if claim else 47
        for i in range(rows):
            top = 261+i*pitch
            if i%2==0:
                rect(left,top,right-left,pitch,"#F3F6FA")
            if claim:
                t = chunk[i]
                label(left+5,top+17,frday(t["day"]),8)
                for j,part in enumerate(wrap(t["origin"] + " > " + t["destination"], 39)[:6]):
                    label(cols[1]+4,top+10+8*j,part,7.5,limit=136)
                label(cols[2]+5,top+17,"D. " + km(t["departing"]),8)
                label(cols[2]+5,top+31,"R. " + km(t["returning"]),8)
                for j,num in enumerate([km(t["distance"]), amount(t["allowance"]),amount(t["toll"]),
                                        amount(t["parking"]),amount(t["total"])]):
                    label(cols[4+j]-4,top+18,num,8,j==4,INK,"right",cols[4+j]-cols[3+j]-7)
            else:
                label(cols[2]+5,top+15,"D.",8,False,MUTED)
                label(cols[2]+5,top+35,"R.",8,False,MUTED)
            line(left,top+pitch,right,top+pitch)
        for x in cols:
            line(x,261,x,261+pitch*rows)
        top = 261 + rows*pitch + 14
        if page == len(chunks):
            rect(left,top,right-left,43,"#FFF1D1",5)
            if claim:
                label(left+12,top+18,km(claim["distance"])+" km   •   Indemnités "+money(claim["allowance"]),10,True)
                label(left+12,top+33,"Péages "+money(claim["toll"])+"     Parking "+money(claim["parking"]),9)
            else:
                label(left+12,top+26,"Kilométrage total  ................................... km",10,True)
            label(right-12,top+27,"Total   " + (money(claim["total"]) if claim else "........................ €"),14,True,INK,"right")
            top += 65
            if claim:
                label(left,top,"Le conducteur a certifié les trajets et les frais déclarés lors du dépôt en ligne.",9,True)
                pieces = (f"Justificatifs en annexe ({len(receipts)})." if receipts else "Aucun justificatif de frais joint.")
                label(left,top+16,pieces + " " +
                      ("RIB déclaré déjà transmis." if claim["rib_on_file"] else "RIB déposé séparément."),9,False,MUTED)
                if claim.get("reviewed"):
                    label(left,top+38,"Contrôle du " + frday(claim["reviewed"]) + "    " + (
                          "Formateur : " + claim["reviewer"] if claim.get("reviewer") else "Refus enregistré"),10,True,limit=515)
                if claim.get("paid"):
                    label(left,top+56,"Remboursée le " + frday(claim["paid"]) + "    •    " + money(claim["total"]),10,True)
            else:
                label(left,top,"Une fiche par conducteur et par véhicule. Comptez les kilomètres de la mission, retour compris.",9)
                label(left,top+15,"Joignez les justificatifs de péage et de stationnement. Transmettez votre RIB séparément si nécessaire.",9)
                label(left,top+40,"Date et signature du conducteur",9,True)
                label(317,top+40,"Visa du formateur",9,True)
        else:
            label(left,top+10,"Suite des trajets et total général en page suivante.",10,True)
        line(left,788,right,788)
        label(left,808,"Intégrale Sécurité Formations   /   Intégrale Academy",9,True,MUTED)
        label(right,808,f"Fiche   {page} / {len(chunks)}",9,False,MUTED,"right")
        c.showPage()
    # Keep one full page per image or PDF page, in the order shown on each trip.
    remaining, budget = 150, 40 * 1024**2
    numbers = {}
    for item, (position, mime, data) in enumerate(receipts, 1):
        t = trips[position-1]
        numbers[position] = numbers.get(position, 0) + 1
        try:
            for picture, page, pages in _receipt_pages(mime, data, remaining):
                remaining -= 1
                budget -= len(picture)
                if remaining < 0 or budget < 0:
                    raise InvalidReceipt("Les justificatifs sont trop volumineux. Déposez les missions séparément.")
                rect(0,0,width,70,INK)
                rect(0,70,width,3,GOLD)
                label(left,25,"INTÉGRALE ACADEMY    /    MISSIONS A3P",9,True,GOLD)
                label(left,52,f"Trajet {position}   /   Justificatif {numbers[position]}",16,True,"#FFFFFF")
                label(right,25,"N° " + claim["id"],10,True,"#FFFFFF","right")
                label(right,51,frday(t["day"]),10,True,GOLD,"right")
                label(left,96,t["origin"] + "  >  " + t["destination"],10,True,limit=right-left)
                image = ImageReader(BytesIO(picture))
                c.drawImage(image, left, height-772, width-2*left, 658, preserveAspectRatio=True, anchor="c")
                line(left,788,right,788)
                label(left,808,f"Annexe {item} / {len(receipts)}    •    Fiche {claim['id']}",9,True,MUTED)
                label(right,808,f"Page {page} / {pages}",9,False,MUTED,"right")
                c.showPage()
        except InvalidReceipt:
            raise
        except (pdfium.PdfiumError, OSError, ValueError, OverflowError, IndexError) as error:
            raise InvalidReceipt(
                f"Trajet {position} – justificatif {numbers[position]} illisible. Utilisez une photo ou un PDF sans protection."
            ) from error
    c.save()
    return dest.getvalue()
