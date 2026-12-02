"""Заявка сопряжения без шлюза на связи: ввод кода до прихода шлюза, отмена, вышедший срок, неудачный возврат
линка, перезапуск агента посреди сопряжения, бот шлюза до кода (`join_wait`, `join_code`, `join_cancel`,
`join_bot_put`, `bot`, такт `slots.liveness`).

Цена ошибки: код, введённый раньше прихода шлюза, сжигает попытку или «принимается»; отменённая заявка
оставляет линк на ключах токена (шлюз с той командой придёт снова), а номер слота — занятым; час прошёл, а
заявка живёт; неудачный возврат линка молча забыт — линк висит на чужих ключах; после перезапуска агента заявка
пропадает или, наоборот, считается подтверждённой без сессии; токен бота, введённый до кода, теряется.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError

from .._make import TOKEN, link_name, why
from ._make import GW_ME, JOIN_TTL_S, SERVER_BOT_TOKEN, UNDO_NEW_FIRST, Session, code_for, first_of, link_steps, \
    secrets_in

PROGRESS = "evt_gateway_join_progress"
FAILED = "evt_gateway_join_failed"


def _progress(w, variant):
    return [e for e in w.events("slots").of(PROGRESS) if e.variant == variant]


# ── код до прихода шлюза ─────────────────────────────────────────────────────

def test_before_the_gateway_comes_the_code_waits_and_burns_no_try(w):
    j = w.issue().join
    assert w.slots.join_wait(1, j.id) == "wait"
    with w.acts():
        got = w.slots.join_code(1, j.id, "K7F-2QX")
    assert (got.result, got.left) == ("wait", m.JOIN_TRIES), "попытка сгорела без сессии шлюза"
    assert w.slots.join(1).left == m.JOIN_TRIES


def test_a_code_not_of_the_form_burns_no_try(w):
    j = w.issue().join
    with w.acts():
        got = w.slots.join_code(1, j.id, "?")
    assert (got.result, got.left) == ("format", m.JOIN_TRIES)


def test_a_code_for_no_join_is_gone(w):
    w.issue()
    with w.acts():
        got = w.slots.join_code(1, "f" * 16, "K7F-2QX")
    assert (got.result, got.join) == ("gone", None)
    assert w.slots.join_wait(1, "f" * 16) == "gone"
    assert w.slots.join_wait(2, "f" * 16) == "gone"


# ── отмена ───────────────────────────────────────────────────────────────────

def test_cancel_takes_the_link_back_and_frees_the_number(w):
    j = w.issue().join
    w.trail.clear()
    with w.acts():
        got = w.slots.join_cancel(1, j.id)
    assert got is not None and got.join.id == j.id
    assert got.revert.ok is True and (got.revert.end, got.revert.why) == ("", "")
    assert UNDO_NEW_FIRST in link_steps(w, link_name(1)), "линк обвязки остался на ключах токена"
    assert w.slots.joins() == [] and w.slots.join(1) is None
    assert w.slots.join_command(1, j.id) is None, "команда отменённой заявки действует"
    assert w.slots.join_peek() == 1


def test_cancel_closes_the_live_line_once(w):
    j = w.issue().join
    with w.acts():
        w.slots.join_cancel(1, j.id)
    closed = _progress(w, "closed")
    assert len(closed) == 1 and closed[0].fields["close"] == "cancel" and closed[0].fields["join"] == j.id


def test_cancel_twice_is_nothing_the_second_time(w):
    j = w.issue().join
    with w.acts():
        w.slots.join_cancel(1, j.id)
    w.trail.clear()
    with w.acts():
        assert w.slots.join_cancel(1, j.id) is None
    assert w.trail.names("core") == [], "повтор отмены снова трогал линк"
    assert len(_progress(w, "closed")) == 1


def test_cancel_of_no_join_is_none(w):
    with w.acts():
        assert w.slots.join_cancel(1, "f" * 16) is None


def test_cancel_of_a_replacement_keeps_the_slot_on_its_device(w):
    d = w.admin_device("Pi1")
    w.slot(1, d)
    j = w.issue("replace", 1).join
    w.trail.clear()
    with w.acts():
        got = w.slots.join_cancel(1, j.id)
    assert got.revert.ok is True
    assert ("link.slot_join", "revert") in link_steps(w, link_name(1)), "прежние ключи замены не вернулись"
    s = w.slots.get(1)
    assert (s.device, s.replacing) == (d, False), "отмена замены тронула слот"


# ── неудачный возврат линка ──────────────────────────────────────────────────

def _undo_refused(w):
    for op in ("link.slot_join", "link.slot_reset", "link.slot_rollback"):
        w.host_refuse(op, "failed", why="read", detail="DUMMY")


def test_a_failed_revert_is_in_the_answer_and_the_tick_repeats_it(w):
    """Правило 38: возврат не удался — такт повторяет; сказано один раз."""
    j = w.issue().join
    _undo_refused(w)
    with w.acts():
        got = w.slots.join_cancel(1, j.id)
    # отказ самой операции службы хоста: `Revert.end` пуст, `why` — её код (`HostRefusal.code`, договор `Revert`)
    assert (got.revert.ok, got.revert.end, got.revert.why) == (False, "", "failed"), "неудачный возврат назван удачным"
    w.trail.clear()
    w.tick("slots.liveness")
    w.tick("slots.liveness")
    assert link_steps(w, link_name(1)).count(UNDO_NEW_FIRST) >= 2, "такт не повторяет возврат линка"
    failed = [e for e in w.events("slots").of(FAILED) if e.variant == "revert_failed"]
    assert len(failed) <= 1, "о неудачном возврате сказано на каждом такте"


def test_a_failed_revert_by_the_term_is_told_once_with_the_host_refusal(w):
    """Возврат по сроку (не из чата) не удался: событие `revert_failed` один раз, полями отказа службы хоста."""
    w.issue()
    _undo_refused(w)
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    w.tick("slots.liveness")
    failed = [e for e in w.events("slots").of(FAILED) if e.variant == "revert_failed"]
    assert len(failed) == 1, "о неудачном возврате сказано не один раз"
    f = failed[0].fields
    assert (f["code"], f["reason"]) == ("failed", "read") and f["op"], "отказ службы хоста не назван полями"


def test_after_the_host_heals_the_tick_finishes_and_stops(w):
    j = w.issue().join
    _undo_refused(w)
    with w.acts():
        w.slots.join_cancel(1, j.id)
    for op in ("link.slot_join", "link.slot_reset", "link.slot_rollback"):
        w.host_heal(op)
    w.tick("slots.liveness")
    w.trail.clear()
    w.tick("slots.liveness")
    assert UNDO_NEW_FIRST not in link_steps(w, link_name(1)), "вернувшийся линк возвращают снова"
    assert w.slots.join_peek() == 1


# ── срок ─────────────────────────────────────────────────────────────────────

def test_within_the_hour_the_tick_keeps_the_join(w):
    j = w.issue().join
    w.clock.shift(seconds=JOIN_TTL_S - 60)
    w.tick("slots.liveness")
    assert [x.id for x in w.slots.joins()] == [j.id]
    assert w.slots.join_wait(1, j.id) == "wait"


def test_after_the_hour_the_tick_closes_the_join_and_takes_the_link_back(w):
    j = w.issue().join
    w.trail.clear()
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    assert w.slots.joins() == [] and w.slots.join_wait(1, j.id) == "gone"
    assert UNDO_NEW_FIRST in link_steps(w, link_name(1)), "линк просроченной заявки остался на ключах токена"
    closed = _progress(w, "closed")
    assert [e.fields["close"] for e in closed] == ["expired"]


def test_the_expiry_is_told_once(w):
    w.issue()
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    w.tick("slots.liveness")
    assert [e.variant for e in w.events("slots").of(FAILED)] == ["expired"], "о вышедшем сроке — не один раз"


def test_a_code_after_the_hour_closes_too(w):
    """Ввод кода после срока закрывает заявку сразу, не дожидаясь такта."""
    j = w.issue().join
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    with w.acts():
        got = w.slots.join_code(1, j.id, "K7F-2QX")
    assert got.result == "expired" and got.revert is not None and got.revert.ok is True
    assert w.slots.joins() == []


# ── перезапуск агента ────────────────────────────────────────────────────────

def test_a_restart_keeps_the_join_and_its_command(w):
    issued = w.issue()
    w2 = w.restart()
    assert [j.id for j in w2.slots.joins()] == [issued.join.id], "заявка пропала с перезапуском"
    assert w2.slots.join_command(1, issued.join.id) == issued.command


def test_after_a_restart_the_code_waits_for_a_new_session(w):
    """Живая сессия сопряжения — в памяти процесса: после перезапуска код ждёт, пока шлюз придёт снова."""
    j = w.issue().join
    w2 = w.restart()
    assert w2.slots.join_wait(1, j.id) == "wait"
    with w2.acts():
        assert w2.slots.join_code(1, j.id, "K7F-2QX").result == "wait"


def test_after_a_restart_the_hour_still_ends_the_join(w):
    j = w.issue().join
    w2 = w.restart()
    w2.clock.shift(seconds=JOIN_TTL_S + 60)
    w2.tick("slots.liveness")
    assert w2.slots.join_wait(1, j.id) == "gone"


# ── бот шлюза при сопряжении ─────────────────────────────────────────────────

def test_the_join_token_goes_to_a_number_without_a_row(w):
    w.issue()
    with w.acts():
        w.slots.join_bot_put(1, TOKEN, GW_ME)
    bot = w.slots.bot(1)
    assert (bot.slot, bot.token, bot.off) == (1, True, False)
    assert bot.identity == m.BotIdent(provider="telegram", handle=GW_ME.username, name=GW_ME.name), \
        "имя бота из ответа мессенджера потеряно"
    assert w.secrets().get("GW_BOT_TOKEN_1") == TOKEN, "токен не в секретах агента под номером слота"


def test_the_join_token_without_me_has_no_identity_yet(w):
    w.issue()
    with w.acts():
        w.slots.join_bot_put(1, TOKEN)
    assert w.slots.bot(1).identity is None, "имя бота выдумано без ответа мессенджера"


def test_a_join_token_of_the_server_bot_is_refused(w):
    w.issue()
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_bot_put(1, SERVER_BOT_TOKEN)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "server"
    assert w.slots.bot(1).token is False
    assert secrets_in(e.value.data, SERVER_BOT_TOKEN) == [], "токен — в данных отказа"


def test_a_join_token_not_of_the_form_is_refused(w):
    w.issue()
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_bot_put(1, "DUMMY-not-a-token-at-all")
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "form"


# ── история номера у маршрутизации при возврате ──────────────────────────────

def _accepted(w, **kw):
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    return j


def test_a_rolled_back_new_slot_clears_the_routing_history_of_its_number_with_the_row(w):
    """Ключи после верного кода не встали за час: строка нового слота уходит, номер снова свободен."""
    _accepted(w)
    seen: list[tuple[int, list[int]]] = []
    w.up.set("traffic.forget", lambda slot: seen.append((int(slot), [s.id for s in w.slots.list()])))
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    assert seen == [(1, [1])], "история номера не стёрта вместе с уходом строки"
    assert w.slots.list() == []


def test_a_cancel_or_an_expiry_before_the_code_forgets_nothing(w):
    j = w.issue().join
    with w.acts():
        w.slots.join_cancel(1, j.id)
    w.issue()
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    assert w.trail.of("traffic.forget") == []


def test_the_revert_of_a_replacement_forgets_nothing(w):
    w.slot(1, lan=["192.168.1.0/24"], lan_mode=True)
    _accepted(w, kind="replace", slot=1)
    w.trail.clear()
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    assert w.slots.get(1).replacing is False
    assert w.trail.of("traffic.forget") == []
