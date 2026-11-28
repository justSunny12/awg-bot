"""server.py — сборка роли сервера AWG (правила сборки — шапка пакета `roles`)."""
from __future__ import annotations

from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.roles import Assembled, Site


def server(base: Base, host: HostClient, site: Site) -> Assembled:
    """Сервер AWG. Первая строка — `access.model.table(apis_of(defs("server")))`; последняя —
    `settings` получает порт `Owners` над проверками и реакциями настроек всех `Built`; `site.files` —
    принятые значения настроек, только модулю `settings` (то же ядро настроек, что `base.conf`). Адаптера
    Telegram может не быть (установка «настроить позже»): сборка от этого не зависит — разница
    только в факте `channels.telegram.adapter().on`."""
    raise NotImplementedError


__all__ = ["server"]
