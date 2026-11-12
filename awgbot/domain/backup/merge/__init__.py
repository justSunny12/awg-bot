"""
merge/ — прежний путь слияния распакованного бэкапа с текущим состоянием хоста
(`awg-bot restore`, его исполняет tools/restore_merge) и трёхстороннего слияния
возврата пользователей с резерва.

Тела — в `awgbot/agent/backups/merge/`; там же — устройство слияния. Части
`data`, `files`, `recheck`, `report`, `policy`, `reserve` этого пакета — те же
объекты модулей, что части пакета агента, а не копии: подмены атрибутов модулей
доходят до тела. Соседей прежнего слоя, которых частям агента импортировать
нельзя, ставят при импорте прежние пути частей; самому пакету агента — здесь
(настройки установки, метка копии). Пакет переотдаёт прежние имена: `run`,
`MergeError`, `REPORT_NAME` — те же объекты.
"""
from __future__ import annotations

import importlib
from typing import Any

from awgbot.agent.backups import merge as _same
from awgbot.common import config

from .. import meta as _meta
from .. import plan as _plan  # noqa: F401 — прежний путь плана ставит место установки


class _Late:
    """Имя соседа, которое тело прежде импортировало внутри функции: импорт — в
    момент обращения, как было."""

    __slots__ = ("_mod", "_attr")

    def __init__(self, mod: str, attr: str | None = None) -> None:
        self._mod, self._attr = mod, attr

    def _target(self) -> Any:
        src = importlib.import_module(self._mod)
        return src if self._attr is None else getattr(src, self._attr)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target(), name)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._target()(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<в момент обращения: {self._mod}{'.' + self._attr if self._attr else ''}>"


_same.config = config
_same._meta = _meta

from . import data, files, recheck  # noqa: E402, F401 — прежние пути частей ставят им соседей
from awgbot.agent.backups.merge import MergeError, REPORT_NAME, _finalize, run  # noqa: E402, F401 — прежние имена
from awgbot.agent.backups.merge.report import build_report  # noqa: E402, F401 — прежнее имя пакета

__all__ = ["run", "MergeError", "REPORT_NAME"]
