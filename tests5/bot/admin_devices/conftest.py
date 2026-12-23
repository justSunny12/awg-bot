"""Фикстуры раздела устройств администратора: стенд экранов (сеть закрыта, своя память страниц, «сейчас» — часы
стенда) и каталог сокета агента."""
from __future__ import annotations

from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot.screens.conftest import _fresh_pages, _network_closed, _stand_now  # noqa: F401 — фикстуры
