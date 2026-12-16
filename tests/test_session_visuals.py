import re

import pytest

import app
from services import session_catalogue


def test_card_counts_use_registered_trainees_and_never_invent_zero(monkeypatch):
    calls = []
    rows = [
        dict(id='platform-aps', sold=13, capacity=12),
        dict(id='gestion-linked', sold=0), dict(id='platform-closed', sold=2, visibility='closed'),
        dict(id='platform-mask', sold=0, visibility='closed'),
        dict(id='platform-duplicate', sold=2), dict(id='platform-duplicate', sold=3),
        dict(id='platform-removed', sold=1, deleted=True),
        dict(id='platform-ssiap-recyclage', sold=6, slug='recyclage-ssiap-1'),
        dict(id='platform-missing', capacity=12),
    ]

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return dict(version=1, sessions=rows)

    def fetch(url, **options):
        calls.append(url)
        assert options['headers'] == {'Authorization': 'Bearer test-catalogue'}
        assert options['params'] == {'view': 'rosters'}
        return Reply()

    monkeypatch.setenv('SESSION_CATALOG_TOKEN', 'test-catalogue')
    monkeypatch.setattr(session_catalogue, '_next_counts_read', 0)
    monkeypatch.setattr(session_catalogue, '_counts_cache', None)
    monkeypatch.setattr(session_catalogue.requests, 'get', fetch)
    client = app.app.test_client()
    endpoint = '/sessions/effectifs.json'
    assert client.get(endpoint).status_code == 302
    assert not calls
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
    for _ in range(2):
        assert client.get(endpoint).get_json() == {
            'counts': {'platform-aps': 13, 'gestion-linked': 0, 'platform-closed': 2}}
    assert calls == [session_catalogue.AVAILABILITY_URL]
    monkeypatch.setattr(session_catalogue, '_next_counts_read', 0)

    def offline(*args, **kwargs):
        raise session_catalogue.requests.Timeout()

    monkeypatch.setattr(session_catalogue.requests, 'get', offline)
    response = client.get(endpoint)
    assert response.status_code == 503
    assert response.get_json() == {'counts': {}}


def test_past_effectifs_require_a_unique_period_and_respect_explicit_links(monkeypatch):
    base = dict(formation="APS", date_debut="2020-06-02", date_fin="2020-06-30", date_exam="2020-07-01")
    group = dict(id="old", **base)
    plans = [group]
    monkeypatch.setattr(app, "load_sessions", lambda: {"sessions":plans})
    row = dict(id="gestion-local", sold=7, slug="aps", centre="puget",
               start="2020-06-02", end="2020-06-30", exam="2020-07-01")
    rows = [row]
    counts = {"gestion-local":7, "platform-empty":0}
    monkeypatch.setattr(session_catalogue, "_read_rosters", lambda: (counts, rows))
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
    url = "/sessions/effectifs.json"
    assert client.get(url).json["counts"] == {"platform-empty":0}
    def history():
        return client.get(url+"?history=1").json["counts"]
    assert history() == {"platform-old":7, "platform-empty":0}
    plans.append(dict(id="other", **base))
    assert "platform-old" not in history()
    plans.pop()
    rows.append(dict(row, id="gestion-duplicate"))
    assert "platform-old" not in history()
    rows.pop()
    group["date_exam"] = "2020-07-02"
    assert "platform-old" not in history()
    group["catalogue_target_id"] = "local"
    assert history() == {"gestion-local":7, "platform-empty":0}
    group.update(base, catalogue_target_id="")
    counts["platform-old"] = 0
    assert history()["platform-old"] == 0


def test_occupancy_uses_the_same_capacity_and_default_marker_as_the_catalogue(monkeypatch):
    base = dict(formation="APS", date_debut="2098-01-05", date_fin="2098-02-05",
                date_exam="2098-02-06", steps=[], jurys=[])
    plans = [dict(base, id="standard"), dict(base, id="small", catalogue_capacity=10),
             dict(base, id="twelve", catalogue_capacity=12), dict(base, id="manual", formation="GENERAL")]
    monkeypatch.setattr(app, "load_sessions", lambda: {"sessions":plans})
    rows = {r["id"]:r for r in session_catalogue.rows(app, plans)}
    assert rows["standard"]["capacity"] == 12 and rows["standard"]["default_capacity"]
    assert rows["small"]["capacity"] == 10 and not rows["twelve"].get("default_capacity")
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
    html = client.get("/sessions?statut=toutes").text
    assert html.count('class="session-occupancy"') == 4 and 'effectifs.json?history=1' in html
    assert html.count('data-capacity="12"') == 2 and 'data-capacity="10"' in html
    assert html.count('title="Capacité par défaut du catalogue"') == 1
    assert html.count('data-capacity=""') == 1
    assert '0 libres' not in html and 'data-enrolled>—' in html
    assert session_catalogue.card_capacity(dict(base, catalogue_capacity=0)) == (None, False)


@pytest.mark.parametrize(('start', 'end', 'expected'), [
    ('2027-01-04', '2027-01-13', '4 – 13 janv. 2027'),
    ('14/01/2027', '08/02/2027', '14 janv. – 8 févr. 2027'),
    ('2026-12-28', '2027-01-05', '28 déc. 2026 – 5 janv. 2027'),
    ('2027-02-09', None, '9 févr. 2027'),
    (None, None, '—'),
])
def test_calendar_spans_keep_exact_dates(start, end, expected):
    assert app.session_calendar_span(start, end) == expected


def test_desp_periods_without_daily_slots_on_cards_detail_and_catalogue(monkeypatch):
    row = dict(id='puget', formation='DIRIGEANT', dirigeant_location='PUGET', steps=[], jurys=[],
               date_debut='2098-02-01', date_fin='2098-03-18', date_exam='2098-03-19',
               remote_start='2098-02-01', remote_end='2098-03-05',
               onsite_start='2098-03-08', onsite_end='2098-03-18')
    monkeypatch.setattr(app, 'load_sessions', lambda: dict(sessions=[row], jurys=[]))
    monkeypatch.setattr(app, 'save_sessions', lambda data: None)
    with app.app.test_client() as client:
        with client.session_transaction() as auth:
            auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
        for path in ('/sessions?formation=DIRIGEANT&statut=a-venir', '/sessions/puget'):
            result = client.get(path)
            assert result.status_code == 200
            milestones = re.findall(r'<small>(Distanciel|Présentiel|Examen)</small>\s*<b>([^<]+)</b>',
                                    result.get_data(as_text=True))
            assert milestones == [
                ('Distanciel', '1 févr. – 5 mars 2098'), ('Présentiel', '8 – 18 mars 2098'), ('Examen', '19 mars 2098')]
    published, = session_catalogue.rows(app, [row])
    assert all(published[field] == row[field] for field in session_catalogue.PERIODS)


def test_desp_uses_saved_periods_then_daily_slots_then_legacy_dates():
    row = dict(formation='DIRIGEANT', date_debut='2098-02-01', date_fin='2098-03-18',
               despPresentielStart='08/03/2098', date_distanciel_fin='05/03/2098')
    assert app.session_modality_date_range(row, 'elearning') == {'start': '2098-02-01', 'end': '2098-03-05'}
    assert app.session_modality_date_range(row, 'presentiel') == {'start': '2098-03-08', 'end': '2098-03-18'}
    row['apsPlanningData'] = [dict(date='2098-03-10', slots=[dict(modality='presentiel')])]
    assert app.session_modality_date_range(row, 'presentiel') == {'start': '2098-03-10', 'end': '2098-03-10'}
    row.update(onsite_start='2098-03-09', onsite_end='2098-03-15')
    assert app.session_modality_date_range(row, 'presentiel') == {'start': '2098-03-09', 'end': '2098-03-15'}
    row.update(onsite_start='', onsite_end='', catalogue_cleared_periods=['onsite_start', 'onsite_end'])
    assert app.session_modality_date_range(row, 'presentiel') is None


def test_missing_desp_periods_are_explicit_and_ssiap_keeps_full_attendance():
    row = dict(formation='DIRIGEANT', date_debut='2098-03-01', date_fin='2098-03-20',
               apsPlanningData=[dict(date='2098-02-15', slots=[dict(modality='elearning')])])
    with app.app.test_request_context():
        render = app.app.jinja_env.get_template('session_visuals.html').module.milestones
        html = render(row)
        assert html.count('À renseigner') == 2
        html = render({**row, 'formation': 'SSIAP1'})
        assert 'Distanciel' not in html and '1 – 20 mars 2098' in html


@pytest.mark.parametrize(('formation', 'sections', 'absent'), [
    ('APS', ('steps-section', 'aps-attendance-section', 'aps-contracts-section'), ('afc-dsf-section',)),
    ('A3P', ('a3p-contracts-section',), ('aps-contracts-section',)),
    ('AFC_APS_SSIAP', ('afc-dsf-section', 'aps-attendance-section'), ('steps-section',)),
    ('GENERAL', ('steps-section', 'jury-section'), ('aps-attendance-section', 'aps-contracts-section')),
])
def test_detail_links_match_available_panels(monkeypatch, formation, sections, absent):
    row = dict(id='sheet', formation=formation, date_debut='2027-01-04',
               date_fin='2027-02-08', date_exam='2027-02-09', steps=[], jurys=[])
    monkeypatch.setattr(app, 'load_sessions', lambda: dict(sessions=[row], jurys=[]))
    monkeypatch.setattr(app, 'save_sessions', lambda data: None)
    with app.app.test_client() as client:
        with client.session_transaction() as auth:
            auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
        response = client.get('/sessions/sheet')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Créer un visuel' not in html
    assert '/social-post/new' not in html
    for panel in ('session-overview', 'planning-section', *sections):
        assert f'href="#{panel}" data-sheet-link="{panel}"' in html
        assert f'id="{panel}" data-sheet-panel="{panel}"' in html
    for panel in absent:
        assert f'data-sheet-link="{panel}"' not in html


@pytest.mark.parametrize(('state', 'expected'), [
    ('missing', True), ('draft', True), ('expired', True),
    ('ongoing', False), ('signed', False),
])
def test_contract_alert_only_when_action_is_needed(state, expected):
    row = {'formation': 'APS'}
    if state != 'missing':
        row['apsTrainerContracts'] = [{'id':'c1', 'trainerName':'Test', 'yousign':{'status':state}}]
    assert app.session_trainer_contract_summary(row)['action_required'] is expected


def test_edit_inputs_use_saved_dates_in_both_formats():
    assert app.session_input_date('03/11/2026') == '2026-11-03'
    assert app.session_input_date('2026-12-09') == '2026-12-09'
    assert app.session_input_date('') == ''


@pytest.mark.parametrize(('states', 'label', 'tone'), [
    ([], 'Jurys 0/2 présents', 'session-alert'),
    (['present', 'absent', 'pending'], 'Jurys 1/2 présents', 'session-alert'),
    (['present', 'present', 'absent'], 'Jurys 2/2 présents', 'jury-complete'),
    (['present'] * 3, 'Jurys 3 présents (2 attendus)', 'jury-complete'),
])
def test_jury_badge_on_cards_overview_and_jury_tab(monkeypatch, states, label, tone):
    row = dict(id='jury-check', formation='APS', date_debut='2099-01-04',
               date_fin='2099-02-08', date_exam='2099-02-09', steps=[],
               jury_notification_status='notified' if states else 'to_notify',
               jurys=[dict(id=str(i), status=st, notified_at='2026-11-20') for i, st in enumerate(states)])
    monkeypatch.setattr(app, 'load_sessions', lambda: dict(sessions=[row], jurys=[]))
    monkeypatch.setattr(app, 'save_sessions', lambda data: None)
    with app.app.test_client() as client:
        with client.session_transaction() as auth:
            auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
        for path, occurrences in [('/sessions?statut=a-venir', 1), ('/sessions/jury-check', 2)]:
            response = client.get(path)
            assert response.status_code == 200
            html = response.get_data(as_text=True)
            assert html.count(f'class="jury-presence {tone}"') == occurrences
            assert html.count(f'<span>{label}</span>') == occurrences
            assert f'Absents : {states.count("absent")}' in html
            assert f'En attente de réponse : {states.count("pending")}' in html


@pytest.mark.parametrize(('formation', 'name', 'statuses', 'label'), [
    ('SSIAP1', '', ['pending', 'absent'], '0/1 présent'),
    ('SSIAP', 'SSIAP 1 novembre', ['present', 'pending'], 'Jury complet · 1/1 présent'),
    ('SSIAP 1', '', ['present', 'present'], 'Jury complet · 2 présents (1 attendu)'),
    ('SSIAP', 'SSIAP 2 novembre', ['present'], 'Jurys 1/2 présents'),
    ('SSIAP3', '', ['present'], 'Jurys 1/2 présents'),
])
def test_ssiap_jury_threshold(formation, name, statuses, label):
    row = dict(formation=formation, display_name=name, jurys=[dict(status=s) for s in statuses])
    with app.app.test_request_context():
        badge = app.app.jinja_env.get_template('session_visuals.html').module.jury_presence(row)
    assert label in badge
    assert ('jury-complete' in badge) == label.startswith('Jury complet')
    assert ('Jury à notifier' in badge) != label.startswith('Jury complet')


def test_afc_ssiap_jury_is_complete_while_aps_still_needs_another_member(monkeypatch):
    member = dict(id='j', status='present')
    row = dict(id='afc', formation='AFC_APS_SSIAP', date_debut='2099-01-04', date_fin='2099-03-01',
               date_exam='2099-03-01', steps=[], jurys=[],
               afc_exam_jurys={'aps': [dict(member)], 'ssiap1': [dict(member)]})
    monkeypatch.setattr(app, 'load_sessions', lambda: dict(sessions=[row], jurys=[]))
    monkeypatch.setattr(app, 'save_sessions', lambda data: None)
    with app.app.test_client() as client:
        with client.session_transaction() as auth:
            auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
        for path, count in [('/sessions?statut=a-venir', 1), ('/sessions/afc', 2)]:
            response = client.get(path)
            assert response.status_code == 200
            html = response.get_data(as_text=True)
            assert html.count('Jury complet · 1/1 présent') == count
            assert html.count('Jurys 1/2 présents') == count
            assert html.count('class="jury-presence jury-complete"') == count
