"""Запуск без ответа службы хоста и отказ от копии посреди осмотра.

Цена ошибки: служба хоста не ответила в срок, а юнит встал — агент снимает признак «идёт», убирает подготовленное
из-под сценария, и второе нажатие запускает второе восстановление; либо юнит не встал, а признак висит до конца
процесса — восстановить нельзя, пока агента не перезапустят. Человек бросил команду, а осмотр, ждавший
очереди, всё равно оставил на диске копию с ключами.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import _restore
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError, HostRefusal

from ._make import PHRASE, UNIT, why


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


def deferred(b) -> str:
    made = b.api.make()
    return b.api.inspect(b.blob(b.copy_bytes(made.names[0])), "a").fp


def _prepared(b) -> bool:
    return (b.dir / _restore.PENDING).exists() and (b.dir / _restore.PLAN).exists()


def _no_answer(b, code: str) -> str:
    """Отложить копию и запустить её так, что служба хоста не ответила; ответ — отпечаток."""
    fp = deferred(b)
    b.w.host.reset("update.restore").refuse("update.restore", code)  # type: ignore[arg-type]
    with pytest.raises(ApiError) as e:
        b.api.restore(fp)
    assert why(e) == ("failed", "launch") and e.value.data.get("code") == code
    b.w.host.reset("update.restore").answer("update.restore", UNIT)
    return fp


@pytest.mark.parametrize("code", sorted(_restore.UNSURE))
def test_no_answer_to_the_launch_keeps_the_mark_and_the_prepared_copy(ready, code):
    fp = _no_answer(ready, code)
    assert _prepared(ready), "подготовленное убрано, а юнит мог встать"
    ready.w.install_busy = True
    assert ready.api.restore_ready(fp).running is True, "признак «идёт» снят после запуска без ответа"


def test_a_second_press_while_the_restore_goes_is_running(ready):
    fp = _no_answer(ready, "timeout")
    ready.w.install_busy = True                       # замок установки держит сценарий восстановления
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "running")
    assert len(ready.w.host.calls_of("update.restore")) == 1, "второе восстановление запущено поверх идущего"
    assert _prepared(ready)


def test_a_second_press_when_nothing_goes_launches(ready):
    fp = _no_answer(ready, "unavailable")
    got = ready.api.restore_ready(fp)
    assert (got.running, got.file) == (False, True), "кнопка не видит, что запуск не состоялся"
    assert ready.api.restore(fp) == UNIT
    assert len(ready.w.host.calls_of("update.restore")) == 2
    ready.w.install_busy = True
    assert ready.api.restore_ready(fp).running is True


def test_an_unknown_installer_keeps_the_mark(ready):
    """Не узнать, идёт ли восстановление, — не «не идёт»: признак остаётся, подготовленное лежит."""
    fp = _no_answer(ready, "timeout")
    ready.w.updates.reset("install").raises("install", HostRefused(HostRefusal(op="update.state", code="failed")))
    with pytest.raises(Exception):
        ready.api.restore(fp)
    assert ready.w.host.calls_of("update.restore") and len(ready.w.host.calls_of("update.restore")) == 1
    assert _prepared(ready)


@pytest.mark.parametrize("busy", [True, False], ids=["goes", "nothing"])
def test_the_sweep_settles_an_old_launch_without_an_answer(ready, busy):
    _no_answer(ready, "timeout")
    ready.w.install_busy = busy
    ready.st.clock.shift(minutes=61)
    ready.st.tick("backups.sweep")
    assert _prepared(ready) is busy, "уборка не сверилась с установщиком"


# ── отказ от копии посреди осмотра ───────────────────────────────────────────

def test_an_inspection_reaching_the_stash_after_the_drop_leaves_nothing(ready, monkeypatch):
    made = ready.api.make()
    sent = ready.copy_bytes(made.names[0])
    real = _restore.stash
    seen: list[str] = []

    def late(ctx, fp, *a, **kw):                      # отказ пришёл, пока осмотр расшифровывал
        seen.append(fp)
        ready.api.restore_drop(fp)
        return real(ctx, fp, *a, **kw)

    monkeypatch.setattr(_restore, "stash", late)
    fp = ready.api.inspect(ready.blob(sent), "a").fp
    assert seen == [fp]
    assert ready.api.restore_ready(fp).file is False, "осмотр, начатый до отказа, отложил копию"
    assert not list((ready.dir / _restore.STASH_DIR).glob("pending-*")), "на диске осталась отложенная копия"


def test_an_inspection_after_the_drop_stashes_again(ready):
    """Бросил команду и запустил снова — копия откладывается как обычно."""
    sent = ready.copy_bytes(ready.api.make().names[0])
    fp = ready.api.inspect(ready.blob(sent), "a").fp
    ready.api.restore_drop(fp)
    assert ready.api.inspect(ready.blob(sent), "a").fp == fp
    assert ready.api.restore_ready(fp).file is True, "отказ от копии помешал следующему осмотру того же файла"
