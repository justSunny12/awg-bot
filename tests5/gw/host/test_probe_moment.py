"""Линк в обходе: момент последнего рукопожатия, а не возраст; проверка `link` без возраста; такт без долга
перевыставления долга из базы не читает.

Цена ошибки: возраст другой на каждом замере — записи фактов и замера монитора переписываются каждый такт там, где
линк тот же, и изнашивают карту памяти шлюза; чтение долга каждым тактом — лишний поход в базу в покое.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from awgbot.agent.gw.host.model import Stale
from awgbot.agent.gw.host.store import Store

from ._make import host_stand


def _link_check(probe):
    return next(c for c in probe.checks if c.code == "link")


def test_the_link_carries_the_moment_of_its_last_handshake(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.link_age(40)
    probe = st.api.probe()
    assert probe.link.handshake_at is not None
    assert datetime.fromisoformat(probe.link.at) - datetime.fromisoformat(probe.link.handshake_at) == \
        timedelta(seconds=40)
    st.api.observed(probe)
    assert st.api.link().handshake_at == probe.link.handshake_at


def test_the_link_check_has_no_age_and_two_walks_give_the_same_check(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.link_age(40)
    first = _link_check(st.api.probe())
    scene.clock.shift(seconds=70)
    scene.link_age(10)
    assert first.ok is True and first.note is None
    assert _link_check(st.api.probe()) == first


def test_no_handshake_has_no_moment_and_says_never(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.link_age(None)
    probe = st.api.probe()
    assert probe.link.handshake_at is None
    got = _link_check(probe)
    assert got.ok is False and got.note is not None and got.note.code == "never"


def test_a_tick_without_a_debt_reads_the_debt_from_the_base_once_per_process(tmp_path, monkeypatch):
    reads: list[int] = []
    owed = Store.owed

    def spy(self) -> bool:
        reads.append(1)
        return owed(self)
    monkeypatch.setattr(Store, "owed", spy)
    st, _scene = host_stand(tmp_path)

    def walk() -> None:
        probe = st.api.probe()
        st.api.observed(probe)
        st.api.heal(probe.stale)
    walk()
    assert len(reads) == 1, f"первый такт процесса прочитал долг из базы {len(reads)} раз, а не один"
    walk()
    walk()
    st.api.heal(Stale())
    assert len(reads) == 1, f"такт без долга читал долг из базы: ещё {len(reads) - 1} раз"
