"""Слова гостевого экземпляра боту резерва (`HostSide`): каждое доходит до исполнителя бота резерва тем же значением
и тем же типом, что гость передал."""
from __future__ import annotations

from typing import Any

import pytest

from ._make import (A1, A2, JRN_CUT, JRN_PLAIN, M1, W_JCNT, W_JEV, W_JNEED, W_JTAIL, W_JTAIL_OK, W_RELEASED, link,
                    norm)

# (операция, аргументы вызова, ожидаемые аргументы у исполнителя с умолчаниями подписи)
CASES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("hello", {"online": 3, "jrn": JRN_CUT, "hook_foreign": True},
     {"online": 3, "jrn": JRN_CUT, "hook_foreign": True}),
    ("hello", {"online": 0, "jrn": None, "hook_foreign": False},
     {"online": 0, "jrn": None, "hook_foreign": False}),
    ("online", {"n": 5, "jrn": JRN_PLAIN}, {"n": 5, "jrn": JRN_PLAIN}),
    ("online", {"n": 0, "jrn": None}, {"n": 0, "jrn": None}),
    ("tg_taken", {}, {}),
    ("back_req", {}, {}),
    ("replica", {"blob": bytes(range(256)) * 3}, {"blob": bytes(range(256)) * 3}),
    ("blocks", {"addrs": [A1, A2]}, {"addrs": [A1, A2]}),
    ("blocks", {"addrs": []}, {"addrs": []}),
    ("webhook", {"state": "foreign", "since": M1, "error": "DUMMY system text"},
     {"state": "foreign", "since": M1, "error": "DUMMY system text"}),
    ("webhook", {"state": "stalled", "since": None, "error": ""}, {"state": "stalled", "since": None, "error": ""}),
    ("webhook", {"state": "ours", "since": M1, "error": ""}, {"state": "ours", "since": M1, "error": ""}),
    ("jro", {"e": 7, "at": M1}, {"e": 7, "at": M1, "rearm": False, "superseded": 0}),
    ("jro", {"e": 0, "at": None, "rearm": True, "superseded": 4},
     {"e": 0, "at": None, "rearm": True, "superseded": 4}),
    ("qcount", {"y": 2, "v": 3, "t": 2}, {"y": 2, "v": 3, "t": 2}),
    ("jrn", {"word": W_JEV}, {"word": W_JEV}),
    ("jrn", {"word": W_JCNT}, {"word": W_JCNT}),
    ("jrn", {"word": W_JNEED}, {"word": W_JNEED}),
    ("jrn", {"word": W_JTAIL}, {"word": W_JTAIL}),
    ("jrn", {"word": W_JTAIL_OK}, {"word": W_JTAIL_OK}),
    ("jrn", {"word": W_RELEASED}, {"word": W_RELEASED}),
    ("bye", {}, {}),
]


@pytest.mark.parametrize(("op", "args", "want"), CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_every_word_of_the_guest_reaches_the_reserve_bot_as_sent(op: str, args: dict[str, Any],
                                                                 want: dict[str, Any]) -> None:
    """Цена ошибки: слово гостя теряется или меняется по дороге — бот резерва не узнаёт, что вебхук поставлен (гость
    повторяет `tg_taken` вечно), не видит границу `cut` открытия по коду (решения бывшей основы не отбрасываются),
    теряет пустой `blocks` (снятая блокировка остаётся у держателя) или реплику с байтом, похожим на конец строки."""
    ln = link()
    getattr(ln.to_host, op)(**args)
    ln.pump_host()
    assert ln.host.calls and len(ln.host.calls) == 1, f"слово {op!r} не дошло до бота резерва ровно один раз"
    got_op, got = ln.host.calls[0]
    assert got_op == op, f"дошло другое слово: {got_op!r} вместо {op!r}"
    assert norm(got) == norm(want), f"аргументы {op!r} изменились по дороге: {got!r}"
    assert ln.guest.calls == [], "слово гостя исполнено и у самого гостя"


def test_the_cut_of_an_opening_by_code_arrives_with_its_type() -> None:
    """Цена ошибки: граница `cut` приходит строкой без типа или теряется у `GuestJrn` — бот резерва кладёт второй
    стороне точку без границы, и правило «решения бывшей основы после кода не сохраняются» не действует."""
    ln = link()
    ln.to_host.hello(online=1, jrn=JRN_CUT, hook_foreign=False)
    ln.pump_host()
    jrn = ln.host.calls[0][1]["jrn"]
    assert type(jrn) is type(JRN_CUT), f"журнал гостя пришёл не типом GuestJrn: {type(jrn).__name__}"
    assert (jrn.e, jrn.last, jrn.fork, jrn.cut) == (7, 120, 100, M1), f"поля журнала гостя изменились: {jrn!r}"


def test_a_guest_opened_not_by_code_has_no_cut_after_the_channel() -> None:
    """Цена ошибки: пустая граница превращается по дороге в пустую строку или момент — бот резерва отбрасывает
    решения основы при открытии по голосам или кнопкой, где правило не действует."""
    ln = link()
    ln.to_host.online(n=2, jrn=JRN_PLAIN)
    ln.pump_host()
    assert ln.host.calls[0][1]["jrn"].cut is None, "у гостя, открытого не кодом, появилась граница cut"


def test_the_replica_bytes_are_not_cut_at_a_newline_or_zero_byte() -> None:
    """Цена ошибки: реплика гостя рвётся на байте перевода строки или нуле — бот резерва получает обрывок базы и
    сливает его при возврате вместо базы гостя."""
    ln = link()
    blob = b"\n\x00\r\n" * 1000 + b"\xff" * 10
    ln.to_host.replica(blob=blob)
    ln.pump_host()
    got = ln.host.calls[0][1]["blob"]
    assert isinstance(got, bytes), "реплика пришла не байтами"
    assert got == blob, f"реплика изменилась по дороге: {len(got)} байт вместо {len(blob)}"
