"""terms.py — данные кнопок раздела, общие его экранам: откуда начат ввод сайтов и имя списка сайтов у листания (ввод
открывает список на новых)."""
from __future__ import annotations

from typing import Final

FROM_PANEL: Final = "panel"             # метка «➕ Сайт» с панели: итог — на ней же
SITES_SCREEN: Final = "rtsites"

__all__ = ["FROM_PANEL", "SITES_SCREEN"]
