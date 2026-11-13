"""_ready.py — копии (см. __init__): можно ли начинать восстановление отложенной копии.

Кнопка «♻️ Восстановить» отвечает на нажатие до подготовки: подготовка качает выпуск
копии и бывает дольше, чем чат ждёт ответа на нажатие. Поэтому «уже
восстанавливаю», «файла уже нет» и «замок установки занят» кнопка узнаёт отдельным
чтением — теми же проверками и в том же порядке, что делает подготовка
(`_flows.restore_prepare`): флаг процесса, отложенная копия, замок установки.

Отложенная копия — та же проверка, что у подготовки (`_restore.stashed`): копия
старше часа при этом убирается с диска, как и прежде на этом нажатии.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.backups import _restore
from awgbot.agent.backups.model import RestoreReady

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups


def restore_ready(m: Backups, fp: str) -> RestoreReady:
    """Флаг «запущено», отложенная копия под `fp`, замок установки — последний
    спрашивается, только когда первые два пропускают (как у подготовки)."""
    running = bool(m.p.hooks.running())
    file = not running and _restore.stashed(m, fp) is not None
    busy = file and bool(m.p.host.install_busy())
    return RestoreReady(running=running, file=file, install_busy=busy)
