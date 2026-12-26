"""Когда документ уходит шлюзу и как растёт его поколение (`cfg`, `channel_touch`): документ — по расхождению отпечатков снимка с желаемым, один раз за сессию на отпечаток; поколение — только
при смене отпечатка; состояние документа пересчитывают действия и такт, чтение не пишет; вход документа у модулей
выше слотов и у нижних меняется вызовом `channel_touch`.

Цена ошибки: документ уходит на каждом снимке (шлюз переприменяет обвязку и рвёт локальную сеть) или не уходит
вовсе после правки; «конфигурация №18» превращается в «№4000» от открытия карточки; смена входа документа без
действия слотов не доезжает до шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import _slot
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError

from .._make import why
from ._make import Sess, doc_of, first_doc, settled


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
    initial = w.dns.host
    w.dns.host = "srv-two"
    w.slots.channel_touch(1)
    g1 = w.slots.cfg(1).gen
    assert g1 == g0 + 1
    w.dns.host = "srv-three"
    w.slots.channel_touch(1)
    w.dns.host = initial
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).gen == g1 + 2, "возврат к прежнему имени не дал нового номера"


def test_an_action_shows_in_cfg_at_once_without_a_tick(w):
    """Правило 20 (новое): действие, меняющее вход документа, само пересчитывает состояние — чтение `cfg` видит
    новое без такта."""
    w.usable_slot(1)
    w.slots.channel_touch(1)
    g0 = w.slots.cfg(1).gen
    with w.admin_acts():
        w.slots.lan_nets(1, "192.168.77.0/24")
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

def test_channel_touch_without_a_slot_recomputes_every_usable_slot(w):
    w.usable_slot(1)
    w.usable_slot(2)
    before = {n: w.slots.cfg(n).gen for n in (1, 2)}
    w.dns.host = "srv-two"                       # имя хоста сервера — вход раздела `server`, не действие слотов
    w.slots.channel_touch()
    assert {n: w.slots.cfg(n).gen for n in (1, 2)} == {n: g + 1 for n, g in before.items()}


def test_channel_touch_delivers_the_new_document_to_a_gateway_on_line(w):
    """Шлюз на связи получает новый документ сейчас, а не на следующем такте."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    w.dns.host = "srv-two"
    start = len(s.got)
    w.slots.channel_touch(1)
    got = _cfgs(s.got[start:] + s.settle())
    assert got and doc_of(got[-1]).server == doc.ServerSec(name="srv-two"), "новый документ не доехал до шлюза на связи"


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


def test_a_gateway_being_replaced_gets_no_document_until_the_replacement_ends(w, monkeypatch):
    """У линка ключи новой команды, а сессия ещё прежнего шлюза: он отверг бы их как чужие, и администратору пришло бы
    «конфигурация не прошла проверку». После отмены документ уходит сразу."""
    w.usable_slot(1)
    s = Sess(w, 1)
    first_doc(s)
    s.close()
    monkeypatch.setattr(_slot, "replacing", lambda _ctx, slot: int(slot) == 1)
    s2 = Sess(w, 1)
    assert _cfgs(s2.settle()) == [], "документ ушёл прежнему шлюзу посреди замены"
    monkeypatch.undo()
    w.slots.channel_touch(1)
    assert len(_cfgs(s2.settle())) == 1
