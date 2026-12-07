"""Read the CRM's hourly VTC totals; retain the last complete snapshot locally."""
from datetime import datetime
import hashlib
import hmac
import os
import time

import requests

CRM_SUMMARY = 'https://assistance-alw9.onrender.com/api/integrations/audience-vtc'
SCHEMA = '''
    CREATE TABLE IF NOT EXISTS vtc_form_hours (
        day TEXT NOT NULL, hour INTEGER NOT NULL, started INTEGER NOT NULL, received INTEGER NOT NULL,
        PRIMARY KEY(day,hour)
    ) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS vtc_form_sync (
        id INTEGER PRIMARY KEY CHECK(id=1), attempted INTEGER NOT NULL DEFAULT 0,
        synced INTEGER NOT NULL DEFAULT 0, since TEXT
    );
    INSERT OR IGNORE INTO vtc_form_sync(id) VALUES(1);
    CREATE VIEW IF NOT EXISTS audience_report AS
        SELECT * FROM audience UNION ALL
        SELECT day,hour,'lead','/vtc','Chauffeur VTC','crm_vtc','','','','','',received
        FROM vtc_form_hours WHERE received>0;
'''


def refresh(db):
    key = os.getenv('VTC_FUNNEL_KEY')
    if not key:
        return
    now = int(time.time())
    # Claim the refresh across Gunicorn workers without holding a lock during the HTTP request.
    with db:
        claimed = db.execute('UPDATE vtc_form_sync SET attempted=? WHERE id=1 AND attempted <= ?', (now, now - 60)).rowcount
    if not claimed:
        return
    token = hmac.new(key.encode(), b'vtc-hourly-summary-v1', hashlib.sha256).hexdigest()
    try:
        response = requests.get(CRM_SUMMARY, headers={'Authorization': 'Bearer ' + token}, timeout=(2, 4), allow_redirects=False)
        if response.status_code != 200:
            return
        payload = response.json()
        since = datetime.fromisoformat(payload['since'])
        if since.tzinfo is None or not isinstance(payload['hours'], list) or len(payload['hours']) > 395 * 24:
            return
        rows = []
        for hour, started, received in payload['hours']:
            stamp = datetime.strptime(hour, '%Y-%m-%dT%H')
            if not all(type(count) is int and count >= 0 for count in (started, received)):
                return
            rows.append((stamp.date().isoformat(), stamp.hour, started, received))
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return
    with db:
        if db.execute('UPDATE vtc_form_sync SET synced=?,since=? WHERE id=1 AND attempted=?',
                      (now, since.isoformat(), now)).rowcount:
            db.execute('DELETE FROM vtc_form_hours')
            db.executemany('INSERT INTO vtc_form_hours VALUES(?,?,?,?)', rows)


def report(db, start, end, unique, zone):
    attempt, synced, since = db.execute('SELECT attempted,synced,since FROM vtc_form_sync WHERE id=1').fetchone()
    coverage = datetime.fromisoformat(since).astimezone(zone) if since else None
    days = (start.isoformat(), end.isoformat())
    clicks = db.execute("SELECT COALESCE(SUM(n),0) FROM audience WHERE day BETWEEN ? AND ? AND page='/vtc' AND kind='click' AND action='vtc_form'", days).fetchone()[0]
    started, received = db.execute('SELECT COALESCE(SUM(started),0),COALESCE(SUM(received),0) FROM vtc_form_hours WHERE day BETWEEN ? AND ?', days).fetchone()
    measured = coverage is not None and end >= coverage.date()
    return dict(unique=unique, clicks=clicks if measured or clicks else None, started=started if measured else None,
                received=received if measured else None, since=coverage, stale=attempt!=synced,
                updated=datetime.fromtimestamp(synced, zone) if synced else None)
