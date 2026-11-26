"""Сборка стороны лидера сервера: что названо движку, что несёт ответ, перезапуск над той же базой."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.quorum.build import Server
from awgbot.agent.reserve.quorum.cand_host import CandHost
from awgbot.agent.reserve.quorum.cand_keys import PeerKeysSide
from awgbot.agent.reserve.quorum.cand_side import CandSide
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.probe_side import ProbeSide
from awgbot.agent.reserve.quorum.qback_side import QBackSide
from awgbot.agent.reserve.quorum.qk_side import QkSide
from awgbot.agent.reserve.quorum.quorum import ServerQuorum
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.reserve.quorum.sock_build import Socks
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams, QKeys, QMemOk, QProbe
from tests5.reserve.qbuild._make import ENABLED, lead_fits, lines, make, watched
from tests5.reserve.qprobe._make import ROW_HOST, key


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def test_the_build_names_the_leader_machine_before_the_engine_starts(tmp_path, caplog):
    """Цена ошибки: стартовое событие движка уходит автомату, которого ещё нет, — ограждение старта потеряно."""
    b = make(tmp_path, start=False)
    assert b.rig.state() == "off", "строка автомата читается до старта: автомат назван"
    b.rig.engine.start()
    b.round()
    assert b.q.st_part() is not None


def test_the_answer_carries_the_sides(tmp_path, caplog):
    """Цена ошибки: сторона кандидата и общая сборка резерва собирают вторые экземпляры сторон."""
    built = make(tmp_path).built
    assert isinstance(built, Server)
    kinds = (ServerQuorum, Routes, LeadSide, QkSide, ProbeSide, Socks, GwViews, CandSide, PeerKeysSide, CandHost,
             QBackSide)
    parts = (built.quorum, built.routes, built.lead, built.qk, built.probes, built.socks, built.gw, built.cand,
             built.pkeys, built.host, built.qback)
    assert all(isinstance(part, kind) for part, kind in zip(parts, kinds))
    assert lead_fits(built.lead) is built.lead


def test_a_named_table_is_the_one_in_the_answer_with_the_leader_handlers(tmp_path, caplog):
    """Цена ошибки: обработчики, названные до сборки, теряются — сборка заводит свою таблицу."""
    b = make(tmp_path, start=False)
    routes, seen = Routes(), []

    def early(word: Any) -> bool:
        seen.append(word)
        return False
    routes.on(QMemOk, early)
    b.restart(routes=routes)
    assert b.built.routes is routes
    mine, theirs = QMemOk("a", 1), QMemOk("b", 1)
    b.q.word_in(mine)
    assert seen == [mine] and lines(caplog, "qword_unrouted") == [], "после раннего обработчика слово взяла сторона"
    b.q.word_in(theirs)
    assert lines(caplog, "qword_unrouted") == [("qword_unrouted", "qmem_ok")]


def test_a_second_build_on_the_same_engine_is_an_engine_error(tmp_path, caplog):
    """Цена ошибки: две стороны ключей исполняют одно действие — многочлен выпускается дважды."""
    b = make(tmp_path)
    with pytest.raises(Exception) as caught:
        b.assemble()
    assert type(caught.value).__name__ == "TableError"


def test_the_probe_side_reads_the_view_of_the_own_voter(tmp_path, caplog):
    """Цена ошибки: сторона зондов не знает, что свой голосующий слеп, и не меняет конечную точку зонда."""
    b = make(tmp_path)
    b.q.tick()
    probe = ProbeParams(addr=qaddrs.node_addr("b", "a"), priv=key(1), opts=(AwgOpt("Jc", "4"),), peer_pub=key(2),
                        psk=key(3), allowed=qaddrs.responder_addr("b"), endpoint=f"{ROW_HOST}:443")
    b.q.word_in(QProbe(l="b", g=1, probe=probe))
    b.q.probe_tick()
    wanted = list(b.built.probes.wanted())
    assert len(wanted) == 1
    assert b.built.socks.voters.view(wanted[0]) == "new", "голосующий встал на желаемый интерфейс"
    assert lines(caplog, "probe_apply_failed") == [] and lines(caplog, "probe_voters_failed") == []


def test_a_restart_keeps_the_key_and_the_composition_and_says_the_key_once(tmp_path, caplog):
    """Цена ошибки: после перезапуска многочлен выпускается заново — точки шлюзов и второго сервера негодны."""
    b = make(tmp_path).enable().confirm()
    keys, part, said = b.q.keys(), b.q.st_part(), len(b.words(QKeys))
    assert keys is not None and all(h.ok for h in keys.holders) and b.built.gw.all()
    b.restart()
    assert b.q.keys() == keys and b.q.st_part() == part
    assert b.built.gw.all() == {}, "взгляды шлюзов — память процесса"
    b.round()
    again = b.words(QKeys)[said:]
    assert [w.q_gen for w in again] == [keys.q_gen], "первой сессии процесса ключ сказан заново, один раз"
    b.round()
    assert len(b.words(QKeys)) == said + 1
    assert b.q.keys() == keys and len(b.rig.told(ENABLED)) == 1, "повторного действия над ключом нет"
