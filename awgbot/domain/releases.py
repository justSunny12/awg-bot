"""releases.py — выпуски на GitHub для прежнего слоя: один на процесс клиент
(`agent/updates/github/fetch.GitHub`) над соседями прежнего слоя.

Клиенту нужны сеть наружу «только IPv4» и часы показа — портами конструктора;
здесь они собираются над `util/net4` и `util/timeutil`. Сеть — сам модуль:
его атрибут читается в момент вызова, и подмена `net4.urlopen` видна клиенту.
Часы показа импортируются, только когда до них дошло дело (время сброса лимита
API), как прежде.

`github` — узел подмен: прежний слой, порты модулей агента над ним и
инструменты терминала зовут сеть и список выпусков через этот экземпляр, сам
клиент — через себя, и подмена его метода (`github._request`,
`github.list_releases`) видна всем.
"""
from __future__ import annotations

from awgbot.agent.updates.github.fetch import GitHub
from awgbot.util import net4


class _Clock:
    def fmt_clock_ui(self, at):
        from awgbot.util import timeutil
        return timeutil.fmt_clock_ui(at)


github = GitHub(net=net4, clock=_Clock())

__all__ = ["github"]
