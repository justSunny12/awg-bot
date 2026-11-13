"""Прежнее место снимков списков: сами снимки и записи сообщений — в хранилище бота
(awgbot/bot/store/listsnap). Здесь — то, что зовут по прежнему пути нижние слои: примесь
базы `ListSnapMixin` (переход к хранилищу, awgbot/infra/db/nav.py) и параметр /start
снимка `snap_param` (прежний слой резерва пишет снимок хвоста журнала по базе).
"""
from __future__ import annotations

from awgbot.common.uiport import snap_param
from awgbot.infra.db.nav import ListSnapMixin

__all__ = ["ListSnapMixin", "snap_param"]
