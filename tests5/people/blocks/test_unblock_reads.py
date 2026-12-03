"""Снятие ручной причины с устройства читает маску после действия один раз: по ней решается, говорить ли, и
ею же отвечается.

Цена ошибки: лишнее чтение базы на каждое снятие причины.
"""
from __future__ import annotations


def test_a_device_unblock_reads_the_mask_after_it_once(w, monkeypatch):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_block(d, "admin_notified")
    store = type(w.blocks._core.store)
    real = store.device
    reads: list[int] = []
    monkeypatch.setattr(store, "device", lambda self, device: reads.append(int(device)) or real(self, device))
    got = w.blocks.device_unblock(d, ["admin_notified"])
    assert got.reasons == [] and got.changed is True
    assert len(reads) == 4, reads                       # три — запись причины, одно — маска после
