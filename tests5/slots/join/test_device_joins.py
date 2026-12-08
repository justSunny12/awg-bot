"""Своё устройство в заявках и отказ принятия кода.

Цена ошибки: одно устройство названо двум открытым заявкам — второй верный код падает на строке первого слота
необъяснимым отказом, заявка висит до срока, а повтор кода падает так же; список кандидатов предлагает уже
названное. Отказ транзакции принятия оставляет у администратора устройство «Шлюз N» без слота, и каждый повтор
кода заводит ещё одно. Отказ заведения устройства уходит человеку кодом нижнего модуля, не по договору.
"""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.agent.slots.join import _rec
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Session, accepted, code_for, first_of


def _ctx(w):
    return w.built.api._ctx


def _ids(w) -> set[int]:
    return {int(d.id) for d in w.devices.all()}


def test_a_device_named_by_an_open_join_is_not_named_again(w):
    d = w.admin_device("Pi1")
    assert d in {c.id for c in w.slots.candidates()}
    w.issue(device=d)
    assert d not in {c.id for c in w.slots.candidates()}, "кандидаты предлагают устройство открытой заявки"
    w.prepare(2)
    with w.acts():
        e = refused(w.slots.join_issue, "new", None, d)
    assert (e.name, e.data.get("why"), e.data.get("device")) == ("failed", m.DEVICE, "busy")
    assert [j.slot for j in w.slots.joins()] == [1]


def test_a_new_command_of_the_same_number_may_name_its_device_again(w):
    w.slot(1)
    d = w.admin_device("Pi1")
    w.issue("replace", 1, d)
    again = w.issue("replace", 1, d)
    assert again.replaced is not None and w.slots.join(1).state == "waiting"


def test_the_device_of_an_open_join_stays_a_candidate_for_its_own_number(w):
    w.slot(1)
    w.slot(2)
    d = w.admin_device("Pi1")
    w.issue("replace", 2, d)
    assert d in {c.id for c in w.slots.candidates(m.SlotId(2))}, "повторной выдаче номера не из чего выбрать"
    assert d not in {c.id for c in w.slots.candidates(m.SlotId(3))}
    assert d not in {c.id for c in w.slots.candidates()}


def _connected(w, **kw):
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    return j, gw, s, eph


def test_a_failed_acceptance_leaves_no_new_device_and_spends_no_attempt(w, monkeypatch):
    ctx = _ctx(w)
    j, gw, _s, eph = _connected(w)
    before = _ids(w)

    def boom(*_a, **_k):
        raise ApiError("failed", {"why": m.BOT, "bot": "refused"})

    monkeypatch.setattr(ctx.parts.bot, "after_code", boom)
    with w.acts():
        e = refused(w.slots.join_code, j.slot, j.id, code_for(gw, eph, j.id))
    assert (e.name, e.data.get("why")) == ("failed", m.BOT)
    assert _ids(w) == before, "устройство «Шлюз N» осталось после отказа принятия"
    assert w.slots.list() == []
    assert (w.slots.join(1).state, w.slots.join(1).left) == ("connected", m.JOIN_TRIES)
    monkeypatch.undo()
    with w.acts():
        assert w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id)).result == "ok"
    assert len(_ids(w) - before) == 1, "повтор кода завёл не одно устройство"


def test_a_device_already_in_another_slot_row_is_refused_at_the_code(w):
    """Заявка, назвавшая устройство до того, как его заняла строка другого слота (запись прежнего агента): код —
    `failed{device: busy}` по договору, попытка не потрачена."""
    d = w.admin_device("Pi1")
    accepted(w, device=d)
    j, gw, _s, eph = _connected(w)
    ctx = _ctx(w)
    rec = _rec.get(ctx, j.slot)
    rec["device"] = int(d)
    _rec.put(ctx, j.slot, rec)
    with w.acts():
        e = refused(w.slots.join_code, j.slot, j.id, code_for(gw, eph, j.id))
    assert (e.name, e.data.get("why"), e.data.get("device")) == ("failed", m.DEVICE, "busy")
    assert w.slots.join(j.slot).left == m.JOIN_TRIES


def test_a_refused_new_device_is_a_device_refusal(w, monkeypatch):
    ctx = _ctx(w)
    j, gw, _s, eph = _connected(w)

    def no_seat(*_a, **_k):
        raise ApiError("failed", {"why": "no_seat"})

    monkeypatch.setattr(ctx.devices, "add", no_seat)
    with w.acts():
        e = refused(w.slots.join_code, j.slot, j.id, code_for(gw, eph, j.id))
    assert (e.name, e.data.get("why"), e.data.get("device")) == ("failed", m.DEVICE, "no_seat")
    assert w.slots.join(1).left == m.JOIN_TRIES

