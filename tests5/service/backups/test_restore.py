"""Запуск восстановления отложенной копии (`restore_ready`, `restore`, `restore_drop`): что уходит службе хоста,
что остаётся на диске при каждом исходе, занятость установщика, пара и повтор.

Цена ошибки: восстановление запускается поверх идущего обновления; при отказе запуска файл копии с ключами
остаётся лежать подготовленным; второе нажатие запускает второе восстановление; «не узнать, занят ли
установщик» превращается в «свободен»; при занятой паре отложенная копия пропадает и человек присылает её
заново.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.proto.errors import ApiError

from ._make import PHRASE, held, why


def deferred(b) -> str:
    """Снять копию, прислать её и отложить; ответ — отпечаток."""
    made = b.api.make()
    data = b.copy_bytes(made.names[0])
    return b.api.inspect(b.blob(data), "awg-backup.tar.gpg").fp


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


# ── что знает кнопка ─────────────────────────────────────────────────────────

def test_ready_with_a_deferred_copy_and_a_free_installer(ready):
    fp = deferred(ready)
    from awgbot.agent.backups.model import RestoreReady
    assert ready.api.restore_ready(fp) == RestoreReady(running=False, file=True, installing=False)


def test_ready_names_a_busy_installer(ready):
    fp = deferred(ready)
    ready.w.install_busy = True
    assert ready.api.restore_ready(fp).installing is True, "идущее обновление не видно кнопке"


def test_ready_without_a_copy_does_not_ask_the_installer(ready):
    """Занятость спрашивается, только когда копия есть: без копии отказ службы хоста не мешает ответу."""
    ready.w.updates.reset("install").raises("install", HostRefused(HostRefusal(op="update.state", code="failed")))
    got = ready.api.restore_ready("0123456789ab")
    assert (got.file, got.running) == (False, False)
    assert ready.w.updates.calls_of("install") == [], "без копии спрошена занятость установщика"


def test_an_unknown_installer_is_not_free(ready):
    """Не узнать занятость — отказ, а не «свободен»."""
    fp = deferred(ready)
    ready.w.updates.reset("install").raises("install", HostRefused(HostRefusal(op="update.state", code="failed")))
    from tests5.kit import refused
    e = refused(ready.api.restore_ready, fp)
    assert e.name in {"unavailable", "failed"}, "не узнанная занятость стала ответом «свободен»"


# ── запуск ───────────────────────────────────────────────────────────────────

def test_restore_hands_the_copy_to_the_host_in_the_catalog(ready):
    fp = deferred(ready)
    assert ready.api.restore(fp) is None
    calls = ready.w.host.calls_of("update.restore")
    assert len(calls) == 1, "запуск восстановления — не один"
    copy = Path(calls[0]["copy"])
    assert copy.parent == ready.dir, "служба хоста получила файл не прямо из каталога копий"
    assert not copy.is_symlink()


def test_after_the_launch_the_deferred_copy_is_gone_and_restore_is_running(ready):
    fp = deferred(ready)
    ready.api.restore(fp)
    got = ready.api.restore_ready(fp)
    assert got.file is False, "отложенная копия не убрана после запуска"
    assert got.running is True, "кнопка не видит запущенного восстановления"


def test_a_second_restore_while_running_is_refused(ready):
    ready.api.restore(deferred(ready))
    ready.st.clock.shift(minutes=1)
    fp2 = deferred(ready)
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp2)
    assert why(e) == ("failed", "running")
    assert len(ready.w.host.calls_of("update.restore")) == 1, "второе восстановление запущено"


def test_restore_of_an_unknown_fingerprint_is_no_file(ready):
    with pytest.raises(ApiError) as e:
        ready.api.restore("0123456789ab")
    assert why(e) == ("failed", "no_file")
    assert ready.w.host.calls_of("update.restore") == []


def test_restore_after_an_hour_is_no_file(ready):
    fp = deferred(ready)
    ready.st.clock.shift(minutes=61)
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "no_file")


def test_a_busy_installer_refuses_before_the_host(ready):
    fp = deferred(ready)
    ready.w.install_busy = True
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "installing")
    assert ready.w.host.calls_of("update.restore") == [], "восстановление запущено поверх обновления"


@pytest.mark.parametrize("h", [held("away"), held("reserve_busy", busy="returning")])
def test_the_pair_refuses_and_the_deferred_copy_stays(ready, h):
    """Пара мешает — отложенная копия остаётся, повторить можно."""
    fp = deferred(ready)
    ready.w.held = h
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", h.why)
    assert ready.api.restore_ready(fp).file is True, "отказ пары убрал отложенную копию"
    ready.w.held = None
    ready.api.restore(fp)
    assert len(ready.w.host.calls_of("update.restore")) == 1, "повтор после пары не запустил восстановление"


@pytest.mark.parametrize("code, why_", [("denied", "copy"), ("denied", "installing"), ("failed", "spawn")])
def test_a_declined_launch_cleans_everything_up(ready, code, why_):
    """Запуск не принят — подготовленное и отложенная копия убраны этим же вызовом: файл с ключами не лежит."""
    made = ready.api.make()
    copies = ready.files()                                 # каталог до осмотра: только снятая копия
    fp = ready.api.inspect(ready.blob(ready.copy_bytes(made.names[0])), "a").fp
    ready.w.host.reset("update.restore").refuse("update.restore", code, why=why_, detail="DUMMY")
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "launch"), f"отказ запуска — не код launch: {e.value.data!r}"
    assert e.value.data.get("op") == "update.restore" and e.value.data.get("code") == code, \
        "отказ запуска не несёт полей отказа службы хоста"
    assert e.value.data.get("host_why") == why_, "причина службы хоста — не полем host_why"
    assert ready.api.restore_ready(fp).file is False, "отложенная копия осталась после отказа запуска"
    assert ready.files() == copies, "после отказа запуска на диске остались отложенные или подготовленные файлы"
    assert ready.api.restore_ready(fp).running is False, "отказ запуска оставил признак «идёт»"
    assert os.listdir(ready.dir), "отказ запуска убрал и саму снятую копию"


# ── отказ от отложенной копии ────────────────────────────────────────────────

def test_drop_removes_the_deferred_copy(ready):
    fp = deferred(ready)
    before = ready.files()
    assert ready.api.restore_drop(fp) is None
    assert ready.api.restore_ready(fp).file is False
    assert len(ready.files()) < len(before), "отказ от копии не убрал её файл с диска"
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "no_file")


def test_drop_of_nothing_does_nothing_and_twice_is_harmless(ready):
    before = ready.files()
    ready.api.restore_drop("0123456789ab")
    assert ready.files() == before
    fp = deferred(ready)
    ready.api.restore_drop(fp)
    ready.api.restore_drop(fp)
    assert ready.api.restore_ready(fp).file is False
