"""Когда документ уходит шлюзу и как растёт его поколение (`slots.md` II.3 `cfg`, `channel_touch`; правила 19, 20,
25): документ — по расхождению отпечатков снимка с желаемым, один раз за сессию на отпечаток; поколение — только
при смене отпечатка; состояние документа пересчитывают действия и такт, чтение не пишет; вход документа у модулей
выше слотов (резерв, маршрутизация) меняется вызовом `channel_touch`.

Цена ошибки: документ уходит на каждом снимке (шлюз переприменяет обвязку и рвёт локальную сеть) или не уходит
вовсе после правки; «конфигурация №18» превращается в «№4000» от открытия карточки; смена раздела резерва не
доезжает до шлюза, и кворум голосует по старому составу.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from .._make import TOKEN, TOKEN_2, why
from ._make import Sess, doc_of, first_doc, reserve_section, settled


def _cfgs(words):
    return [m for m in words if m.kind == "cfg"]


# ── по отпечаткам ────────────────────────────────────────────────────────────

def test_a_snapshot_with_the_same_prints_brings_no_document(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    s.delta(egress_ok=True)
    assert _cfgs(s.settle()) == [], "всё совпадает, а документ уходит снова"
    assert w.slots.cfg(1).due == []


def test_the_same_document_goes_once_per_session(w):
    """Шлюз не ответил и снова прислал прежние отпечатки — тот же документ в этой сессии второй раз не едет."""
    w.usable_slot(1)
    s = Sess(w, 1)
    first_doc(s)
    s.delta(egress_ok=False)
    s.delta(egress_ok=True)
    assert _cfgs(s.settle()) == [], "тот же документ ушёл в той же сессии повторно"


def test_a_new_session_brings_the_due_document_again(w):
    """Отметка «послано» живёт сессию: после переподключения расходящийся документ уходит снова."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    s.close()
    s2 = Sess(w, 1)
    assert first_doc(s2).hash == d.hash, "после переподключения расходящийся документ не ушёл"


def test_a_section_drift_in_the_snapshot_brings_the_document(w):
    """Отпечаток одного раздела в снимке разошёлся с желаемым (на шлюзе поменяли руками) — документ уходит."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    start = len(s.got)
    s.delta(cfg={"gen": d.gen, "env": "0" * 16})
    assert _cfgs(s.got[start:] + s.settle()), "расхождение раздела не вернуло документ"
    assert "env" in w.slots.cfg(1).due


def test_without_a_snapshot_nothing_is_due(w):
    w.usable_slot(1)
    assert w.slots.cfg(1).due == [], "документ «уйдёт» шлюзу, о котором ничего не известно"


# ── поколение ────────────────────────────────────────────────────────────────

def test_the_generation_grows_only_when_the_document_changes(w):
    """Повторное чтение и пересчёт того же документа номер не двигают; каждая смена — плюс один, и возврат к
    прежнему значению — тоже смена (новый номер, а не прежний)."""
    w.usable_slot(1)
    w.slots.channel_touch(1)                         # документ слота собран (так его собирает сопряжение)
    g0 = w.slots.cfg(1).gen
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).gen == g0, "пересчёт того же документа сдвинул поколение"
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN)
    g1 = w.slots.cfg(1).gen
    assert g1 == g0 + 1
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN_2)
        w.slots.bot_put(1, TOKEN)
    assert w.slots.cfg(1).gen == g1 + 2, "возврат к прежнему токену не дал нового номера"


def test_an_action_shows_in_cfg_at_once_without_a_tick(w):
    """Правило 20 (новое): действие, меняющее вход документа, само пересчитывает состояние — чтение `cfg` видит
    новое без такта."""
    w.usable_slot(1)
    g0 = w.slots.cfg(1).gen
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN)
    assert w.slots.cfg(1).gen == g0 + 1, "новое состояние документа видно только после такта"


def test_reading_cfg_writes_nothing(w):
    """Чтение не пишет (прежнее `card` писало поколение при чтении): ни одного коммита."""
    w.usable_slot(1)
    w.slots.cfg(1)
    commits = []
    w.kernel.on_commit(commits.append)
    for _ in range(3):
        w.slots.cfg(1)
        w.slots.drift(1)
    assert commits == [], "чтение документа записало в базу"


# ── вход документа у модулей выше слотов ─────────────────────────────────────

def test_a_reserve_change_reaches_the_document_by_channel_touch(w):
    """Смену раздела сообщает резерв вызовом `channel_touch(slot)`: без него документ прежний, с ним — новый."""
    w.usable_slot(1)
    body, pr, _ = reserve_section("idle")
    w.up.set("sections.of", lambda slot: {"reserve": (body, pr)})
    w.slots.channel_touch(1)
    g0 = w.slots.cfg(1).gen
    body2, pr2, _ = reserve_section("away")
    w.up.set("sections.of", lambda slot: {"reserve": (body2, pr2)})
    assert w.slots.cfg(1).gen == g0, "чтение пересобрало документ"
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).gen == g0 + 1


def test_channel_touch_without_a_slot_recomputes_every_usable_slot(w):
    w.usable_slot(1)
    w.usable_slot(2)
    before = {n: w.slots.cfg(n).gen for n in (1, 2)}
    body, pr, _ = reserve_section("away")
    w.up.set("sections.of", lambda slot: {"reserve": (body, pr)})
    w.slots.channel_touch()
    assert {n: w.slots.cfg(n).gen for n in (1, 2)} == {n: g + 1 for n, g in before.items()}


def test_channel_touch_delivers_the_new_document_to_a_gateway_on_line(w):
    """Шлюз на связи получает новый документ сейчас, а не на следующем такте."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    body, pr, sec = reserve_section("away")
    w.up.set("sections.of", lambda slot: {"reserve": (body, pr)})
    start = len(s.got)
    w.slots.channel_touch(1)
    got = _cfgs(s.got[start:] + s.settle())
    assert got and doc_of(got[-1]).reserve == sec, "новый раздел резерва не доехал до шлюза на связи"


def test_channel_touch_sends_the_role_when_the_active_slot_changed(w):
    """Активный слот сменился (маршрутизация зовёт `channel_touch`) — слово `role` с новым признаком сейчас."""
    w.usable_slot(1)
    s = Sess(w, 1)
    assert s.first.kind == "role"
    active = s.first.body["active"]
    w.up.set("traffic.active", None if active else 1)
    start = len(s.got)
    w.slots.channel_touch()
    roles = [m for m in s.got[start:] + s.settle() if m.kind == "role"]
    assert roles and roles[-1].body["active"] is (not active)


def test_the_role_is_not_resent_without_a_change(w):
    """Правило 25: `role` — только при смене тела."""
    w.usable_slot(1)
    s = Sess(w, 1)
    w.slots.channel_touch()
    assert [m.kind for m in s.settle()].count("role") == 0, "то же слово role ушло повторно"


def test_channel_touch_of_a_missing_slot_is_no_slot(w):
    w.usable_slot(1)
    with pytest.raises(ApiError) as e:
        w.slots.channel_touch(7)
    assert why(e) == ("failed", "no_slot")


def test_cfg_of_a_missing_slot_is_no_slot(w):
    with pytest.raises(ApiError) as e:
        w.slots.cfg(3)
    assert why(e) == ("failed", "no_slot")
