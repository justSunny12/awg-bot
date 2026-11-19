"""cloudflare.py — Cloudflare DNS API (токен с правом `Zone.DNS: Edit` на одну зону).

Зона и запись ищутся по имени при каждом вызове: id не хранятся, чтобы перенос зоны или пересоздание записи не
ломали смену. Правка — `PATCH` записи с её же TTL (нет — 60) и выключенным прокси.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.dnsapi.common import AuthRead, Calls, Deadline, ipv4, need_token
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4

API: Final = "https://api.cloudflare.com/client/v4"
# срок доставки правки из API на авторитетные серверы зоны: документированный максимум Cloudflare — «изменения могут
# занять до 5 минут»; Auto TTL — 300 с
APPLY_S: Final = 300


def _ok(code: int, data: dict[str, object]) -> bool:
    return code == 200 and bool(data.get("success"))


def _error(data: dict[str, object]) -> str:
    errors = data.get("errors")
    items = errors[:2] if isinstance(errors, list) else []
    return "; ".join(str(e.get("message", e) if isinstance(e, dict) else e) for e in items)


class Cloudflare:
    id: Provider = "cloudflare"
    apply_s: int = APPLY_S

    def __init__(self, http: Http, auth: AuthRead, monotonic: Callable[[], float]) -> None:
        self._http: Final = http
        self._monotonic: Final = monotonic

    def _calls(self, conf: DnsConf) -> Calls:
        need_token(conf)
        return Calls(self._http, conf, Deadline(self._monotonic))

    def _call(self, calls: Calls, conf: DnsConf, method: str, path: str,
              body: dict[str, object] | None = None) -> dict[str, object]:
        return calls.json_call(method, API + path, headers={"Authorization": f"Bearer {conf.token}"}, body=body,
                               ok=_ok, error=_error)

    def _zone_id(self, calls: Calls, conf: DnsConf) -> str:
        labels = conf.name.strip(".").split(".")
        for i in range(len(labels) - 1):
            zone = ".".join(labels[i:])
            res = self._call(calls, conf, "GET", f"/zones?name={zone}&status=active").get("result")
            if isinstance(res, list) and res and isinstance(res[0], dict):
                return str(res[0].get("id", ""))
        raise DnsApiError("no_zone")

    def _record(self, calls: Calls, conf: DnsConf) -> tuple[str, dict[str, object]]:
        zid = self._zone_id(calls, conf)
        res = self._call(calls, conf, "GET", f"/zones/{zid}/dns_records?type=A&name={conf.name}").get("result")
        recs = [r for r in res if isinstance(r, dict)] if isinstance(res, list) else []
        if not recs:
            raise DnsApiError("no_record")
        if len(recs) > 1:
            raise DnsApiError("many_records", str(len(recs)))
        return zid, recs[0]

    def read(self, conf: DnsConf) -> Addr4:
        calls = self._calls(conf)
        return ipv4(self._record(calls, conf)[1].get("content", ""))

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        target = ipv4(ip)
        calls = self._calls(conf)
        zid, rec = self._record(calls, conf)
        ttl = rec.get("ttl")
        self._call(calls, conf, "PATCH", f"/zones/{zid}/dns_records/{rec.get('id', '')}",
                   {"content": target, "ttl": ttl if isinstance(ttl, int) and ttl > 0 else 60, "proxied": False})

    def check(self, conf: DnsConf) -> Addr4:
        return self.read(conf)


__all__ = ["API", "APPLY_S", "Cloudflare"]
