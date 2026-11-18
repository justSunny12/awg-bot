"""parse.py — чистая логика имён: нормализация ввода человека, разбор пачки, запретный список, домены для
конфига резолвера и разбор внешних списков. Обращений к хосту нет.

Зачем нормализация: человек вставляет не домен, а то, что скопировал из адресной строки —
`https://www.sberbank.ru/ru/person?x=1`. Срезаются схема, учётные данные, порт, путь, `www.` и завершающая
точка; IDN — в punycode (резолвер сравнивает домены байтами). Отказ — кодом договора (`model.DomainWhy`).
"""
from __future__ import annotations

import re
from typing import Iterable

from awgbot.agent.routing.model import DomainWhy

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")   # \Z: `$` пропустил бы перевод строки
_IPV4 = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}\Z")           # принимаем только имена: адреса резолвер не направляет

MAX_DOMAIN_LEN = 253
MAX_LABEL_LEN = 63


class Rejected(Exception):
    def __init__(self, why: DomainWhy) -> None:
        super().__init__(why)
        self.why: DomainWhy = why


def normalize(raw: str) -> str:
    s = (raw or "").strip().strip('.,;"\'<>()[]')
    if not s:
        raise Rejected("empty")
    s = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", s)   # схема
    s = s.split("/", 1)[0]                               # путь
    s = s.split("?", 1)[0].split("#", 1)[0]
    if "@" in s:                                         # user:pass@host или e-mail
        s = s.rsplit("@", 1)[1]
    s = s.rsplit(":", 1)[0] if re.search(r":\d+$", s) else s   # порт
    s = s.strip().rstrip(".").lower()
    if s.startswith("www."):
        s = s[4:]
    if not s:
        raise Rejected("empty")
    if any(ord(ch) > 127 for ch in s):                   # до проверки меток: те работают с ASCII
        try:
            s = s.encode("idna").decode("ascii")
        except UnicodeError:
            raise Rejected("idna") from None
    if _IPV4.match(s):
        raise Rejected("ip")
    if len(s) > MAX_DOMAIN_LEN:
        raise Rejected("too_long")
    labels = s.split(".")
    if len(labels) < 2:
        raise Rejected("format")
    for lab in labels:
        if not lab or len(lab) > MAX_LABEL_LEN or not _LABEL.match(lab):
            raise Rejected("chars")
    if labels[-1].isdigit():
        raise Rejected("zone")
    return s


def is_plain(domain: str) -> bool:
    """Готовый домен, каким его отдаёт `normalize`. Этим проверяется всё, что идёт в конфиг резолвера: строки
    личных списков приходят и с другой машины (реплика, журнал резерва), а строка с «/» или переводом строки
    стала бы в конфиге другой директивой."""
    if not isinstance(domain, str) or not domain or len(domain) > MAX_DOMAIN_LEN:
        return False
    labels = domain.split(".")
    return len(labels) >= 2 and all(len(lab) <= MAX_LABEL_LEN and _LABEL.fullmatch(lab) for lab in labels)


def is_denied(domain: str, denylist: Iterable[str]) -> bool:
    """Домен сам или его родитель в запретном списке (собственная инфраструктура, `ru`-подобные записи):
    совпадение по суффиксу, чтобы `mail.X` не проезжал, когда запрещён `X`."""
    for bad in denylist:
        bad = (bad or "").strip().lower().lstrip(".")
        if bad and (domain == bad or domain.endswith("." + bad)):
            return True
    return False


def entries(text: str, *, denylist: Iterable[str]) -> tuple[list[str], list[tuple[str, DomainWhy]]]:
    """Пачка как ввёл человек: (принятые, [(исходная запись, причина)]). Повторы внутри пачки — молча."""
    deny = list(denylist)
    accepted: list[str] = []
    rejected: list[tuple[str, DomainWhy]] = []
    seen: set[str] = set()
    for chunk in (c for c in re.split(r"[\s,;]+", text or "") if c.strip()):
        try:
            dom = normalize(chunk)
        except Rejected as e:
            rejected.append((chunk, e.why))
            continue
        if dom in seen:
            continue
        if is_denied(dom, deny):
            rejected.append((chunk, "reserved"))
            continue
        seen.add(dom)
        accepted.append(dom)
    return accepted, rejected


def plain(domains: Iterable[str | None]) -> list[str]:
    """Домены конфигу резолвера: нижний регистр, без завершающей точки и повторов, по алфавиту, только годные."""
    out = {(d or "").strip().rstrip(".").lower() for d in domains}
    return sorted(d for d in out if is_plain(d))


def domain_list(text: str) -> list[str]:
    """Имена из внешнего списка: строки `ipset=/домен/…`, `nftset=/домен/…` или построчный список. Имена, а не
    директивы: резолвер применяет для домена одну директиву, и домен общего и личного списков иначе оказался
    бы лишь в одном наборе. Мусор (HTML вместо списка, адреса) — мимо."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("ipset=/") or line.startswith("nftset=/"):
            parts = line.split("/")
            dom = parts[1] if len(parts) > 2 else ""
        else:
            dom = line
        dom = dom.strip().lower().strip(".")
        if not dom or dom in seen:
            continue
        try:
            dom = normalize(dom)
        except Rejected:
            continue
        if dom in seen:
            continue
        seen.add(dom)
        out.append(dom)
    return out


__all__ = ["Rejected", "domain_list", "entries", "is_denied", "is_plain", "normalize", "plain"]
