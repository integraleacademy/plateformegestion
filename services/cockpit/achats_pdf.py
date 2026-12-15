"""Extraction locale des factures. Une pièce ambiguë reste en contrôle humain."""
import datetime as dt
import os
import re
import subprocess
import sys
import unicodedata

MAX_PDF = 5 * 1024 * 1024
_COMPANIES = {
    'ISF': r'integrale securite formations?',
    'ISP': r'integrale securite privee',
    'AGENCE': r'agence integrale',
    'GROUP': r'integrale group',
    'SCI': r'integrale developpement',
}
_BUYER = re.compile(
    r"^(?:adresse de facturation|adresse de facture|facturation|facture[e]? a|"
    r"destinataire|client(?:e)?|acheteur|bill(?:ed)? to|raison sociale du client)\b"
    r"(?:\s*(?:[:\-]\s*|$)|\s+)(.*)$"
)
_SELLER = re.compile(r"^(?:fournisseur|emetteur|vendeur|supplier|vendor|emis[e]? par)\s*:?\s*(.*)$")
_LEGAL = r"(?:sas(?:u)?|sarl|eurl|sa|sci|snc|selarl|ltd|inc|gmbh)"
_TITLE = r"(?:facture|invoice)"
_NUMBER = r"(?:n(?:[°ºo.]|umero)?\.?|number|#)"
_ID = re.compile(
    rf"^(?:{_NUMBER}\s+(?:de\s+)?(?:la\s+)?{_TITLE}|{_TITLE}\s*(?:{_NUMBER})?)"
    r"\s*[:#-]?\s*([a-z0-9][a-z0-9./_-]{2,49})(?=\s|$)"
)
_MONTHS = 'janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre'.split()
_DATE = re.compile(
    r"\b(?:\d{4}[./-]\d{1,2}[./-]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}|"
    rf"\d{{1,2}}(?:er)? (?:{'|'.join(_MONTHS)}) \d{{4}})\b"
)
_ISSUED = re.compile(
    r"^(?:date(?: de (?:la )?facture| facture| de facturation| d[' ]emission)?|"
    r"invoice date|emise? le|facture du|facture (?:n\S* )?\S+ du)\s*:?\s*$"
)
_NON_INVOICE = re.compile(
    r"^(?:cgv|conditions generales|devis|(?:facture )?pro[ -]?forma|(?:(?:facture|note) (?:d[' ])?)?avoir|"
    r"note de credit|credit note|bon de (?:commande|livraison|retrait)|confirmation de commande|"
    r"releve de compte|echeancier|duplicata de devis|mandat sepa|convention de formation)\b"
)
_MONEY = re.compile(
    r"^(?:[:=]\s*)?(?:(?:eur(?:os?)?|€)\s*)?"
    r"([0-9]{1,9}|[0-9]{1,3}(?:[ .][0-9]{3}){1,2})[,.]([0-9]{2})"
    r"(?:\s*(?:eur(?:os?)?|€))?$"
)
_AMOUNTS = {
    'gross': r"(?:total|montant(?: total)?|net a payer|total a payer)\s*t\.?\s*t\.?\s*c\.?",
    'payable': r"(?:montant (?:total )?a payer|net a payer|total a payer|total due)",
    'vat': r"(?:(?:dont|total|montant(?: total)?)(?: de la)? )?t\.?\s*v\.?\s*a\.?",
    'net': r"(?:total|montant(?: total)?)\s*h\.?\s*t\.?",
}


def _fold(text):
    s = unicodedata.normalize("NFKD", text).casefold().replace("’", "'")
    return ' '.join(''.join(c for c in s if not unicodedata.combining(c)).split())


def _words(text):
    return ' '.join(re.findall(r"[a-z0-9]+", _fold(text)))


def _companies(text):
    s = _words(text)
    return {k for k, pattern in _COMPANIES.items() if re.search(rf'\b{pattern}\b', s)}


def _billed_companies(text):
    # Une adresse « chez ... » ou le nom du payeur ne suffit pas à désigner l'acheteur.
    s = _words(text)
    return {k for k, pattern in _COMPANIES.items()
            if re.fullmatch(rf'(?:{_LEGAL} )?{pattern}(?: {_LEGAL})?', s)}


def _result(kind='review', reason=''):
    return dict(supplier='', number='', day='', cents=0, vat=None, company='',
                kind=kind, reason=reason, currency='')


def _read(data):
    # This subprocess has no inherited application variables or open connections.
    import io
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (192 << 20, 192 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 12:
        raise ValueError
    root = reader.trailer['/Root']
    names = root['/Names'] if '/Names' in root else {}
    if '/AA' in root or '/JavaScript' in names:
        raise ValueError
    text = []
    for page in reader.pages:
        chunk = page.extract_text() or ''
        if len(chunk) > 40000 or '/AA' in page:
            raise ValueError
        text.append(chunk)
    return '\n'.join(text).encode('utf-8')


def parse_pdf(data: bytes, filename: str) -> dict:
    """Aucune écriture du fichier sur disque, aucun renvoi du texte brut."""
    name = _words(os.path.basename(filename or ''))
    if _NON_INVOICE.match(name) or re.search(r'\b(?:cgv|conditions generales)\b', name):
        return _result('ignore', 'Document annexe ou commercial')
    if not data or len(data) > MAX_PDF or not data.startswith(b'%PDF-'):
        return _result('ignore', 'Format non PDF ou taille supérieure à 5 Mio')
    try:
        run = subprocess.run(
            [sys.executable, "-I", "-B", os.path.abspath(__file__)],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={}, timeout=6, check=True,
        )
        return _parse_text(run.stdout.decode('utf-8'))
    except (OSError, ValueError, subprocess.SubprocessError):
        return _result(reason='PDF illisible, protégé ou trop complexe')


def _iso(value):
    try:
        if ' ' in value:
            day, month, year = value.split()
            return dt.date(int(year), _MONTHS.index(month) + 1, int(day.removesuffix('er'))).isoformat()
        parts = re.split(r'[./-]', value)
        if len(parts[0]) != 4:
            parts.reverse()
        return dt.date(*map(int, parts)).isoformat()
    except (TypeError, ValueError):
        return ''


def _amounts(lines):
    amounts = {key: set() for key in _AMOUNTS}
    for index, line in enumerate(lines):
        for key, label in _AMOUNTS.items():
            match = re.match(rf'^{label}(?![a-z])\s*:?\s*', line)
            if not match:
                continue
            rest = line[match.end():] or (lines[index+1] if index+1 < len(lines) else '')
            amount = _MONEY.fullmatch(rest)
            if amount:
                whole, cents = amount.groups()
                amounts[key].add(int(re.sub('[ .]', '', whole)) * 100 + int(cents))
            elif key in ('gross', 'payable') and not re.match(r'^t\.?t\.?c', rest):
                amounts[key].add(None)
    return amounts


def _unique(values, default=''):
    return next(iter(values)) if len(values) == 1 else default


def _parse_text(text):
    """N’accepter automatiquement que des mentions explicites et cohérentes."""
    lines = [_fold(line) for line in text.splitlines() if line.strip()]
    if not lines:
        return _result(reason='PDF sans texte exploitable, lecture manuelle nécessaire')
    if len(lines) > 3500 or any(len(line) > 1600 for line in lines):
        return _result(reason='Mise en page à contrôler')
    head = '\n'.join(lines[:40])
    if any(_NON_INVOICE.match(line) for line in lines[:12]) or re.search(
        r"\b(?:facture d[' ]avoir|facture pro[ -]?forma|note de credit)\b", head
    ):
        return _result('ignore', 'Document commercial, avoir ou annexe')
    if not re.search(r'\b(?:facture|invoice|recu|ticket de caisse)\b', head):
        return _result('ignore', 'Aucune mention de facture ou de reçu')

    doc = _result()
    suppliers, buyers, numbers, dates = set(), set(), set(), set()
    conflicting_buyer = False
    for i, line in enumerate(lines):
        following = lines[i+1] if i + 1 < len(lines) else ''
        buyer = _BUYER.match(line)
        seller = _SELLER.match(line)
        if buyer:
            value = buyer[1] or following
            owners = _billed_companies(value)
            if not owners and not re.match(r'^(?:n[°o.]|numero|code|\d)', value):
                conflicting_buyer = True
            buyers.update(owners)
        if seller:
            value = seller[1] or following
            if _companies(value) or _words(value) == 'integrale academy':
                return _result('ignore', 'Facture émise par une société du groupe')
            suppliers.add(value)
        if i < 5 and not buyer and not seller:
            if i == 0 and (_companies(line) or _words(line) == 'integrale academy'):
                return _result('ignore', 'En-tête au nom du groupe, vente probable')
            if not _companies(line) and (
                re.match(rf"^{_LEGAL} ", line) or re.search(rf" {_LEGAL}$", line)
                or re.fullmatch(r"electro depot|leroy merlin|bruneau|boulanger|123elec|"
                                r"free mobile|nespresso|ionos|ulys|canva|optilib|filiz", line)
            ):
                if not i or not _BUYER.match(lines[i-1]):
                    suppliers.add(line)
        number = _ID.match(line) or (_ID.match(line + ' ' + following) if re.fullmatch(
            rf'(?:{_TITLE}\s*{_NUMBER}|{_NUMBER} (?:de )?{_TITLE})\s*:?', line) else None)
        if number and re.search(r'\d', number[1]) and not _DATE.fullmatch(number[1]):
            numbers.add(number[1].upper())
        for m in _DATE.finditer(line):
            if _ISSUED.fullmatch(line[:m.start()].strip()):
                dates.add(_iso(m.group()))
        if _ISSUED.fullmatch(line) and _DATE.fullmatch(following):
            dates.add(_iso(following))

    doc['day'] = _unique(dates)
    doc['number'] = _unique(numbers)
    doc['company'] = _unique(buyers) if not conflicting_buyer else ''
    supplier = _unique(suppliers)
    if supplier and len(supplier) <= 90 and not re.search(r'[@:;<>]|\d{5,}', supplier):
        doc['supplier'] = supplier.upper()
    currency = set()
    body = '\n'.join(lines)
    if re.search(r'€|\beur(?:os?)?\b', body):
        currency.add('EUR')
    currency.update(m.upper() for m in re.findall(r'\b(?:usd|gbp|chf|cad|aud|jpy|mad|tnd|cny)\b', body))
    if '$' in body and not currency.intersection({'CAD', 'AUD'}):
        currency.add('USD')
    if '£' in body:
        currency.add('GBP')
    doc['currency'] = _unique(currency)
    amounts = _amounts(lines)
    gross = amounts['gross'] or amounts['payable']
    doc['cents'] = _unique(gross, 0) or 0
    doc['vat'] = _unique(amounts['vat'], None)
    net = _unique(amounts['net'], None)
    if not re.search(r'\b(?:facture|invoice)\b', head):
        doc['reason'] = 'Reçu à vérifier'
    elif re.search(r'\b(?:acompte|echeancier|remboursement|annulee?|paiement fractionne)\b', head):
        doc['reason'] = 'Acompte, échéances ou régularisation à vérifier'
    elif not doc['company'] or _companies(body) != {doc['company']}:
        doc['reason'] = 'Société facturée à confirmer'
    elif not doc['supplier'] or not doc['number'] or not doc['day']:
        doc['reason'] = 'Fournisseur, numéro ou date à confirmer'
    elif doc['currency'] != 'EUR' or not doc['cents'] or not amounts['gross']:
        doc['reason'] = 'Total TTC ou devise à confirmer'
    elif (amounts['payable'] - {doc['cents']} or len(amounts['vat']) > 1 or len(amounts['net']) > 1
          or doc['vat'] is None or doc['vat'] > doc['cents']
          or (net is not None and net + doc['vat'] != doc['cents'])):
        doc['reason'] = 'TVA ou cohérence des montants à vérifier'
    else:
        doc['kind'] = 'invoice'
    return doc


def match_score(doc, tx) -> int:
    """Un score élevé exige aussi que l'appelant contrôle l'unicité des deux côtés."""
    if doc.get('kind') == 'ignore' or tx.get('excluded') or tx.get('attached'):
        return 0
    if not doc.get('cents') or doc['cents'] <= 0 or doc['cents'] != tx.get('cents'):
        return 0
    if not doc.get('currency') or doc['currency'] != tx.get('currency'):
        return 0
    if doc.get('company') and doc['company'] != tx.get('company'):
        return 0
    try:
        lag = (dt.date.fromisoformat(tx.get('day', '')) - dt.date.fromisoformat(doc.get('day', ''))).days
    except (ValueError, TypeError):
        lag = None
    if lag is not None and abs(lag) > 45:
        return 0
    name = re.sub(rf'\b{_LEGAL}\b', '', _words(doc.get('supplier') or ''))
    name = ' '.join(name.split())
    label = _words(tx.get('label') or '')
    specific = (len(name.replace(' ', '')) >= 5 and re.search('[a-z]', name)
                and name not in {'services', 'facture', 'france', 'paris', 'paypal', 'stripe',
                                 'sumup', 'revolut', 'amazon', 'google', 'restaurant', 'societe'})
    same = bool(specific and (f' {name} ' in f' {label} ' or name.replace(' ', '') in label.split()))
    if (same and doc.get('kind') == 'invoice' and doc.get('number') and doc.get('vat') is not None
            and doc.get('company') in _COMPANIES and doc['currency'] == 'EUR'
            and lag is not None and -1 <= lag <= 3):
        return 100 - abs(lag)
    return 30 + 15 * bool(doc.get('company')) + 25 * same + 15 * (lag is not None and abs(lag) <= 7)


if __name__ == '__main__':
    sys.stdout.buffer.write(_read(sys.stdin.buffer.read(MAX_PDF + 1)))
