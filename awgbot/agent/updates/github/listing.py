"""listing.py — список выпусков с GitHub и скачивание поставки над сетью модуля (`updates/_net.Net`).

Список — `/releases` (не `/latest`), по 100 на страницу; своей версии на первой странице нет (отстали больше чем
на 100 выпусков) — вторая страница по ссылке `rel="next"` заголовка `Link` (только https на api.github.com), дальше
не идём. Нерелизные теги и черновики отбрасываются. Метаданные качаются только релизной сборке и только для
выпусков новее установленного или своей линии и выше — и мимо кэша вызывающего (`{тег: {digest, meta}}`:
выпущенный тег не меняется, тот же digest — метаданные из кэша, если они проходят тот же разбор; кэш прежнего
вида — не попадание, ассет качается заново). Битый ассет — `Release.meta_bad` с кодом причины.
"""
from __future__ import annotations

import hashlib
import json
import logging
import urllib.parse
from dataclasses import dataclass
from typing import Any, Final, Literal, Optional

from awgbot.agent.updates._net import Net, Reply
from awgbot.agent.updates.model import MetaBad

from . import meta as _meta
from .pick import is_release_build
from .release import Release, UpdateError, parse_version

log = logging.getLogger(__name__)

API: Final = "https://api.github.com"
JSON: Final = "application/vnd.github+json"
BLOB: Final = "application/octet-stream"


@dataclass(frozen=True)
class Names:
    """Где лежит проект: репозиторий и имена ассетов (настройки `updates.repo`, `updates.asset_name`,
    `updates.meta_asset_name`)."""
    repo: str
    asset: str
    meta: str

    @property
    def sig(self) -> str:
        return f"{self.asset}.sig"


@dataclass(frozen=True)
class Fetched:
    """Архив поставки, сверенный с sha256 выпуска, и текст файла подписи (пусто — подписи у выпуска нет)."""
    blob: bytes
    sig: bytes


def _page(raw: Reply) -> list[Any]:
    try:
        data = json.loads(raw.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise UpdateError(f"некорректный ответ GitHub: {e}") from None
    if not isinstance(data, list):
        raise UpdateError("некорректный ответ GitHub: список выпусков не массив")
    return data


def _next_page(raw: Reply) -> str:
    link = raw.headers.get("link", "")
    for part in link.split(","):
        url, _, params = part.partition(";")
        url = url.strip()
        if not (url.startswith("<") and url.endswith(">")):
            continue
        rels = [p.strip() for p in params.split(";")]
        if 'rel="next"' not in rels and "rel=next" not in rels:
            continue
        url = url[1:-1]
        parts = urllib.parse.urlsplit(url)
        if parts.scheme == "https" and parts.hostname == urllib.parse.urlsplit(API).hostname:
            return url
    return ""


def _asset_url(a: dict[str, Any]) -> Optional[str]:
    """Прямая ссылка releases/download/… — она в лимит API не считается; её нет — API-адрес."""
    got = a.get("browser_download_url") or a.get("url")
    return str(got) if got else None


def _digest_hex(asset: dict[str, Any]) -> Optional[str]:
    d = str(asset.get("digest") or "")
    return d[7:].strip().lower() if d.startswith("sha256:") else None


def withdrawn_reason(r: dict[str, Any], title: str) -> str:
    """Снятый выпуск: флаг prerelease и заголовок «снят: причина» (тег и ассеты не трогаются — выпуски
    иммутабельны). Причина как есть («снят» без причины — «без причины»); не снят — пусто."""
    if not r.get("prerelease"):
        return ""
    head, _, why = title.partition(":")
    if head.strip().lower() != "снят":
        return ""
    return why.strip() or "без причины"


def _strip_tag(name: str, tag: str) -> str:
    name = name.strip()
    if name.startswith(tag):
        name = name[len(tag):].lstrip(" —–-:")
    return name


def _read_meta(net: Net, tag: str, asset: dict[str, Any],
               cache: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Literal[MetaBad, ""]]:
    """Метаданные выпуска и пусто — или `None` и код причины, почему не прочитаны."""
    digest = _digest_hex(asset)
    if not digest:
        return None, "no_digest"
    hit = cache.get(tag)
    if isinstance(hit, dict) and hit.get("digest") == digest:
        try:
            return _meta.check(hit.get("meta"), tag), ""
        except _meta.MetaError:
            pass                                          # кэш прежнего вида — не попадание
    url = _asset_url(asset)
    if not url:
        return None, "no_url"
    if int(asset.get("size") or 0) > _meta.META_MAX:
        return None, "too_big"
    blob = net.get(url, BLOB).body
    if hashlib.sha256(blob).hexdigest() != digest:
        return None, "digest_mismatch"
    try:
        meta = _meta.parse(blob, tag)
    except _meta.MetaError as e:
        # подробность разбора — разработчику в журнал; наружу (`Skipped.detail`) идёт только код
        log.warning("обновление: метаданные %s не прочитаны: %s", tag, e)
        return None, e.why or "not_object"
    cache[tag] = {"digest": digest, "meta": meta}
    return meta, ""


def releases(net: Net, names: Names, installed: tuple[int, ...] | None, line: tuple[int, ...],
             cache: dict[str, Any]) -> list[Release]:
    """Все выпуски репозитория по возрастанию версии; `cache` вызывающего дополняется прочитанным."""
    raw = net.get(f"{API}/repos/{names.repo}/releases?per_page=100", JSON)
    data = _page(raw)
    nxt = _next_page(raw)
    tags = [v for v in (parse_version(str(r.get("tag_name", ""))) for r in data
                        if isinstance(r, dict) and not r.get("draft")) if v]
    if nxt and installed is not None and not is_release_build(installed, tags):
        # выпуск, вышедший между запросами, сдвигает страницы: двойник по тегу отбрасываем
        seen = {r.get("tag_name") for r in data if isinstance(r, dict)}
        data = data + [r for r in _page(net.get(nxt, JSON))
                       if not (isinstance(r, dict) and r.get("tag_name") in seen)]
    found: list[tuple[dict[str, Any], tuple[int, ...]]] = []
    for r in data:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        ver = parse_version(str(r.get("tag_name", "")))
        if ver is not None:
            found.append((r, ver))
    release_build = installed is not None and is_release_build(installed, [v for _, v in found])
    out: list[Release] = []
    for r, ver in found:
        tag = str(r["tag_name"])
        asset_url = sha256 = sig_url = None
        meta_asset: dict[str, Any] | None = None
        for a in r.get("assets") or []:
            if not isinstance(a, dict):
                continue
            if a.get("name") == names.asset:
                asset_url, sha256 = _asset_url(a), _digest_hex(a)
            elif a.get("name") == names.meta:
                meta_asset = a
            elif a.get("name") == names.sig:
                sig_url = _asset_url(a)
        meta: Optional[dict[str, Any]] = None
        bad: Literal[MetaBad, ""] = ""
        # метаданные — только релизной сборке: нерелизная не обновляется вовсе, и ходить ей за ассетами незачем
        if meta_asset is not None and release_build and installed is not None and (ver > installed or ver[:3] >= line):
            meta, bad = _read_meta(net, tag, meta_asset, cache)
        title = _strip_tag(str(r.get("name") or ""), tag)
        out.append(Release(tag=tag, version=ver, body=str(r.get("body") or "").strip(), asset_url=asset_url,
                           sha256=sha256, title=title, meta=meta, meta_bad=bad,
                           withdrawn=withdrawn_reason(r, title), prerelease=bool(r.get("prerelease")),
                           sig_url=sig_url))
    out.sort(key=lambda x: x.version)
    return out


def fetch(net: Net, tag: str, asset_url: str | None, sha256: str | None, sig_url: str | None) -> Fetched:
    """Архив поставки, сверенный с sha256 выпуска, и файл подписи, если он у выпуска есть (подпись здесь не
    проверяется: её проверяют ключи установленной поставки у службы хоста). Нет архива, нет digest, не совпал —
    `UpdateError`."""
    if not asset_url:
        raise UpdateError(f"в выпуске {tag} нет архива поставки")
    if not sha256:
        raise UpdateError(f"у архива выпуска {tag} нет sha256-digest — целостность не проверить")
    blob = net.get(asset_url, BLOB).body
    actual = hashlib.sha256(blob).hexdigest()
    if actual != sha256:
        raise UpdateError(f"sha256 не совпал (ожидалось {sha256[:12]}…, получено {actual[:12]}…)")
    sig = net.get(sig_url, BLOB).body if sig_url else b""
    return Fetched(blob, sig)


__all__ = ["API", "Fetched", "Names", "fetch", "releases", "withdrawn_reason"]
