"""Порядок и повтор: слова исполняются в том порядке, в каком сказаны, повтор доходит каждый раз, а слово одного
конца не мешает словам встречного направления."""
from __future__ import annotations

from ._make import A1, HOSTED, JRN_PLAIN, M1, W_JEV, W_JNEED, link


def test_words_of_the_guest_are_executed_in_the_order_they_were_said() -> None:
    """Цена ошибки: `jro` (уступил) исполняется раньше `hello`, а `bye` — раньше реплики: бот резерва снимает факт
    уступки по устаревшему слову или ждёт реплику, которую уже получил."""
    ln = link()
    ln.to_host.hello(online=1, jrn=JRN_PLAIN, hook_foreign=False)
    ln.to_host.jro(e=7, at=M1)
    ln.to_host.jrn(word=W_JEV)
    ln.to_host.replica(blob=b"DUMMY-replica")
    ln.to_host.bye()
    ln.pump_host()
    assert ln.host.ops() == ["hello", "jro", "jrn", "replica", "bye"], f"порядок слов изменился: {ln.host.ops()}"


def test_words_of_the_reserve_bot_are_executed_in_the_order_they_were_said() -> None:
    """Цена ошибки: `tg_retake` приходит гостю раньше `tg{go, foreign}` — гость берёт вебхук, не зная, что адрес
    снова его, и снова уступает; `stop` раньше `state` — гость уходит со старым рычагом."""
    ln = link()
    ln.to_guest.state(s=HOSTED)
    ln.to_guest.tg(go=True, foreign=True)
    ln.to_guest.tg_retake()
    ln.to_guest.jrn(word=W_JNEED)
    ln.to_guest.stop()
    ln.pump_guest()
    assert ln.guest.ops() == ["state", "tg", "tg_retake", "jrn", "stop"], f"порядок слов изменился: {ln.guest.ops()}"


def test_a_repeated_word_is_delivered_every_time() -> None:
    """Цена ошибки: канал глотает повтор `tg_taken` («повторяется до подтверждения») — если первое слово пришло,
    когда бот резерва его не принял, второго он не увидит, и вебхук гостя так и не подтверждается."""
    ln = link()
    ln.to_host.tg_taken()
    ln.pump_host()
    ln.to_host.tg_taken()
    ln.to_host.tg_taken()
    ln.pump_host()
    assert ln.host.ops() == ["tg_taken", "tg_taken", "tg_taken"], f"повторы потеряны: {ln.host.ops()}"


def test_a_second_pump_with_nothing_new_executes_nothing_again() -> None:
    """Цена ошибки: исполненное слово исполняется второй раз при следующем приёме — `back_req` дважды просит основу
    вернуть пользователей, `blocks` дважды переписывает блокировки."""
    ln = link()
    ln.to_host.blocks(addrs=[A1])
    ln.pump_host()
    ln.pump_host()
    assert ln.host.ops() == ["blocks"], f"слово исполнено повторно: {ln.host.ops()}"


def test_both_directions_go_independently() -> None:
    """Цена ошибки: несданное слово гостя держит слова бота резерва (или наоборот) — `stop` при возврате ждёт, пока
    бот резерва разберёт хвост `online`, и возврат срывается по сроку."""
    ln = link()
    ln.to_host.online(n=3, jrn=JRN_PLAIN)
    ln.to_guest.stop()
    ln.pump_guest()
    assert ln.guest.ops() == ["stop"], "слово бота резерва не дошло, пока слово гостя ждёт приёма"
    assert ln.host.ops() == [], "слово гостя исполнено без приёма у бота резерва"
    ln.pump_host()
    assert ln.host.ops() == ["online"]
