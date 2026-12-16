"""Dashboard links, counts and cards must describe the same subset."""
from datetime import date, timedelta
from html import unescape
import re

import pytest

import app
from services import cnaps_tracking, prefecture_exams


@pytest.fixture
def dashboard(monkeypatch):
    today = date.today()

    def session(sid, code, start, end, **extra):
        return dict(id=sid, formation=code, date_debut=start, date_fin=end,
                    date_exam="", jurys=[], steps=[], **extra)

    future = (today + timedelta(days=1)).strftime("%d/%m/%Y")
    yesterday = (today - timedelta(days=1)).isoformat()
    rows = [
        session("starts-ends-today", "A3P", today.isoformat(), today.isoformat()),
        session("future", "A3P", future, future),
        session("past", "A3P", yesterday, yesterday),
        session("manual-archive", "A3P", future, future, archived=True),
        session("other-course", "APS", future, future),
        session("incomplete", "A3P", "", ""),
    ]
    monkeypatch.setattr(app, "load_sessions", lambda: {"sessions": rows})
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
    return client


@pytest.mark.parametrize("status,expected", [
    ("toutes", {"starts-ends-today", "future", "past", "manual-archive", "incomplete"}),
    ("en-cours", {"starts-ends-today"}), ("a-venir", {"future"}),
    ("terminees", {"past", "manual-archive"}),
])
def test_combined_filters_match_cards_and_selected_total(dashboard, status, expected):
    response = dashboard.get("/sessions", query_string={"formation": "A3P", "statut": status})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert set(re.findall(r'data-session-id="([^"]+)"', html)) == expected
    selected = re.search(r'<a class="metric[^"]*" data-state="[^"]+"[^>]* aria-current="true">(.*?)</a>', html, re.S)
    assert f'<strong class="metric-value">{len(expected)}</strong>' in selected[1]
    assert 'href="/sessions?formation=A3P&amp;statut=a-venir#selection-sessions"' in html


def test_status_then_course_link_preserves_status_and_shows_empty_result(dashboard):
    html = dashboard.get("/sessions?statut=en-cours").get_data(as_text=True)
    link = re.search(r'<a class="chip" data-code="APS" href="([^"]+)"', html)
    empty = dashboard.get(unescape(link[1])).get_data(as_text=True)
    assert 'Aucune session pour cette sélection' in empty
    assert 'data-session-id="' not in empty
    assert 'Effacer les filtres' in empty


def test_sync_tab_groups_followups_and_keeps_card_links_and_permissions(dashboard, monkeypatch):
    monkeypatch.setattr(app, "ADMIN_USER", "owner")
    url = "/sessions?formation=A3P&statut=a-venir&cnaps=toutes"
    restricted = dashboard.get(url).get_data(as_text=True)
    assert 'href="#synchronisations"' in restricted
    assert 'id="edof"' not in restricted and 'id="ed-dialog"' not in restricted
    assert 'data-ed-card=' not in restricted

    with dashboard.session_transaction() as auth:
        auth["admin_email"] = "owner"
    page = dashboard.get(url).get_data(as_text=True)
    navigation, views = page.split('<div id="synchronisations"', 1)
    sync, listing = views.split('<div id="session-list"', 1)
    assert 'href="#selection-sessions" aria-controls="session-list"' in navigation
    assert 'href="#synchronisations" aria-controls="synchronisations"' in navigation
    assert re.findall(r'<section class="cn-panel[^"]*" id="([^"]+)"', sync) == ["cnaps", "edof", "prefecture"]
    assert 'id="cn-future"' in sync and 'id="catalogue"' not in sync
    assert 'Dernière modification' in sync and 'Dernier passage automatique' not in sync
    assert 'formation=A3P&amp;statut=a-venir&amp;cnaps=toutes#cn-future' in listing
    assert 'data-ed-card="future"' in listing
    assert 'data-url="/sessions/edof"' in sync
    assert 'Filtrer' not in sync and 'cn-filter' not in sync
    assert 'cn-stat cn-all' in sync and 'id="cn-other-course"' in sync
    old_link = dashboard.get("/sessions?formation=SSIAP&statut=terminees&cnaps=synchronisees").get_data(as_text=True)
    assert 'id="cn-future"' in old_link and 'id="cn-other-course"' in old_link
    assert 'id="ed-dialog"' in listing.split('</main>', 1)[1]


def test_compact_prefecture_badges_and_no_tracking_for_finished_cards(dashboard, monkeypatch):
    def training(sid, done=False):
        return dict(id=sid, formation="SSIAP", ssiap_level="1", date_debut="2099-01-03",
                    date_fin="2099-01-15", date_exam="2099-01-16", jurys=[],
                    steps=[dict(name=prefecture_exams.LABEL, done=done)])

    rows = [training("sent", True), training("todo"), dict(training("old"), archived=True)]
    monkeypatch.setattr(app, "load_sessions", lambda: {"sessions": rows})
    page = dashboard.get("/sessions?formation=SSIAP&statut=toutes").get_data(as_text=True)
    cards = page.split('<div id="session-list"', 1)[1]
    assert cards.count('class="session-sync"') == 2 and 'Voir le suivi' not in cards
    assert cards.count('>PRÉFECTURE OK</a>') == 1 and '>PRÉFECTURE À DÉCLARER</a>' in cards
    assert 'prefecture=tous#prefecture-sent' in cards and 'prefecture=tous#prefecture-todo' in cards


def test_cnaps_badge_requires_both_training_and_exam(dashboard, monkeypatch):
    row = dict(id="aps", formation="APS", date_debut="2099-01-02", date_fin="2099-01-10",
               date_exam="2099-01-11", steps=[], jurys=[])
    monkeypatch.setattr(app, "load_sessions", lambda: {"sessions": [row]})
    now = cnaps_tracking._now()
    source = cnaps_tracking._source(app, [row])
    entries = [["aps", k, "lu", str(i), source["aps"][k]["date"]] for i, k in enumerate(("F", "E"), 1)]
    state = cnaps_tracking._report({}, source, dict(jour=now.date().isoformat(), bilan="initial", fiches=entries), now)
    monkeypatch.setattr(cnaps_tracking, "_load", lambda services: (1, state))

    def listing():
        page = dashboard.get("/sessions?statut=a-venir").get_data(as_text=True)
        return page.split('<div id="session-list"', 1)[1]

    confirmed = listing()
    assert 'cnaps=toutes#cn-aps' in confirmed and '>CNAPS OK</a>' in confirmed
    row["date_exam"] = "2099-01-12"
    assert '>CNAPS À VÉRIFIER</a>' in listing()


def test_dashboard_opens_on_current_sessions_and_links_to_all(dashboard):
    html = dashboard.get("/sessions").get_data(as_text=True)
    assert 'id="global-default-zoom"' not in html
    assert re.findall(r'class="metric metric-([^"]+)"', html) == [
        "en-cours", "a-venir", "terminees", "toutes",
    ]
    assert re.findall(r'data-session-id="([^"]+)"', html) == ["starts-ends-today"]
    assert re.search(r'class="metric metric-en-cours"[^>]*aria-current="true"', html)
    all_link = re.search(r'class="metric metric-toutes"[^>]*href="([^"]+)"', html)
    html = dashboard.get(unescape(all_link[1])).get_data(as_text=True)
    assert re.findall(r'<article class="session-card"[^>]*data-state="([^"]+)"', html) == [
        "en-cours", "a-venir", "a-venir", "terminees", "terminees", "incomplet",
    ]
    assert 'Dates à compléter' in html
