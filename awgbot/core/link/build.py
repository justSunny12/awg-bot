"""build.py — сборка модуля link: линк слота сервера и обвязка шлюза скриптами поставки.

`build(base)` собирает исполнитель над `base.host`: скрипты — из `base.paths.scripts` (нет —
их операции `unavailable{why: scripts}`), конфиги AWG — `base.paths.awg_dir`, временные файлы
конфигов для скриптов — в `link/` каталога состояния `base.paths.state`; замок обвязки шлюза —
`base.lock`, задание полной обвязки — `base.jobs`; свои ожидания (замки прогонов линков,
замок обвязки, бюджет начала транзакции аплинка) умножаются на `base.scale`. Шаг `settle` (после открытия сокета) —
уборка временных конфигов прежнего процесса.
"""
from __future__ import annotations

from typing import Final

from awgbot.core.link import api
from awgbot.core.link._res import GW_ETC, GW_UNIT, UNIT_DIR
from awgbot.core.link.gw import GwLink
from awgbot.core.link.gw_env import GwEnvFile
from awgbot.core.link.gw_state import GwStateFiles
from awgbot.core.link.ops import Link
from awgbot.core.link.slot import Slot
from awgbot.core.os.base import Base, Built

STATE: Final = "/var/lib/awg-core"       # каталог состояния, когда сборка его не назвала


def build(base: Base) -> Built:
    paths = base.paths
    state = str(paths.state) if paths.state is not None else STATE
    env = GwEnvFile(base.host, base.lock, scale=base.scale)
    impl = Link(Slot(base.host, scripts=paths.scripts, conf_dir=paths.awg_dir, scale=base.scale),
                GwLink(base.host, env, base.lock, base.jobs, scripts=paths.scripts, state=state,
                       conf_dir=paths.awg_dir, scale=base.scale),
                env, GwStateFiles(base.host, env, conf_dir=paths.awg_dir))
    # `link/` — копии конфигов на вызов скрипта (с закрытыми ключами): от прежнего процесса — все прочь
    # каталог юнитов systemd — общий: уборке там — только юнит обвязки
    return Built("link", api.Api, impl, settle=impl.sweep, staged=base.dirs(GW_ETC),
                 scratch=base.dirs(f"{state.rstrip('/')}/link"), owned=base.own(f"{UNIT_DIR}/{GW_UNIT}"),
                 served=api.SERVED)
