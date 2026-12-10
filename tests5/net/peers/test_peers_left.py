"""Долгая задача `peers.watch`: приём модели интерфейса из файла, не взявший строк, — одно событие `left`
администратору на приём (по отметке приёма), не на ответ и не на старт агента; отметка сказанного — в памяти,
база читается, только когда отметка ответа с ней разошлась.

Цена ошибки: администратор не узнаёт, что `PostUp` и `DNS` его конфига больше не исполняются (пользователи без
интернета после перезагрузки), или получает то же сообщение каждые десять секунд и после каждого перезапуска;
чтение базы на каждом ответе длинного чтения — лишняя нагрузка, пока работает агент.
"""
from __future__ import annotations

from awgbot.agent.peers.store import Store
from awgbot.core.iface.model import ConfChange, Left

from . import _make
from ._make import MAIN

EDITED = "evt_interface_config_edited"
PATH = "/var/lib/awg-core/iface-prev/awg0.conf"


def _said(st) -> list:
    return [e for e in st.events.of(EDITED) if e.variant == "left"]


def _answer(rev: str, left: Left | None):
    return lambda: ConfChange(rev=rev, foreign=False, known=True, left=left)


def _left(stamp: str = "DUMMY-stamp-1", keys=("PostUp", "DNS"), comments: int = 2, peer_keys=(), peers=0) -> Left:
    return Left(stamp=stamp, keys=keys, comments=comments, path=PATH, peer_keys=peer_keys, peers=peers)


def test_an_accept_is_one_event_with_names_count_and_path(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    left = _left()
    _make.watch(st, ports, _answer("DUMMY-r1", left), _answer("DUMMY-r1", left), _answer("DUMMY-r2", left))
    said = _said(st)
    assert len(said) == 1, "о приёме сказано не одним событием"
    assert said[0].fields == {"iface": MAIN, "keys": ["PostUp", "DNS"], "comments": 2, "path": PATH,
                              "peer_keys": [], "peers": 0}


def test_peers_off_the_rule_alone_are_an_event_with_their_count_and_keys(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    _make.watch(st, ports, _answer("DUMMY-r1", _left(keys=(), comments=0, peer_keys=("Endpoint",), peers=2)))
    said = _said(st)
    assert len(said) == 1 and (said[0].fields["peer_keys"], said[0].fields["peers"]) == (["Endpoint"], 2)


def test_the_told_stamp_is_read_from_the_base_only_when_the_answer_differs(tmp_path, monkeypatch):
    reads = []
    real = Store.left_told
    monkeypatch.setattr(Store, "left_told", lambda self, iface: reads.append(iface) or real(self, iface))
    st, ports = _make.peers_stand(tmp_path)
    left = _left()
    _make.watch(st, ports, *(_answer("DUMMY-r1", left) for _ in range(5)),
                _answer("DUMMY-r2", _left("DUMMY-stamp-2")), _answer("DUMMY-r2", _left("DUMMY-stamp-2")))
    assert len(_said(st)) == 2
    assert len(reads) == 2, f"отметка сказанного читается из базы на каждом ответе: {len(reads)} чтений"


def test_a_restart_of_the_agent_does_not_repeat_the_event(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    left = _left()
    _make.watch(st, ports, _answer("DUMMY-r1", left))
    again = _make.rebuild(st, ports)
    _make.watch(st, ports, _answer("DUMMY-r1", left), built=again)
    assert len(_said(st)) == 1, "после перезапуска агента о том же приёме сказано снова"


def test_a_new_accept_is_a_new_event(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    _make.watch(st, ports, _answer("DUMMY-r1", _left()), _answer("DUMMY-r2", _left("DUMMY-stamp-2", ("Table",), 0)))
    said = _said(st)
    assert [e.fields["keys"] for e in said] == [["PostUp", "DNS"], ["Table"]], "новый приём не сказан"


def test_no_record_or_nothing_left_out_is_no_event(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    _make.watch(st, ports, _answer("DUMMY-r1", None), _answer("DUMMY-r1", _left(keys=(), comments=0)))
    assert _said(st) == [], "о приёме без выброшенного сказано"
