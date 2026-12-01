"""Сторож обновления и метки установщика: отметка жизни, откат сторожем, обрыв установки, откат и фиксация
ступени шлюза, уборка снимка данных.

Цена ошибки: новая версия подтверждает жизнь до первого ответа Telegram — сторож не откатит мёртвый бот; сервер
без бота Telegram («настроить позже») не подтверждает жизнь вовсе — сторож откатывает каждое обновление; «вернулась
прежняя версия» не приходит или приходит на каждом старте; метка отката с лишним ключом теряет событие;
«обновление прервалось» теряется; откат ступени шлюза «некуда» читается как «есть
куда»; отказ службы хоста при чтении «есть ли на что откатиться» превращается в «нет».
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.update.model import PrevData
from tests5.kit import refused

from ._make import NEWER, VERSION, ack, bare, step


def _again(u, **start):
    u.restart()
    u.st.start(**start)
    return u


# ── отметка жизни ────────────────────────────────────────────────────────────

def test_the_life_mark_is_set_once_per_process_and_commits_at_once(u):
    u.p.marks.guard()
    u.p.host.answer("update.alive", None)
    assert u.api.alive("telegram") is True
    assert u.p.marks.has("update-ok") and u.p.marks.text("update-ok").split()[0] == VERSION, \
        "отметка жизни не своей версией"
    assert u.api.alive("telegram") is False, "отметка жизни поставлена второй раз за процесс"
    assert u.p.host.ops().count("update.alive") == 1, "фиксация по отметке жизни — не один раз"


def test_without_an_armed_guard_the_life_mark_is_nothing(u):
    assert u.api.alive("channel") is False
    assert not u.p.marks.has("update-ok") and "update.alive" not in u.p.host.ops()


def test_a_server_without_a_telegram_adapter_marks_its_life_itself_after_the_socket(make):
    u = make(start=False)
    u.p.telegram.reset("adapter").answer("adapter", Adapter(on=False))
    u.p.marks.guard()
    u.p.host.answer("update.alive", None)
    u.st.start(after_listen=False)
    assert not u.p.marks.has("update-ok"), "отметка жизни раньше подъёма сокета"
    step(u.st, "updates.alive_self").run()
    assert u.p.marks.has("update-ok"), "сервер без бота не подтвердил жизнь — сторож откатит обновление"
    assert step(u.st, "updates.alive_self").after_listen is True


def test_a_server_with_a_telegram_adapter_waits_for_the_first_telegram_answer(make):
    u = make(start=False)
    u.p.marks.guard()
    u.st.start()
    assert not u.p.marks.has("update-ok"), "жизнь подтверждена без ответа Telegram"
    assert "update.alive" not in u.p.host.ops()


def test_the_gateway_has_no_self_life_step(make):
    u = make(role="gateway", start=False)
    assert "updates.alive_self" not in [s.name for s in u.st.built.starts]


# ── откат сторожем ───────────────────────────────────────────────────────────

def test_a_rollback_by_the_guard_is_told_with_its_window_and_mark(u):
    mark = u.p.marks.rolled(version=NEWER, prev=VERSION, minutes=10)
    _again(u, after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_rolled_back")
    assert len(told) == 1, "о возврате прежней версии не сказано (или сказано дважды)"
    f = told[0].fields
    assert (f["version"], f["prev"], f["window"], f["mark"]) == (NEWER, VERSION, 600, mark["at"])


def test_the_rollback_mark_stays_until_delivery_and_is_told_again(u):
    u.p.marks.rolled()
    _again(u, after_listen=False)
    assert u.p.marks.has("update-rolled-back"), "метка отката ушла до доставки"
    u.st.events.clear()
    u.st.tick("updates.fleet")
    assert u.st.events.of("evt_softwareUpdate_rolled_back"), "недоставленное «вернулась прежняя версия» не повторено"


def test_after_delivery_the_rollback_is_not_told_again(u):
    u.p.marks.rolled()
    _again(u, after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_rolled_back")[0]
    ack(u.st, "updates.rolled_told", told)
    assert not u.p.marks.has("update-rolled-back"), "доставленная метка осталась лежать"
    _again(u)
    u.st.tick("updates.fleet")
    assert u.st.events.of("evt_softwareUpdate_rolled_back") == [], "о возврате сказано после доставки"


def test_a_delivery_ack_drops_only_its_own_mark(u):
    """Пока шло подтверждение, сторож откатил ещё раз: подтверждение прежнего отката новую метку не снимает."""
    u.p.marks.rolled(at=None)
    _again(u, after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_rolled_back")[0]
    u.st.clock.shift(hours=1)
    newer = u.p.marks.rolled(at=u.st.clock.now())
    ack(u.st, "updates.rolled_told", told)
    assert u.p.marks.has("update-rolled-back") and u.p.marks.json("update-rolled-back")["at"] == newer["at"], \
        "подтверждение прежнего отката сняло метку следующего"


def test_a_rollback_mark_with_a_told_key_is_told_like_any_other(u):
    """Метку пишет только установщик, и сказанной он её не помечает: ключ `told`, поставленный руками, не прячет
    событие — иначе о возврате прежней версии не сказал бы никто."""
    mark = u.p.marks.rolled(told=True)
    _again(u, after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_rolled_back")
    assert [e.fields["mark"] for e in told] == [mark["at"]], "метка с ключом told разобрана без события"
    assert u.p.marks.has("update-rolled-back"), "метка ушла до доставки"


def test_the_gateway_takes_and_removes_the_rollback_mark(make):
    u = make(role="gateway")
    u.p.marks.rolled(version=NEWER, prev=VERSION, minutes=3)
    got = u.api.rolled_take()
    assert got is not None and (bare(got.version), bare(got.prev), got.minutes) == (NEWER, VERSION, 3)
    assert not u.p.marks.has("update-rolled-back")
    assert u.api.rolled_take() is None


def test_a_broken_rollback_mark_is_not_a_rollback(make):
    u = make(role="gateway")
    u.p.marks.put("update-rolled-back", "{")
    assert u.api.rolled_take() is None


@pytest.mark.parametrize("minutes, got", [(3, 3), (60, 60), (1, None), (61, None)])
def test_the_window_of_the_mark_follows_its_bounds(make, minutes, got):
    u = make(role="gateway")
    u.p.marks.rolled(minutes=minutes)
    assert u.api.rolled_take().minutes == got


# ── обрыв установки ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("variant", ["partial", "reverted", "reverted_with_data"])
def test_an_aborted_installation_is_told_once_and_its_mark_is_removed(u, variant):
    u.p.marks.put_json("update-aborted", {"variant": variant, "at": "2026-01-15T11:00:00+03:00"})
    _again(u, after_listen=False)
    assert u.st.events.kinds() == [("evt_softwareUpdate_install_aborted", variant)]
    assert not u.p.marks.has("update-aborted")
    _again(u, after_listen=False)
    assert u.st.events.of("evt_softwareUpdate_install_aborted") == [], "обрыв установки сказан второй раз"


# ── откат и фиксация по команде сервера (сторона шлюза) ──────────────────────

def test_revert_without_a_previous_version_refuses_no_prev(make):
    u = make(role="gateway")
    u.p.host.answer("update.revert_ready", False)
    e = refused(u.api.revert)
    assert (e.name, e.data["why"]) == ("failed", "no_prev")
    assert "update.revert" not in u.p.host.ops()


def test_revert_with_a_previous_version_orders_the_host_service(make):
    u = make(role="gateway")
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    u.api.revert()
    assert "update.revert" in u.p.host.ops()


def test_revert_ready_unknown_is_a_refusal_not_no(make):
    u = make(role="gateway")
    u.p.host.refuse("update.revert_ready", "failed", why="exit")
    e = refused(u.api.revert_ready)
    assert (e.name, e.data["via"], e.data["op"]) == ("unavailable", "core", "update.revert_ready"), \
        "не узнать — прочитано как «откатиться некуда»"


def test_commit_orders_the_host_service(make):
    u = make(role="gateway")
    u.p.host.answer("update.commit", None)
    u.api.commit()
    assert u.p.host.ops().count("update.commit") == 1


# ── снимок данных прежней версии ─────────────────────────────────────────────

def test_a_dropped_snapshot_is_told(u):
    u.p.host.answer("update.prev_sweep", PrevData(state="dropped", version=VERSION, until=None))
    u.st.tick("updates.prev_sweep")
    assert [e.fields.get("version") for e in u.st.events.of("evt_softwareUpdate_prev_data_dropped")] == [VERSION]


@pytest.mark.parametrize("state", ["none", "pending", "kept", "busy"])
def test_a_kept_snapshot_is_not_told(u, state):
    until = "2026-01-20T12:00:00+03:00" if state == "kept" else None
    u.p.host.answer("update.prev_sweep", PrevData(state=state, version=VERSION, until=until))  # type: ignore[arg-type]
    u.st.tick("updates.prev_sweep")
    assert u.st.events.of("evt_softwareUpdate_prev_data_dropped") == []


def test_a_refused_sweep_tells_nothing(u):
    """Отказ службы хоста — «не узнать», а не «убран»: события нет (отказ такта планировщик пишет в журнал)."""
    u.p.host.refuse("update.prev_sweep", "failed", why="exit")
    try:
        u.st.tick("updates.prev_sweep")
    except HostRefused:
        pass
    assert u.st.events.of("evt_softwareUpdate_prev_data_dropped") == []
