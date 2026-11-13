"""
domains.py — чистая логика доступа через шлюзы: нормализация пользовательских
доменов, разбор пачки, домены для конфига резолвера и разбор внешних списков.

Здесь НЕТ обращений к хосту — только преобразования строк. Команды (таблица
транзита, резолвер) — у службы хоста за фасадом прежнего слоя. Чистое
тестируется без сервера, грязное — руками.

Зачем нормализация вообще: человек вставляет не домен, а то, что скопировал из
адресной строки — `https://www.sberbank.ru/ru/person?x=1`. Требовать от него
ручной чистки бессмысленно, он просто не будет пользоваться списком.

У отказа две стороны: текст — готовая причина для человека (прежний слой
показывает её дословно), `why` — причина договора (`model.DomainWhy`).
"""

from __future__ import annotations

import re
from typing import Iterable

# Метка домена: буквы/цифры/дефис, не начинается и не кончается дефисом.
_RE_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")   # \Z: `$` пропустил бы перевод строки в конце метки
# Похоже на IPv4 — отсекаем: принимаем ТОЛЬКО доменные имена. CIDR и адреса dnsmasq через `ipset=` не обрабатывает в принципе.
_RE_IPV4 = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}\Z")

MAX_DOMAIN_LEN = 253
MAX_LABEL_LEN = 63

# причины договора для отказов сверх `normalize`: запрещённый домен и повтор в списке
DENIED_TEXT = "этот домен добавлять нельзя"
DUPLICATE_TEXT = "уже в списке"


class DomainRejected(Exception):
    """Домен не принят. Текст — готовая причина для пользователя; `why` — причина договора."""

    def __init__(self, text: str, why: str = "format") -> None:
        super().__init__(text)
        self.why = why


def normalize(raw: str) -> str:
    """Приводит пользовательский ввод к голому домену в нижнем регистре.

    Срезает схему, креды, порт, путь, `www.` и завершающую точку; IDN переводит
    в punycode (`сбербанк.рф` → `xn--80aesfpebagmfblc0a.xn--p1ai`), потому что
    dnsmasq сравнивает домены байтами и кириллицу как есть не поймёт.

    Поднимает DomainRejected с человекочитаемой причиной — вызывающий показывает
    её пользователю дословно.
    """
    s = (raw or "").strip().strip('.,;"\'<>()[]')
    if not s:
        raise DomainRejected("пусто", "empty")

    s = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", s)   # схема
    s = s.split("/", 1)[0]                               # путь
    s = s.split("?", 1)[0].split("#", 1)[0]              # query/fragment
    if "@" in s:                                         # user:pass@host или e-mail
        s = s.rsplit("@", 1)[1]
    s = s.rsplit(":", 1)[0] if re.search(r":\d+$", s) else s   # порт
    s = s.strip().rstrip(".").lower()
    if s.startswith("www."):
        s = s[4:]
    if not s:
        raise DomainRejected("пусто", "empty")

    # IDN → punycode. Делаем ДО валидации меток: те работают с ASCII.
    if any(ord(ch) > 127 for ch in s):
        try:
            s = s.encode("idna").decode("ascii")
        except UnicodeError:
            raise DomainRejected("не удалось разобрать имя", "idna")

    if _RE_IPV4.match(s):
        raise DomainRejected("это IP-адрес, а нужен домен", "ip")
    if len(s) > MAX_DOMAIN_LEN:
        raise DomainRejected("слишком длинное имя", "too_long")

    labels = s.split(".")
    if len(labels) < 2:
        raise DomainRejected("нужен адрес вида sberbank.ru")
    for lab in labels:
        if not lab or len(lab) > MAX_LABEL_LEN or not _RE_LABEL.match(lab):
            raise DomainRejected("недопустимые символы в имени", "chars")
    if labels[-1].isdigit():
        raise DomainRejected("зона не может быть числом", "zone")
    return s


def is_plain(domain: str) -> bool:
    """Строка — готовый домен, каким его отдаёт `normalize`: метки из букв,
    цифр и дефиса через точку, не меньше двух.

    Этим проверяется всё, что идёт в конфиг резолвера, — у самого конфига.
    Домен в базе не обязательно прошёл `normalize` при вводе: строки личных
    списков приходят ещё и с другой машины (реплика, журнал резерва, слияние
    при возврате), а строка с «/» или переводом строки стала бы в конфиге
    другой директивой — подменой ответа или записью файла от имени резолвера.
    Негодный домен в конфиг не идёт; спрашивать здесь некого, так что молча.
    """
    if not isinstance(domain, str) or not domain or len(domain) > MAX_DOMAIN_LEN:
        return False
    labels = domain.split(".")
    return len(labels) >= 2 and all(len(lab) <= MAX_LABEL_LEN and _RE_LABEL.fullmatch(lab) for lab in labels)


def is_denied(domain: str, denylist: Iterable[str] | None) -> bool:
    """Домен запрещён к добавлению: он сам или его родитель есть в денай-листе.

    Денай-лист защищает от двух вещей: увода в туннель собственной управляющей
    инфраструктуры (заперев себя) и от `ipset=/ru/...`-подобных записей, которые
    загнали бы туда пол-интернета. Совпадение по суффиксу — чтобы `mail.X` не
    проезжал, когда запрещён `X`.
    """
    for bad in denylist or ():
        bad = (bad or "").strip().lower().lstrip(".")
        if not bad:
            continue
        if domain == bad or domain.endswith("." + bad):
            return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Разбор пользовательского ввода пачкой
# ─────────────────────────────────────────────────────────────────────────────

def parse_entries(text: str, *, denylist: Iterable[str] | None = ()) -> tuple[list[str], list[tuple[str, str, str]]]:
    """То же, что `parse_batch`, с причиной договора у каждого отказа:
    (принятые, [(исходная_строка, причина для человека, причина договора)])."""
    chunks = [c for c in re.split(r"[\s,;]+", text or "") if c.strip()]
    accepted: list[str] = []
    rejected: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for chunk in chunks:
        try:
            dom = normalize(chunk)
        except DomainRejected as e:
            rejected.append((chunk, str(e), e.why))
            continue
        if dom in seen:
            continue
        if is_denied(dom, denylist):
            rejected.append((chunk, DENIED_TEXT, "reserved"))
            continue
        seen.add(dom)
        accepted.append(dom)
    return accepted, rejected


def parse_batch(text: str, *, denylist: Iterable[str] | None = ()) -> tuple[list[str], list[tuple[str, str]]]:
    """Разбирает многострочный/через-запятую ввод.

    Возвращает (принятые, отклонённые) — где отклонённые это (исходная_строка,
    причина). Пользователь вставляет списком, и молча проглотить половину
    введённого нельзя: он должен видеть, что именно не взяли и почему.

    Дубли внутри одной пачки схлопываются молча — это не ошибка ввода.
    """
    accepted, rejected = parse_entries(text, denylist=denylist)
    return accepted, [(chunk, reason) for chunk, reason, _why in rejected]


# ─────────────────────────────────────────────────────────────────────────────
# Домены для конфига резолвера
# ─────────────────────────────────────────────────────────────────────────────

def plain_domains(domains: Iterable[str | None] | None) -> list[str]:
    """Домены списка в том виде, в каком они идут держателю конфига резолвера:
    в нижнем регистре, без завершающей точки, без повторов, по алфавиту — и
    только годные (`is_plain`); негодное отбрасывается молча. Сам текст конфига
    («домен → наборы») собирает тот, кто его пишет: на хосте — core, у гостевого
    экземпляра — его процесс тем же сборщиком."""
    out = {(d or "").strip().rstrip(".").lower() for d in domains or ()}
    return sorted(d for d in out if is_plain(d))


def parse_domain_list(text: str) -> list[str]:
    """Вытащить домены из внешнего списка.

    Возвращает ИМЕНА, а не готовые директивы: имя набора подставляется потом, при
    сборке общего файла. Иначе базовые домены пришлось бы писать отдельно от
    личных, а dnsmasq применяет для домена только одну директиву `ipset=` — и
    домен, попавший в оба файла, оказался бы лишь в одном наборе.

    Формат источников — строки `ipset=/домен/чужой_набор`; годится и простой
    построчный список доменов.
    """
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
            dom = normalize(dom)                  # то же правило, что у личных доменов
        except (DomainRejected, ValueError):
            # HTML вместо списка, адрес, мусорные метки — мимо конфига. Отказ домена — своё
            # исключение, не ValueError: непойманное, оно срывало обновление списков и весь
            # такт монитора за ним
            continue
        if dom in seen:
            continue
        seen.add(dom)
        out.append(dom)
    return out


__all__ = [
    "DomainRejected", "normalize", "is_denied",
    "parse_batch", "parse_entries", "plain_domains", "parse_domain_list", "is_plain",
    "MAX_DOMAIN_LEN", "MAX_LABEL_LEN", "DENIED_TEXT", "DUPLICATE_TEXT",
]
