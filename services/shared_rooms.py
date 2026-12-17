"""Shared room reservations; no trainee information leaves this application."""
from contextlib import contextmanager
from datetime import date, timedelta
import hashlib
import hmac
import json
import logging
import os
import re
import secrets

import requests
from flask import abort, jsonify, request

from services.session_storage import SessionStorageError, _locked, _read

log = logging.getLogger(__name__)


class RoomError(SessionStorageError):
    def __init__(self, message, conflicts=None, status=409):
        super().__init__(message)
        self.conflicts, self.status = conflicts or [], status


def enabled():
    return bool(os.environ.get('SHARED_ROOMS_TOKEN') and os.environ.get('BTS_ROOMS_URL'))


def call(path, data):
    if not enabled():
        raise RoomError('La liaison des salles n’est pas configurée.', status=503)
    try:
        response = requests.post(os.environ['BTS_ROOMS_URL'].rstrip('/') + '/internal/rooms/' + path,
                                 json=data, headers={'Authorization': 'Bearer ' + os.environ['SHARED_ROOMS_TOKEN']},
                                 timeout=(5, 25), allow_redirects=False)
        value = response.json()
    except (requests.RequestException, ValueError):
        raise RoomError('Le planning commun des salles est indisponible. La modification n’a pas été enregistrée.', status=503)
    if not response.ok or value.get('ok') is False:
        raise RoomError(value.get('message', 'Réservation de salle refusée.'), value.get('conflicts'),
                        409 if response.status_code == 409 else 503)
    return value


def clock(value, end=False):
    value = str(value or '').strip()
    if end and value == '24:00':
        return value
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise RoomError('Les horaires du planning doivent être complétés avant de réserver une salle.')
    return value


def physical_name(value):
    value = str(value or '').strip()
    # Addresses and generic training locations are not physical room identities.
    return value if re.match(r'^salle\s+\S', value, re.I) and len(value) <= 100 else ''


def projection_v1(row):
    row = dict(row)
    owner = 'session:' + str(row['id'])
    title = str(row.get('nom') or row.get('formation') or 'Session') + ' · ' + str(row.get('date_debut') or '')
    config = row.get('sharedRoom') or {}
    room_id = config.get('room_id')
    slots = []
    planning = row.get('a3pPlanningData') if row.get('formation') == 'A3P' else row.get('apsPlanningData')
    if isinstance(planning, list) and planning:
        for day in planning:
            for slot in day.get('slots') or []:
                modality = str(slot.get('modality') or '').lower().replace('-', '').replace('_', '')
                if modality in ('elearning', 'distanciel', 'remote', 'distance'):
                    continue
                name = physical_name(slot.get('room') or day.get('room') or row.get('salle') or row.get('room'))
                if not room_id and not name:
                    continue
                slots.append(dict(date=date.fromisoformat(day['date']).isoformat(), start=clock(slot.get('start')),
                                  end=clock(slot.get('end'), True), **({'room_id': room_id} if room_id else {'room_name': name})))
    else:
        name = physical_name(row.get('salle') or row.get('room') or row.get('a3pRoom'))
        if room_id or name:
            try:
                first, last = date.fromisoformat(row['date_debut']), date.fromisoformat(row['date_fin'])
            except (KeyError, ValueError, TypeError):
                raise RoomError('Complétez les dates de la session avant de lui affecter une salle.')
            if not 0 <= (last-first).days <= 1100:
                raise RoomError('La période de réservation est invalide.')
            start, end = ('00:00', '24:00') if not config else (clock(config.get('start', '08:00')), clock(config.get('end', '18:00'), True))
            weekdays = list(range(7)) if not config else config.get('weekdays', [0, 1, 2, 3, 4])
            for offset in range((last-first).days+1):
                day = first + timedelta(days=offset)
                if day.weekday() in weekdays:
                    slots.append(dict(date=day.isoformat(), start=start, end=end,
                                      **({'room_id': room_id} if room_id else {'room_name': name})))
    canonical = dict(owner=owner, title=title, slots=sorted(slots, key=lambda s: json.dumps(s, sort_keys=True)))
    revision = hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return dict(canonical, revision=revision)


def session_metadata(row):
    planning = row.get('a3pPlanningData') if row.get('formation') == 'A3P' else row.get('apsPlanningData')
    days, exams = [], set()
    for day in planning or []:
        for slot in day.get('slots') or []:
            modality = str(slot.get('modality') or day.get('modality') or '').lower().replace('-', '').replace('_', '')
            if modality in ('elearning','distanciel','remote','distance'):
                continue
            exam_code=any(str(slot.get(k) or '').upper().startswith('EXAM') for k in ('uv','part','category','afcCategory','title'))
            if day.get('exam') or day.get('isExam') or slot.get('exam') or modality in ('exam','examen') or exam_code:
                exams.add(day['date'])
            else:
                days.append(day['date'])
    embedded=sorted(exams)
    for key in ('date_exam','exam_date'):
        if row.get(key):
            exams.add(date.fromisoformat(row[key]).isoformat())
            break
    config = row.get('sharedRoom') or {}
    formation = str(row.get('formation') or '').upper()
    code = 'DESP' if formation in ('DIRIGEANT','DESP') else 'SSIAP' if formation.startswith('SSIAP') else 'APS' if formation=='AFC_APS_SSIAP' else formation
    start = min(days) if days else config.get('presence_start') or row.get('despPresentielStart') or row.get('date_presentiel_debut')
    end = max(days) if days else config.get('presence_end') or row.get('despPresentielEnd') or row.get('date_presentiel_fin') or row.get('date_fin')
    if not start and not planning and (code in ('A3P','SSIAP') or row.get('apsPlanningMode')=='full_presentiel'):
        start = row.get('date_debut')
    return dict(name=row.get('display_name') or row.get('name') or row.get('nom') or formation or 'Session',
                formation=code, start=start, end=end, formation_start=row.get('date_debut'),
                exam_dates=sorted(exams),embedded_exam_dates=embedded,assignment=config.get('assignment',''))


def trainer_names(value):
    values = value if isinstance(value, list) else [value]
    return tuple(dict.fromkeys(name.strip() for name in values
                               if isinstance(name, str) and name.strip() not in ('', '-', '—')))


def session_trainer(row):
    formation = str(row.get('formation') or '').upper()
    fallback = row.get('formateur') or row.get('trainer')
    if formation == 'A3P':
        return row.get('a3pTrainerName') or fallback
    if formation.startswith('SSIAP'):
        return row.get('ssiapTrainer') or fallback
    return fallback


def display_trainers(row, groups):
    """Coalesce consecutive modules taught by the same people in the same room."""
    days = {}
    for (day, room_id, room_name, names), ranges in groups.items():
        spans = []
        for start, end in sorted(ranges):
            if spans and start <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], end)
            else:
                spans.append([start, end])
        room = {'room_name': room_name} if room_name else {'room_id': room_id}
        days.setdefault(day, []).append(dict(**room, names=list(names), spans=spans))
    staff = {'days': days} if days else {}
    if not (row.get('apsPlanningData') or row.get('a3pPlanningData')):
        names = trainer_names(session_trainer(row))
        if names:
            staff['default'] = list(names)
    exam = trainer_names(row.get('ssiapExamTrainer')) if str(row.get('formation') or '').upper().startswith('SSIAP') else ()
    if exam:
        staff['exam'] = list(exam)
    return staff


def room_period(row):
    """Dates of the published in-person period, independent of module drafts."""
    cleared = row.get('catalogue_cleared_periods') or ()
    if 'onsite_start' in cleared or 'onsite_end' in cleared:
        return None
    try:
        lower, upper = date.fromisoformat(row['date_debut']), date.fromisoformat(row['date_fin'])
        full = row.get('formation') == 'A3P'
        first = date.fromisoformat(row.get('onsite_start') or (row['date_debut'] if full else ''))
        last = date.fromisoformat(row.get('onsite_end') or (row['date_fin'] if full else ''))
    except (KeyError, ValueError, TypeError):
        return None
    if lower <= first <= last <= upper and (last-first).days <= 365:
        return [first.isoformat(), last.isoformat()]


def align_room_slots(row, planning, slots, metadata):
    """An explicit room decision only. Never edit or move training modules."""
    config = row['sharedRoom']
    first, last = config['room_period']
    exams = set(metadata['exam_dates'])
    kept = [s for s in slots if first <= s['date'] <= last or s['date'] in exams]
    covered = {s['date'] for s in kept} | exams | set(config.get('holidays', ()))
    # Never turn an explicit online day into a physical reservation.
    covered.update(d['date'] for d in planning if d.get('slots'))
    day, until = date.fromisoformat(first), date.fromisoformat(last)
    while day <= until:
        if day.weekday() < 5 and day.isoformat() not in covered:
            kept.append(dict(date=day.isoformat(), start=config['start'], end=config['end'],
                             room_id=config['room_id']))
        day += timedelta(days=1)
    metadata.update(start=first, end=last)
    return kept


def _projection(row, include_unassigned=False, trainer_groups=None):
    """Preserve v2 exactly; v3 also publishes real slots awaiting a room."""
    old = projection_v1(row)
    metadata = session_metadata(row)
    config = row.get('sharedRoom') or {}
    planning = row.get('a3pPlanningData') if row.get('formation')=='A3P' else row.get('apsPlanningData')
    arrival_date = config.get('arrival_date') if config.get('arrival_room_id') else None
    if arrival_date in metadata['exam_dates']:
        arrival_date = None
    slots = [dict(s) for s in old['slots']]
    needs_schedule=False
    if planning:
        slots=[]
        if include_unassigned and not any(day.get('slots') for day in planning):needs_schedule=True
        for day in planning:
            for slot in day.get('slots') or []:
                modality=str(slot.get('modality') or day.get('modality') or '').lower().replace('-','').replace('_','')
                if modality in ('elearning','distanciel','remote','distance'):continue
                name=physical_name(slot.get('room') or day.get('room') or row.get('salle') or row.get('room'))
                room={'room_id':config['room_id']} if config.get('room_id') else {'room_name':name} if name else {}
                # Preserve a dated reception room when the timetable is
                # published later. Never move an exam or another day.
                if arrival_date and day['date'] == arrival_date:
                    room = {'room_id': config['arrival_room_id']}
                if not room and include_unassigned:room={'room_id':None}
                if room:
                    try:
                        start,end=clock(slot.get('start')),clock(slot.get('end'),True)
                        if include_unassigned and start>=end:raise RoomError('Complétez les horaires du présentiel.')
                        slots.append(dict(date=day['date'],start=start,end=end,**room))
                        if trainer_groups is not None:
                            names = tuple(dict.fromkeys(trainer_names(slot.get('trainer')) + trainer_names(slot.get('trainers'))))
                            if not names:
                                names = trainer_names(day.get('trainers') or day.get('trainer')
                                                      or (row.get('a3pTrainerName') if row.get('formation') == 'A3P' else None))
                            if names:
                                key = (day['date'], room.get('room_id'), room.get('room_name'), names)
                                trainer_groups.setdefault(key, []).append((start, end))
                    except RoomError:
                        if not include_unassigned or room.get('room_id') or room.get('room_name'):raise
                        needs_schedule=True
    if planning and config.get('room_period') and config['room_period'] == room_period(row):
        slots = align_room_slots(row, planning, slots, metadata)
    if include_unassigned and not planning and not slots:
        # Only explicit presence dates, weekdays and hours may become teaching
        # slots. A formation start alone must never invent a presence schedule.
        if metadata['start'] and metadata['end'] and config.get('start') and config.get('end') and config.get('weekdays'):
            slots=[dict(date=metadata['start'],start=clock(config['start']),end=clock(config['end'],True),room_id=None)]
        else:needs_schedule=True
    # Without a detailed timetable, an explicit presence range replaces the
    # old whole-formation range. Unknown existing ranges remain conservative.
    if not planning and metadata['start'] and metadata['end'] and slots:
        first,last=map(date.fromisoformat,(metadata['start'],metadata['end']))
        if not 0 <= (last-first).days <= 1100:
            raise RoomError('Complétez les dates du présentiel.')
        room={key:slots[0][key] for key in ('room_id','room_name') if key in slots[0]}
        start,end=(clock(config.get('start','08:00')),clock(config.get('end','18:00'),True)) if config else ('00:00','24:00')
        weekdays=config.get('weekdays',[0,1,2,3,4]) if config else list(range(7))
        slots=[dict(date=(first+timedelta(days=n)).isoformat(),start=start,end=end,**room)
               for n in range((last-first).days+1) if (first+timedelta(days=n)).weekday() in weekdays]
        if config.get('holidays'):
            slots = [slot for slot in slots if slot['date'] not in config['holidays']]
        # A break applies only to fallback reservations. Explicit timetable
        # entries take precedence, and exams are added independently below.
        if config.get('pause_start') and config.get('pause_end'):
            slots = [s for s in slots if not config['pause_start'] <= s['date'] <= config['pause_end']]
    if arrival_date and (not planning or config.get('room_period')):
        for slot in slots:
            if slot['date'] == arrival_date:
                slot['room_id'] = config['arrival_room_id']
                slot.pop('room_name', None)
    represented_exams=set()
    for day in planning or []:
        if day['date'] in metadata['embedded_exam_dates'] and any(s['date']==day['date'] for s in slots):
            represented_exams.add(day['date'])
    assumed=[]
    for exam in metadata['exam_dates']:
        if exam in represented_exams:
            continue
        name=physical_name(row.get('exam_room') or row.get('ssiapExamRoom') or row.get('salle') or row.get('room') or row.get('a3pRoom'))
        room={'room_id':config['room_id']} if config.get('room_id') else {'room_name':name} if name else {}
        if not room and slots:
            previous=sorted(slots,key=lambda s:s['date'])[-1]
            room={key:previous[key] for key in ('room_id','room_name') if key in previous}
        if not room:
            if not include_unassigned:continue
            room={'room_id':None}
        start=row.get('exam_start_time') or row.get('ssiapExamStartTime')
        end=row.get('exam_end_time') or row.get('ssiapExamEndTime')
        if not start or not end:
            start,end='00:00','24:00';assumed.append(exam)
        # A separate exam is reserved even outside the training period and
        # irrespective of the selected teaching weekdays.
        slots.append(dict(date=exam,start=clock(start),end=clock(end,True),**room))
    metadata['exam_full_day']=assumed
    if include_unassigned:metadata['needs_schedule']=needs_schedule
    canonical=dict(owner=old['owner'],title=metadata['name'],slots=sorted(slots,key=lambda s:json.dumps(s,sort_keys=True)),metadata=metadata)
    revision=hashlib.sha256(json.dumps(canonical,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return dict(canonical,revision=revision,legacy_revision=old['revision'],schema=2)


def projection_v2(row):
    return _projection(row)


def projection(row):
    """Carry venue changes through the same durable protocol as room changes."""
    trainer_groups = {}
    result = dict(_projection(row, True, trainer_groups), schema=3, compat_revision=projection_v2(row)['revision'])
    location = {
        'site': row.get('dirigeant_location') or row.get('dirigeant_location_label'),
        'venue': (row.get('a3pRoom') if row.get('formation') == 'A3P' else None) or row.get('salle') or row.get('room'),
        'exam_venue': row.get('exam_room') or row.get('ssiapExamRoom'),
    }
    location = {key: value.strip()[:300] for key, value in location.items() if isinstance(value, str) and value.strip()}
    if location:
        result['pre_location_revision'] = result['revision']
        result['metadata']['location'] = location
        canonical = {key: result[key] for key in ('owner', 'title', 'slots', 'metadata')}
        result['revision'] = hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    # Staff are refreshed from the saved timetable, independently of room holds.
    # Keep their names out of the reservation checksum, including for old sessions.
    result['metadata']['display_trainers'] = display_trainers(row, trainer_groups)
    return result


def empty_projection(item):
    empty = dict(owner=item['owner'], title=item['title'], slots=[],metadata=dict(item.get('metadata',{}),deleted=True))
    empty['metadata'].pop('display_trainers', None)
    return dict(empty, revision=hashlib.sha256(json.dumps(empty, sort_keys=True, ensure_ascii=False).encode()).hexdigest())


@contextmanager
def reserve_changes(changes):
    if not enabled():
        yield
        return
    tokens = []
    saving = False
    try:
        for old, new in changes:
            if old['revision'] == new['revision']:
                continue
            result = call('prepare', dict(new, previous_revision=old['revision'],previous_projection=old))
            if result.get('token'):
                tokens.append(result['token'])
        saving = True
        yield
    except BaseException:
        # A failed fsync can occur after rename: retain both sets until recovery.
        for token in ([] if saving else tokens):
            try:
                call('finish', dict(token=token, commit=False))
            except RoomError:
                log.warning('ROOM_ABORT_PENDING; rooms remain held until reconciliation')
        raise
    else:
        for token in tokens:
            try:
                call('finish', dict(token=token, commit=True))
            except RoomError:
                # The source has been durably saved. Never report a failed save
                # or release either reservation; a later locked save reconciles.
                log.warning('ROOM_COMMIT_PENDING; rooms remain held until reconciliation')


@contextmanager
def session_guard(current, candidate):
    if not enabled():
        yield
        return
    before = {str(s['id']): s for s in current['sessions']}
    after = {str(s['id']): s for s in candidate['sessions']}
    changes = []
    for sid in before.keys() | after.keys():
        if before.get(sid) == after.get(sid):
            continue
        old = projection(before[sid]) if sid in before else None
        new = projection(after[sid]) if sid in after else None
        # A new session has no central overrides. The next calendar refresh
        # imports its unassigned slots from the durable source via reconcile.
        if old is None and not any(slot.get('room_id') or slot.get('room_name') for slot in new['slots']):
            continue
        old, new = old or empty_projection(new), new or empty_projection(old)
        changes.append((old, new))
    with reserve_changes(changes):
        yield


def register(app, load_sessions, save_sessions, sessions_file):
    def authorized():
        token = os.environ.get('SHARED_ROOMS_TOKEN', '')
        if not token or not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer '+token):
            abort(403)

    @app.errorhandler(RoomError)
    def room_error(exc):
        if request.path.startswith('/api/') or request.is_json:
            return jsonify(ok=False, message=str(exc), conflicts=exc.conflicts), exc.status
        from flask import render_template
        return render_template('shared_room_error.html', message=str(exc), conflicts=exc.conflicts,
                               rooms_url=os.environ.get('BTS_ROOMS_URL', '').rstrip('/')+'/admin/salles'), exc.status

    @app.post('/api/shared-rooms/bootstrap')
    def bootstrap_rooms():
        authorized()
        # Prevent any source writer from slipping between snapshot and ledger seed.
        with _locked(sessions_file, exclusive=True):
            data = _read(sessions_file, False)
            owners = [projection(s) for s in data['sessions']]
            result = call('bootstrap', dict(owners=owners))
        return jsonify(ok=True, count=result['count'])

    @app.route('/api/shared-rooms/sessions', methods=['GET', 'POST'])
    def shared_room_sessions():
        authorized()
        if request.method == 'GET':
            rows = []
            with _locked(sessions_file, exclusive=True):
                data = _read(sessions_file, False)
                sources = data['sessions']
                projections = [projection(s) for s in sources]
                registry = call('reconcile', dict(owners=projections,complete=True))
            for source, p in zip(sources, projections):
                assignment=registry.get('assignments',{}).get(p['owner'],{})
                total=assignment.get('total',len(p['slots']))
                unassigned=assignment.get('unassigned',sum(not (s.get('room_id') or s.get('room_name')) for s in p['slots']))
                assigned=total-unassigned
                period = room_period(source)
                dates = {key:p['metadata'][key] for key in ('start','end','formation_start','formation','exam_dates','exam_full_day','needs_schedule')}
                generated = bool(source.get('a3pPlanningData') or source.get('apsPlanningData'))
                if period and not generated and not source.get('sharedRoom') and not p['metadata']['start']:
                    dates['start'], dates['end'] = period
                rows.append(dict(owner=p['owner'], title=p['title'], revision=p['revision'],
                                 name=source.get('display_name') or source.get('name') or source.get('nom') or source.get('formation') or 'Session',
                                 **dates, onsite_period=period,
                                 count=total, assigned=bool(total and not unassigned and not p['metadata']['needs_schedule']),
                                 assigned_count=assigned, unassigned_count=unassigned,
                                 generated=generated,
                                 config=source.get('sharedRoom') or {}))
            return jsonify(ok=True, sessions=rows, source='sessions', registry=registry)
        data = load_sessions()
        payload = request.get_json(silent=True) or {}
        owner = payload.get('owner', '')
        rid = payload.get('room_id')
        if not isinstance(rid, str) or not rid or len(rid) > 100:
            raise RoomError('Choisissez une salle dans le planning commun.')
        if isinstance(owner,str) and owner.startswith('session:'):
            row = next((s for s in data['sessions'] if str(s['id']) == owner[8:]), None)
            if not row or projection(row)['revision'] != payload.get('revision'):
                raise RoomError('La session a changé. Rechargez la liste.')
            start, end = clock(payload.get('start', '08:00')), clock(payload.get('end', '18:00'), True)
            weekdays = payload.get('weekdays', [0, 1, 2, 3, 4])
            if start >= end or not isinstance(weekdays, list) or not weekdays or any(type(d) is not int or d not in range(7) for d in weekdays):
                raise RoomError('Choisissez les jours et les horaires de présence.')
            config=dict(room_id=rid,start=start,end=end,weekdays=weekdays,assignment=secrets.token_urlsafe(16))
            if payload.get('room_period'):
                period = room_period(row)
                if not period or period != payload['room_period'] or row.get('formation') != 'A3P' or not row.get('a3pPlanningData'):
                    raise RoomError('Les dates de la fiche ont changé. Rechargez la session.')
                config['room_period'] = period
            if not (row.get('a3pPlanningData') or row.get('apsPlanningData')):
                metadata=session_metadata(row)
                try:
                    first=date.fromisoformat(payload.get('presence_start') or metadata['start'])
                    last=date.fromisoformat(payload.get('presence_end') or metadata['end'])
                except (ValueError,TypeError):
                    raise RoomError('Précisez les dates de début et de fin du présentiel.')
                if first>last or (last-first).days>1100 or (row.get('date_debut') and first<date.fromisoformat(row['date_debut'])):
                    raise RoomError('Vérifiez les dates du présentiel.')
                config.update(presence_start=first.isoformat(),presence_end=last.isoformat())
                if payload.get('pause_start') or payload.get('pause_end'):
                    try:
                        pause_start = date.fromisoformat(payload.get('pause_start'))
                        pause_end = date.fromisoformat(payload.get('pause_end'))
                    except (ValueError,TypeError):
                        raise RoomError('Indiquez les deux dates de l’interruption.')
                    if not first < pause_start <= pause_end < last:
                        raise RoomError('L’interruption doit se situer entre le début et la fin du présentiel.')
                    config.update(pause_start=pause_start.isoformat(), pause_end=pause_end.isoformat())
            if payload.get('holidays') and ('presence_start' in config or 'room_period' in config):
                dates = payload['holidays']
                if not isinstance(dates, list) or len(dates) > 48 or any(
                        not isinstance(d, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', d) for d in dates):
                    raise RoomError('Vérifiez les jours fériés.')
                config['holidays'] = sorted(set(dates))
            arrival = payload.get('arrival_room_id')
            if arrival:
                arrival_date = config.get('presence_start') or session_metadata(row)['start']
                if (not isinstance(arrival, str) or not arrival.strip() or len(arrival) > 100 or
                        not arrival_date or arrival_date != payload.get('arrival_date') or
                        arrival_date in session_metadata(row)['exam_dates']):
                    raise RoomError('Vérifiez la date et la salle du premier jour de présentiel.')
                if arrival != rid:
                    config.update(arrival_date=arrival_date, arrival_room_id=arrival)
                    candidate = projection(dict(row, sharedRoom=config))
                    if not any(s['date'] == arrival_date and s.get('room_id') == arrival for s in candidate['slots']):
                        raise RoomError('Aucun cours en présentiel à cette date. Vérifiez le premier jour et les jours cochés.')
            row['sharedRoom'] = config
            save_sessions(data)
        else:
            raise RoomError('Choisissez une session de la page Sessions.',status=400)
        return jsonify(ok=True, message='La salle est réservée pour cette session.')
