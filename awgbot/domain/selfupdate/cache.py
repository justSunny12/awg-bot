"""cache.py — часть пакета selfupdate (см. __init__): сохранённый список
релизов, кэш метаданных и отметка последнего похода на GitHub — прежние имена
над модулем своей установки агента (`agent/updates/self/_cache.py`: там и
устройство). Замок выбора — тот же объект процесса, что у модуля."""
from __future__ import annotations

from awgbot.agent.updates.self._common import BODY_MAX as _BODY_MAX
from awgbot.agent.updates.self._common import CHECK_INTERVAL_S, CHECKED_KEY, META_KEY, RELEASES_KEY
from awgbot.agent.updates.self._common import LOCK as _LOCK
from awgbot.agent.updates.self._common import log

from .core import _su

__all__ = ["SelfUpdateCacheMixin", "_BODY_MAX", "_LOCK", "log"]


class SelfUpdateCacheMixin:
    """Список релизов и метаданные в state, отметка похода на GitHub."""

    _RELEASES_KEY = RELEASES_KEY
    _META_KEY = META_KEY

    def _update_meta_cache(self) -> dict:
        return _su(self).meta_cache()

    def _update_store(self, releases: list, meta_cache) -> None:
        """Скачанный список (только новее установленного) и кэш метаданных — в
        state: по ним пересчёт без сети и следующая проверка без лишних
        запросов."""
        _su(self).store(releases, meta_cache)

    _CHECKED_KEY = CHECKED_KEY
    _CHECK_INTERVAL_S = CHECK_INTERVAL_S

    def update_check_note(self) -> None:
        """Проверка идёт в сеть — отметить время и версию (до запроса: оборванный
        остановкой поход тоже в счёт)."""
        _su(self).check_note()

    def update_check_recent(self) -> bool:
        """Прошлая проверка этой версии была меньше обычного интервала назад
        (updates.poll_schedule: сутки, неделя, месяц — по 28 дней): стартовой
        проверке в сеть не идти."""
        return _su(self).check_recent()

    def _update_cached_releases(self, strict: bool = True):
        """Сохранённый список (Release по возрастанию) или None: проверки не
        было или (strict) она была на другой установленной версии."""
        return _su(self).cached_releases(strict)
