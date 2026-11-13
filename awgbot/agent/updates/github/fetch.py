"""fetch.py — часть пакета github (см. __init__): запросы к GitHub (список
релизов с метаданными, тело релиза), выбор цели по свежему списку, скачивание
поставки со сверкой sha256 и файла её подписи — класс `GitHub`. Установку
запускает служба хоста (`agent/updates/self/install`).

Соседи — портами конструктора: сеть наружу «только IPv4» (`Net`) и часы показа
(`Clock`: время сброса лимита API словами). Настройки установки — свой импорт,
читаются в момент вызова. Сетевые вызовы и список выпусков части зовут через
экземпляр (`self._request`, `self.list_releases`): подмена на экземпляре видна
всем, кто им пользуется.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, ContextManager, Final, Optional, Protocol

from awgbot.common import config
from awgbot.common.netbytes import Asset, Body

from . import meta as _meta
from . import pick as _pick
from .release import Release, UpdateError, parse_version

_API = "https://api.github.com"
_TIMEOUT = 10                   # с — правило проекта: наружу не дольше 10 с; повторы ниже

_ATTEMPTS = 3                   # попыток на один запрос: аплинк может терять часть SYN
_RETRY_PAUSE = 1.0              # с между попытками


class Reply(Protocol):
    """Ответ на запрос: тело; заголовки (`headers`) — если они у ответа есть."""

    def read(self) -> bytes: ...


class Net(Protocol):
    """Сеть наружу «только IPv4»."""

    def urlopen(self, url_or_req: urllib.request.Request, timeout: float | None) -> ContextManager[Reply]:
        """Открыть запрос; неудача — исключения `urllib`, `OSError`, `http.client`."""


class Clock(Protocol):
    """Часы показа."""

    def fmt_clock_ui(self, at: datetime) -> str:
        """Время суток в поясе показа, с меткой пояса."""


def sig_asset_name() -> str:
    """Имя ассета подписи: рядом с архивом поставки, с хвостом `.sig`."""
    return f"{config.UPDATES_ASSET_NAME}.sig"


def _asset_url(a: dict[str, Any]) -> Optional[str]:
    """Адрес для скачивания ассета: прямая ссылка releases/download/… — она в лимит
    API не считается (API-адрес ассета считается как запрос); её нет — API-адрес."""
    return a.get("browser_download_url") or a.get("url")


def _digest_hex(asset: dict[str, Any]) -> Optional[str]:
    """assets[].digest = 'sha256:<hex>' → '<hex>' (иначе None)."""
    d = asset.get("digest") or ""
    return d[7:].strip().lower() if d.startswith("sha256:") else None


def _release_page(raw: bytes) -> list[Any]:
    """Страница списка выпусков: JSON-массив, иначе UpdateError."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise UpdateError(f"некорректный ответ GitHub: {e}")
    if not isinstance(data, list):
        raise UpdateError("некорректный ответ GitHub: список выпусков не массив")
    return data


def _next_page(raw: bytes) -> str:
    """Адрес следующей страницы из заголовка Link (rel="next") или ''. Только
    https на api.github.com: по ссылке из ответа в другое место не ходим."""
    hdrs = getattr(raw, "headers", None) or {}
    link = str(hdrs.get("Link", "") or hdrs.get("link", "") or "")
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
        if parts.scheme == "https" and parts.hostname == urllib.parse.urlsplit(_API).hostname:
            return url
    return ""


def withdrawn_reason(r: dict[str, Any], title: str) -> str:
    """Снятый выпуск: флаг prerelease и заголовок «снят: причина» (тег и
    ассеты не трогаются — выпуски иммутабельны). Причина словами; «снят» без
    причины — «без причины»; не снят — пусто."""
    if not r.get("prerelease"):
        return ""
    head, sep, why = title.partition(":")
    if head.strip().lower() != "снят":
        return ""
    return why.strip() or "без причины"


def _strip_tag(name: str, tag: str) -> str:
    """«v2.17.2 — ядро опознаётся по тегу» → «ядро опознаётся по тегу»."""
    name = name.strip()
    if name.startswith(tag):
        name = name[len(tag):].lstrip(" —–-:")
    return name


class GitHub:
    """Выпуски репозитория проекта на GitHub."""

    def __init__(self, net: Net, clock: Clock) -> None:
        self._net: Final = net
        self._clock: Final = clock

    def _request(self, url: str, accept: str) -> bytes:
        """GET к GitHub. Сетевая неудача (нет соединения, таймаут, обрыв) —
        повтор до _ATTEMPTS раз: запрос идемпотентный, а потеря части SYN на
        аплинке иначе роняла бы ступень обновления на ровном месте. Ответ HTTP с
        кодом ошибки — без повторов. Возвращает Body — байты с заголовками
        ответа."""
        import time
        req = urllib.request.Request(url)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "awg-bot-updater")
        host = urllib.parse.urlsplit(url).hostname or url               # какой именно запрос повис — в причине
        last: Exception | None = None
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                with self._net.urlopen(req, timeout=_TIMEOUT) as resp:         # только IPv4
                    body = Body(resp.read())
                    body.headers = getattr(resp, "headers", None) or {}
                    return body
            except urllib.error.HTTPError as e:
                raise UpdateError(self._http_error(e, host))
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                # HTTPException — обрыв посреди тела (IncompleteRead) и битый ответ:
                # не OSError, а сетевой сбой ровно того же рода
                last = e
                if attempt < _ATTEMPTS:
                    time.sleep(_RETRY_PAUSE)
        raise UpdateError(f"сеть недоступна ({host}): {last}")

    def _http_error(self, e: urllib.error.HTTPError, host: str) -> str:
        """Текст отказа HTTP; исчерпанный лимит API GitHub (60 запросов в час на адрес —
        у ВПС он общий со шлюзами за NAT) — со временем сброса, чтобы не стучать зря."""
        hdrs = getattr(e, "headers", None)
        remaining = str(hdrs.get("x-ratelimit-remaining", "") if hdrs else "").strip()
        reset = str(hdrs.get("x-ratelimit-reset", "") if hdrs else "").strip()
        if e.code in (403, 429) and remaining == "0" and reset.isdigit():
            from datetime import timezone
            when = self._clock.fmt_clock_ui(datetime.fromtimestamp(int(reset), timezone.utc))
            return f"лимит запросов к GitHub исчерпан — сброс в {when}"
        return f"GitHub HTTP {e.code} ({host}): {e.reason}"

    def list_releases(self, meta_cache: Optional[dict[str, Any]] = None, fetch_meta: bool = True,
                      meta_tag: str = "") -> list[Release]:
        """Все релизы репо, отсортированные по возрастанию версии. Нерелизные теги
        (не semver) и черновики отбрасываются.

        Метаданные (ассет config.UPDATES_META_ASSET_NAME) качаются только
        релизной сборке (_is_release_build), только для релизов новее
        установленного или в линии совместимости (не ниже COMPAT_FLOOR) и только
        мимо кэша: meta_cache —
        {тег: {"digest", "meta"}}, его даёт и хранит вызывающий (здесь БД не
        знают); тот же digest — метаданные из кэша, другой — перечитать.
        Выпущенный тег не меняется, поэтому обычно за проверку уходит ноль или
        один лишний запрос. Битый ассет (нет digest, не совпал, не JSON, не та
        схема или версия) — Release.meta_bad с причиной; сеть — UpdateError.
        meta_tag — метаданные этого тега читаются всегда (переход на выпуск
        бэкапа): установка может быть и не релизной сборкой (предрелизная
        X.Y.Z.N), а без метаданных выпуск бэкапа ложно «не прочитан»."""
        # per_page=100 — потолок API: без него 30 последних, и установка, отставшая
        # больше чем на 30 выпусков, не нашла бы своей версии («нерелизная сборка»)
        raw = self._request(f"{_API}/repos/{config.UPDATES_REPO}/releases?per_page=100",
                             "application/vnd.github+json")
        data = _release_page(raw)
        installed = parse_version(config.INSTALLED_VERSION)
        # своей версии на первой странице нет (отстали больше чем на 100 выпусков) —
        # вторая страница по ссылке rel="next" из заголовка Link; дальше не идём:
        # отставшей на 200 выпусков установке хватит и «нерелизной сборки»
        nxt = _next_page(raw)
        if nxt and installed is not None and not _pick._is_release_build(
                installed, [v for v in (parse_version(r.get("tag_name", "")) for r in data
                                        if isinstance(r, dict) and not r.get("draft")) if v]):
            # выпуск, вышедший между запросами, сдвигает страницы — хвост первой
            # приходит второй раз; двойник по тегу отбрасываем
            seen = {r.get("tag_name") for r in data if isinstance(r, dict)}
            data = data + [r for r in _release_page(self._request(nxt, "application/vnd.github+json"))
                           if not (isinstance(r, dict) and r.get("tag_name") in seen)]
        found = []
        for r in data:
            if r.get("draft"):
                continue
            ver = parse_version(r.get("tag_name", ""))
            if ver is None:
                continue
            asset_url = sha256 = sig_url = None
            meta_asset = None
            for a in r.get("assets", []):
                if a.get("name") == config.UPDATES_ASSET_NAME:
                    asset_url = _asset_url(a)
                    sha256 = _digest_hex(a)
                elif a.get("name") == config.UPDATES_META_ASSET_NAME:
                    meta_asset = a
                elif a.get("name") == sig_asset_name():
                    sig_url = _asset_url(a)
            found.append((r, ver, asset_url, sha256, meta_asset, sig_url))
        # метаданные — только релизной сборке: нерелизная не обновляется вовсе, и
        # ходить ей за ассетами незачем
        release_build = installed is not None and _pick._is_release_build(installed, [f[1] for f in found])
        # и ниже установленного — в линии совместимости: набор обновлений ведёт
        # шлюзы и вниз, вслед за сервером AWG (версия роли в выпуске — по адресатам)
        from awgbot.common.compat import COMPAT_FLOOR, version_key
        floor = version_key(COMPAT_FLOOR)
        out: list[Release] = []
        for r, ver, asset_url, sha256, meta_asset, sig_url in found:
            meta = bad = None
            wanted = bool(meta_tag) and r["tag_name"].lstrip("v") == meta_tag.lstrip("v")
            if fetch_meta and meta_asset is not None and (
                    wanted or (release_build and (ver > installed or ver[:3] >= floor))):  # type: ignore[operator]
                meta, bad = self._read_meta(r["tag_name"], meta_asset, meta_cache)
            title = _strip_tag(r.get("name") or "", r["tag_name"])
            out.append(Release(tag=r["tag_name"], version=ver,
                               body=(r.get("body") or "").strip(),
                               asset_url=asset_url, sha256=sha256, title=title,
                               meta=meta, meta_bad=bad or "", withdrawn=withdrawn_reason(r, title),
                               prerelease=bool(r.get("prerelease")), sig_url=sig_url))
        out.sort(key=lambda x: x.version)
        return out

    def _read_meta(self, tag: str, asset: dict[str, Any],
                   cache: Optional[dict[str, Any]]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
        """(метаданные, None) или (None, причина) — ассет метаданных релиза."""
        digest = _digest_hex(asset)
        if not digest:
            return None, "у метаданных релиза нет digest"
        hit = (cache or {}).get(tag)
        if isinstance(hit, dict) and hit.get("digest") == digest and isinstance(hit.get("meta"), dict):
            return hit["meta"], None
        url = _asset_url(asset)
        if not url:
            return None, "у метаданных релиза нет адреса"
        if int(asset.get("size") or 0) > _meta.META_MAX:
            return None, "метаданные релиза больше 16 КБ"
        blob = self._request(url, "application/octet-stream")
        if hashlib.sha256(blob).hexdigest() != digest:
            return None, "sha256 метаданных релиза не совпал"
        try:
            meta = _meta.parse(blob, tag)
        except _meta.MetaError as e:
            return None, f"метаданные релиза: {e}"
        if cache is not None:
            cache[tag] = {"digest": digest, "meta": meta}
        return meta, None

    def download_asset(self, release: Release) -> bytes:
        """Скачать ассет-поставку релиза и проверить sha256 против assets[].digest.
        Нет ассета/нет digest/несовпадение — UpdateError (обновление не применяем).

        Вместе с архивом — файл его подписи, если он есть у выпуска (`Asset.sig`);
        нет ассета подписи — подписи нет, и это не отказ: принимать ли архив без
        неё, решает служба хоста при установке. Сама подпись здесь не проверяется
        и с digest не сверяется: её проверяют ключи установленной поставки."""
        if not release.asset_url:
            raise UpdateError(f"в релизе {release.tag} нет ассета "
                              f"{config.UPDATES_ASSET_NAME}")
        if not release.sha256:
            raise UpdateError(f"у ассета релиза {release.tag} нет sha256-digest — "
                              f"целостность не проверить, обновление отклонено")
        blob = self._request(release.asset_url, "application/octet-stream")
        actual = hashlib.sha256(blob).hexdigest()
        if actual != release.sha256:
            raise UpdateError(f"sha256 не совпал (ожидалось {release.sha256[:12]}…, "
                              f"получено {actual[:12]}…) — обновление отклонено")
        out = Asset(blob)
        sig_url = getattr(release, "sig_url", None)
        if sig_url:
            out.sig = bytes(self._request(sig_url, "application/octet-stream"))
        return out

    def release_body(self, tag: str) -> str:
        """Тело релиза по тегу (для итога после рестарта). Сеть/отсутствие → ''."""
        try:
            for r in self.list_releases(fetch_meta=False):
                if r.tag == tag:
                    return r.body
        except UpdateError:
            pass
        return ""

    def next_release(self, role: Optional[str] = None,
                     max_generation: Optional[int] = None,
                     peer: Optional[_pick.Peer] = None,
                     meta_cache: Optional[dict[str, Any]] = None,
                     decide: Optional[_pick.Decide] = None) -> Optional[Release]:
        """Цель обновления для ЭТОЙ РОЛИ, или None.

        Цель — последний релиз новее установленного, адресованный роли; чужие не
        в счёт: агент шлюза на 2.4.5 при релизах 2.4.6 (только main) и 2.4.7 (gw)
        идёт на 2.4.7. Минимум роли у любого из пропускаемых релизов, которого
        установленная версия не достигла, опускает цель до ближайшего релиза роли
        не ниже него; у той ступени может быть свой минимум — цепочка. Релизы с
        непрочитанными метаданными не рассматриваются вовсе (Release.usable).

        max_generation — потолок поколения AmneziaWG (идёт переезд: поставка дальше
        его цели недопустима, профили на трёх интерфейсах мигрировать нечем); релизы
        выше потолка не рассматриваются вовсе.

        peer — условие на версию другой роли (см. pick_target); без него условий
        нет. meta_cache — кэш метаданных вызывающего (list_releases). decide —
        выбор у вызывающего (вместо pick_target): зовётся только у релизной
        сборки — нерелизной решать не о чем, и её сохранённое не затирается.

        None означает «обновлять не на что / не от чего»:
          • установленная версия НЕ найдена среди тегов релизов → молчим навсегда
            (нерелизная сборка);
          • нет релиза новее установленной, адресованного этой роли (и под потолком).
        """
        installed = parse_version(config.INSTALLED_VERSION)
        if installed is None:
            return None
        role = (role if role is not None else config.ROLE) or ""
        releases = (self.list_releases(meta_cache=meta_cache) if meta_cache is not None
                    else self.list_releases())
        if not _pick._is_release_build(installed, releases):
            return None                      # нерелизная сборка → не трогаем (и кэш вызывающего тоже)
        if decide is not None:
            return decide(installed, releases, role, max_generation)
        return _pick.pick_target(installed, releases, role, max_generation, peer)
