"""Копия сервера, присланная в чат бота шлюза (порт `slots.Rider` семейства `restore`): части `rst_part` каналом
слота, осмотр, ответ шлюзу `rst_done` и вопрос администратору сервера — событие `evt_backup_copy_relayed`.

Цена ошибки: копия, пришедшая через шлюз, осмотрена и отложена, а администратор сервера о ней не узнаёт —
отложенная копия с ключами лежит час без вопроса; вопрос приходит об отвергнутой копии или посреди идущего
восстановления; шлюз ждёт ответа на передачу, которой уже нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import relay
from awgbot.agent.wire.gwchan.kinds import Message

from ._make import PHRASE, rider, slot

RELAYED = "evt_backup_copy_relayed"


def send(b, data: bytes, slot_id: int = 1, name: str = "awg-bot-backup-main-20260115_120000.tgz.enc") -> list:
    """Передать файл частями словами канала слота; ответ — все слова модуля шлюзу."""
    r = rider(b)
    out: list = []
    for body in relay.split(data, name):
        out.extend(r.word(slot_id, Message("rst_part", body)))
    return out


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    b.w.slots = [slot(1, name="North")]
    return b


def copy_of(b) -> bytes:
    return b.copy_bytes(b.api.make().names[0])


def test_an_inspected_copy_is_deferred_and_asked_once(ready):
    data = copy_of(ready)
    words = send(ready, data)
    assert [(k, body.get("ok")) for k, body in words] == [("rst_done", True)], "шлюз не получил «принято»"
    asked = ready.events.of(RELAYED)
    assert len(asked) == 1, "о копии через шлюз не спрошено или спрошено не один раз"
    fp = asked[0].fields["fp"]
    assert asked[0].fields["slot"] == {"id": 1, "name": "North"}, "вопрос не называет шлюз, через который пришла копия"
    assert ready.api.restore_ready(fp).file is True, "копия из вопроса не отложена под его отпечатком"
    assert ready.events.kinds() == [(RELAYED, "")], "осмотр копии через шлюз сказал что-то ещё"


def test_a_refused_inspection_answers_the_gateway_and_asks_nothing(ready):
    data = copy_of(ready)
    ready.phrase("DUMMY-not-that-phrase")
    words = send(ready, data)
    assert len(words) == 1 and words[0][0] == "rst_done" and words[0][1]["ok"] is False
    assert words[0][1]["why"]["c"] == "unreadable" and words[0][1]["why"]["k"] == "wrong_phrase", \
        "отказ шлюзу не несёт кода осмотра"
    assert ready.events.of(RELAYED) == [], "об отвергнутой копии задан вопрос"


def test_a_running_restore_refuses_the_relayed_copy_and_asks_nothing(ready):
    first = copy_of(ready)
    fp = ready.api.inspect(ready.blob(first), "a").fp
    ready.api.restore(fp)
    ready.st.clock.shift(minutes=1)
    words = send(ready, copy_of(ready))
    assert len(words) == 1 and words[0][1]["ok"] is False and words[0][1]["why"]["c"] == "closed", \
        "посреди восстановления копия через шлюз не отвергнута"
    assert ready.events.of(RELAYED) == [], "посреди восстановления задан вопрос о новой копии"


def test_the_pair_refuses_the_relayed_copy_before_decryption(ready):
    from ._make import held
    data = copy_of(ready)
    ready.w.held = held("reserve_busy", busy="taking")
    words = send(ready, data)
    assert words[0][1]["ok"] is False and words[0][1]["why"]["k"] == "reserve_busy"
    assert ready.events.of(RELAYED) == []


def test_a_second_copy_from_the_same_slot_waits_its_rate(ready):
    """Осмотр — расшифровка ключевой фразой: по слоту не чаще раза в минуту."""
    send(ready, copy_of(ready))
    ready.st.clock.shift(seconds=10)
    words = send(ready, copy_of(ready))
    assert words[0][1]["ok"] is False and words[0][1]["why"]["c"] == "rate", "второй осмотр подряд не придержан"
    assert words[0][1]["why"]["n"] > 0, "отказ частоты не называет, сколько ждать"
    assert len(ready.events.of(RELAYED)) == 1
