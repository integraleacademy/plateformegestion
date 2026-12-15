"""Tests locaux, sans connexion ni données réelles."""
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

from reportlab.pdfgen.canvas import Canvas

spec = importlib.util.spec_from_file_location(
    'achats_pdf', Path(__file__).resolve().parents[1] / 'services/cockpit/achats_pdf.py'
)
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)

BODY = """ELECTRO DÉPÔT
Facture n° TEST-123456
Facturé à : Intégrale Sécurité Formations
Date de facture : 10/12/2026
Date d'échéance : 10/01/2027
Total HT : 1 000,00 €
Total TVA : 200,00 €
Total TTC : 1 200,00 €"""

TX = dict(day='2026-12-11', cents=120000, company='ISF', label='CB ELECTRODEPOT 123', currency='EUR')


def pdf(body):
    fp = io.BytesIO()
    canvas = Canvas(fp)
    for i, line in enumerate(body.splitlines()):
        canvas.drawString(10, 800 - i * 18, line)
    canvas.showPage()
    canvas.save()
    return fp.getvalue()


class TestInvoices(unittest.TestCase):
    def test_extract_real_pdf(self):
        data = pdf(BODY)
        doc = ap.parse_pdf(data, 'Facture__07122026-130547.pdf')
        self.assertEqual(doc, dict(
            supplier='ELECTRO DEPOT', number='TEST-123456', day='2026-12-10', cents=120000,
            vat=20000, company='ISF', currency='EUR', kind='invoice', reason='',
        ))
        self.assertGreaterEqual(ap.match_score(doc, TX), 90)
        self.assertEqual(ap.parse_pdf(data, 'CGV PRO_FR.pdf')['kind'], 'ignore')

    def test_buyer_must_be_named(self):
        for buyer, code in [('Intégrale Sécurité Privée', 'ISP'), ('Agence Intégrale', 'AGENCE'),
                            ('Intégrale Group', 'GROUP'), ('SCI Intégrale Développement', 'SCI')]:
            with self.subTest(buyer=buyer):
                doc = ap._parse_text(BODY.replace(
                    'Facturé à : Intégrale Sécurité Formations', 'Adresse de facturation\n' + buyer))
                self.assertEqual(doc['company'], code)
                self.assertEqual(doc['kind'], 'invoice')
                self.assertEqual(ap.match_score(doc, TX), 0)
        for buyer in ['M. DUPONT', 'Intégrale Academy', 'ISF', 'Intégrale Formation',
                      'M. DUPONT chez Intégrale Sécurité Formations',
                      'Intégrale Sécurité Formations Partenaires']:
            with self.subTest(buyer=buyer):
                doc = ap._parse_text(BODY.replace('Intégrale Sécurité Formations', buyer))
                self.assertEqual(doc['company'], '')
                self.assertEqual(doc['kind'], 'review')
                self.assertLess(ap.match_score(doc, TX), 90)

    def test_intercompany_and_personal_documents(self):
        for text in [BODY + '\nClient : Intégrale Group', BODY + '\nClient : Jean PERSONNE',
                     BODY.replace('Facturé à', 'Livraison à'),
                     BODY.replace('Facturé à', 'Adresse de livraison'),
                     BODY.replace('Facturé à', 'Facturé à : Particulier\nAdresse de livraison')]:
            self.assertEqual(ap._parse_text(text)['kind'], 'review')
        for seller in ['Intégrale Academy', 'Intégrale Sécurité Formations', 'Émetteur : Intégrale Sécurité Privée']:
            self.assertEqual(ap._parse_text(BODY.replace('ELECTRO DÉPÔT', seller))['kind'], 'ignore')

    def test_non_invoices(self):
        for title in ['CGV PRO', 'Conditions générales de vente', 'Devis', 'Bon de commande',
                      'Bon de livraison', 'Facture pro forma', 'Facture d’avoir', 'Avoir', 'Note d’avoir',
                      'Facture avoir', 'Note de crédit']:
            with self.subTest(title=title):
                self.assertEqual(ap._parse_text(title + '\n' + BODY)['kind'], 'ignore')

    def test_ambiguity_and_missing_fields(self):
        cases = [
            BODY + '\nFacture n° TEST-123458', BODY + '\nTotal TTC 120,01 EUR',
            BODY + '\nNet à payer : 800,00 €', BODY.replace('1 000,00', '1 001,00'),
            BODY.replace('200,00 €\nTotal TTC', '201,00 €\nTotal TTC'), BODY.replace('€', 'USD'),
            BODY.replace('€', ''), BODY.replace('1 200,00', '-1 200,00'), BODY.replace('€', '€ / USD'),
            BODY.replace('10/12/2026', '31/04/2026'), BODY.replace('Total TVA', 'Référence'),
            BODY.replace('ELECTRO DÉPÔT', ''), BODY.replace('1 200,00', '1 2000,00'),
            BODY + '\nFacture d’acompte', BODY.replace('n° TEST-123456', 'du 10/12/2026'),
        ]
        for text in cases:
            with self.subTest(text=text):
                doc = ap._parse_text(text)
                self.assertNotEqual(doc['kind'], 'invoice')
                self.assertLess(ap.match_score(doc, TX), 90)

    def test_french_labels(self):
        for value in ['10 décembre 2026', '10-12-2026', '2026/12/10']:
            self.assertEqual(ap._parse_text(BODY.replace('10/12/2026', value))['day'], '2026-12-10')
        doc = ap._parse_text("""Fournisseur : SARL Testbureau
Numéro de facture : INV-01234
Adresse de facturation :
INTEGRALE SECURITE FORMATIONS
Date d’émission : 2026-12-10
Total H.T. : 3.435,85 EUR
Montant total de la TVA : 687,17 EUR
Montant TTC
4 123,02 EUR""")
        self.assertEqual(doc['cents'], 412302)
        self.assertEqual(doc['vat'], 68717)
        self.assertEqual(doc['kind'], 'invoice')
        self.assertEqual(doc['supplier'], 'SARL TESTBUREAU')
        self.assertGreaterEqual(ap.match_score(doc, dict(TX, label='VIR TESTBUREAU', cents=412302)), 90)

    def test_matching(self):
        doc = ap._parse_text(BODY)
        for change in [dict(currency='USD'), dict(day='2026-10-25'), dict(day='2027-01-25'),
                       dict(company='GROUP'), dict(cents=120001), dict(cents=-120000),
                       dict(attached=True), dict(excluded=True)]:
            self.assertEqual(ap.match_score(doc, dict(TX, **change)), 0)
        for change in [dict(day='2026-12-14'), dict(day='2026-12-08'), dict(day=''),
                       dict(label='ELECTRO'), dict(label='CB AUTRE'), dict(label='ELECTRODEPOTPRO')]:
            self.assertTrue(0 < ap.match_score(doc, dict(TX, **change)) < 90)
        for change in [dict(kind='review'), dict(company=''), dict(number=''), dict(vat=None),
                       dict(supplier=''), dict(day='')]:
            self.assertLess(ap.match_score(dict(doc, **change), TX), 90)
        self.assertEqual(ap.match_score(dict(doc, kind='ignore'), TX), 0)

    def test_isolation_and_limits(self):
        self.assertEqual(ap.parse_pdf(b'%PDF-' + b'x' * ap.MAX_PDF, 'test.pdf')['kind'], 'ignore')
        self.assertEqual(ap.parse_pdf(b'HTML', 'test.pdf')['kind'], 'ignore')
        self.assertEqual(ap.parse_pdf(b'%PDF-broken', 'test.pdf')['kind'], 'review')
        self.assertEqual(ap.parse_pdf(pdf(''), 'test.pdf')['kind'], 'review')
        with patch.object(ap.subprocess, 'run', side_effect=OSError()) as run:
            self.assertEqual(ap.parse_pdf(b'%PDF-1.3', 'test.pdf')['kind'], 'review')
            self.assertEqual(run.call_args.kwargs['env'], {})


if __name__ == '__main__':
    unittest.main()
