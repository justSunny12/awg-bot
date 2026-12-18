"""_cache.py — сохранённый список выпусков, кэш метаданных, отметка похода на GitHub, digest установки.

Проверка ходит на GitHub раз в день, неделю или месяц и сохраняет выпуски новее установленного и своей линии и
выше — с метаданными и телами: по ним без сети строятся план набора, цель кнопки и список
изменений итога. Метаданные выпущенного тега не меняются — их кэш держится по тегу и digest ассета. Сохранённые
метаданные читаются тем же разбором, что скачанные (`meta.check`): не прошли (записаны прежним видом) — выпуск в
списке не прочитан, а кэш по нему не попадание.

Отметка похода — момент похода (удачного или нет) и версия установки: служба, перезапускающаяся часто, не ходит
на GitHub на каждом старте (строго периодический запрос выглядит маячком), а после обновления стартовая проверка
идёт сразу (следующая ступень видна, не дожидаясь утра).

Digest установки — «<версия> <sha256>» архива, совпавшего с выпуском той же версии: метка копии и команда шлюзу
называют им выпуск. Первый старт новой версией откладывает прежний digest (до трёх строк, свежая первой), откат
на версию отложенного — возвращает его: без копии прежняя версия после отката осталась бы без digest.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Final, Literal, Optional, get_args

from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates.github import meta as _meta
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import POLL_SCHEDULE, MetaBad
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.updates")

BODY_MAX: Final = 4096                    # тело выпуска в сохранённом списке — не длиннее
CHECK_INTERVAL_S: Final = {"day": 86400, "week": 7 * 86400, "month": 28 * 86400}
DIGEST_PREV_MAX: Final = 3
_HEX: Final = re.compile(r"[0-9a-f]{64}")


def installed() -> tuple[int, ...] | None:
    return parse_version(own_release.VERSION)


def line() -> tuple[int, ...]:
    return parse_version(own_release.LINE) or (0, 0, 0)


def meta_cache(c: Ctx) -> dict[str, Any]:
    return c.store.get_dict(st.META)


def save(c: Ctx, releases: list[Release], cache: dict[str, Any]) -> None:
    """Скачанный список (новее установленного, та же база, своя линия и выше) и кэш метаданных — в состояние."""
    inst = installed()
    floor = line()
    keep = [r for r in releases if inst is not None
            and (r.version >= inst or r.version[:3] == inst[:3] or r.version[:3] >= floor)]
    tags = {r.tag for r in keep}
    c.store.put(st.META, json.dumps({t: v for t, v in cache.items() if t in tags}, ensure_ascii=False))
    own = next((r for r in releases if r.version == inst and r.sha256), None)
    if own is not None:
        adopt_release_digest(c, own_release.VERSION, own.sha256)
    c.store.put(st.RELEASES, json.dumps({
        "installed": own_release.VERSION,
        "releases": [{"tag": r.tag, "title": r.title, "body": (r.body or "")[:BODY_MAX], "asset_url": r.asset_url,
                      "sha256": r.sha256, "sig_url": r.sig_url, "meta": r.meta, "meta_bad": r.meta_bad,
                      "withdrawn": r.withdrawn, "prerelease": bool(r.prerelease)} for r in keep],
    }, ensure_ascii=False))


def cached(c: Ctx, strict: bool = True) -> Optional[list[Release]]:
    """Сохранённый список по возрастанию; `None` — проверки не было или (`strict`) она была на другой
    установленной версии. Набору годится и список прежней версии: выпуски линии в нём те же."""
    data = c.store.get_dict(st.RELEASES)
    if not data or (strict and data.get("installed") != own_release.VERSION):
        return None
    out: list[Release] = []
    for r in data.get("releases") or []:
        if not isinstance(r, dict):
            continue
        ver = parse_version(str(r.get("tag") or ""))
        if ver is None:
            continue
        meta, bad = _checked(r.get("meta"), str(r["tag"]), _bad(r.get("meta_bad")))
        out.append(Release(tag=str(r["tag"]), version=ver, body=str(r.get("body") or ""),
                           asset_url=r.get("asset_url") or None, sha256=r.get("sha256") or None,
                           title=str(r.get("title") or ""), meta=meta, meta_bad=bad,
                           withdrawn=str(r.get("withdrawn") or ""), prerelease=bool(r.get("prerelease")),
                           sig_url=r.get("sig_url") or None))
    out.sort(key=lambda x: x.version)
    return out


def _checked(raw: object, tag: str,
             bad: Literal[MetaBad, ""]) -> tuple[Optional[dict[str, Any]], Literal[MetaBad, ""]]:
    """Сохранённые метаданные выпуска — тем же разбором, что скачанные; не прошли — не прочитаны, с кодом причины."""
    if raw is None:
        return None, bad
    try:
        return _meta.check(raw, tag), ""
    except _meta.MetaError as e:
        return None, e.why or "not_object"


def _bad(raw: object) -> Literal[MetaBad, ""]:
    """Код причины из сохранённого списка; не код (список записан до кодов) — пусто: такой выпуск и так не
    рассматривается, а договор не повезёт чужую фразу."""
    return next((w for w in get_args(MetaBad) if w == raw), "")


def release_of(c: Ctx, tag: str) -> Release | None:
    want = parse_version(tag)
    return next((r for r in cached(c, strict=False) or [] if r.version == want), None) if want else None


# ── отметка похода ───────────────────────────────────────────────────────────

def check_note(c: Ctx) -> None:
    """Проверка идёт в сеть — отметить момент и версию до запроса: оборванный остановкой поход тоже в счёт."""
    c.store.put(st.CHECKED, json.dumps({"version": own_release.VERSION, "at": int(c.clock.now().timestamp())}))


def checked_at(c: Ctx) -> Optional[int]:
    """Секунды эпохи последнего похода этой версии; `None` — эта версия ещё не ходила."""
    data = c.store.get_dict(st.CHECKED)
    if data.get("version") != own_release.VERSION:
        return None
    at = data.get("at")
    return at if isinstance(at, int) and not isinstance(at, bool) else None


def check_recent(c: Ctx) -> bool:
    """Прошлая проверка этой версии была меньше интервала расписания назад (сутки, неделя, месяц — 28 дней):
    стартовой проверке в сеть не идти. Отметки нет, она другой версии или из будущего — идти."""
    at = checked_at(c)
    if at is None:
        return False
    sch = str(c.conf.get(POLL_SCHEDULE)).lower()
    interval = CHECK_INTERVAL_S.get(sch, CHECK_INTERVAL_S["day"])
    return 0 <= int(c.clock.now().timestamp()) - at < interval


# ── digest установки ─────────────────────────────────────────────────────────

def digest(c: Ctx) -> str:
    """«sha256:<hex>» установленного выпуска; пусто — сборка не из выпуска или digest не известен."""
    ver, _, hexd = c.store.get(st.DIGEST).partition(" ")
    hexd = hexd.strip()
    return f"sha256:{hexd}" if ver == own_release.VERSION and _HEX.fullmatch(hexd) else ""


def adopt_release_digest(c: Ctx, version: str, sha256: Optional[str]) -> bool:
    """Digest пуст, а установленная версия — опубликованный выпуск с таким архивом: записать его (непустой
    digest этой версии дал архив при установке — не трогается)."""
    sha = str(sha256 or "").lower()
    if not _HEX.fullmatch(sha):
        return False
    cur = c.store.get(st.DIGEST)
    if cur.partition(" ")[0] == version and _HEX.search(cur):
        return False
    c.store.put(st.DIGEST, f"{version} {sha}")
    log.info("установка — выпуск v%s: digest архива взят из списка выпусков", version)
    return True


def _shift(c: Ctx) -> None:
    cur = c.store.get(st.DIGEST)
    if cur.partition(" ")[0] == own_release.VERSION:
        return
    kept = [x.strip() for x in c.store.get(st.DIGEST_PREV).splitlines() if x.strip()]
    back = next((x for x in kept if x.partition(" ")[0] == own_release.VERSION), "")
    if not cur and not back:
        return
    kept = [x for x in kept if x != back]
    if cur:
        kept = [cur] + [x for x in kept if x.partition(" ")[0] != cur.partition(" ")[0]]
    if back:
        c.store.put(st.DIGEST, back)
        log.info("digest выпуска v%s возвращён после отката", own_release.VERSION)
    c.store.put(st.DIGEST_PREV, "\n".join(kept[:DIGEST_PREV_MAX]))


def adopt_installed_digest(c: Ctx) -> bool:
    """Шаг старта: отложить или вернуть прежний digest, затем метку `installed-digest` — в состояние (файл другой
    версии — не наш: обновление прервалось до старта, откат; снимается, база не трогается)."""
    _shift(c)
    raw = c.host.digest_take()
    if raw is None:
        return False
    ver, _, hexd = raw.partition(" ")
    hexd = hexd.strip().lower()
    if ver == own_release.VERSION and _HEX.fullmatch(hexd):
        c.store.put(st.DIGEST, f"{ver} {hexd}")
        log.info("установка из выпуска v%s: digest известен", ver)
        return True
    log.info("installed-digest не этой установки (%s) — снят", ver or "пусто")
    return False


__all__ = ["BODY_MAX", "CHECK_INTERVAL_S", "adopt_installed_digest", "adopt_release_digest", "cached",
           "check_note", "check_recent", "checked_at", "digest", "installed", "line", "meta_cache", "release_of",
           "save"]
