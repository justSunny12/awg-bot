"""_net.py — сеть модуля channels.telegram: анонсы сетей автономных систем Telegram (RIPEstat).

Только IPv4 (`common/net4`), запрос не дольше 10 с, ответ — не больше 4 МБ. Адрес источника — из
настройки (`reserve.tg_pool_url`, подстановка `{asn}`). Анонсируемым сейчас считается префикс, чей
последний отрезок жизни кончается в `latest_time` ответа; прочее и мусор отбрасываются.
"""
from __future__ import annotations

import ipaddress
import json
import logging
from typing import Final, Protocol

from awgbot.agent.channels.telegram.model import PoolError
from awgbot.common import net4

log = logging.getLogger("awgbot.agent.telegram")

FETCH_TIMEOUT = 10.0                     # с — правило проекта: наружу не дольше 10 с
BODY_MAX: Final = 4 * 1024 * 1024


class Net(Protocol):
    """Сеть модуля — то, что получает сборка (`Ripe()`; тестам — подставная)."""

    def announced(self, asn: int, url: str) -> tuple[list[str], PoolError]:
        """Префиксы IPv4, анонсируемые AS сейчас, и код неудачи (пусто — ответ получен и разобран)."""
        ...


def parse_ripestat(doc: object) -> list[str] | None:
    """Префиксы IPv4 из ответа RIPEstat, анонсируемые сейчас; ответ не того вида — `None`."""
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict):
        return None
    latest = str(data.get("latest_time") or "")
    out: set[str] = set()
    for item in data.get("prefixes") or []:
        if not isinstance(item, dict):
            continue
        try:
            net = ipaddress.ip_network(str(item.get("prefix") or ""), strict=False)
        except ValueError:
            continue
        if net.version != 4:
            continue
        ends = [str(t.get("endtime") or "") for t in item.get("timelines") or [] if isinstance(t, dict)]
        if latest and ends and max(ends) < latest:
            continue
        out.add(str(net))
    return sorted(out)


class Ripe:
    """RIPEstat `announced-prefixes`."""

    def announced(self, asn: int, url: str) -> tuple[list[str], PoolError]:
        target = str(url).replace("{asn}", str(int(asn)))
        try:
            with net4.urlopen(target, timeout=FETCH_TIMEOUT) as resp:
                raw = resp.read(BODY_MAX)
        except Exception as e:                           # noqa: BLE001 — сеть, TLS, HTTP: источник недоступен
            log.info("анонсы AS%d не получены: %s: %s", asn, type(e).__name__, str(e)[:120])
            return [], "fetch"
        try:
            got = parse_ripestat(json.loads(raw.decode("utf-8", errors="replace")))
        except ValueError:
            got = None
        if got is None:
            log.info("анонсы AS%d: ответ источника не разобран", asn)
            return [], "parse"
        return got, ""


__all__ = ["Net", "Ripe", "parse_ripestat"]
