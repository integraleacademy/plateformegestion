"""Tests hors réseau du connecteur Gmail."""
import email.policy
import importlib.util
import imaplib
import re
import ssl
import unittest
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

_spec = importlib.util.spec_from_file_location('achats_mail', Path(__file__).resolve().parents[1] / 'services/cockpit/achats_mail.py')
mail = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mail)
ADDRESS = 'tests+achats@example.test'
APP_PASS = 'aaaa bbbb cccc dddd'
TODAY = datetime.now(mail.PARIS).date()
PDF = b'%PDF-1.6\nFAKE\n%%EOF\n'


def message(subject='Votre facture n° 123', sender='Marchand <vente@example.org>', files=()):
    msg = EmailMessage(policy=email.policy.SMTP)
    msg['From'] = sender
    msg['Subject'] = subject
    msg.set_content('Votre document : https://exemple.invalid/non-suivi')
    for name, data in files:
        msg.add_attachment(data, maintype='application', subtype='octet-stream', filename=name)
    return msg.as_bytes()


class Gmail:
    def __init__(self):
        self.messages = {}
        self.commands = []
        self.closed = False
        self.validity = 441
        self.searches = []

    def login(self, address, password):
        assert address == ADDRESS and password == APP_PASS.replace(' ', '')
        return 'OK', [b'Welcome']

    def list(self):
        return 'OK', [b'(\\HasNoChildren) "/" INBOX', b'(\\All \\HasNoChildren) "/" "[Gmail]/Tous les messages"']

    def select(self, folder, readonly):
        assert readonly and folder == b'"[Gmail]/Tous les messages"'
        return 'OK', [b'3']

    def response(self, name):
        assert name == 'UIDVALIDITY'
        return name, [str(self.validity).encode()]

    def uid(self, action, *args):
        self.commands.append((action, args))
        if action == 'SEARCH':
            assert args[:3] == ('CHARSET', 'UTF-8', 'UID')
            assert args[-1] == 'X-GM-RAW'
            self.searches.append(self.literal.decode())
            self.literal = None
            end = int(args[3].split(':')[1])
            return 'OK', [b' '.join(str(uid).encode() for uid in sorted(self.messages) if uid <= end)]
        assert action == 'FETCH' and 'BODY.PEEK[' in args[1]
        result = []
        for uid in map(int, args[0].split(',')):
            msg = self.messages[uid]
            if 'HEADER.FIELDS' in args[1]:
                hdr = msg.partition(b'\r\n\r\n')[0]
                meta = (f'{uid} (X-GM-MSGID {123456 + uid} INTERNALDATE " 1-Jul-2026 23:11:59 +0000" '
                        f'RFC822.SIZE {len(msg)} BODY[HEADER.FIELDS (FROM DATE SUBJECT CONTENT-TYPE)]<0> {{{len(hdr)}}}')
                result += [(meta.encode(), hdr), f' UID {uid})'.encode()]
            else:
                result += [(f'{uid} (BODY[]'.encode(), msg), b')']
        return 'OK', result

    def logout(self):
        self.closed = True


class TestGmail(unittest.TestCase):
    def setUp(self):
        self.server = Gmail()
        stub = patch.object(imaplib, 'IMAP4_SSL', return_value=self.server)
        self.connector = stub.start()
        self.addCleanup(stub.stop)
        self.items = []

    def collect(self, cursor=''):
        return mail.collect(ADDRESS, APP_PASS, TODAY - timedelta(days=120), cursor, lambda *x: self.items.append(x))

    def test_verify_tls_and_no_message_download(self):
        mail.verify(ADDRESS, APP_PASS)
        self.assertTrue(self.server.closed)
        self.assertEqual(self.connector.call_args.args, ('imap.gmail.com', 993))
        context = self.connector.call_args.kwargs['ssl_context']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertEqual([x[0] for x in self.server.commands], ['SEARCH'])

    def test_french_mime_no_cgv_and_replay(self):
        self.server.messages[4] = message('Votre reçu électro', files=[
            ('CGV PRO_FR.pdf', PDF), ('Conditions générales.pdf', PDF),
            ('../Facture décembre.pdf', PDF), ('logo.png', b'PNG')])
        self.assertEqual(self.collect(), '')
        self.assertEqual(len(self.items), 1)
        key, sender, subject, day, link, name, data = self.items[0]
        self.assertEqual(sender, 'vente@example.org')
        self.assertEqual(subject, 'Votre reçu électro')
        self.assertEqual(day, '2026-07-02')
        self.assertEqual(name, 'Facture décembre.pdf')
        self.assertEqual(data, PDF)
        self.assertEqual(link, f'https://mail.google.com/mail/u/?authuser=tests%2Bachats%40example.test#all/{123460:x}')
        self.assertIn('subject:reçu', self.server.searches[0])
        self.assertIn('-in:sent', self.server.searches[0])
        stamp = int(re.search(r'after:(\d+)', self.server.searches[0])[1])
        self.assertEqual(datetime.fromtimestamp(stamp + 1, mail.PARIS).date(), TODAY - timedelta(days=89))
        self.collect()
        self.assertEqual(self.items[-1][0], key)

    def test_portals_and_noise(self):
        self.server.messages = {
            1: message('Votre facture télépéage Ulys est disponible', 'noreply@facturation2.vinci-autoroutes.com'),
            2: message('Votre facture mobile Free est disponible', 'noreply@free-mobile.fr'),
            3: message('Votre facture Canva', 'noreply@account.canva.com'),
            4: message('Votre facture FL-2026-469 a été payée', 'noreply@qonto.com'),
            5: message('Relance de facture'),
            6: message('Votre devis', files=[('Facture.pdf', PDF)]),
            7: message('Découvrez nos nouveautés', 'noreply@account.canva.com')}
        self.collect()
        self.assertEqual(len(self.items), 3)
        self.assertTrue(all(x[-1] is None and x[-2] == '' for x in self.items))
        self.assertTrue(all(x[4].startswith('https://mail.google.com/') for x in self.items))

    def test_pagination_new_mail_and_uidvalidity_change(self):
        self.server.messages = {i: message(f'Facture {i}') for i in range(1, mail.BATCH + 4)}
        cursor = self.collect()
        self.assertTrue(cursor)
        self.assertEqual(len(self.items), mail.BATCH)
        self.server.messages[102] = message('Facture nouvelle')
        self.assertEqual(self.collect(cursor), '')
        self.assertEqual(len({x[0] for x in self.items}), mail.BATCH + 3)
        self.assertNotIn('Facture nouvelle', [x[2] for x in self.items])
        self.server.validity += 1
        self.collect(cursor)
        self.assertIn('Facture nouvelle', [x[2] for x in self.items])

    def test_malformed_and_oversized_pdf_are_not_accepted(self):
        self.server.messages = {
            1: message(files=[('facture.pdf', b'!DOCTYPE html')]),
            2: message(files=[('facture.pdf', b'%PDF-X' + b'A' * mail.MAX_PDF + b'%%EOF')]),
            3: message() + b'X' * mail.MAX_MSG}
        self.collect()
        self.assertEqual(len(self.items), 3)
        self.assertTrue(all(x[-1] is None for x in self.items))
        self.assertNotIn('3', [args[0] for cmd, args in self.server.commands if cmd == 'FETCH'])

    def test_budget_resume(self):
        raw = message()
        self.server.messages = {i: raw for i in range(1, 4)}
        with patch.object(mail, 'BUDGET', len(raw) * 2):
            token = self.collect()
            self.assertTrue(token)
            self.assertEqual(len(self.items), 2)
            self.assertEqual(self.collect(token), '')
            self.assertEqual(len({x[0] for x in self.items}), 3)

    def test_login_error_sanitized_and_closed(self):
        with patch.object(self.server, 'login', side_effect=imaplib.IMAP4.error(APP_PASS)):
            with self.assertRaises(mail.MailError) as err:
                self.collect()
        self.assertNotIn(APP_PASS, str(err.exception))
        self.assertTrue(self.server.closed)

    def test_reject_injection(self):
        with self.assertRaises(mail.MailError):
            mail.verify('bad\r\n LOGIN @example.org', APP_PASS)
        with self.assertRaises(mail.MailError):
            mail.verify(ADDRESS, 'my\npass')
        self.connector.assert_not_called()
        with self.assertRaises(mail.MailError):
            self.collect('30:1\r\nEXAMINE')
        self.assertFalse(self.server.commands)


if __name__ == '__main__':
    unittest.main()
