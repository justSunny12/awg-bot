"""digitalplat.py — DigitalPlat DNS (кабинет DigitalPlat One, ключ `dp_live_…` с областями `dns.read` и `dns.write`).

Домен в кабинете ищется по имени при каждом вызове (самый длинный суффикс имени среди доменов ключа), запись — по
имени внутри зоны (`@` — сам домен). Запись меняется `PATCH` по её id с `If-Match` на отданный etag и
`Idempotency-Key`: провайдер применяет правку очередью, ответ — `operation_id`.
"""
from __future__ import annotations

import uuid
from typing import Callable, Final

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.dnsapi.common import AuthRead, Calls, Deadline, ipv4, need_token
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4

API: Final = "https://domain-api.digitalplat.org/api/v1"
# срок доставки правки на авторитетные серверы dns1/dns2.digitalplat.org: официальной цифры нет, правка идёт
# очередью; TTL записи — 300 с
APPLY_S: Final = 300


def _ok(code: int, data: dict[str, object]) -> bool:
    return code // 100 == 2 and bool(data.get("success"))


def _error(data: dict[str, object]) -> str:
    err = data.get("error") or {}
    return str(err.get("message") or err.get("code") or "") if isinstance(err, dict) else str(err)


def _items(data: dict[str, object]) -> list[dict[str, object]]:
    got = data.get("data")
    return [d for d in got if isinstance(d, dict)] if isinstance(got, list) else []


class DigitalPlat:
    id: Provider = "digitalplat"
    apply_s: int = APPLY_S

    def __init__(self, http: Http, auth: AuthRead, monotonic: Callable[[], float]) -> None:
        self._http: Final = http
        self._monotonic: Final = monotonic

    def _calls(self, conf: DnsConf) -> Calls:
        need_token(conf)
        return Calls(self._http, conf, Deadline(self._monotonic))

    def _call(self, calls: Calls, conf: DnsConf, method: str, path: str, body: dict[str, object] | None = None,
              headers: dict[str, str] | None = None) -> dict[str, object]:
        hdrs = {"Authorization": f"Bearer {conf.token}", "Accept": "application/json", **(headers or {})}
        return calls.json_call(method, API + path, headers=hdrs, body=body, ok=_ok, error=_error)

    def _split(self, calls: Calls, conf: DnsConf) -> tuple[str, str]:
        """(домен в кабинете, имя записи внутри зоны): «vpn.example.dpdns.org» → («example.dpdns.org», «vpn»), сам
        домен → «@»."""
        name = conf.name.strip().strip(".").lower()
        domains = [str(d.get("domain") or d.get("name") or "").strip(".").lower()
                   for d in _items(self._call(calls, conf, "GET", "/domains"))]
        best = ""
        for dom in domains:
            if dom and (name == dom or name.endswith("." + dom)) and len(dom) > len(best):
                best = dom
        if not best:
            raise DnsApiError("no_zone")
        rel = name[:-len(best)].rstrip(".") if name != best else ""
        return best, rel or "@"

    def _record(self, calls: Calls, conf: DnsConf) -> tuple[str, dict[str, object]]:
        dom, rel = self._split(calls, conf)
        full = conf.name.strip().strip(".").lower()
        recs = [r for r in _items(self._call(calls, conf, "GET", f"/domains/{dom}/dns/records"))
                if str(r.get("type", "")).upper() == "A"
                and (str(r.get("fqdn") or "").strip(".").lower() == full
                     or str(r.get("name") or "@").strip(".").lower() in (rel, full))]
        if not recs:
            raise DnsApiError("no_record")
        if len(recs) > 1:
            raise DnsApiError("many_records", str(len(recs)))
        return dom, recs[0]

    def read(self, conf: DnsConf) -> Addr4:
        calls = self._calls(conf)
        return ipv4(self._record(calls, conf)[1].get("value", ""))

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        target = ipv4(ip)
        calls = self._calls(conf)
        dom, rec = self._record(calls, conf)
        hdrs = {"Idempotency-Key": uuid.uuid4().hex}
        if rec.get("etag"):
            hdrs["If-Match"] = str(rec["etag"])
        ttl = rec.get("ttl")
        self._call(calls, conf, "PATCH", f"/domains/{dom}/dns/records/{rec.get('id', '')}",
                   {"value": target, "ttl": ttl if isinstance(ttl, int) and ttl > 0 else 300, "disabled": False},
                   headers=hdrs)

    def check(self, conf: DnsConf) -> Addr4:
        return self.read(conf)


__all__ = ["API", "APPLY_S", "DigitalPlat"]
