"""Стенд экранов: сеть закрыта, как во всём `tests5/`, и попытка выйти в сеть — провал теста, даже если её
поймал и проглотил модуль агента (такт, сборка): снимок экрана не вправе зависеть от внешнего мира. Память страниц
листания — процесса бота, а процесс тестов у снимков один: каждому тесту стенда — своя, как у нового процесса,
иначе листание прежнего снимка открыло бы этот не с той страницы."""
from __future__ import annotations

import pytest

from awgbot.bot import paging
from awgbot.bot.lists import msgs
from tests5.kit import netguard
from tests5.bot.screens.kit import bot
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура


@pytest.fixture(autouse=True)
def _network_closed():
    netguard.take()
    yield
    left = netguard.take()
    assert not left, "стенд пытался выйти в сеть: " + "; ".join(left)


@pytest.fixture(autouse=True)
def _fresh_pages(monkeypatch) -> None:
    monkeypatch.setattr(paging, "_pages", {})


@pytest.fixture(autouse=True)
def _stand_now(monkeypatch):
    """«Сейчас» показа — по часам стенда: по настоящим вид следа зависел бы от дня прогона."""
    monkeypatch.setattr(msgs, "utc_now", bot.now)
    yield
    bot._clock.clear()
