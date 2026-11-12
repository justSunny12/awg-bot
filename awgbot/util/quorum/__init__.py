"""quorum — чистые правила кворума взаимного резерва серверов переехали в
`awgbot/common/quorum/` (только стандартная библиотека: их крутят обе роли).
Здесь и в модулях пакета — прежние имена для импортов прежнего процесса и
тестов: те же объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.quorum import ROLES, VIEWS

__all__ = ["VIEWS", "ROLES"]
