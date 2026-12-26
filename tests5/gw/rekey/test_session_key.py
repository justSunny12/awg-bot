"""Исход смены ключей решает ключ сессии, в которой ответил сервер, и сроки смены не зависят от шага часов хоста.

Цена ошибки: сервер ответил на новых ключах и убрал прежние, а такт в те же секунды вернул шлюзу прежний конфиг —
запись смены стёрта, стороны на разных ключах, линк мёртв до подключения командой на месте; синхронизация часов
сразу после загрузки срывает исправную смену.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import FAILED, K_NEW, K_OLD, RID, SERVER, STANDING, SWITCHED, keys_of, switched


def _live(w) -> str:
    return keys_of(w.scene.live).priv


def _returned(w) -> None:
    """Срок ответа вышел: такт вернул прежний конфиг."""
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert _live(w) == K_OLD


def test_an_answer_on_the_new_keys_over_the_returned_config_brings_the_new_one_back(w):
    switched(w.st, w.p)
    _returned(w)
    w.scene.session = K_NEW                               # сессия открыта до возврата конфига
    w.p.part.opened(SERVER)
    assert _live(w) == K_NEW, "сервер на новых ключах, шлюз остался на прежних"
    assert w.scene.said("link_done") == [] and w.p.api.busy() is True, "исход закреплён по мёртвой сессии"
    w.scene.session = None
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": True, "keys": "new"}]
    assert [e.kind for e in w.st.events.emitted if e.kind in (FAILED, SWITCHED)][-1] == SWITCHED
    assert w.p.api.state() is None


def test_a_busy_host_there_leaves_the_search_to_bring_it_back(w):
    switched(w.st, w.p)
    _returned(w)
    w.scene.session, w.scene.outcomes, w.scene.alive = K_NEW, ["busy"], False
    w.p.part.opened(SERVER)
    assert w.p.api.state().phase == "back", "запись смены стёрта при непоставленном конфиге"
    for _ in range(3):
        w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S + 1)
        w.p.tick()
    assert _live(w) == K_NEW


def test_an_answer_on_the_old_keys_over_the_new_config_does_not_fix_the_new(w):
    switched(w.st, w.p)
    w.scene.session = K_OLD
    w.p.part.opened(SERVER)
    assert _live(w) == K_OLD and w.scene.said("link_done") == []
    w.scene.session = None
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": False, "keys": "old"}]


def test_an_unknown_session_key_is_judged_by_the_standing_config(w):
    switched(w.st, w.p)
    w.scene.session, w.scene.live = "", STANDING
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": False, "keys": "old"}]


def test_a_clock_step_does_not_break_the_switch(w):
    ctx, mono = w.p.api._ctx, [50.0]
    ctx.monotonic = lambda: mono[0]
    switched(w.st, w.p)
    w.st.clock.shift(days=30)                             # синхронизация после загрузки
    mono[0] += 20
    w.p.tick()
    assert _live(w) == K_NEW and w.p.api.state().phase == "switched", "шаг часов сошёл за срок ответа сервера"
    mono[0] += rekey_model.SWITCH_S
    w.p.tick()
    assert _live(w) == K_OLD
