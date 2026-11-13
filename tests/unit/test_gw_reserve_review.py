"""Агент шлюза и резерв после ревью (domain/gateway/reserve/store.py): линк к
резерву, не поднявшийся при применении раздела, — раздел принят, повтор
тактом раз в минуту; прежняя очередь заметок (`pending_notes`), оставшаяся на
диске после обновления, — строкой журнала каждая запись и без отправки, ключ
снят первым тактом; своё о ходе дел переживает новый документ.

Обвязка — `gw`/`host` из test_gw_reserve_agent (база, rsvlink и запись
DNS подменены).

Цена ошибки: отказ подъёма линка как отказ раздела — сервер AWG считает
раздел отвергнутым до смены отпечатка, шлюз без резерва; без повтора — линк
не встанет, пока не придёт новый документ; запись прежней очереди, отправленная
после обновления, — устаревшее «пользователи переехали» без переезда; стёртая
молча (новым документом до первого такта) — администратор не узнает, что
недоставленное было.
"""
from __future__ import annotations

import pytest

from awgbot.domain.gateway.reserve import store as store_mod
from awgbot.infra.gwguard import rsv as rsvlink
from awgbot.proto import events as ev
from tests import eventkit
from tests.unit.test_gw_reserve_agent import _checked, gw, host

pytestmark = pytest.mark.unit
__all__ = ["gw", "host"]


# ── линк к резерву: повтор ──────────────────────────────────────────────────

@pytest.fixture()
def failing_up(host, monkeypatch):
    state = {"fail": "имя резерва не резолвится"}

    def up(conf, admin_ips=None):
        if state["fail"]:
            raise rsvlink.RsvError(state["fail"])
        return host._up(conf, admin_ips)
    monkeypatch.setattr(rsvlink, "up", up)
    return state


def test_a_link_that_does_not_come_up_keeps_the_section_and_says_it_will_retry(gw, host, failing_up):
    host.link = False
    res = gw.reserve_apply(_checked(gw.conf.replace("Jc = 5", "Jc = 6")))
    sec = gw.reserve_section()
    assert sec.get("conf") and sec.get("link_pending") == "имя резерва не резолвится", "раздел отвергнут из-за подъёма"
    assert "повторю" in res["note"], res


def test_the_link_is_retried_once_a_minute_and_a_snapshot_goes_when_it_is_up(gw, host, failing_up):
    host.link = False
    gw.reserve_apply(_checked(gw.conf.replace("Jc = 5", "Jc = 6")))
    assert gw.reserve_link_retry_tick(now=1000.0) == []
    assert gw.reserve_link_retry_tick(now=1030.0) == [] and host.ups[-1:] != ["x"]
    failing_up["fail"] = ""
    ups = len(host.ups)
    assert gw.reserve_link_retry_tick(now=1030.0) == [], "повтор чаще раза в минуту"
    assert len(host.ups) == ups
    assert gw.reserve_link_retry_tick(now=1061.0) == [("push",)], "линк встал — серверу не ушёл снимок"
    assert "link_pending" not in gw.reserve_section()
    assert gw.reserve_link_retry_tick(now=2000.0) == [], "встал — повторять нечего"


def test_a_link_that_vanished_from_the_host_is_raised_again(gw, host):
    host.link = False
    assert gw.reserve_link_retry_tick(now=5000.0) == [("push",)] and host.link


# ── прежняя очередь заметок ─────────────────────────────────────────────────

LEGACY = [{"id": "a1", "text": "🔴 DUMMY: пользователи переехали на резерв «Beta» — запись", "sound": True,
           "silent": False, "critical": True, "cond": {"open": True}, "at": "2026-10-30T10:05:00+03:00",
           "tried": 1.0, "kind": "evt_gateway_users_moved_to_reserve", "variant": "dead"},
          {"id": "b2", "text": "📨 DUMMY: аплинк молчит", "sound": False, "silent": True, "critical": False,
           "cond": {"tg_via": "2026-10-30T10:05:00+03:00"}, "at": "2026-10-30T10:05:00+03:00", "tried": 1.0},
          "не запись"]


def _legacy(gw) -> None:
    cur = gw.reserve_section()
    cur["pending_notes"] = list(LEGACY)
    store_mod._write(cur, gw._RSV_STORE)


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "прежней очереди" in r.getMessage()]


def test_the_legacy_note_queue_is_logged_and_dropped_on_the_first_tick(gw, host, caplog):
    """Запись прежней очереди полей события не несёт — шаблоном её не перерисовать, а её условие
    к обновлению уже прошло: строка журнала с именем события и началом текста, без отправки."""
    import logging
    _legacy(gw)
    with caplog.at_level(logging.WARNING):
        acts = gw.reserve_watch_tick(now=1000.0)
        again = gw.reserve_watch_tick(now=1005.0)
    lines = _lines(caplog)
    assert len(lines) == 2, lines
    assert "evt_gateway_users_moved_to_reserve.dead" in lines[0] and LEGACY[0]["text"][:20] in lines[0], lines
    assert LEGACY[1]["text"] in lines[1], lines
    assert "pending_notes" not in gw.reserve_section(), "ключ прежней очереди остался"
    assert not [a for a in acts + again if a[0] == "notify"], "запись прежней очереди отправлена"
    assert eventkit.queued(gw) == [], "запись прежней очереди стала событием"


def test_the_legacy_queue_survives_a_new_document_until_the_first_tick(gw, host, caplog):
    import logging
    _legacy(gw)
    gw.reserve_apply(_checked(gw.conf, state="serving", move=9))
    assert len(gw.reserve_section().get("pending_notes") or []) == len(LEGACY), "новый документ стёр записи молча"
    with caplog.at_level(logging.WARNING):
        gw.reserve_watch_tick(now=1000.0)
    assert len(_lines(caplog)) == 2 and "pending_notes" not in gw.reserve_section()


def test_without_the_legacy_queue_the_tick_writes_nothing(gw, host, caplog):
    import logging
    with caplog.at_level(logging.WARNING):
        gw.reserve_watch_tick(now=1000.0)
    assert _lines(caplog) == []


# ── решение о пересылке: факт записи не прочитался ──────────────────────────

def _moved(gw) -> list:
    """Т-РА3, выпущенные шагом (забраны из очереди событий): что сказал именно он."""
    return [e for e in eventkit.take(gw) if e.kind == ev.evt_gateway_users_moved_to_reserve]


@pytest.mark.parametrize("was_open", [False, True])
def test_an_unreadable_record_fact_changes_nothing(gw, host, monkeypatch, was_open):
    """Факт записи не прочитался и кэша нет: ни открыть (переезда, может, и
    не было), ни закрыть (пользователи, может, уже у резерва)."""
    host.open = ["198.51.100.0/24"] if was_open else []
    monkeypatch.setattr(gw, "reserve_record_fact", lambda *a, **k: None)
    acts = gw.reserve_state_in("serving", 3)
    assert not [a for a in acts if a and a[0] in ("open", "close")], acts


def test_clients_moved_is_told_once_per_move_on_any_opening(gw, host):
    """Т-РА3 — при открытии пересылки (по слову резерва или по такту) один раз
    на номер переезда: закрылась и открылась снова в том же переезде — молчим."""
    host.fact = True
    host.run(gw.reserve_state_in("serving", 3))
    assert host.open and len(_moved(gw)) == 1
    host.open = []                                            # пересылку закрыли (обрыв, перезапуск обвязки)
    host.run(gw.reserve_forward_decide())
    assert host.open and _moved(gw) == [], "Т-РА3 второй раз в том же переезде"
    host.open = []
    gw.reserve_state_in("idle", 3)
    host.run(gw.reserve_state_in("serving", 4))
    assert len(_moved(gw)) == 1, "новый переезд не объявлен"


# ── отпечаток раздела ───────────────────────────────────────────────────────

def test_the_section_print_covers_the_peer_host_record_name_and_slot(gw, host):
    """Отпечаток раздела в снимке — по нему сервер решает, принят ли раздел:
    смена адреса резерва, записи, имени или слота без смены отпечатка — шлюз
    живёт на прежних, а сервер считает раздел доставленным."""
    base = gw.reserve_print()
    assert base
    for field, value in (("peer_host", "198.51.100.99"), ("record", "vpn-z.example.org"), ("name", "Gamma"),
                         ("slot", 2)):
        gw.reserve_apply(_checked(gw.conf, **{field: value}))
        assert gw.reserve_print() != base, f"{field} не входит в отпечаток раздела"
        base = gw.reserve_print()
