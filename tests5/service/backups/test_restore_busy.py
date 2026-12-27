"""Признак «идёт» после вернувшегося вызова запуска судит занятость установщика; отказ «хост занят» доходит до
живого агента без его перезапуска.

Цена ошибки: сценарий восстановления отказал «хост занят» до остановки частей и агента не перезапустил —
признак «идёт» висит до конца процесса, кнопка отвечает «уже запущено», в чате тишина; отказ, начатый с
терминала, не сказан вовсе. Либо повтор посреди идущего вызова запуска спрашивает службу хоста и запускает
второе восстановление.
"""
from __future__ import annotations

import pytest

import json

from awgbot.agent.backups import _restore
from awgbot.agent.backups.model import RestoreFailed
from awgbot.core.update.model import UpdateState
from awgbot.proto.errors import ApiError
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
    return b.marker("restore-failed", RestoreFailed(code="busy", detail="DUMMY: lock busy"))


def reasons(b) -> list[str]:
    return [e.fields["reason"] for e in b.events.of(FAILED)]


def test_a_free_installer_after_an_accepted_launch_settles_and_tells_the_busy_refusal(ready):
    ready.api.restore(deferred(ready))
    marker = busy_marker(ready)
    ready.w.installer_done()                          # сценарий отказал, не тронув частей, и отпустил замок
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
    busy_marker(ready)
    assert ready.api.restore_ready("").running is True
    ready.st.clock.shift(minutes=1)
    with pytest.raises(ApiError) as e:
        ready.api.restore(deferred(ready))
    assert why(e) == ("busy", "running")
    assert reasons(ready) == [], "отказ сказан, пока установщик занят"
    ready.w.installer_done()
    assert ready.api.restore_ready("").running is False
    assert reasons(ready) == ["busy"]


def test_a_repeat_while_the_restore_goes_is_a_temporary_busy_and_touches_nothing(ready):
    """Повтор при идущем восстановлении — временный отказ: запуска нет, отложенная копия цела."""
    ready.api.restore(deferred(ready))
    fp = deferred(ready)
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("busy", "running"), "повтор при идущем восстановлении — не временный отказ"
    assert len(ready.w.host.calls_of("update.restore")) == 1
    assert f"backups/{_restore.STASH_DIR}/pending-{fp}.bin" in ready.files(), "повтор убрал отложенную копию"


def test_a_press_while_the_launch_call_goes_is_running_without_asking_the_host(ready):
    fp = deferred(ready)
    seen: list[object] = []

    def launch(*_a, **_kw):                           # второе нажатие посреди вызова запуска
        asked = len(ready.w.updates.calls_of("install")) + len(ready.w.host.calls_of("update.state"))
        try:
            ready.api.restore(fp)
        except ApiError as e:
            seen.append(why(e))
        seen.append(len(ready.w.updates.calls_of("install")) + len(ready.w.host.calls_of("update.state")) - asked)
        return ready.w.launched()

    ready.w.host.reset("update.restore").answer_with("update.restore", launch)
    assert ready.api.restore(fp) == UNIT
    assert seen == [("busy", "running"), 0], "повтор посреди вызова спросил службу хоста или не ответил «идёт»"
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
    ready.w.installer_done()                          # сценарий отказал, не тронув частей, и отпустил замок
    ready.st.tick("backups.sweep")
    assert reasons(ready) == ["busy"]
    assert ready.api.restore_ready("").running is False


def test_the_sweep_keeps_the_mark_when_the_installer_is_unknown(ready):
    ready.api.restore(deferred(ready))
    marker = busy_marker(ready)
    ready.w.host.reset("update.state").refuse("update.state", "failed")
    ready.st.tick("backups.sweep")
    ready.w.host.reset("update.state").answer("update.state", UpdateState(busy=True))
    assert ready.api.restore_ready("").running is True, "не узнать занятость — признак снят"
    assert not marker.exists() and reasons(ready) == ["busy"], "такт не прочёл маркер без условия на признак"


def test_a_fleet_run_refuses_the_restore_between_its_installations(ready):
    """Сервер уже на новой версии и ждёт шлюзы: установщик свободен, а откат хода вернул бы снимок данных, снятый до
    восстановления, — восстановленное пропало бы молча."""
    fp = deferred(ready)
    ready.w.fleet_running = True
    got = ready.api.restore_ready(fp)
    assert (got.running, got.file, got.busy) == (False, True, True)
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("busy", "update")
    assert not ready.w.host.calls_of("update.restore"), "восстановление запущено посреди хода"
    ready.w.fleet_running = False
    assert ready.api.restore(fp) == UNIT, "ход кончился, а отложенная копия не цела"


def test_the_words_of_a_busy_refusal_are_the_occupied_words():
    assert render.restore_why("busy") == OCCUPIED
    assert "installing" not in render.RESTORE_WHY, "прежний код занятости вернулся в слова"
    assert OCCUPIED in render.failed_text(render.restore_why("busy"))


def test_the_settling_asks_the_host_once_and_only_whether_the_installer_is_busy(ready):
    ready.api.restore(deferred(ready))
    states, installs = len(ready.w.host.calls_of("update.state")), len(ready.w.updates.calls_of("install"))
    ready.st.tick("backups.sweep")
    assert len(ready.w.host.calls_of("update.state")) - states == 1
    assert len(ready.w.updates.calls_of("install")) == installs, "сверка спросила и сторожа установки"


def test_a_fresh_preparation_beside_an_orphaned_old_one_is_kept(ready):
    """Нажатие посреди такта уборки: такт уже прочёл план осиротевшей подготовки старше часа."""
    ready.dir.mkdir(parents=True, exist_ok=True)
    (ready.dir / _restore.PENDING).write_bytes(b"DUMMY orphan")
    (ready.dir / _restore.PLAN).write_text(json.dumps({_restore.PREPARED_AT: ready.st.clock.moment()}))
    ready.st.clock.shift(hours=2)
    fp = deferred(ready)
    old = _restore._prepared_old
    pressed: list[str] = []

    def racing(ctx):
        got = old(ctx)
        if not ctx.live.restoring.locked():             # такт вне замка: нажатие успевает до уборки
            pressed.append(ready.api.restore(fp))
        return got

    _restore._prepared_old = racing
    try:
        ready.st.tick("backups.sweep")
    finally:
        _restore._prepared_old = old
    if not pressed:
        pressed.append(ready.api.restore(fp))
    assert pressed == [UNIT] and len(ready.w.host.calls_of("update.restore")) == 1
    assert (ready.dir / _restore.PENDING).exists(), "такт убрал свежую подготовку запуска"
    assert (ready.dir / _restore.PENDING).read_bytes() != b"DUMMY orphan", "осиротевшая подготовка не убрана"
