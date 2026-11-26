"""Возврат своих пользователей по кворуму через объект протокола: отъезд, свой голосующий о клоне, слова своих шлюзов
о клоне → решение → «забираю» своим шлюзам → их подтверждения → событие `quorum:back` автомату возврата той же
транзакцией; счёт о клоне до, во время и после; перезапуск посреди подтверждения."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.fsm.views import QBackView
from awgbot.agent.reserve.move.table_model import QuorumBack
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.quorum.words import QTakeOk
from tests5.reserve.qbuild._make import Bench, lines, make, watched
from tests5.reserve.qbuild.test_server_back import answer, msg

CLONE = probe_iface("a", "r")                    # свой голосующий о клоне у второго сервера (своя линия — `a`)
LIMIT = 300                                      # секунд стенда на решение: с запасом к срокам машины


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def away(tmp_path: Any) -> Bench:
    """Кворум своей линии включён, мои пользователи у второго сервера; свой голосующий о клоне стоит."""
    b = make(tmp_path).enable().confirm()
    b.rig.put("out", state="away")
    assert b.built.socks.voters.seen(CLONE) is None, "дома голосующего о клоне нет"
    b.q.probe_tick()
    assert b.built.socks.voters.seen(CLONE) is not None, "в отъезде зонд клона встаёт тактом зондов"
    return b


def taking(b: Bench) -> Any:
    return b.rig.engine.view(QBackView).taking


def said(b: Bench, kind: str) -> list[tuple[int, dict[str, Any]]]:
    """Слова названного вида, ушедшие своим шлюзам по каналу конфигурации: (слот, тело)."""
    return [(slot, body) for slot, kind_, body in b.gw_said() if kind_ == kind]


def decide(b: Bench) -> Any:
    """Свои шлюзы не видят клон: обороты долгой задачи до решения «забираю своих»."""
    done = 0
    for _ in range(LIMIT):
        b.rig.shift(1)
        b.turn()
        done = answer(b, "uns", done)
        if taking(b) is not None:
            return taking(b)
    raise AssertionError(f"решения нет за {LIMIT} с: счёт {b.q.back_seen()}")


def oks(b: Bench) -> None:
    """Свои шлюзы подтверждают последний круг «забираю»."""
    last = {slot: body for slot, body in said(b, "qtake")}
    for slot, body in sorted(last.items()):
        b.q.gw_word(slot, msg(QTakeOk(l="a", e=body["e"], n=body["n"])))


def test_the_take_word_goes_to_the_own_gateways_after_the_decision_is_on_disk(tmp_path, caplog):
    """Цена ошибки: «забираю» уходит раньше записи решения — после перезапуска шлюзы держат эпоху решения, о котором
    сервер не помнит, и откат по `qrel` некому сделать."""
    b = away(tmp_path)
    seen_at_say: list[Any] = []

    def say(slot: int, kind: str, body: Any) -> bool:
        if kind == "qtake":
            seen_at_say.append(taking(b))
        return True
    b.rig.slots.reset("say").answer_with("say", say)
    t = decide(b)
    assert t.stage == "confirm" and set(t.nodes) == {"a1", "a2"}
    assert {slot for slot, _ in said(b, "qtake")} == {1, 2}
    assert all(body["e"] == t.e and body["n"] == t.n and body["l"] == "a" for _, body in said(b, "qtake"))
    assert seen_at_say and all(x is not None and x.e == t.e for x in seen_at_say), \
        "к слову шлюзу строка решения уже в базе"
    assert b.backs == []


def test_confirmations_of_the_own_gateways_send_the_back_event_once(tmp_path, caplog):
    """Цена ошибки: свои шлюзы подтвердили «забираю», а автомат возврата события не получил — пользователи остаются
    у второго сервера, чей бот никто не видит."""
    b = make(tmp_path).enable().confirm()
    b.q.tick()
    mine = b.q.mine()
    assert b.q.back_seen() is None and mine is not None and mine.back is False, "дома счёта о клоне нет"
    b.rig.put("out", state="away")
    b.q.probe_tick()
    decide(b)
    assert b.q.back_seen() == Seen(y=0, v=3)
    mine = b.q.mine()
    assert mine is not None and (mine.back, mine.yes, mine.voters) == (True, 0, 3), "во время — счёт о клоне"
    b.q.tick()
    assert taking(b) is not None and taking(b).stage == "confirm", "такт посреди подтверждения решение не снимает"
    oks(b)
    assert taking(b).stage == "opened"
    assert b.backs == [QuorumBack(y=0, v=3)], "событие возврату ушло один раз со счётом машины"
    for _ in range(3):
        b.rig.shift(1)
        b.turn()
    assert len(b.backs) == 1, "обороты после события его не повторяют"
    b.rig.put("out", state="home")
    b.q.tick()
    mine = b.q.mine()
    assert b.q.back_seen() is None and mine is not None and mine.back is False, "после возврата счёта нет"
    assert lines(caplog, "owngw_failed") == [] and lines(caplog, "gwword_unrouted") == []


def test_a_refused_back_event_rolls_the_take_step_back_and_the_next_round_sends_it(tmp_path, caplog):
    """Цена ошибки: автомат возврата отказал, а решение уже в стадии «событие ушло» — возврат не идёт, а машина
    считает его начатым и больше не просит; либо событие уходит дважды."""
    b = away(tmp_path)
    b.back_fail = True
    decide(b)
    oks(b)
    t = taking(b)
    assert t is not None and t.stage == "confirm", "переход шага откатился вместе с событием"
    assert b.backs == []
    assert [x[1] for x in lines(caplog, "gw_port_failed")] == ["gw_word"], "отказ — вызывающему слова шлюза"
    b.back_fail = False
    asked = len(said(b, "qtake"))
    for _ in range(LIMIT):
        b.rig.shift(1)
        b.turn()
        if len(said(b, "qtake")) > asked:
            break
    assert len(said(b, "qtake")) > asked, "следующий круг «забираю» не пошёл"
    oks(b)
    assert taking(b).stage == "opened" and b.backs == [QuorumBack(y=0, v=3)]


def test_a_restart_while_confirming_keeps_the_row_and_releases_the_gateways_once(tmp_path, caplog):
    """Цена ошибки: после перезапуска строка решения потеряна до сверки либо шлюзы, поднявшие эпоху по «забираю»,
    не получают `qrel` — или получают его каждым тактом."""
    b = away(tmp_path)
    t = decide(b)
    takes = said(b, "qtake")
    b.restart()
    assert taking(b) == t, "строка решения пережила перезапуск"
    assert b.q.back_seen() is None, "машина — память процесса"
    b.q.tick()
    b.round()
    assert taking(b) is None, "машина создана заново и решения не ведёт: сверка снимает решение строки"
    assert said(b, "qtake") == takes, "после перезапуска «забираю» не повторён"
    assert sorted((slot, body["e"]) for slot, body in said(b, "qrel")) == [(1, t.e), (2, t.e)], \
        "каждому шлюзу, кому ушло «забираю», — один `qrel` с эпохой решения"
    b.q.tick()
    b.round()
    assert len(said(b, "qrel")) == 2, "`qrel` — одной попыткой"
    assert b.backs == []
