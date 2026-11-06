"""render.py — часть пакета nftguard (см. __init__): текст таблицы по спецификации.

Текст собирает core (`awgbot/core/fw/host/render.py`) — он же ставит таблицу.
Здесь тот же сборщик зовётся ради сверки «файл = желаемому» и показа таблицы
человеку до применения: спецификация переводится в договор core (`to_host`)
и рендерится его кодом, так что показанное и поставленное — один текст.
"""
from __future__ import annotations

from awgbot.core.fw.host import render as core_render
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты


def render(spec: pkg.GuardSpec) -> str:
    """Полный текст файла таблицы. Спецификация не по форме — `GuardError`."""
    try:
        return core_render.render(pkg.to_host(spec))
    except ValueError as e:
        raise pkg.GuardError(str(e)) from None
