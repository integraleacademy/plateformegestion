"""Roomless actual sessions are projected without creating artificial schedules."""
from copy import deepcopy
import json

import pytest
from services import shared_rooms as rooms
from services.session_storage import load_session_store, save_session_store
from test_shared_rooms import source, linked, api


def unassigned():
    row=source();row.pop('sharedRoom');row['display_name']='APS JANVIER 2027'
    return row


def test_real_roomless_presence_and_exam_are_published_remote_and_drafts_excluded():
    s=unassigned();s.update(date_exam='2027-01-09',stagiaires=[{'nom':'PRIVATE'}],a3pPlanningEditorDraft=[{'date':'2027-02-01'}])
    s['apsPlanningData'].insert(0,dict(date='2026-12-01',modality='remote',slots=[dict(start='08:00',end='12:00')]))
    p=rooms.projection(s)
    assert p['slots']==[dict(date='2027-01-04',start='09:00',end='12:00',room_id=None),dict(date='2027-01-09',start='00:00',end='24:00',room_id=None)]
    assert p['metadata']['start']=='2027-01-04' and not p['metadata']['needs_schedule']
    assert p['metadata']['exam_full_day']==['2027-01-09']
    assert 'PRIVATE' not in json.dumps(p) and '2027-02-01' not in json.dumps(p)
    assert rooms.projection_v2(s)['slots']==[]


def test_partial_room_mapping_keeps_assigned_slots_and_single_embedded_exam():
    s=unassigned();s['apsPlanningData'][0]['slots'][0]['room']='Salle 1'
    s['apsPlanningData'].append(dict(date='2027-01-05',slots=[dict(start='09:00',end='12:00',category='EXAM_APS')]))
    s['date_exam']='2027-01-05'
    p=rooms.projection(s)
    assert p['slots']==[dict(date='2027-01-04',start='09:00',end='12:00',room_name='Salle 1'),dict(date='2027-01-05',start='09:00',end='12:00',room_id=None)]
    assert p['metadata']['exam_dates']==['2027-01-05'] and not p['metadata']['exam_full_day']


def test_unknown_schedule_appears_as_needs_schedule_without_fake_presence():
    s=unassigned();s.pop('apsPlanningData');s['date_exam']='2027-01-09'
    p=rooms.projection(s)
    assert p['metadata']['start'] is None and p['metadata']['needs_schedule']
    assert p['slots']==[dict(date='2027-01-09',start='00:00',end='24:00',room_id=None)]
    s.update(formation='DIRIGEANT',despPresentielStart='2027-01-04',date_fin='2027-01-08')
    p=rooms.projection(s)
    assert p['metadata']['start']=='2027-01-04' and p['metadata']['needs_schedule']
    assert len(p['slots'])==1  # Knowing dates alone does not invent daily hours.
    s['sharedRoom']=dict(presence_start='2027-01-04',presence_end='2027-01-08',start='08:30',end='16:00',weekdays=[0,2])
    p=rooms.projection(s)
    assert not p['metadata']['needs_schedule']
    assert {r['date'] for r in p['slots']}=={'2027-01-04','2027-01-06','2027-01-09'}
    assert all(r['room_id'] is None for r in p['slots'])


def test_incomplete_unassigned_hours_do_not_hide_other_sessions_or_invent_slots():
    s=unassigned();s['apsPlanningData'][0]['slots'][0].pop('end')
    p=rooms.projection(s)
    assert p['slots']==[] and p['metadata']['needs_schedule']
    s['apsPlanningData']=[dict(date='2027-01-04',slots=[])]
    assert rooms.projection(s)['metadata']['needs_schedule']
    s['apsPlanningData'][0]['slots']=[dict(start='09:00',end='12:00',modality='remote')]
    assert not rooms.projection(s)['metadata']['needs_schedule'] and not rooms.projection(s)['slots']


def test_exact_v2_hash_remains_compatible():
    assert rooms.projection(source())['compat_revision']=='71cc8ae3dd1b6f599335323697f2adb5bdce9dda40080a8cad1dc18471f4bc93'


def test_site_change_is_published_even_for_a_generic_title_and_room():
    session = dict(source(), formation='DIRIGEANT', display_name='Dirigeant', dirigeant_location='PARIS',
                   salle='Salle 1', exam_room='Salle des examens')
    paris = rooms.projection(session)
    puget = rooms.projection(dict(session, dirigeant_location='PUGET'))
    assert paris['metadata']['location'] == dict(site='PARIS', venue='Salle 1', exam_venue='Salle des examens')
    assert paris['revision'] != puget['revision'] and paris['slots'] == puget['slots']
    assert paris['pre_location_revision'] == puget['pre_location_revision'] == rooms._projection(session, True)['revision']


@pytest.mark.parametrize('formation,field', [('APS', 'apsPlanningData'), ('A3P', 'a3pPlanningData'),
                                             ('SSIAP1', 'apsPlanningData'), ('DIRIGEANT', 'apsPlanningData'),
                                             ('AFC_APS_SSIAP', 'apsPlanningData')])
def test_published_trainers_follow_saved_in_person_slots(formation, field):
    row = dict(id='school', formation=formation, date_debut='2027-01-04', date_fin='2027-01-04')
    def slot(start, end, name, **changes):
        return dict(start=start, end=end, trainer=name, room='Salle A', **changes)
    row[field] = [dict(date='2027-01-04', slots=[
        slot('08:30', '10:00', 'Anne Martin'), slot('10:00', '12:00', 'Anne Martin'),
        slot('13:00', '17:00', '', trainers=['Hugo Petit', 'Léa Vidal']),
        slot('17:00', '18:00', 'En ligne', modality='elearning')])]
    original = rooms.projection(row)
    staff = original['metadata']['display_trainers']
    assert staff == {'days': {'2027-01-04': [
        dict(room_name='Salle A', names=['Anne Martin'], spans=[['08:30', '12:00']]),
        dict(room_name='Salle A', names=['Hugo Petit', 'Léa Vidal'], spans=[['13:00', '17:00']])]}}
    row[field][0]['slots'][0]['trainer'] = 'Remplacement'
    changed = rooms.projection(row)
    assert changed['revision'] == original['revision']
    assert changed['metadata']['display_trainers'] != staff
    assert rooms.empty_projection(changed) == rooms.empty_projection(original)


def test_a3p_default_and_separate_ssiap_exam_are_scoped():
    row = dict(id='school', formation='A3P', date_debut='2027-01-04', date_fin='2027-01-04',
               a3pTrainerName='Léa Vidal', salle='Salle A')
    assert rooms.projection(row)['metadata']['display_trainers'] == {'default': ['Léa Vidal']}
    row['a3pPlanningData'] = [dict(date=row['date_debut'], slots=[dict(start='09:00', end='12:00')])]
    assert rooms.projection(row)['metadata']['display_trainers']['days'][row['date_debut']][0]['names'] == ['Léa Vidal']
    ssiap = dict(id='fire', formation='SSIAP1', salle='Salle A', date_debut='2027-01-04', date_fin='2027-01-05',
                 ssiapTrainer='Émilie Roy', ssiapExamTrainer='Hugo Petit', date_exam='2027-01-06')
    assert rooms.projection(ssiap)['metadata']['display_trainers'] == {'default': ['Émilie Roy'], 'exam': ['Hugo Petit']}


@pytest.mark.parametrize('remaining,assigned',[(1,False),(0,True)])
def test_sessions_api_uses_effective_central_room_overrides(api,monkeypatch,remaining,assigned):
    client,path,legacy,calls=api
    data=load_session_store(path);data['sessions']=[unassigned()];save_session_store(path,data)
    monkeypatch.setattr(rooms,'call',lambda *a:dict(assignments={'session:aps':dict(total=2,unassigned=remaining)}))
    response=client.get('/api/shared-rooms/sessions',headers={'Authorization':'Bearer test'})
    assert response.status_code==200,response.json
    row=response.json['sessions'][0]
    assert row['assigned'] is assigned and row['unassigned_count']==remaining and row['assigned_count']==2-remaining
    assert not row['needs_schedule']


def test_missing_presence_can_be_completed_and_assigned_from_shared_page(api):
    client,path,legacy,calls=api
    data=load_session_store(path);s=unassigned();s.pop('apsPlanningData');data['sessions']=[s];save_session_store(path,data)
    before=rooms.projection(s)
    result=client.post('/api/shared-rooms/sessions',headers={'Authorization':'Bearer test'},json=dict(owner=before['owner'],revision=before['revision'],room_id='r2',presence_start='2027-01-04',presence_end='2027-01-05',start='08:30',end='16:00',weekdays=[0,1]))
    assert result.status_code==200,result.json
    p=rooms.projection(load_session_store(path)['sessions'][0])
    assert not p['metadata']['needs_schedule'] and len(p['slots'])==2
    assert all(r['room_id']=='r2' and r['start']=='08:30' for r in p['slots'])
    assert [c[0] for c in calls]==['prepare','finish']


def test_deleted_incomplete_session_cannot_reappear_in_needs_schedule():
    s=unassigned();s.pop('apsPlanningData')
    removed=rooms.empty_projection(rooms.projection(s))
    assert not removed['slots'] and removed['metadata']['deleted']


def test_calendar_refresh_publishes_new_unassigned_session(api):
    client, path, _, calls = api
    data = load_session_store(path)
    row = dict(unassigned(), id='new-session')
    data['sessions'].append(row)
    save_session_store(path, data, reservation_guard=rooms.session_guard)
    assert not calls

    response = client.get('/api/shared-rooms/sessions', headers={'Authorization':'Bearer test'})
    assert response.status_code == 200
    action, payload = calls[0]
    assert action == 'reconcile' and payload['complete']
    assert rooms.projection(row) in payload['owners']


@pytest.mark.parametrize('existing,room', [(False, 'Salle 1'), (False, 'r2'), (True, None)])
def test_creation_with_room_and_edits_still_require_ledger(api, monkeypatch, existing, room):
    _, path, _, _ = api
    row = dict(unassigned(), id='check')
    if room == 'r2':
        row['sharedRoom'] = {'room_id': room}
    elif room:
        row['salle'] = room
    data = load_session_store(path)
    data['sessions'].append(row)
    if existing:
        save_session_store(path, data)
        row['display_name'] = 'New title'  # A central override may already exist.
    original = path.read_bytes()

    def offline(action, payload):
        assert action == 'prepare'
        raise rooms.RoomError('Planning indisponible', status=503)

    monkeypatch.setattr(rooms, 'call', offline)
    with pytest.raises(rooms.RoomError):
        save_session_store(path, data, reservation_guard=rooms.session_guard)
    assert path.read_bytes() == original


def test_presence_dates_are_proposed_without_writing_or_creating_courses(api):
    client, path, _, calls = api
    data = load_session_store(path)
    row = data['sessions'][0]
    row.pop('apsPlanningData')
    row.pop('sharedRoom')
    row.update(date_fin='2027-01-29', onsite_start='2027-01-15', onsite_end='2027-01-29')
    save_session_store(path, data)
    before = path.read_bytes()
    item = client.get('/api/shared-rooms/sessions', headers={'Authorization': 'Bearer test'}).json['sessions'][0]
    assert (item['start'], item['end']) == ('2027-01-15', '2027-01-29')
    assert item['needs_schedule'] and not item['assigned']
    assert rooms.projection(row)['slots'] == [] and path.read_bytes() == before
    assert rooms.room_period(dict(row, catalogue_cleared_periods=['onsite_start'])) is None


def test_explicit_a3p_room_period_preserves_module_times_exam_and_source(api):
    client, path, _, calls = api
    data = load_session_store(path)
    row = data['sessions'][0]
    row.pop('apsPlanningData')
    row.update(formation='A3P', date_debut='2027-10-28', date_fin='2027-11-03', date_exam='2027-11-04',
               a3pPlanningData=[dict(date=d, slots=[dict(start='08:30', end='11:00')])
                                for d in ['2027-10-25','2027-10-28']] +
                                [dict(date='2027-10-29', slots=[dict(modality='remote')])])
    save_session_store(path, data)
    original = deepcopy(row)
    body = dict(owner='session:aps', room_id='r2', revision=rooms.projection(row)['revision'],
                room_period=['2027-10-27','2027-11-03'], holidays=['2027-11-01'])
    def reserve():
        return client.post('/api/shared-rooms/sessions',json=body,headers={'Authorization':'Bearer test'})
    assert reserve().status_code == 409 and calls == []
    body['room_period'] = ['2027-10-28','2027-11-03']
    assert reserve().status_code == 200
    updated = load_session_store(path)['sessions'][0]
    assert dict(updated, sharedRoom=original['sharedRoom']) == original
    result = rooms.projection(updated)
    assert [(s['date'], s['start'], s['end']) for s in result['slots']] == [
        ('2027-10-28','08:30','11:00'), ('2027-11-02','08:00','18:00'),
        ('2027-11-03','08:00','18:00'), ('2027-11-04','00:00','24:00')]
    assert result['metadata']['start'] == '2027-10-28'
    assert result['metadata']['end'] == '2027-11-03'
    assert [a for a, _ in calls] == ['prepare','finish']


def test_holidays_only_skip_fallback_lessons_not_exam():
    row = dict(id='test', formation='SSIAP1', date_debut='2028-04-14', date_fin='2028-04-27',
               date_exam='2028-04-28', sharedRoom=dict(room_id='r3', start='08:00', end='18:00',
                                                       holidays=['2028-04-17', '2028-04-28']))
    result = rooms.projection(row)
    assert len(result['slots']) == 10
    assert result['slots'][-1]['date'] == '2028-04-28'
    assert '2028-04-17' not in [s['date'] for s in result['slots']]


def test_break_for_fallback_never_cancels_exam_or_detailed_slots(api):
    client, path, _, calls = api
    data = load_session_store(path)
    row = data['sessions'][0]
    row.pop('apsPlanningData')
    row.update(formation='A3P',date_debut='2027-06-07',date_fin='2027-08-10',date_exam='2027-08-11')
    save_session_store(path, data)
    body = dict(owner='session:aps', room_id='r1', revision=rooms.projection(row)['revision'],
                presence_start='2027-06-08',presence_end='2027-08-10',holidays=['2027-07-14'])
    def reserve(**params):
        return client.post('/api/shared-rooms/sessions',json=dict(body,**params),headers={'Authorization':'Bearer test'})
    assert reserve(pause_start='2027-06-21').status_code == 409
    assert reserve(pause_start='2027-06-21', pause_end='2027-08-11').status_code == 409
    assert not calls
    assert reserve(pause_start='2027-06-21', pause_end='2027-06-25').status_code == 200
    updated = load_session_store(path)['sessions'][0]
    days = [s['date'] for s in rooms.projection(updated)['slots']]
    assert not any('2027-06-21' <= d <= '2027-06-25' or d == '2027-07-14' for d in days)
    assert '2027-06-18' in days and '2027-06-28' in days and days[-2:] == ['2027-08-10','2027-08-11']
    updated['date_exam'] = '2027-06-24'
    assert '2027-06-24' in [s['date'] for s in rooms.projection(updated)['slots']]
    updated['a3pPlanningData'] = [dict(date='2027-06-22', slots=[dict(start='08:30',end='11:00')])]
    assert [s['date'] for s in rooms.projection(updated)['slots']] == ['2027-06-22','2027-06-24']


def test_first_day_room_checked_together_with_main_room_and_retained_after_timetable(api):
    client, path, _, calls = api
    data = load_session_store(path)
    row = data['sessions'][0]
    row.pop('apsPlanningData')
    row.update(formation='A3P', date_debut='2027-06-07', date_fin='2027-08-10', date_exam='2027-08-11',
               sharedRoom=dict(room_id='r1', presence_start='2027-06-08', presence_end='2027-08-10',
                               start='08:00', end='18:00', weekdays=[0,1,2,3,4], holidays=['2027-07-14'],
                               pause_start='2027-06-21', pause_end='2027-06-25'))
    save_session_store(path, data)
    old = rooms.projection(row)
    body = dict(row['sharedRoom'], owner=old['owner'], revision=old['revision'], arrival_room_id='r1c',
                arrival_date='2027-06-07', presence_start='2027-06-07')
    def reserve(**params):
        return client.post('/api/shared-rooms/sessions',json=dict(body,**params),headers={'Authorization':'Bearer test'})
    assert reserve(arrival_date='2027-06-08').status_code == 409
    assert reserve(holidays=['2027-06-07']).status_code == 409
    assert reserve(weekdays=[1, 2, 3, 4]).status_code == 409
    assert reserve(arrival_room_id=['r1c']).status_code == 409
    assert not calls
    assert reserve().status_code == 200
    updated = load_session_store(path)['sessions'][0]
    new = rooms.projection(updated)
    assert new['metadata']['start'] == '2027-06-07'
    assert new['slots'][0] == dict(room_id='r1c',date='2027-06-07',start='08:00',end='18:00')
    assert new['slots'][1:] == old['slots']
    assert len(new['slots']) == 42 and new['slots'][-1]['room_id'] == 'r1'
    assert [a for a, _ in calls] == ['prepare', 'finish']
    assert calls[0][1]['slots'] == new['slots']
    updated['a3pPlanningData'] = [dict(date=d, slots=[dict(start='08:30',end='12:30',trainer='X'),
                                                  dict(start='13:00',end='15:00')])
                                  for d in ['2027-06-07','2027-06-08']]
    detail = rooms.projection(updated)
    assert [s['room_id'] for s in detail['slots']] == ['r1c', 'r1c', 'r1', 'r1', 'r1']
    assert detail['metadata']['display_trainers']['days']['2027-06-07'][0]['room_id'] == 'r1c'
    updated['a3pPlanningData'].pop(0)
    assert all(s['room_id'] == 'r1' for s in rooms.projection(updated)['slots'])
