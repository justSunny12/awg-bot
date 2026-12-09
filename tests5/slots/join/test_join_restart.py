"""Верный код сопряжения, пока переезд ждёт перезапуска службы: `busy{why: restart}` нижнего — наверх как есть.

Цена ошибки: код съедает попытку или запись заявки меняется, хотя отказ пройдёт сам; бот показывает «устройство не
заведено» там, где достаточно повторить код через минуту.
"""
from __future__ import annotations

from awgbot.agent.devices.model import Relocating
from awgbot.agent.slots import model as m
from awgbot.agent.slots.join import _rec
from tests5.kit import refused

from ._make import Session, code_for, first_of


def test_a_code_while_the_restart_is_pending_is_busy_and_spends_nothing(w):
    j = w.issue().join
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    ctx = w.built.api._ctx
    before = dict(_rec.get(ctx, j.slot))
    devices = {int(d.id) for d in w.devices.all()}
    w.window.restart_pending()
    with w.acts():
        e = refused(w.slots.join_code, j.slot, j.id, code_for(gw, eph, j.id))
    assert (e.name, e.data) == ("busy", {"why": "restart"}), e
    assert dict(_rec.get(ctx, j.slot)) == before, "запись заявки тронута"
    assert w.slots.join(j.slot).left == m.JOIN_TRIES, "попытка потрачена"
    assert {int(d.id) for d in w.devices.all()} == devices, "устройство заведено"
    w.window.state = Relocating(open=False, show_new=False, restart_pending=False)      # служба перезапущена
    with w.acts():
        assert w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id)).result == "ok"
