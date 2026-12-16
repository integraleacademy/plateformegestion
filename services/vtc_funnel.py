"""Read hourly CRM totals by course and retain the last complete snapshot locally."""
from datetime import datetime
import hashlib
import hmac
import os
import time

import requests

from . import course_pages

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
    CREATE TABLE IF NOT EXISTS course_form_hours (
        day TEXT NOT NULL, hour INTEGER NOT NULL, page TEXT NOT NULL, label TEXT NOT NULL,
        started INTEGER NOT NULL, received INTEGER NOT NULL, PRIMARY KEY(day,hour,page)
    ) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS course_form_sync (
        id INTEGER PRIMARY KEY CHECK(id=1), synced INTEGER NOT NULL, since TEXT NOT NULL
    );
    CREATE VIEW IF NOT EXISTS course_audience_report AS
        SELECT * FROM audience_report UNION ALL
        SELECT day,hour,'lead',page,label,'crm_course','','','','','',received
        FROM course_form_hours WHERE received>0;
'''


def snapshot(payload, *, courses=False):
    since = datetime.fromisoformat(payload['since'])
    hours = payload['hours']
    if since.tzinfo is None or not isinstance(hours, list) or len(hours) > 395 * 24 * (100 if courses else 1):
        raise ValueError('Invalid CRM coverage')
    rows, seen = [], set()
    catalog = course_pages.catalogue([])
    for row in hours:
        if not isinstance(row, list):
            raise ValueError('Invalid CRM row')
        if courses:
            page, hour, started, received = row
            if not isinstance(page, str) or page == '/vtc' or not course_pages.is_course(page):
                raise ValueError('Invalid course')
        else:
            hour, started, received = row
            page = '/vtc'
        stamp = datetime.strptime(hour, '%Y-%m-%dT%H')
        if (page, stamp) in seen or not all(type(count) is int and 0 <= count <= 2**31 - 1 for count in (started, received)):
            raise ValueError('Duplicate or invalid CRM hour')
        seen.add((page, stamp))
        label = catalog.get(page, ('', page))[1]
        dimensions = (page, label) if courses else ()
        rows.append((stamp.date().isoformat(), stamp.hour, *dimensions, started, received))
    return since.isoformat(), rows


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
        since, rows = snapshot(payload)
        # During a rolling upgrade the CRM may still return the original VTC-only payload.
        extended = snapshot(payload['courses'], courses=True) if 'courses' in payload else None
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return
    with db:
        if db.execute('UPDATE vtc_form_sync SET synced=?,since=? WHERE id=1 AND attempted=?',
                      (now, since, now)).rowcount:
            db.execute('DELETE FROM vtc_form_hours')
            db.executemany('INSERT INTO vtc_form_hours VALUES(?,?,?,?)', rows)
            if extended is not None:
                coverage, courses = extended
                db.execute('INSERT OR REPLACE INTO course_form_sync VALUES(1,?,?)', (now, coverage))
                db.execute('DELETE FROM course_form_hours')
                db.executemany('INSERT INTO course_form_hours VALUES(?,?,?,?,?,?)', courses)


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


def reports(db, start, end, unique, zone, site):
    forms = {'/vtc': report(db, start, end, unique.get('/vtc', 0) if unique is not None else None, zone)}
    sync = db.execute('''SELECT v.attempted,c.synced,c.since FROM course_form_sync c
                         JOIN vtc_form_sync v ON v.id=c.id WHERE c.id=1''').fetchone()
    if not sync:
        return forms
    attempt, synced, since = sync
    coverage = datetime.fromisoformat(since).astimezone(zone)
    measured = end >= coverage.date()
    counts = {p: (s, r) for p, s, r in db.execute('''SELECT page,SUM(started),SUM(received)
        FROM course_form_hours WHERE day BETWEEN ? AND ? GROUP BY page''', (start.isoformat(), end.isoformat()))}
    for path in course_pages.catalogue(site['pages']):
        if path == '/vtc':
            continue
        clicks = site['actions_by_page'][path]['course_form']
        started, received = counts.get(path, (0, 0))
        forms[path] = dict(unique=unique.get(path, 0) if unique is not None else None,
                           clicks=clicks if measured or clicks else None,
                           started=started if measured else None, received=received if measured else None,
                           since=coverage, updated=datetime.fromtimestamp(synced, zone), stale=attempt != synced)
    return forms
