"""Collecte Gmail en lecture seule. La tâche conserve le curseur après chaque lot réussi."""
import hashlib
import imaplib
import re
import ssl
import time
import unicodedata
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesHeaderParser, BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
BATCH = 25
MAX_PDF = 5 * 1024 * 1024
MAX_MSG = 8 * 1024 * 1024  # un PDF de 5 Mio en base64, avec ses en-têtes
BUDGET = 24 * 1024 * 1024
FIELDS = "(UID X-GM-MSGID INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM DATE SUBJECT CONTENT-TYPE AUTHENTICATION-RESULTS)]<0.16384>)"
SEARCH = (
    '-in:sent -in:drafts -in:spam -in:trash '
    '{subject:facture subject:factures subject:facturation subject:invoice subject:invoices '
    'subject:receipt subject:reçu subject:recu subject:justificatif subject:quittance '
    'subject:ticket subject:billing filename:facture filename:invoice filename:receipt '
    'filename:justificatif from:free-mobile.fr from:vinci-autoroutes.com from:account.canva.com}'
)
INVOICE = re.compile(r'\b(factures?|facturation|invoices?|receipts?|recus?|justificatifs?|quittances?|billing|ticket de caisse)\b')
IGNORE = re.compile(r'\b(cgv|conditions generales|pro ?forma|devis|avoir|bon de (?:commande|livraison)|commande confirmee|'
                    r'echeancier|convocation|convention|programme|fiche de paie|bulletin de paie|relance|rappel|'
                    r'a ete payee|a ete reglee|a ete refusee|a ete rejetee|payment received|has been paid)\b')
PORTALS = ('free-mobile.fr', 'vinci-autoroutes.com', 'ulys.com', 'canva.com')


class MailError(RuntimeError):
    """Message communicable sans identifiant ni réponse du serveur."""


def _ok(reply):
    status, data = reply
    if status != 'OK':
        raise MailError("Gmail n’a pas pu terminer la lecture. Réessaie plus tard.")
    return data


def _folder(client):
    # Le drapeau spécial \All est indépendant de la langue et du nom du dossier.
    for entry in _ok(client.list()):
        if not isinstance(entry, bytes):
            continue
        match = re.fullmatch(rb'\(([^)]*)\) (?:"."|NIL) ("[^"\r\n\\]+"|[\w./&-]+)', entry)
        if match and b'\\all' in match[1].lower().split():
            return match[2]
    return b'INBOX'


@contextmanager
def _mailbox(address, password):
    if not re.fullmatch(r'[a-z0-9._%+-]{1,64}@[a-z0-9.-]{1,190}\.[a-z]{2,63}', address):
        raise MailError("Adresse Gmail invalide.")
    password = password.replace(' ', '')
    if not re.fullmatch(r'[a-zA-Z0-9]{16}', password):
        raise MailError("Utilise un mot de passe d’application Google de 16 caractères.")
    client = None
    try:
        client = imaplib.IMAP4_SSL('imap.gmail.com', 993, ssl_context=ssl.create_default_context(), timeout=12)
        client.debug = 0
        try:
            _ok(client.login(address, password))
        except imaplib.IMAP4.error:
            raise MailError("Connexion Gmail refusée. Vérifie le mot de passe d’application et l’accès IMAP.") from None
        folder = _folder(client)
        _ok(client.select(folder, readonly=True))
        validity = int(client.response('UIDVALIDITY')[1][0])
        yield client, f'{hashlib.sha256(folder).hexdigest()[:10]}-{validity}'
    except MailError:
        raise
    except Exception:
        raise MailError("Lecture Gmail interrompue. Le lot pourra être repris.") from None
    finally:
        if client:
            with suppress(Exception):
                client.logout()


def _search(client, since, ceiling):
    # Littéral UTF-8 pour les accents français. Aucun texte fourni par l’utilisateur.
    start = int(datetime.combine(since, datetime.min.time(), PARIS).timestamp())
    client.literal = f'after:{start - 1} {SEARCH}'.encode()
    response = _ok(client.uid('SEARCH', 'CHARSET', 'UTF-8', 'UID', f'1:{ceiling}', 'X-GM-RAW'))
    return sorted({int(x) for line in response if line for x in line.split() if x.isdigit()}, reverse=True)


def verify(address, password):
    with _mailbox(address.strip().lower(), password) as (client, _):
        _search(client, datetime.now(PARIS).date(), 1)


def _clean(value, size):
    return ' '.join(str(value or '').replace('\x00', '').split())[:size]


def _norm(value):
    return re.sub('[^a-z0-9]+', ' ', unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode().lower())


def _date(meta, header):
    stamp = re.search(rb'INTERNALDATE "([^"]+)"', meta)
    candidates = [stamp[1].decode('ascii', 'ignore').replace('-', ' ', 2) if stamp else '', header.get('Date', '')]
    for value in candidates:
        try:
            dt = parsedate_to_datetime(str(value))
            return (dt if dt.tzinfo else dt.replace(tzinfo=PARIS)).astimezone(PARIS).date().isoformat()
        except (ValueError, TypeError, OverflowError):
            continue
    return ''


def _pdfs(raw):
    # Refuser une structure anormale avant de construire l’arbre MIME.
    if raw.count(b'\n--') > 160 or raw.lower().count(b'\ncontent-type:') > 120:
        raise ValueError
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    parts = [msg]
    found = []
    skipped = False
    while parts:
        part = parts.pop()
        if part.get_content_maintype() == 'message':  # ne jamais importer les courriels joints
            continue
        if part.is_multipart():
            parts.extend(reversed(part.get_payload()))
            continue
        name = _clean(part.get_filename(), 255).replace('\\', '/').rsplit('/', 1)[-1]
        if not name.lower().endswith('.pdf') and part.get_content_type() != 'application/pdf':
            continue
        if IGNORE.search(_norm(name)):
            continue
        if len(found) >= 8:
            skipped = True
            break
        data = part.get_payload(decode=True) or b''
        if not (data.startswith(b'%PDF-') and len(data) <= MAX_PDF and b'%%EOF' in data[-2048:]):
            skipped = True
            continue
        found.append((name if name.lower().endswith('.pdf') else 'facture.pdf', data))
    return found, skipped


def _headers(client, page):
    response = _ok(client.uid('FETCH', ','.join(map(str, page)), FIELDS))
    result = {}
    for i, item in enumerate(response):
        if not isinstance(item, tuple):
            continue
        meta, raw = item
        # Un serveur IMAP peut renvoyer les attributs avant ou après le littéral.
        if i + 1 < len(response) and isinstance(response[i + 1], bytes):
            meta += b' ' + response[i + 1]
        uid = int(re.search(rb'\bUID (\d+)', meta)[1])
        mid = int(re.search(rb'\bX-GM-MSGID (\d+)', meta)[1])
        size = int(re.search(rb'\bRFC822.SIZE (\d+)', meta)[1])
        result[uid] = (mid, size, meta, raw)
    return result


def verified_domain(header, sender):
    """Only trust the first Authentication-Results added by the receiving Gmail server."""
    value = ' '.join(str(header.get('Authentication-Results', '')).lower().split())
    if not value.startswith('mx.google.com;'):
        return False
    domain = sender.rsplit('@', 1)[-1]
    result = re.search(r'(?:^|;) *dmarc=pass\b[^;]*?header\.from=([a-z0-9.-]+)(?:\s|;|$)', value)
    return bool(result and domain == result[1])


def collect(address, password, since, cursor, receive):
    """25 mails/lot, 24 Mio bruts, 8 PDF de 5 Mio max par mail. Rejouable par clé stable."""
    address = address.strip().lower()
    since = max(since, datetime.now(PARIS).date() - timedelta(days=89))
    with _mailbox(address, password) as (client, epoch):
        limit = 4294967295
        if cursor:
            if not re.fullmatch(r'[a-f0-9]{10}-\d{1,10}:[1-9]\d{0,9}', cursor):
                raise MailError("Curseur Gmail invalide. Relance la recherche.")
            last, end = cursor.split(':')
            if last == epoch:
                limit = min(int(end), limit)
        uids = _search(client, since, limit)
        if not uids:
            return ''
        page = uids[:BATCH]
        headers = _headers(client, page)
        remaining, deadline = BUDGET, time.monotonic() + 30
        for i, uid in enumerate(page):
            if uid not in headers:  # supprimé entre la recherche et la lecture
                continue
            mid, size, meta, raw_header = headers[uid]
            try:
                header = BytesHeaderParser(policy=policy.default).parsebytes(raw_header)
                sender = _clean(parseaddr(str(header.get('From', '')))[1], 254).lower()
                subject = _clean(header.get('Subject'), 240)
                day = _date(meta, header)
                trusted = verified_domain(header, sender)
            except (ValueError, TypeError, LookupError, IndexError, UnicodeError):
                sender, subject, day, trusted = '', 'Message à vérifier', '', False
            label = _norm(subject)
            domain = sender.rsplit('@', 1)[-1]
            if IGNORE.search(label) or domain == 'qonto.com' or domain.endswith('.qonto.com'):
                continue
            notice = INVOICE.search(label) or (
                any(domain == x or domain.endswith('.' + x) for x in PORTALS)
                and re.search(r'\b(document|prelevement|disponible|achat)\b', label)
            )
            link = f'https://mail.google.com/mail/u/?authuser={quote(address, safe="")}#all/{mid:x}'
            prefix = hashlib.sha256(f'{address}/{mid}'.encode()).hexdigest()
            files, skipped = [], size > MAX_MSG
            if not skipped:
                if size > remaining or (i and time.monotonic() >= deadline):
                    return f'{epoch}:{uid}'
                body = _ok(client.uid('FETCH', str(uid), f'(BODY.PEEK[]<0.{MAX_MSG}>)'))
                raw = next((v[1] for v in body if isinstance(v, tuple)), None)
                if raw is None:
                    continue
                remaining -= len(raw)
                try:
                    files, skipped = _pdfs(raw)
                except (ValueError, TypeError, LookupError, RecursionError, AttributeError):
                    skipped = True
                del raw, body
            for index, (name, data) in enumerate(files):
                receive(f'{prefix}:{index}' + (':ok' if trusted else ''), sender, subject, day, link, name, data)
            if skipped or (notice and not files):
                receive(f'{prefix}:notice', sender, subject, day, link, '', None)
        return f'{epoch}:{uids[BATCH]}' if len(uids) > BATCH else ''
