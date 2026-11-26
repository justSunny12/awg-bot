"""Чтения объекта протокола о второй стороне и об отъезде: `peer()` без ответа своего голосующего и без её состава,
чтение не меняет такта; удаление пары в транзакции, которая откатывается, — записи на месте, память сторон забыта."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.fsm.views import CandView
from awgbot.agent.reserve.quorum.lead_facts import own_timing
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._make import PKEYS_KEY, QKEYS_KEY, Bench, lines, make, watched
from tests5.reserve.qbuild.test_server_cand import GEN, ready, voting
from tests5.reserve.qbuild.test_server_doors import answering, seeing
from tests5.reserve.qcand._facts import word as qkeys_word


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def bench(tmp_path: Any, name: str) -> Bench:
    (tmp_path / name).mkdir()
    return make(tmp_path / name)


# ── peer() ───────────────────────────────────────────────────────────────────
def test_an_own_voter_without_a_reply_counts_no_yes(tmp_path, caplog):
    """Цена ошибки: экран показывает «да» её лидера, которого он не говорил, — администратор верит счёту, которого
    нет."""
    b = voting(ready(make(tmp_path)))
    b.q.tick()
    peer = b.q.peer()
    assert b.built.socks.voters.seen(b.her_iface) is not None, "свой голосующий о её сервере стоит"
    assert peer is not None and (peer.yes, peer.yes_of) == (0, 0)


def test_the_yes_of_her_leader_comes_from_the_last_reply(tmp_path, caplog):
    """Цена ошибки: «да» и «из скольких» её лидера перепутаны либо потеряны — экран считает её кворум неверно."""
    b = voting(ready(make(tmp_path)))
    sent = answering(b)
    seeing(b, sent, until=lambda: b.built.socks.voters.seen(b.her_iface).last is not None)
    peer = b.q.peer()
    assert peer is not None and (peer.yes, peer.yes_of) == (1, 3), "ответ её лидера — «да» 1 из 3"
    assert peer.my_view == b.built.socks.voters.seen(b.her_iface).view


def test_without_her_composition_there_are_no_voters_and_no_gateways(tmp_path, caplog):
    """Цена ошибки: экран строит шлюзы её основы по составу, которого у меня нет, — либо падает на нём."""
    b = make(tmp_path)
    b.live.update({1, 2})
    b.q.guest_word_in(1, QView(l="b", g=1, w="see", since="", e=1))
    b.q.tick()
    peer = b.q.peer()
    assert peer is not None and (peer.voters, peer.gateways, peer.candidate) == (0, (), None)


def test_a_gateway_view_is_shown_as_the_gateway_said_it(tmp_path, caplog):
    """Цена ошибки: экран показывает «видит» у шлюза её основы, который сказал «не вижу», — администратор ждёт, что
    переезда не будет."""
    b = ready(make(tmp_path))
    b.q.guest_word_in(1, QView(l="b", g=1, w="uns", since="", e=1))
    b.q.guest_word_in(2, QView(l="b", g=1, w="see", since="", e=1))
    peer = b.q.peer()
    assert peer is not None and [(g.slot, g.view, g.silent) for g in peer.gateways] == [(1, "uns", False),
                                                                                       (2, "see", False)]


def test_the_blindness_of_the_own_probe_is_one_judgement_shown_on_the_card(tmp_path, caplog):
    """Цена ошибки: свой зонд к её серверу слеп, а карточка этого не показывает — либо суждений о слепоте несколько,
    и журнал называет один эпизод слепоты несколько раз."""
    b = ready(make(tmp_path))
    limit = blind_limit(own_timing(b.rig.conf).up_s)
    b.q.tick()
    start = b.rig.clock.clock.now()
    assert b.q.peer().blind_since is None, "голосующего нет меньше предела — не слеп"
    for _ in range(limit + 5):
        b.rig.shift(1)
        b.q.tick()
        b.turn()
    peer = b.q.peer()
    assert peer is not None and peer.blind_since == b.rig.clock.clock.moment(start), \
        "слеп с первого суждения без голосующего"
    assert len(lines(caplog, "qcand_blind")) == 1, "эпизод слепоты назван один раз"
    b.rig.put("session", peer_st=None)
    assert b.q.peer().blind_since is None, "её кворум не включён — слепота не показывается"


def trail(b: Bench) -> dict[str, Any]:
    """Всё, что такты оставили снаружи: слова второй стороне и шлюзам, события, сработавшие строки автоматов."""
    rows = b.rig.kernel.conn().execute("SELECT machine, rule FROM rsv_trace ORDER BY n").fetchall()
    return {"said": [type(w).__name__ for w in b.said],
            "gw": [(x[0], x[1], x[2].KIND, getattr(x[2], "e", None), getattr(x[2], "n", None))
                   for x in b.log if x[0] == "gw"],
            "disk": [x for x in b.log if x[0] == "disk"],
            "events": b.rig.events.kinds(), "rules": [tuple(r) for r in rows],
            "taking": b.rig.engine.view(CandView).taking}


def test_reading_peer_and_mine_between_ticks_changes_nothing(tmp_path, caplog):
    """Цена ошибки: экран, открытый администратором, сдвигает суждение о слепоте или круги машины — решение о
    переезде зависит от того, смотрят ли на карточку."""
    read, plain = (voting(ready(bench(tmp_path, name))) for name in ("read", "plain"))
    reads: list[Any] = []
    for _ in range(120):
        for b in (read, plain):
            b.rig.shift(1)
            if b is read:                                # сроки машины пришли, а оборота ещё не было
                reads.append((read.q.peer(), read.q.mine()))
                assert read.q.peer() == reads[-1][0], "повторное чтение даёт то же"
            b.turn()
            b.q.tick()
            b.answer()
    assert any(p is not None and p.candidate is not None for p, _ in reads), "карточка читалась при живой машине"
    assert trail(read) == trail(plain)
    assert trail(read)["taking"] is not None, "за время чтений машина дошла до решения"


# ── удаление пары, которое откатилось ────────────────────────────────────────
def counting(tmp_path: Any) -> Bench:
    """Её состав в силе, её ключи у меня, машина кандидата считает, слово шлюза её основы помнится."""
    b = ready(make(tmp_path))
    b.q.word_in(qkeys_word(poly=GEN, l="b"))
    b.q.guest_word_in(1, QView(l="b", g=1, w="see", since="", e=1))
    peer = b.q.peer()
    assert peer is not None and peer.candidate is not None and [g.silent for g in peer.gateways] == [False, True]
    assert b.raw(PKEYS_KEY) is not None
    return b


def test_a_rolled_back_removal_keeps_the_pair_and_forgets_the_candidate_memory(tmp_path, caplog):
    """Цена ошибки: удаление пары сорвалось, а ключи её линии уже сняты — либо память стороны кандидата помнит слова и
    счёт, которые после удаления пришли бы новой паре."""
    b = counting(tmp_path)
    b.base.rolled_back(b.q.unpaired)
    assert b.raw(PKEYS_KEY) is not None, "откат вернул ключи её линии"
    peer = b.q.peer()
    assert peer is not None, "пара на месте"
    assert peer.candidate is None, "машина кандидата забыта"
    assert [g.silent for g in peer.gateways] == [True, True], "слова шлюзов её основы забыты"
    b.q.tick()
    assert b.q.peer().candidate is not None, "ближайший такт по живой паре заводит машину снова"


def test_a_rolled_back_removal_forgets_the_guest_count(tmp_path, caplog):
    """Цена ошибки: после сорвавшегося удаления пары экран показывает счёт гостя прежней сессии."""
    b = ready(make(tmp_path))
    b.rig.put("in", state="serving")
    b.q.tick()
    b.q.guest_qcount(1, 3, 2)
    assert b.q.guest_count() == (1, 3, 2)
    b.base.rolled_back(b.q.unpaired)
    assert b.q.peer() is not None, "пара на месте"
    assert b.q.guest_count() is None, "счёт гостя забыт"


def away(tmp_path: Any) -> Bench:
    """Отъезд: счёт о клоне идёт, взгляд своего шлюза 1 о моём сервере помнится."""
    b = make(tmp_path).enable().confirm()
    b.rig.put("out", state="away")
    kind: Any = "qview"
    b.q.gw_word(1, Message(kind, words.encode(QView(l="a", g=1, w="uns", since="", e=1))))
    b.q.tick()
    mine = b.q.mine()
    assert b.q.back_seen() is not None and mine is not None and mine.back is True
    assert [m.view for m in mine.members if m.slot == 1] == ["uns"], "взгляд шлюза — по его слову"
    return b


def test_a_rolled_back_removal_away_keeps_the_records_and_forgets_the_count_about_the_clone(tmp_path, caplog):
    """Цена ошибки: после сорвавшегося удаления пары экран отъезда показывает счёт о клоне и взгляды шлюзов, которых
    машина уже не помнит, — либо ключ кворума своей линии снят у живой пары."""
    b = away(tmp_path)
    before = b.raw(QKEYS_KEY)
    b.base.rolled_back(b.q.unpaired)
    assert b.raw(QKEYS_KEY) == before and before is not None, "откат вернул ключ кворума"
    assert b.q.back_seen() is None, "машина своей линии в отъезде забыта"
    mine = b.q.mine()
    assert mine is not None and mine.back is False
    assert [m.view for m in mine.members if m.slot == 1] == ["new"], "слово шлюза забыто"
    b.q.tick()
    assert b.q.back_seen() is not None, "ближайший такт по живой паре заводит машину снова"
