"""serves.py — исполнение своего порта `Owners` над тем, что модули роли назвали сборке.

`Owners.of(built)` — проверки своих ключей (`Built.setting_checks`) и реакции на их изменение
(`Built.setting_reacts`) всех модулей роли. Привязку ставит сборка последней строкой функции роли,
когда собраны все модули: `owners.put(settings_serves.Owners.of(built))`.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.kernel.wiring import Built
from awgbot.agent.settings.model import Key, Text

log = logging.getLogger("awgbot.agent.settings")


class Owners:
    """Проверки и реакции владельцев ключей; у ключа без проверки — `None` (тогда — по объявлению)."""

    def __init__(self, checks: Mapping[str, Callable[[str], object]], reacts: Mapping[str, Callable[[], None]]) -> None:
        self._checks: Final = dict(checks)
        self._reacts: Final = dict(reacts)

    @classmethod
    def of(cls, built: Sequence[Built[object]]) -> "Owners":
        checks: dict[str, Callable[[str], object]] = {}
        reacts: dict[str, Callable[[], None]] = {}
        for module in built:
            checks.update(module.setting_checks)
            reacts.update(module.setting_reacts)
        return cls(checks, reacts)

    def checked(self, key: Key, text: Text) -> object | None:
        check = self._checks.get(key)
        return None if check is None else check(text)

    def changed(self, key: Key) -> None:
        react = self._reacts.get(key)
        if react is None:
            return
        try:
            react()
        except Exception as e:                           # noqa: BLE001 — записанное реакцией не отменяется
            log.warning("реакция владельца на изменение %s: %s", key, e)


__all__ = ["Owners"]
