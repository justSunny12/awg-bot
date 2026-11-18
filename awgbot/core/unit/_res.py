"""_res.py — юниты и файлы, которые называет модуль unit (владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

IFACE_UNIT: Final = "awg-quick@{iface}.service"   # подъём интерфейса AWG штатным юнитом (владелец — iface)
AGENT_UNIT: Final = "awg-agent.service"           # юнит самого агента: перезапуск — без ожидания итога
BOT_UNIT: Final = "awg-bot.service"               # юнит части бота: его файл окружения — адаптер
ENV_NAME: Final = "bot.env"                       # файл окружения юнита части бота в её каталоге
BOT_USER: Final = "awg-bot"                       # пользователь части бота: заведён — файл его, нет — root
