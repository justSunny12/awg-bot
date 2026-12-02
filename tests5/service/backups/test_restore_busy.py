"""Признак «идёт» после вернувшегося вызова запуска судит занятость установщика; отказ «хост занят» доходит до
живого агента без его перезапуска.

Цена ошибки: сценарий восстановления отказал «хост занят» до остановки частей и агента не перезапустил —
признак «идёт» висит до конца процесса, кнопка отвечает «уже запущено», в чате тишина; отказ, начатый с
терминала, не сказан вовсе. Либо повтор посреди идущего вызова запуска спрашивает службу хоста и запускает
второе восстановление.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups.model import RestoreFailed
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.model import Install
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.render import restore as render
from awgbot.render.words import OCCUPIED

from ._make import PHRASE, UNIT, why

FAILED = "evt_backup_restore_failed"


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


def deferred(b) -> str:
    made = b.api.make()
    return b.api.inspect(b.blob(b.copy_bytes(made.names[0])), "a").fp


def busy_marker(b):
    """Маркер отказа «хост занят», как его оставляет сценарий, не тронувший частей."""
    return b.marker("restore-failed", RestoreFailed(code="busy", detail="DUMMY: lock busy", version="",
                                                    installed="5.0.0"))


def reasons(b) -> list[str]:
    return [e.fields["reason"] for e in b.events.of(FAILED)]


def test_a_free_installer_after_an_accepted_launch_settles_and_tells_the_busy_refusal(ready):
    ready.api.restore(deferred(ready))
    marker = busy_marker(ready)
    assert ready.api.restore_ready("").running is False, "признак «идёт» живёт при свободном установщике"
    assert reasons(ready) == ["busy"], "отказ «хост занят» не сказан или сказан не тем кодом"
    assert not marker.exists(), "маркер отказа не убран"
    ready.api.restore_ready("")
    assert reasons(ready) == ["busy"], "отказ сказан дважды"
    ready.st.clock.shift(minutes=1)
    assert ready.api.restore(deferred(ready)) == UNIT, "после отказа кнопка всё ещё «уже запущено»"
    assert len(ready.w.host.calls_of("update.restore")) == 2


def test_a_busy_installer_keeps_the_mark_until_it_is_free(ready):
    ready.api.restore(deferred(ready))
    ready.w.install_busy = True                       # замок установки держит сценарий восстановления
    busy_marker(ready)
    assert ready.api.restore_ready("").running is True
    ready.st.clock.shift(minutes=1)
    with pytest.raises(ApiError) as e:
        ready.api.restore(deferred(ready))
    assert why(e) == ("failed", "running")
    assert reasons(ready) == [], "отказ сказан, пока установщик занят"
    ready.w.install_busy = False
    assert ready.api.restore_ready("").running is False
    assert reasons(ready) == ["busy"]


def test_a_press_while_the_launch_call_goes_is_running_without_asking_the_host(ready):
    fp = deferred(ready)
    seen: list[object] = []

    def launch(*_a, **_kw):                           # второе нажатие посреди вызова запуска
        asked = len(ready.w.updates.calls_of("install"))
        try:
            ready.api.restore(fp)
        except ApiError as e:
            seen.append(why(e))
        seen.append(len(ready.w.updates.calls_of("install")) - asked)
        return UNIT

    ready.w.host.reset("update.restore").answer_with("update.restore", launch)
    assert ready.api.restore(fp) == UNIT
    assert seen == [("failed", "running"), 0], "повтор посреди вызова спросил службу хоста или не ответил «идёт»"
    assert len(ready.w.host.calls_of("update.restore")) == 1


def test_the_sweep_tells_a_refusal_without_a_launch_here(ready):
    """Отказ «хост занят» сценария, запущенного с терминала: агент не перезапущен, говорит такт уборки."""
    marker = busy_marker(ready)
    ready.st.tick("backups.sweep")
    assert reasons(ready) == ["busy"]
    assert not marker.exists()
    ready.st.tick("backups.sweep")
    assert reasons(ready) == ["busy"], "отказ сказан на каждом такте"


def test_the_sweep_settles_a_launch_at_once_and_not_after_an_hour(ready):
    ready.api.restore(deferred(ready))
    busy_marker(ready)
    ready.st.tick("backups.sweep")
    assert reasons(ready) == ["busy"]
    assert ready.api.restore_ready("").running is False


def test_the_sweep_keeps_the_mark_when_the_installer_is_unknown(ready):
    ready.api.restore(deferred(ready))
    marker = busy_marker(ready)
    ready.w.updates.reset("install").raises("install", HostRefused(HostRefusal(op="update.state", code="failed")))
    ready.st.tick("backups.sweep")
    ready.w.updates.reset("install").answer_with("install", lambda: Install(busy=True, guard=False, jobs=()))
    assert ready.api.restore_ready("").running is True, "не узнать занятость — признак снят"
    assert not marker.exists() and reasons(ready) == ["busy"], "такт не прочёл маркер без условия на признак"


def test_the_words_of_a_busy_refusal_are_the_occupied_words():
    assert render.restore_why("busy") == OCCUPIED
    assert "installing" not in render.RESTORE_WHY, "прежний код занятости вернулся в слова"
    assert OCCUPIED in render.failed_text(render.restore_why("busy"))
