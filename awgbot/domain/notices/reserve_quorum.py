"""reserve_quorum.py — часть пакета notices (см. __init__): кворум резерва —
нехватка голосов и приём аварийного кода (Т-К21, Т-РН3), голосование
включено, без кворума и кворум вернулся (Т-К7, Т-К8, Т-К12), ничья и её итог
(Т-К5…Т-К6).

Тексты — у текстов резерва (`render/reserve/quorum.py`); здесь прежние имена: те
же объекты, а тексты с моментом — прежней подписью, пояс показа берут сами."""
from __future__ import annotations

from awgbot.render.reserve import quorum as _quorum
from awgbot.render.reserve.quorum import (OFF_PLAIN, _names, _off_paren, _qn, _qnames,  # noqa: F401  — те же объекты
                                          code_open_failed, code_window_closed, code_wrong, plural_ru,
                                          quorum_enabled, quorum_enabled_peer, quorum_tie_over, quorum_unfenced)
from awgbot.util import timeutil

from .reserve_fmt import _e, _n, _when  # noqa: F401  — прежние имена модуля


def quorum_code_needed_reserve(primary: str, since: str, n: int, v: int, t: int, admin_opened: bool, off_why: str = "",
                               same_admin: bool = False) -> str:
    return _quorum.quorum_code_needed_reserve(primary, since, n, v, t, admin_opened, off_why, same_admin,
                                              tz=timeutil.TZ)


def quorum_code_needed_primary(primary: str, reserve: str, since: str, n: int, v: int, t: int, off_why: str = "") -> str:
    return _quorum.quorum_code_needed_primary(primary, reserve, since, n, v, t, off_why, tz=timeutil.TZ)


def quorum_manual_dns(primary: str, reserve: str, since: str, n: int, v: int, linked: bool = True) -> str:
    return _quorum.quorum_manual_dns(primary, reserve, since, n, v, linked, tz=timeutil.TZ)


def quorum_fenced(name: str, y: int, v: int, since: str) -> str:
    return _quorum.quorum_fenced(name, y, v, since, tz=timeutil.TZ)


def _tie_head(name: str, since: str, see: list, no: list) -> list[str]:
    return _quorum._tie_head(name, since, see, no, tz=timeutil.TZ)


def _tie_info(name: str, info: dict | None, said: str = "") -> str:
    return _quorum._tie_info(name, info, said, tz=timeutil.TZ)


def quorum_tie_leader(name: str, reserve: str, since: str, see: list, no: list, info: dict | None) -> str:
    return _quorum.quorum_tie_leader(name, reserve, since, see, no, info, tz=timeutil.TZ)


def quorum_tie_candidate(name: str, since: str, see: list, no: list, info: dict | None, said: str, told_peer: bool) -> str:
    return _quorum.quorum_tie_candidate(name, since, see, no, info, said, told_peer, tz=timeutil.TZ)


def quorum_tie_peer(name: str, since: str, see: list, no: list, info: dict | None, said: str) -> str:
    return _quorum.quorum_tie_peer(name, since, see, no, info, said, tz=timeutil.TZ)
