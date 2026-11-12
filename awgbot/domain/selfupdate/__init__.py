"""
selfupdate/ — самообновление бота из GitHub-релизов, общее для обеих ролей:
прежние имена методов над модулем своей установки агента
(`agent/updates/self/`), порты модуля — `domain/services/agentports_updates_self.py`.
Своей логики у пакета нет, кроме слов для человека: модуль отвечает фактами
и кодами, уведомления и отказы строит переходник прежними функциями текста.

Части: core — цель, установка, уведомление, итог после рестарта, перезапуск;
gate — условие на версию другой роли для ступени набора и пропущенные релизы;
cache — сохранённый список релизов, кэш метаданных, отметка похода на GitHub;
marks — метки установки для `awg-bot.sh` (digest выпуска от установщика,
отметка жизни для сторожа обновления, метка отката сторожем): тот же модуль, что
`agent/updates/self/marks.py`, с портом хоста; prevdata — суточная уборка снимка
данных прежней версии по сроку и уведомление о ней.

Цель обновления выбирает только основной бот — цель набора (domain/fleet);
агент шлюза обновляется лишь по команде сервера AWG и берёт отсюда установку,
итог после перезапуска и метки.

SelfUpdateMixin — составной миксин частей под прежним именем.
"""
from __future__ import annotations

from .core import SelfUpdateCoreMixin, log, _notification
from .gate import SelfUpdateGateMixin, UpdatePeer, SERVER_OLD
from .cache import SelfUpdateCacheMixin


class SelfUpdateMixin(SelfUpdateCoreMixin, SelfUpdateGateMixin, SelfUpdateCacheMixin):
    """Самообновление. Подмешивается в Services и GatewayServices."""


__all__ = ["SelfUpdateMixin", "SelfUpdateCoreMixin", "SelfUpdateGateMixin", "SelfUpdateCacheMixin",
           "UpdatePeer", "SERVER_OLD", "log", "_notification"]
