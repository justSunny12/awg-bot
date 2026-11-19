"""Перечень операций канала закрыт двумя протоколами: слово не по форме, незнакомая операция, операция другой
стороны и снятая операция не исполняются; канал не ищет у стороны имён вне перечня; содержимое слова не по форме не
попадает ни в журнал, ни в отказ."""
from __future__ import annotations

import logging

import pytest

from ._make import JRN_PLAIN, SECRET_MARK, W_JACK, W_JCACK, W_JSTALE, forge, link, pump_quiet


def _captured_to_host(op: str, **args: object) -> bytes:
    """Строка канала, которую конец гостя отдаёт для слова `op` (перехват)."""
    ln = link()
    getattr(ln.to_host, op)(**args)
    assert ln.guest_conn.sent, f"конец гостя не отдал строки для {op!r}"
    return ln.guest_conn.sent[-1]


def _captured_to_guest(op: str, **args: object) -> bytes:
    """Строка канала, которую конец бота резерва отдаёт для слова `op` (перехват)."""
    ln = link()
    getattr(ln.to_guest, op)(**args)
    assert ln.host_conn.sent, f"конец бота резерва не отдал строки для {op!r}"
    return ln.host_conn.sent[-1]


GARBAGE = [b"", b"\n", b"\x00\xff\xfe", f"{{\"kind\": \"{SECRET_MARK}\"\n".encode(), b"[1, 2, 3]\n",
           f"not a word {SECRET_MARK}\n".encode()]


@pytest.mark.parametrize("line", GARBAGE, ids=range(len(GARBAGE)))
def test_garbage_from_the_guest_is_not_executed_at_the_reserve_bot(line: bytes) -> None:
    """Цена ошибки: мусор от процесса гостя (не root, юнит в зоне) поднимает исключение в слушателе агента или
    исполняется как слово — гость, которого взломали через бота основы, получает рычаги бота резерва."""
    ln = link()
    ln.host_conn.inject(line)
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], f"мусор исполнен как слово: {ln.host.calls}"
    assert ln.host.stray == [], f"канал искал у стороны имена вне перечня: {ln.host.stray}"


@pytest.mark.parametrize("line", GARBAGE, ids=range(len(GARBAGE)))
def test_garbage_from_the_reserve_bot_is_not_executed_at_the_guest(line: bytes) -> None:
    """Цена ошибки: порченая строка исполняется у гостя как `stop` или `takeover` — гость уходит или берёт эпоху
    без решения бота резерва."""
    ln = link()
    ln.guest_conn.inject(line)
    pump_quiet(ln.pump_guest)
    assert ln.guest.calls == [], f"мусор исполнен как слово: {ln.guest.calls}"
    assert ln.guest.stray == []


def test_a_truncated_word_is_not_executed() -> None:
    """Цена ошибки: обрывок строки (запись прервана сигналом юнита) исполняется с недостающими полями — бот резерва
    получает `hello` без журнала гостя и считает, что гость открыт по реплике."""
    line = _captured_to_host("hello", online=4, jrn=JRN_PLAIN, hook_foreign=True)
    ln = link()
    ln.host_conn.inject(line[: max(1, len(line) // 2)])
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], f"обрывок слова исполнен: {ln.host.calls}"


@pytest.mark.parametrize("op", ["stop", "takeover", "tg_retake", "take_tg"])
def test_the_guest_cannot_speak_a_word_of_the_reserve_bot(op: str) -> None:
    """Цена ошибки: гость шлёт боту резерва слово, которое вправе говорить только бот резерва (`stop`, `takeover`),
    и канал ищет его у стороны бота резерва — перечень операций гостю перестаёт быть закрытым."""
    line = _captured_to_guest(op)
    ln = link()
    ln.host_conn.inject(line)
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], f"слово бота резерва {op!r}, пришедшее от гостя, исполнено: {ln.host.calls}"
    assert ln.host.stray == [], f"канал искал у бота резерва чужое имя: {ln.host.stray}"


@pytest.mark.parametrize("op", ["bye", "back_req", "tg_taken"])
def test_the_reserve_bot_cannot_speak_a_word_of_the_guest(op: str) -> None:
    """Цена ошибки: слово гостя, пришедшее со стороны бота резерва, исполняется у гостя — перечень сторон
    перепутан, и гость сам себе «просит возврат»."""
    line = _captured_to_host(op)
    ln = link()
    ln.guest_conn.inject(line)
    pump_quiet(ln.pump_guest)
    assert ln.guest.calls == [], f"слово гостя {op!r}, пришедшее от бота резерва, исполнено: {ln.guest.calls}"
    assert ln.guest.stray == [], f"канал искал у гостя чужое имя: {ln.guest.stray}"


@pytest.mark.parametrize("name", ["write_allow", "unpair", "__init__", "bye_now"])
def test_an_unknown_or_removed_operation_from_the_guest_is_not_looked_up(name: str) -> None:
    """Цена ошибки: канал исполняет у бота резерва любое имя метода, присланное гостем (`write_allow` снят из
    договора, `unpair` — действие администратора), — сборка гостя получает операции, которых у неё быть не должно."""
    line = forge(_captured_to_host("bye"), "bye", name)
    ln = link()
    ln.host_conn.inject(line)
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], f"незнакомая операция {name!r} исполнена: {ln.host.calls}"
    assert ln.host.stray == [], f"канал искал у бота резерва имя {name!r}: {ln.host.stray}"


@pytest.mark.parametrize("name", ["write_allow", "rearm", "__class__"])
def test_an_unknown_or_removed_operation_to_the_guest_is_not_looked_up(name: str) -> None:
    """Цена ошибки: гостю приходит снятое `write_allow` и исполняется — режим «только читает», которого в
    выпуске нет, возвращается через канал."""
    line = forge(_captured_to_guest("stop"), "stop", name)
    ln = link()
    ln.guest_conn.inject(line)
    pump_quiet(ln.pump_guest)
    assert ln.guest.calls == [], f"незнакомая операция {name!r} исполнена у гостя: {ln.guest.calls}"
    assert ln.guest.stray == [], f"канал искал у гостя имя {name!r}: {ln.guest.stray}"


@pytest.mark.parametrize("word", [W_JACK, W_JSTALE, W_JCACK], ids=["jack", "jstale", "jcack"])
def test_journal_words_of_the_holder_side_are_not_taken_from_the_guest(word: object) -> None:
    """Цена ошибки: гость присылает `jack`/`jstale`/`jcack` — слова, которые в его сторону идут только от бота
    резерва, — и бот резерва исполняет их как свои: подтверждает самому себе события или огораживает держателя."""
    ln = link()
    try:
        ln.to_host.jrn(word=word)
    except (ValueError, TypeError):
        return                                            # конец гостя отказал сам — слово не ушло
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], f"слово журнала не той стороны исполнено у бота резерва: {ln.host.calls}"


def test_a_garbled_word_leaves_no_trace_of_its_content_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: строка не по форме пишется в журнал целиком — в журнал службы попадают куски слов журнала и
    реплики (шифротекст под `K`) и всё, что гость положил в строку, включая секреты."""
    ln = link()
    caplog.set_level(logging.DEBUG)
    ln.host_conn.inject(f"{{\"op\": \"hello\", \"token\": \"{SECRET_MARK}\"\n".encode())
    ln.guest_conn.inject(f"{{\"op\": \"stop\", \"token\": \"{SECRET_MARK}\"}}\n".encode())
    err_h = pump_quiet(ln.pump_host)
    err_g = pump_quiet(ln.pump_guest)
    assert SECRET_MARK not in caplog.text, "содержимое слова не по форме попало в журнал"
    for err in (err_h, err_g):
        if err is not None:
            assert SECRET_MARK not in repr(err) and SECRET_MARK not in str(err), "содержимое слова попало в отказ"
