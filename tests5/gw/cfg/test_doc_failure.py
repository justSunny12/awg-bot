"""Сбой посреди документа (запись присланного, сменившегося во время постановки тактом, — `test_tick.py`).

Цена ошибки: исключение в разделе или в записи итога оставляло сервер без ответа до его сверки — документ не дошёл,
а сервер этого не знает.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg import apply as apply_mod

from ._make import Rig, body_of, document


def _crash_ack(rig: Rig, d):
    ack = rig.send(d)
    assert ack is not None, "на сбой документа ответа нет"
    assert ack.retry is True and set(ack.failed) == {"*"} and ack.applied == (), ack
    assert (ack.gen, ack.hash) == (d.gen, d.hash), "ответ не на этот документ"
    return ack


def test_an_exception_in_a_section_answers_retry_for_the_whole_document(rig):
    rig.scene.fail["gwhost.apply"] = RuntimeError("DUMMY")
    ack = _crash_ack(rig, document(gen=11))
    assert ack.failed["*"].c == "unknown"


def test_an_exception_while_recording_the_outcome_answers_retry(rig, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(apply_mod, "_states", boom)
    _crash_ack(rig, document(gen=12))


def test_an_unreadable_phase_answers_retry_without_touching_the_host(rig):
    rig.scene.join.reset("phase").raises("phase", RuntimeError("DUMMY database"))
    ack = rig.send(document(gen=13))
    assert ack is not None and ack.retry is True and ack.failed["*"].c == "unknown", ack
    assert all(not n.startswith("gwhost.") for n in rig.scene.journal), rig.scene.journal


@pytest.mark.parametrize("digest", [None, "a" * 15, "A" * 16], ids=["none", "short", "upper"])
def test_without_a_usable_print_a_crash_is_only_logged(rig, monkeypatch, digest):
    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(apply_mod, "run", boom)
    before = len(rig.scene.acks())
    body = dict(body_of(document(gen=14)))
    body.pop("hash", None)
    if digest is not None:
        body["hash"] = digest
    rig.part().words()["cfg"](body)
    assert rig.scene.acks()[before:] == []
