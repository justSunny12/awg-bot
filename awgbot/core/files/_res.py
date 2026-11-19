"""_res.py — ресурсы хоста, которые называет модуль files (владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

SIDE_DIR: Final = "/root"                # выданные шлюзовые стороны линков: `gw-<линк>.conf` (пишет скрипт линка)
ADAPTER_FILE: Final = "bot.env"          # токен адаптера части бота — в каталоге настроек службы хоста
BOT_FILES: Final = ("display.yaml",)     # файлы каталога части бота в копии: настройки показа
