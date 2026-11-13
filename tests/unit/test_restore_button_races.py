"""Unit: кнопка «♻️ Восстановить» (bot/handlers/restore.run_restore) — двойное
нажатие и сброс диалога между вопросом и кнопкой.

  • флаг «восстановление идёт» ставится до первого await: два нажатия через
    gather запускают restore один раз, второе — «уже восстанавливаю»;
  • ранние выходы (другой файл, нет файла, замок установки) флаг снимают;
  • файл вопроса лежит на диске под отпечатком (restore_stash), в FSM — только
    отпечаток: state.clear() (другой диалог, /start) между вопросом и кнопкой
    восстановлению не мешает; отказ от вопроса и запуск файл убирают; файл
    старше часа — «нет файла».

Цена ошибки: aiogram ведёт апдейты параллельно — флаг после трёх await
пропускал оба нажатия, и `awg-bot restore` стартовал дважды поверх самого
себя; вопрос в данных FSM стирался любым другим диалогом, и кнопка отвечала
«нет файла» — админ присылал бэкап заново.
"""
from __future__ import annotations

import asyncio
import os
import time

import pytest

from awgbot.bot import texts, ui
from awgbot.bot.handlers import restore as rs
from awgbot.common import config as cfg
from awgbot.domain.selfupdate import marks
from tests.conftest import FakeBot, FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.unit

FP = "aaaaaaaaaaaa"


@pytest.fixture()
def world(services, monkeypatch):
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    launched = []
    services.prepare_restore_release = lambda plan: ""
    services.prepare_restore = lambda blob, plan=None: "/tmp/DUMMY"
    services.launch_restore = lambda path, release="": launched.append(path)
    services.restore_stash(FP, b"DUMMY", {"line": "same"}, "2026-10-05T14:00:00+03:00")
    return services, launched


def _cb():
    bot = FakeBot()
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=bot)
    return FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=bot), msg


async def test_two_taps_at_once_launch_the_restore_once(world):
    services, launched = world
    state = FakeState()
    await state.update_data(restore_fp=FP)
    slow = services.prepare_restore

    async def _press():
        cb, _ = _cb()
        await rs.run_restore(cb, services, state, FP)
        return cb

    def prepare(blob, plan=None):
        time.sleep(0.05)                                   # подготовка в потоке — второе нажатие успевает
        return slow(blob, plan)
    services.prepare_restore = prepare
    a, b = await asyncio.gather(_press(), _press())
    assert launched == ["/tmp/DUMMY"], f"восстановление запущено {len(launched)} раз(а)"
    toasts = [t[0] for cb in (a, b) for t in cb.answers if t[0]]
    assert toasts == [ui.toast(texts.RESTORE_ALREADY)], toasts


async def test_early_refusals_release_the_flag(world, monkeypatch):
    services, launched = world
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, _ = _cb()
    await rs.run_restore(cb, services, state, "bbbbbbbbbbbb")        # другой файл
    assert cb.answers[-1][0] == ui.toast(texts.RESTORE_OTHER_FILE) and not services._restore_running
    monkeypatch.setattr(marks, "install_busy", lambda: True)
    await rs.run_restore(cb, services, state, FP)                    # замок установки
    assert not services._restore_running and launched == []
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    services.restore_unstash(FP)
    await rs.run_restore(cb, services, state, FP)                    # файла нет
    assert cb.answers[-1][0] == ui.Toast.no_file and not services._restore_running and launched == []


async def test_a_cleared_dialog_between_the_question_and_the_button_does_not_lose_the_file(world):
    services, launched = world
    state = FakeState()
    await state.update_data(restore_fp=FP, restore_qmid=5)
    await state.clear()                                              # /start или другой диалог
    cb, msg = _cb()
    await rs.run_restore(cb, services, state, FP)                    # отпечаток — из кнопки
    assert launched == ["/tmp/DUMMY"], [t[0] for t in cb.answers]
    assert any(s[1] == texts.RESTORE_STARTED for s in msg.sent if s[0] == "answer")
    assert services.restore_stashed(FP) is None, "запущенный файл остался на диске"


async def test_the_stash_is_private_short_lived_and_dropped_with_the_question(world):
    services, _ = world
    d = services.agent.backups.stash_dir(cfg.BACKUP_DIR)
    assert oct(os.stat(d / f"pending-{FP}.bin").st_mode & 0o777) == "0o600"
    got = services.restore_stashed(FP)
    assert got["blob"] == b"DUMMY" and got["plan"] == {"line": "same"}
    services.restore_stash("cccccccccccc", b"NEW", {}, "")
    assert services.restore_stashed(FP) is None, "прежний вопрос не убран при новом"
    old = time.time() - services.RESTORE_STASH_TTL - 5
    os.utime(d / "pending-cccccccccccc.bin", (old, old))
    assert services.restore_stashed("cccccccccccc") is None and not (d / "pending-cccccccccccc.bin").exists()

    services.restore_stash(FP, b"DUMMY", {}, "")
    state = FakeState()
    await state.update_data(restore_fp=FP)

    class _Hooks:
        async def main(self, services, chat_id):
            return None
    cb, _ = _cb()
    await rs.drop_restore(cb, services, state, _Hooks())
    assert services.restore_stashed(FP) is None and await state.get_data() == {}


async def test_a_launch_the_host_service_declined_is_said_after_the_started_message(world, tmp_path):
    """Сообщение о начале уходит до запуска (после запуска бот остановят); служба хоста запуск не приняла —
    следом человеку сказано, что восстановление не запущено, файл вопроса и скачанный выпуск убраны, кнопка
    отпущена. Иначе в чате остаётся обещание перезапуска, которого не будет."""
    from awgbot.domain.notices import fleet as nf
    from awgbot.agent.updates.github.release import UpdateError
    services, launched = world
    rel = tmp_path / "DUMMY-release.tgz"
    rel.write_bytes(b"DUMMY")
    (tmp_path / "DUMMY-release.tgz.sig").write_bytes(b"DUMMY")
    services.prepare_restore_release = lambda plan: str(rel)

    def declined(path, release=""):
        raise UpdateError("DUMMY-why")
    services.launch_restore = declined
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, msg = _cb()
    await rs.run_restore(cb, services, state, FP)
    said = [s[1] for s in msg.sent if s[0] == "answer"]
    assert said == [texts.RESTORE_STARTED, nf.restore_not_launched("DUMMY-why")], said
    assert not services._restore_running and services.restore_stashed(FP) is None
    assert not rel.exists() and not (tmp_path / "DUMMY-release.tgz.sig").exists()


async def test_a_launch_that_failed_otherwise_is_not_called_declined(world):
    """Сбой запуска не отказом службы хоста (исход неизвестен) словами «не запущено» не называется."""
    services, _ = world

    def broke(path, release=""):
        raise RuntimeError("DUMMY")
    services.launch_restore = broke
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, msg = _cb()
    with pytest.raises(RuntimeError):
        await rs.run_restore(cb, services, state, FP)
    assert [s[1] for s in msg.sent if s[0] == "answer"] == [texts.RESTORE_STARTED]
    assert not services._restore_running
