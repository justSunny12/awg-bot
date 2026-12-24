"""Занятость слотов, начавшаяся посреди записи копии, и занятость, которую не узнать.

Проверка до записи идёт без общего замка с подключением шлюза и сменой ключей: они могут начаться, пока служба
хоста отдаёт файлы и копия шифруется. После записи — вторая проверка: занято — файл убран до ротации, копия
кнопкой — `busy`, такты переносятся, как при занятости до записи. Состояние смены ключей слота не прочитано —
как смена ключей: копия ждёт.

Цена ошибки: копия с ключами токена подключения или полусменёнными ключами линка снята и отдана —
восстановление из неё поднимает линк, на котором шлюз не стоит; либо убранная копия успела вытеснить ротацией
прежнюю полную, а отпечатки считают снятым то, чего в каталоге нет.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.backups import _archive
from awgbot.proto.errors import ApiError

from ._make import PHRASE, slot
from .test_make_busy import _join
from .test_ticks import asked_retry, done, month_due


def joins_while_writing(b, monkeypatch) -> None:
    """Подключение шлюза начинается, пока копия пишется: после записи файла, до возврата."""
    real = _archive.write

    def writing(ctx: Any) -> Any:
        got = real(ctx)
        b.w.joins = [_join()]
        return got
    monkeypatch.setattr(_archive, "write", writing)


def copies(b) -> list:
    return _archive.copies(b.dir) if b.dir.exists() else []


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    b.w.slots = [slot(1)]
    return b


def test_a_join_begun_while_the_copy_is_written_drops_the_file_and_refuses_busy(ready, monkeypatch):
    for _ in range(_archive.KEEP):
        ready.api.make()
        ready.st.clock.shift(minutes=1)
    before = ready.files()
    joins_while_writing(ready, monkeypatch)
    with pytest.raises(ApiError) as e:
        ready.api.make()
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("slot")) == ("busy", "join", 1)
    assert ready.files() == before, "копия посреди подключения осталась или ротация убрала прежнюю"


def test_a_join_begun_while_the_monthly_copy_is_written_postpones_it(ready, monkeypatch):
    month_due(ready)
    joins_while_writing(ready, monkeypatch)
    ready.st.tick("backups.monthly")
    assert done(ready) == [] and copies(ready) == [], "месячная копия посреди подключения снята"
    retry = asked_retry(ready, "backups.monthly")
    assert retry is not None and 180 <= retry <= 420, f"повтор после подключения — через {retry} с"


def test_a_join_begun_while_the_marked_copy_is_written_keeps_the_mark(ready, monkeypatch):
    ready.api.make()
    ready.st.tick("backups.event")
    ready.w.server_host = "vpn2.example.org"
    ready.st.tick("backups.event")
    ready.st.clock.shift(minutes=11)
    # своя подмена снимается одна: `undo()` снял бы и подмены стенда и автофикстур (дешёвое растяжение ключа)
    with monkeypatch.context() as m:
        joins_while_writing(ready, m)
        ready.st.tick("backups.event")
        assert done(ready) == [] and len(copies(ready)) == 1, "копия по отметке посреди подключения снята"
        assert ready.api.state().event_at is not None, "отметка снята копией, которой нет"
    ready.w.joins = []
    ready.st.clock.shift(minutes=5)
    ready.st.tick("backups.event")
    assert len(done(ready)) == 1, "после конца подключения копия по отметке не снята"


def test_an_unknown_rekey_state_is_not_taken_as_free(ready):
    def unknown(slot: int) -> Any:
        raise ApiError("failed", {"why": "DUMMY"})
    ready.w.slots_api.reset("rekey_state").answer_with("rekey_state", unknown)
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.make()
    assert (e.value.name, e.value.data.get("via")) == ("unavailable", "slots"), "«не узнать» выдано за занятость"
    assert ready.files() == before, "копия снята при неизвестном состоянии смены ключей"
    assert ready.api.state().busy is None, "раздел показывает смену ключей, которой, может, и нет"
    month_due(ready)
    ready.st.tick("backups.monthly")
    assert done(ready) == [] and asked_retry(ready, "backups.monthly") is not None, "месячная не перенесена"
