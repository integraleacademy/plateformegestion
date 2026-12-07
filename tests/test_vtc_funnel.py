from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
from flask import Flask
from services import site_audience as audience, vtc_funnel


class VtcFunnelTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.app = Flask(__name__, template_folder=str(root / 'templates'), static_folder=str(root / 'static'))
        self.app.add_url_rule('/', 'index', lambda: '')
        self.directory = TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        audience.install_site_audience(self.app, self.directory.name)
        self.now = datetime.now(audience.PARIS)

    def test_totals_share_filters_and_repeated_sync_never_doubles_receipts(self):
        now = self.now
        stamp = now.strftime('%Y-%m-%dT%H')
        reply = Mock(status_code=200)
        reply.json.return_value = {'since':now.isoformat(), 'hours':[[stamp,2,1]]}
        with self.app.app_context(), patch.dict('os.environ', VTC_FUNNEL_KEY='fixture'), patch.object(vtc_funnel.requests, 'get', return_value=reply) as get:
            event = dict(kind='click',page='/vtc',label='Chauffeur VTC',zone='content')
            for action in ['vtc_form','vtc_form','phone']:
                audience.increment(audience.fields({**event,'action':action}), now)
            self.assertIsNone(audience.fields({**event,'page':'/aps','action':'vtc_form'}))
            self.assertIsNone(audience.fields({**event,'kind':'lead','action':'crm_vtc'}))
            for visitor in ['a','b','a']:
                audience.record_presence('/vtc',visitor*32,now)
            audience.increment(audience.fields(dict(kind='view',page='/vtc',label='Chauffeur VTC',device='mobile',source='direct')), now)
            client = self.app.test_client()
            for scope in ['', '&page=/vtc']:
                page=client.get('/statistiques-site?periode=1'+scope)
                self.assertEqual(page.status_code,200)
                self.assertIn(b'id="parcours-vtc"',page.data)
                self.assertIn('Formulaire VTC reçu par le CRM',page.get_data(as_text=True))
            self.assertNotIn(b'id="parcours-vtc"',client.get('/statistiques-site?periode=1&page=/aps').data)
            self.assertEqual(get.call_count,1)
            with closing(audience.connect()) as db:
                db.execute('UPDATE vtc_form_sync SET attempted=0'); db.commit()
                vtc_funnel.refresh(db)
                funnel=vtc_funnel.report(db,now.date(),now.date(),2,audience.PARIS)
                self.assertEqual((funnel['unique'],funnel['clicks'],funnel['started'],funnel['received']), (2,2,2,1))
                totals=audience.read_report(db,now.date(),now.date(),'/vtc',now)['totals']
                self.assertEqual(totals['leads'],1)
                self.assertEqual(totals['clicks'],3)
                yesterday=now.date()-timedelta(days=1)
                self.assertIsNone(vtc_funnel.report(db,yesterday,yesterday,0,audience.PARIS)['received'])
                with patch.object(vtc_funnel.requests,'get',side_effect=requests.ConnectionError):
                    db.execute('UPDATE vtc_form_sync SET attempted=0,synced=synced-1'); db.commit()
                    vtc_funnel.refresh(db)
                    cached=vtc_funnel.report(db,now.date(),now.date(),2,audience.PARIS)
                    self.assertTrue(cached['stale']); self.assertEqual(cached['received'],1)
            self.assertIn('/vtc;1;1;3;1;',client.get('/statistiques-site?periode=1&export=pages').get_data(as_text=True))
