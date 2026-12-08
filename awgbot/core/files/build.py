"""build.py — сборка модуля files: выгрузка файлов хоста с ключами для резервной копии."""
from __future__ import annotations

from awgbot.core.files import api
from awgbot.core.files.ops import Files
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("files", api.Api, Files(base.host, awg_dir=base.paths.awg_dir, bot_conf=base.paths.bot_conf,
                                         core_conf=base.paths.core_conf), served=api.SERVED)
