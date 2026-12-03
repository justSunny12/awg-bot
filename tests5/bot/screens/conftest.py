"""Стенд экранов: сеть закрыта, как во всём `tests5/`, и попытка выйти в сеть — провал теста, даже если её
поймал и проглотил модуль агента (такт, сборка): снимок экрана не вправе зависеть от внешнего мира. Память страниц
листания — процесса бота, а процесс тестов у снимков один: каждому тесту стенда — своя, как у нового процесса,
иначе листание прежнего снимка открыло бы этот не с той страницы."""
from __future__ import annotations

import pytest

from awgbot.bot import paging
from tests5.kit import netguard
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
