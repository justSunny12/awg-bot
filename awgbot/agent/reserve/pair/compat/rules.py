"""rules.py — правило матрицы направлений и «что выключит смена выпуска»: чистые функции над сторонами.

Списка совместимых выпусков нет: правило вычисляется. Одинаковые выпуски одной линии — оба направления; разные —
«новый принимает старого» (принимающая не младше отдающей по X.Y.Z). Выпуски и линии сравниваются по X.Y.Z:
четвёртая цифра — хотфикс, на совместимость не влияет.

`after` считает разницу той же матрицы до и после действия, но только по двум её правилам — выпуск принимающей
не младше и линия одна: готовность, порты, шлюз, зона действие не меняет.
"""
from __future__ import annotations

from awgbot.agent.reserve.model import AfterVersion, Version
from awgbot.agent.reserve.pair.compat.model import ORDER, Side
from awgbot.agent.reserve.res.model import DirWhy, Direction, Whose
from awgbot.common.compat import version_key

Key = tuple[int, int, int]


def key(raw: str) -> Key | None:
    """X.Y.Z выпуска или линии; не читается — `None`."""
    got = version_key(str(raw or "").strip().lstrip("v"))
    if not got or len(got) < 3:
        return None
    return int(got[0]), int(got[1]), int(got[2])


def show(raw: str) -> Version:
    return str(raw or "").strip().lstrip("v")


def whose(s: Side) -> Whose:
    """Чья сторона: своя — по признаку `me`, а не по имени (имена серверов могут совпадать)."""
    return "me" if s.me else "peer"


def release(mine: Version, theirs: Version) -> tuple[Version, Whose] | None:
    """Линии разные: (`need` — старшая из двух, кому нужен выпуск: `me` — своя линия младше, иначе `peer`). Линии
    одни или одну не прочесть — `None`."""
    a, b = key(mine), key(theirs)
    if a is None or b is None or a == b:
        return None
    return (show(theirs), "me") if a < b else (show(mine), "peer")


def _checks(src: Side, dst: Side, pkg_fresh: bool) -> dict[DirWhy, Direction | None]:
    """Каждая причина матрицы — её ответ (`None` — причина не выполнена). Порядок спрашивания — `ORDER`."""
    vs, vd = key(src.version), key(dst.version)
    ls, ld = key(src.line), key(dst.line)
    out: dict[DirWhy, Direction | None] = {}
    unread = vs is None or vd is None or ls is None or ld is None
    out["version_unread"] = Direction(ok=False, why="version_unread") if unread else None
    out["release"] = None
    if ls is not None and ld is not None and ls != ld:
        low, high = (src, dst) if ls < ld else (dst, src)
        out["release"] = Direction(ok=False, why="release", side=whose(low), need=show(high.line))
    out["not_ready"] = None
    for s in (src, dst):                     # отдающая раньше принимающей
        if not s.ready:
            out["not_ready"] = Direction(ok=False, why="not_ready", side=whose(s))
            break
    z = dst.zone
    out["zone"] = None if z is None else Direction(ok=False, why="zone", side=whose(dst), zone=z.why,
                                                    need_mb=z.need_mb, free_mb=z.free_mb)
    out["no_gateway"] = None if src.gw else Direction(ok=False, why="no_gateway")
    older = vs is not None and vd is not None and vd < vs
    out["older_reserve"] = (Direction(ok=False, why="older_reserve", version=show(dst.version),
                                      other=show(src.version)) if older else None)
    out["awg_gen"] = (Direction(ok=False, why="awg_gen")
                      if src.gen and dst.gen and src.gen != dst.gen else None)
    clash = sorted(set(src.ports) & set(dst.ports))
    out["port_clash"] = Direction(ok=False, why="port_clash", port=clash[0]) if clash else None
    out["pkg_stale"] = None if pkg_fresh else Direction(ok=False, why="pkg_stale")
    return out


def direction(src: Side, dst: Side, pkg_fresh: bool = True) -> Direction:
    """Готово ли направление «пользователи `src` → на `dst`»: первая выполненная причина по `ORDER` — ответ."""
    checks = _checks(src, dst, pkg_fresh)
    for why in ORDER:
        got = checks.get(why)
        if got is not None:
            return got
    return Direction(ok=True)


def _off(peer: Key, peer_line: Key | None, mine: Key, line: Key | None) -> tuple[bool, bool, bool]:
    """(«мои → к нему» выключено, «его → ко мне» выключено, причина — линия) для этого сервера на выпуске `mine`
    линии `line`; линию, которую не прочесть, — не судим."""
    if line is not None and peer_line is not None and peer_line != line:
        return True, True, True
    return peer < mine, mine < peer, False


def after(peer: Side | None, version: Version, line: Version, *, here_version: Version,
          here_line: Version) -> AfterVersion | None:
    """Что перестанет работать, когда этот сервер перейдёт с `here_version` на `version` линии `line`. Только то,
    что работает сейчас; ничего не изменится, пары нет или второй сервер не назвал выпуск — `None`."""
    if peer is None:
        return None
    pv, tv, hv = key(peer.version), key(version), key(here_version)
    if pv is None or tv is None:
        return None
    pl = key(peer.line)
    now = _off(pv, pl, hv, key(here_line)) if hv is not None else (False, False, False)
    out, inn, by_line = _off(pv, pl, tv, key(line))
    out, inn = out and not now[0], inn and not now[1]     # выключенное уже сейчас действие не меняет
    if not (out or inn):
        return None
    return AfterVersion(out=out, inn=inn, back=hv is not None and tv < hv, line=by_line, peer=peer.name,
                        version=show(version), line_to=show(line), peer_version=show(peer.version),
                        peer_line=show(peer.line))


__all__ = ["after", "direction", "key", "release", "show", "whose"]
