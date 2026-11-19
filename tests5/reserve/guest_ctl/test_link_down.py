"""Нет связи: закрытый канал или застрявшая запись — отдельный исход `ConnectionError` («не узнать», не «нет»), а
не тихий успех и не ответ «сторона сказала нет»."""
from __future__ import annotations

import pytest

from ._make import HOSTED, JRN_PLAIN, link, pump_quiet


@pytest.mark.parametrize("closed", ["guest", "host"])
def test_a_word_to_the_guest_over_a_closed_channel_is_a_connection_error(closed: str) -> None:
    """Цена ошибки: бот резерва считает слово сказанным, когда гостя нет, — «✍️ Вернуть запись гостю» снимает факт
    уступки навсегда (undo не происходит), `tg{go}` считается доставленным, вебхук не ставится никем."""
    ln = link()
    (ln.guest_conn if closed == "guest" else ln.host_conn).close()
    with pytest.raises(ConnectionError):
        ln.to_guest.takeover(rearm=True)
    assert ln.guest.calls == [], "слово по закрытому каналу всё-таки исполнено у гостя"


@pytest.mark.parametrize("closed", ["guest", "host"])
def test_a_word_to_the_reserve_bot_over_a_closed_channel_is_a_connection_error(closed: str) -> None:
    """Цена ошибки: гость считает `tg_taken` сказанным при закрытом канале и перестаёт повторять — бот резерва так и
    не узнаёт, что вебхук поставлен; `back_req` («верни пользователей») пропадает без отказа у пользователя."""
    ln = link()
    (ln.guest_conn if closed == "guest" else ln.host_conn).close()
    with pytest.raises(ConnectionError):
        ln.to_host.back_req()
    assert ln.host.calls == [], "слово по закрытому каналу всё-таки исполнено у бота резерва"


def test_a_stuck_write_to_the_guest_is_a_connection_error_not_a_hang_or_success() -> None:
    """Цена ошибки: запись, у которой истёк срок сокета, выдаётся за доставленное слово или поднимает чужое
    исключение — строка `guest` бота резерва не возвращает факт по `no_link`, а исполнитель действий движка считает
    действие сделанным."""
    ln = link()
    ln.host_conn.stall = True
    with pytest.raises(ConnectionError):
        ln.to_guest.state(s=HOSTED)


def test_a_stuck_write_to_the_reserve_bot_is_a_connection_error() -> None:
    """Цена ошибки: гость считает `online` сказанным при застрявшем канале — такт гостя не повторяет слово, а бот
    резерва держит устаревшее число устройств на связи."""
    ln = link()
    ln.guest_conn.stall = True
    with pytest.raises(ConnectionError):
        ln.to_host.online(n=1, jrn=JRN_PLAIN)


def test_a_word_sent_before_the_channel_closed_is_still_delivered_and_nothing_after() -> None:
    """Цена ошибки: слово, ушедшее до обрыва, теряется при исполнении принятого, либо после обрыва бот резерва
    исполняет то, чего гость не говорил."""
    ln = link()
    ln.to_host.tg_taken()
    ln.guest_conn.close()
    pump_quiet(ln.pump_host)
    assert ln.host.ops() == ["tg_taken"], f"слово до обрыва потеряно или исполнено лишнее: {ln.host.ops()}"
    with pytest.raises(ConnectionError):
        ln.to_host.tg_taken()


def test_a_new_channel_after_a_break_carries_words_again() -> None:
    """Цена ошибки: после перезапуска бота резерва гость не может говорить по новому каналу — пользователи основы
    у резерва остаются без возврата до перезапуска гостя."""
    first = link()
    first.host_conn.close()
    with pytest.raises(ConnectionError):
        first.to_host.bye()
    second = link()
    second.to_host.hello(online=2, jrn=JRN_PLAIN, hook_foreign=False)
    second.pump_host()
    assert second.host.ops() == ["hello"], "по новому каналу слово гостя не дошло"
