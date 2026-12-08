"""Уход записи устройства слота не читает службу хоста (ключ линка в журнал снятых дописывает уборка хвоста до
снятия линка), а уборка хвоста снимает память состояния шлюза и записи резолвера, как снятие слота.

Цена ошибки: транзакция записи устройства держит замок базы, пока служба хоста отвечает на чтение пиров; память
сессии шлюза и «SMB в туннеле» после ухода последнего слота остаются.
"""
from __future__ import annotations

from awgbot.agent.slots import snapshot as slots_snapshot


def _journal(w):
    return w.built.api._ctx.store.state.removed()


def test_the_leaving_record_reads_no_peers_and_the_sweep_completes_the_journal(w, monkeypatch):
    told: list[tuple[int, bool]] = []
    orig = slots_snapshot.Part.removed

    def spy(self, slot, last):
        told.append((int(slot), bool(last)))
        return orig(self, slot, last)

    monkeypatch.setattr(slots_snapshot.Part, "removed", spy)
    d = w.admin_device("Pi1")
    w.usable_slot(1, d)
    w.live(1)
    shows = len(w.low.peers.calls_of("show"))
    w.devices.discard(d)
    assert len(w.low.peers.calls_of("show")) == shows, "уход записи устройства читал пиров у службы хоста"
    rec = _journal(w)[-1]
    assert "tail" in rec and rec["link_gw_pub"] == ""
    assert told == []
    w.tick("slots.links")
    rec = _journal(w)[-1]
    assert "tail" not in rec and rec["link_gw_pub"], f"ключ линка не дописан уборкой: {rec}"
    assert told == [(1, True)]
