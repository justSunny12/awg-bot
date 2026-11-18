"""display.py — настройки части бота: файл `bot/display.yaml` каталога части бота.

Своё у бота — только то, что не нужно ни агенту, ни копии настроек шлюза: публичное имя и описания профиля бота в
Telegram (`setMyName`, `setMyDescription`, `setMyShortDescription` — при каждом старте, если отпечаток в `meta`
хранилища другой; правки в BotFather переживают только до следующего старта) и выключатель «сессия Bot API только
по IPv4» бота шлюза (`IPV4_ONLY`: ключ и умолчание — как в выпуске 4.2; действует в роли шлюза, сессия бота сервера
и гостевого экземпляра — только IPv4 всегда; значение файла 4.2.x под ним кладёт программа переноса). Тихие часы (`quiet_hours.*`), тумблеры
событий пользователей (`notifications.client_events.*`) и запасное письмо (`notifications.email_fallback`) объявляет
агент — бот читает их `settings.get`.

Читает файл бот сам при старте (`common/conf` — разбор файла каталога части; агент этот файл не читает): значение
вне `Limits` — умолчание и строка журнала процесса бота (экрана правки у этих ключей нет); правка
файла руками действует после перезапуска бота (`hot=False`). В резервную копию файл кладёт служба хоста вместе с
каталогом части бота (набор `backup`), токен `bot/bot.env` — тоже она.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.settings.model import Limits, Setting

_DISPLAY: Final = "bot/display.yaml"

# умолчания — значения файла поставки 4.2.0 (`conf/bot_identity.yaml`); пределы — Bot API
NAME: Final = Setting("bot_identity.name", "Очень забывчивый бот", Limits("str", max=64), _DISPLAY, hot=False)
DESCRIPTION: Final = Setting("bot_identity.description", "А мы не могли раньше встречаться?..",
                             Limits("str", max=512), _DISPLAY, hot=False)
SHORT: Final = Setting("bot_identity.short_description", "А мы не могли раньше встречаться?..",
                       Limits("str", max=120), _DISPLAY, hot=False)
# ключ — как в `conf/app.yaml` 4.2.x (там закомментирован, умолчание — только IPv4); сессия создаётся на старте бота
IPV4_ONLY: Final = Setting("app.gateway.ipv4_only", True, Limits("bool"), _DISPLAY, hot=False)
SETTINGS: Final = (NAME, DESCRIPTION, SHORT, IPV4_ONLY)

__all__ = ["DESCRIPTION", "IPV4_ONLY", "NAME", "SETTINGS", "SHORT"]
