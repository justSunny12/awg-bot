"""Пул адресов Telegram в хранилище гостя от процесса открытия (tools/rsvopen.py
`fill_store`): права 0644 — те же, с какими его кладёт служба хоста (`zone.guest_put`,
обновление пула при живом госте); секретов в нём нет. Остальное хранилище — 0600,
как прежде (test_rsvopen).

Цена ошибки: один и тот же файл с разными правами от двух писателей — после
открытия и после первого обновления пула он разный, и сверка прав хранилища гостя
видит расхождение там, где его нет.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.core.zone.ops import GUEST_FILES
from awgbot.infra import rsvzone
from tests.integration.test_rsvopen import box

pytestmark = pytest.mark.integration
__all__ = ["box"]


def test_the_open_process_lays_the_telegram_pool_with_the_rights_of_the_host_service(box):
    assert box.open(**box.points(1), tg_pool=["198.51.100.0/24"], set_record=False) == 0, box.out
    mode = stat.S_IMODE(os.stat(rsvzone.TG_POOL_FILE).st_mode)
    assert mode == GUEST_FILES[rsvzone.TG_POOL_FILE.name][2] == 0o644, oct(mode)
    for p in (rsvzone.K_FILE, rsvzone.WEBHOOK_FILE, box.run_dir / "env"):
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, p.name
