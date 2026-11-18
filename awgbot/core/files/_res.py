"""_res.py — ресурсы хоста, которые называет модуль files (владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

SIDE_DIR: Final = "/root"                # выданные шлюзовые стороны линков: `gw-<линк>.conf` (пишет скрипт линка)
BOT_FILES: Final = ("bot.env", "display.yaml")   # файлы каталога части бота в копии: токен адаптера, показ
