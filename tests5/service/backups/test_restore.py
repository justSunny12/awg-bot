"""Запуск восстановления отложенной копии (`restore_ready`, `restore`, `restore_drop`): что уходит службе хоста,
что остаётся на диске при каждом исходе, занятость установщика, пара и повтор.

Цена ошибки: восстановление запускается поверх идущего обновления; при отказе запуска файл копии с ключами
остаётся лежать подготовленным; второе нажатие запускает второе восстановление; «не узнать, занят ли
установщик» превращается в «свободен»; при занятой паре отложенная копия пропадает и человек присылает её
заново.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError, HostRefusal

from ._make import PHRASE, UNIT, why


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
    assert ready.api.restore_ready(fp) == RestoreReady(running=False, file=True, busy=False)


def test_ready_names_a_busy_installer(ready):
    fp = deferred(ready)
    ready.w.install_busy = True
    assert ready.api.restore_ready(fp).busy is True, "идущее обновление не видно кнопке"


def test_ready_names_a_running_host_job(ready):
    """Кнопка видит занятость той же проверкой, что запуск: задание службы хоста — тоже «занят»."""
    fp = deferred(ready)
    ready.w.install_jobs = ("routeprov",)
    assert ready.api.restore_ready(fp).busy is True, "идущее задание не видно кнопке"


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
    assert ready.api.restore(fp) == UNIT
    calls = ready.w.host.calls_of("update.restore")
    assert len(calls) == 1, "запуск восстановления — не один"
    copy = Path(calls[0]["copy"])
    assert copy.parent == ready.dir, "служба хоста получила файл не прямо из каталога копий"
    assert not copy.is_symlink()


def test_after_the_launch_the_deferred_copy_is_gone_and_restore_is_running(ready):
    fp = deferred(ready)
    ready.api.restore(fp)
    ready.w.install_busy = True                       # замок установки держит сценарий восстановления
    got = ready.api.restore_ready(fp)
    assert got.file is False, "отложенная копия не убрана после запуска"
    assert got.running is True, "кнопка не видит запущенного восстановления"


def test_a_second_restore_while_running_is_refused(ready):
    ready.api.restore(deferred(ready))
    ready.w.install_busy = True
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


@pytest.mark.parametrize("busy, jobs, host_why", [(True, (), "update"), (False, ("routeprov",), "job"),
                                                  (True, ("routeprov",), "update")])
def test_a_busy_host_refuses_before_the_host_and_keeps_the_copy(ready, busy, jobs, host_why):
    """Идёт установка или задание службы хоста — отказ `busy{why}` до подготовки: служба хоста не тронута,
    отложенная копия цела (повтор той же кнопкой)."""
    fp = deferred(ready)
    before = ready.files()
    ready.w.install_busy, ready.w.install_jobs = busy, jobs
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert (e.value.name, e.value.data.get("why")) == ("busy", host_why)
    assert ready.w.host.calls_of("update.restore") == [], "восстановление запущено поверх обновления или задания"
    assert ready.files() == before, "занятость сбросила отложенную копию или оставила подготовленное"
    assert ready.api.restore_ready(fp).running is False
    ready.w.install_busy, ready.w.install_jobs = False, ()
    assert ready.api.restore(fp) == UNIT, "после освобождения копия не запускается той же кнопкой"


@pytest.mark.parametrize("host_why", ["update", "job"])
def test_a_busy_launch_drops_the_prepared_and_keeps_the_copy(ready, host_why):
    """Служба хоста ответила на запуск «занято» (гонка с проверкой) — тот же отказ `busy{why}`, ничего не начато:
    подготовленное прочь, отложенная копия цела."""
    fp = deferred(ready)
    before = ready.files()
    ready.w.host.reset("update.restore").refuse("update.restore", "busy", why=host_why)
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert (e.value.name, e.value.data.get("why")) == ("busy", host_why)
    assert ready.files() == before, "занятость сбросила отложенную копию или оставила подготовленное"
    assert ready.api.restore_ready(fp).file is True and ready.api.restore_ready(fp).running is False


@pytest.mark.parametrize("code, why_", [("denied", "copy"), ("failed", "spawn")])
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


# ── одноразовый ключ, ответ запуска, терминал ────────────────────────────────

def _prepared(b) -> tuple[bytes, dict]:
    from awgbot.agent.backups import _restore
    return (b.dir / _restore.PENDING).read_bytes(), json.loads((b.dir / _restore.PLAN).read_text())


def test_the_launch_answers_with_the_unit_the_host_named(ready):
    assert ready.api.restore(deferred(ready)) == UNIT, "запуск не назвал юнит сценария восстановления"


def test_the_prepared_copy_opens_with_the_key_of_the_plan_and_not_with_the_phrase(ready):
    """Сценарий восстановления расшифровывает копию ключом плана: фраза в него не уходит ни в каком виде."""
    from awgbot.agent.backups import _crypto, _restore
    made = ready.api.make()
    sent = ready.copy_bytes(made.names[0])
    ready.api.restore(ready.api.inspect(ready.blob(sent), "a").fp)
    blob, plan = _prepared(ready)
    with pytest.raises(Exception):
        _crypto.decrypt(blob, PHRASE)
    key = base64.b64decode(plan[_restore.PLAN_KEY])
    assert _crypto.unseal(blob, key) == _crypto.decrypt(sent, PHRASE), "ключ плана не открывает ту же копию"
    for name in (_restore.PENDING, _restore.PLAN):
        assert (ready.dir / name).stat().st_mode & 0o777 == 0o600, f"{name}: не 0600"
        assert PHRASE.encode() not in (ready.dir / name).read_bytes(), f"{name}: фраза на диске"
    assert plan["line"] == "same", "план из вопроса не лёг рядом с копией"


def test_two_launches_never_share_a_key(make):
    keys = []
    for sub in ("a", "b"):
        bk = make(sub)
        bk.phrase(PHRASE)
        bk.api.restore(deferred(bk))
        keys.append(_prepared(bk)[1]["copy_key"])
    assert keys[0] != keys[1], "ключ подготовленной копии не одноразовый"


def test_the_running_mark_lives_while_the_installer_is_busy(ready):
    """Признак «идёт» после принятого запуска не сбрасывается, пока сценарий держит замок установки: он сам
    остановит и поднимет агента."""
    ready.api.restore(deferred(ready))
    ready.w.install_busy = True
    ready.st.clock.shift(hours=3)
    ready.st.tick("backups.sweep")
    fp = deferred(ready)
    assert ready.api.restore_ready(fp).running is True, "признак «идёт» сброшен, пока установщик занят"
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "running")


def test_a_damaged_deferred_copy_is_no_file_and_is_removed(ready):
    fp = deferred(ready)
    (ready.dir / "restore" / f"pending-{fp}.bin").write_bytes(b"DUMMY damaged")
    with pytest.raises(ApiError) as e:
        ready.api.restore(fp)
    assert why(e) == ("failed", "no_file")
    assert ready.w.host.calls_of("update.restore") == []
    assert not any("restore" in n for n in ready.files()), "испорченная копия или подготовленное остались"
    assert ready.api.restore_ready(fp).running is False


def test_the_terminal_restores_a_copy_on_a_new_server_before_the_admin(b, make):
    """Новый сервер без администратора и фразы: терминал осматривает копию своей фразой и запускает её."""
    b.phrase(PHRASE)
    data = b.copy_bytes(b.api.make().names[0])
    fresh = make("fresh")
    fresh.w.admin = None
    fresh.st.act_as("cli:root")
    fp = fresh.api.inspect(fresh.blob(data), "awg-backup.tgz.enc", PHRASE).fp
    assert fresh.api.restore(fp) == UNIT
    assert len(fresh.w.host.calls_of("update.restore")) == 1
