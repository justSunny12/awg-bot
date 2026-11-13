"""Чтение «можно ли начинать восстановление» модуля копий над настоящим прежним слоем.

Кнопка «♻️ Восстановить» отвечает на нажатие до подготовки и поэтому спрашивает отдельно: флаг
процесса «восстановление запущено» (тот же, что ставит подготовка и что видит прежний путь кнопки),
отложенную копию под отпечатком (та же проверка, что у подготовки: копия старше часа убирается) и
замок установки — его чтение спрашивает, только когда первые два пропускают, как подготовка. Где
чтение пропускает, подготовка отказывает тем же: «запущено», «файла нет», «замок занят».

Цена ошибки: чтение говорит «можно», а подготовка отказывает иначе — человек слышит не всплывашку на
нажатие, а строку после «готовлю»; или говорит «нельзя» там, где прежний путь пускал.
"""
from __future__ import annotations

import os
import time

import pytest

from awgbot.agent.backups import _restore
from awgbot.agent.backups.model import RestoreReady
from awgbot.common import config as cfg
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

FP = "0123456789ab"


@pytest.fixture()
def real(services, monkeypatch):
    from awgbot.domain.selfupdate import marks
    asked: list[int] = []
    busy = {"on": False}

    def install_busy():
        asked.append(1)
        return busy["on"]
    monkeypatch.setattr(marks, "install_busy", install_busy)
    services.backup_set_passphrase("DUMMY-phrase-of-the-copies")
    services.asked, services.busy = asked, busy
    return services


def _why(call) -> str:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return str(e.value.data.get("why"))


def test_without_a_stashed_copy_nothing_is_ready_and_the_lock_is_not_asked(real):
    assert real.agent.backups.restore_ready(FP) == RestoreReady(running=False, file=False, install_busy=False)
    assert real.asked == []
    assert _why(lambda: real.agent.backups.restore_prepare(FP)) == "no_file"


def test_a_stashed_copy_is_ready_and_the_lock_is_asked_after_it(real):
    real.restore_stash(FP, b"DUMMY", {}, "")
    assert real.agent.backups.restore_ready(FP) == RestoreReady(running=False, file=True, install_busy=False)
    assert real.asked == [1]
    real.busy["on"] = True
    assert real.agent.backups.restore_ready(FP).install_busy is True
    assert _why(lambda: real.agent.backups.restore_prepare(FP)) == "install_busy"
    assert real.restore_stashed(FP) is not None, "чтение не трогает живую отложенную копию"


def test_the_running_flag_is_the_one_of_the_former_button_and_of_the_preparation(real):
    real.restore_stash(FP, b"DUMMY", {}, "")
    real._restore_running = True                       # флаг прежнего пути кнопки — тот же флаг процесса
    assert real.agent.backups.restore_ready(FP) == RestoreReady(running=True, file=False, install_busy=False)
    assert real.asked == []
    assert _why(lambda: real.agent.backups.restore_prepare(FP)) == "running"


def test_an_expired_copy_is_not_ready_and_is_gone_as_at_the_preparation(real):
    real.restore_stash(FP, b"DUMMY", {}, "")
    path = _restore.stash_dir(cfg.BACKUP_DIR) / f"pending-{FP}.bin"
    old = time.time() - _restore.RESTORE_STASH_TTL - 60
    os.utime(path, (old, old))
    assert real.agent.backups.restore_ready(FP).file is False
    assert real.restore_stashed(FP) is None and not path.exists()


def test_the_read_goes_over_the_wire_to_the_administrator_of_the_bot_class(real):
    from awgbot.bot.agent import scope
    from tests.botagent import client_of
    import asyncio
    real.restore_stash(FP, b"DUMMY", {}, "")
    real.ensure_admin_client()
    agent = client_of(real)

    async def ask():
        with scope(f"telegram:{cfg.ADMIN_ID}", None):
            return await agent.backups.restore_ready(FP)
    assert asyncio.run(ask()) == RestoreReady(running=False, file=True, install_busy=False)

    async def stranger():
        with scope("telegram:777000111", None):
            return await agent.backups.restore_ready(FP)
    with pytest.raises(ApiError) as e:
        asyncio.run(stranger())
    assert e.value.name == "denied"
