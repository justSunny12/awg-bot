"""Сверка слушателей канала читает состав под замком переходов слотов: выдача заявки на освободившийся номер не
вклинивается между чтением состава и снятием слушателя.

Цена ошибки: администратор снял шлюз и сразу выдал команду новому на тот же номер — сверка, прочитавшая состав до
выдачи, снимает слушатель линка новой заявки и закрывает её сессию: шлюз не получает ответа на привет, сопряжение
обрывается до следующей попытки.
"""
from __future__ import annotations

import threading

from awgbot.agent.slots.channel import server as channel_server

from .test_first_preferred import _join


def test_the_channel_reads_its_listeners_under_the_slot_transitions_lock(w, monkeypatch):
    ctx = w.built.api._ctx
    seen: list[bool] = []
    orig = channel_server.Server._wanted

    def wanted(self):
        got: list[bool] = []
        probe = threading.Thread(target=lambda: got.append(ctx.live.lock.acquire(blocking=False)))
        probe.start()
        probe.join()
        if got and got[0]:
            ctx.live.lock.release()
        seen.append(bool(got) and not got[0])
        return orig(self)

    monkeypatch.setattr(channel_server.Server, "_wanted", wanted)
    a = _join(w)
    with w.admin_acts():
        w.slots.remove(a)
    _join(w)
    assert seen, "сверка слушателей не прошла"
    assert all(seen), "состав слушателей прочитан без замка переходов: выдача заявки могла вклиниться"
