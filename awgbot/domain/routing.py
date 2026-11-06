"""
routing.py — чистая логика условной маршрутизации: нормализация пользовательских
доменов и генерация конфига dnsmasq.

Здесь НЕТ обращений к инфраструктуре — только преобразования строк. Команды
(ipset/iptables/systemctl) живут в пакете infra/routing/. Разделение то же, что у
configgen.py против infra/awg/: чистое тестируется без сервера, грязное — руками.

Зачем нормализация вообще: человек вставляет не домен, а то, что скопировал из
адресной строки — `https://www.sberbank.ru/ru/person?x=1`. Требовать от него
ручной чистки бессмысленно, он просто не будет пользоваться списком.
"""

from __future__ import annotations

import re

# Метка домена: буквы/цифры/дефис, не начинается и не кончается дефисом.
_RE_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")   # \Z: `$` пропустил бы перевод строки в конце метки
# Похоже на IPv4 — отсекаем: принимаем ТОЛЬКО доменные имена. CIDR и адреса dnsmasq через `ipset=` не обрабатывает в принципе.
_RE_IPV4 = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}\Z")

MAX_DOMAIN_LEN = 253
MAX_LABEL_LEN = 63


class DomainRejected(Exception):
    """Домен не принят. Текст — готовая причина для пользователя."""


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
        raise DomainRejected("пусто")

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
        raise DomainRejected("пусто")

    # IDN → punycode. Делаем ДО валидации меток: те работают с ASCII.
    if any(ord(ch) > 127 for ch in s):
        try:
            s = s.encode("idna").decode("ascii")
        except UnicodeError:
            raise DomainRejected("не удалось разобрать имя")

    if _RE_IPV4.match(s):
        raise DomainRejected("это IP-адрес, а нужен домен")
    if len(s) > MAX_DOMAIN_LEN:
        raise DomainRejected("слишком длинное имя")

    labels = s.split(".")
    if len(labels) < 2:
        raise DomainRejected("нужен адрес вида sberbank.ru")
    for lab in labels:
        if not lab or len(lab) > MAX_LABEL_LEN or not _RE_LABEL.match(lab):
            raise DomainRejected("недопустимые символы в имени")
    if labels[-1].isdigit():
        raise DomainRejected("зона не может быть числом")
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


def is_denied(domain: str, denylist) -> bool:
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

def parse_batch(text: str, *, denylist=()) -> tuple[list[str], list[tuple[str, str]]]:
    """Разбирает многострочный/через-запятую ввод.

    Возвращает (принятые, отклонённые) — где отклонённые это (исходная_строка,
    причина). Пользователь вставляет списком, и молча проглотить половину
    введённого нельзя: он должен видеть, что именно не взяли и почему.

    Дубли внутри одной пачки схлопываются молча — это не ошибка ввода.
    """
    chunks = [c for c in re.split(r"[\s,;]+", text or "") if c.strip()]
    accepted: list[str] = []
    rejected: list[tuple[str, str]] = []
    seen: set[str] = set()
    for chunk in chunks:
        try:
            dom = normalize(chunk)
        except DomainRejected as e:
            rejected.append((chunk, str(e)))
            continue
        if dom in seen:
            continue
        if is_denied(dom, denylist):
            rejected.append((chunk, "этот домен добавлять нельзя"))
            continue
        seen.add(dom)
        accepted.append(dom)
    return accepted, rejected


# ─────────────────────────────────────────────────────────────────────────────
# Генерация конфига dnsmasq
# ─────────────────────────────────────────────────────────────────────────────

def build_dnsmasq_conf(
    *,
    base_domains=(),
    domains_by_client: dict[int, list[str]],
    base_set: str,
    set_user_prefix: str,
    set_ref=lambda name: name,
) -> str:
    """Конфиг доменов одним файлом: общий список — в общий набор, личные
    добавления профиля — в его набор.

    Для домена резолвер применяет ТОЛЬКО ОДНУ директиву `nftset=`. Поэтому
    домен получает одну директиву со списком ВСЕХ наборов, куда ему надо:
        nftset=/gosuslugi.ru/…#vpn_base             (общий список)
        nftset=/lk.bank.ru/…#vpn_u2                 (личный — только этому)
        nftset=/ozon.ru/…#vpn_base,…#vpn_u2         (и в общем, и у профиля 2)
    Две директивы на один домен (общая и личная) означали бы, что домен из
    общего списка, добавленный кем-то себе, перестаёт попадать в общий набор —
    и у остальных уезжает мимо шлюза. Один человек ломал бы маршрутизацию другим.

    Длина строки не зависит от числа профилей: в ней общий набор и наборы тех
    немногих, кто добавил ЭТОТ домен себе. Резолвер отвергает конфиг целиком,
    если строка длиннее ~1024 байт, — прежняя раскладка «свой набор каждому,
    все — в строке домена» упиралась в этот предел.

    Директива действует на домен И ВСЕ ЕГО ПОДДОМЕНЫ — так работает dnsmasq
    (домены и поддомены сопоставляются как у `--address`), и сопоставление
    идёт по целым меткам. Поэтому `ozon.ru` накрывает `seller.ozon.ru`, но не
    `myozon.ru`, а `lk.bank.ru` не накрывает `bank.ru`. Это и есть контракт для
    пользователя: дал корень — забрал всё под ним, дал поддомен — забрал
    только его ветку.

    `set_ref` — как набор называется в директиве (семейство и таблица перед
    именем). Файл генерится целиком: инкрементальные правки означали бы второй
    источник истины (файл против БД), который однажды разойдётся.
    """
    per_domain: dict[str, list[str]] = {}
    for dom in base_domains or ():
        dom = (dom or "").strip().lower()
        if is_plain(dom):
            per_domain.setdefault(dom, []).append(base_set)
    for client_id, domains in sorted((domains_by_client or {}).items()):
        for dom in domains:
            # Нормализуем ТУТ ЖЕ, как и базовые: ключ словаря должен быть один и
            # тот же для одного домена. Разойдись регистр между источниками —
            # получились бы две директивы на один домен, а резолвер применяет
            # только одну. Поломка была бы молчаливой.
            dom = (dom or "").strip().rstrip(".").lower()
            if is_plain(dom):
                per_domain.setdefault(dom, []).append(f"{set_user_prefix}{int(client_id)}")

    lines = [
        "# Сгенерировано awg-bot. Правки будут перезаписаны.",
        "# Домены, которым нужен РОССИЙСКИЙ адрес: они и уходят на шлюз.",
        "# Всё остальное выходит зарубежным адресом обычным путём.",
        "# Общий список — в общий набор; личные добавления — в набор профиля.",
        "# Директива действует на домен и все его поддомены.",
        "",
    ]
    for dom in sorted(per_domain):
        sets = list(dict.fromkeys(per_domain[dom]))
        if sets:
            lines.append(f"nftset=/{dom}/{','.join(set_ref(s) for s in sets)}")
    lines.append("")
    return "\n".join(lines)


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
    "parse_batch", "build_dnsmasq_conf", "parse_domain_list", "is_plain",
    "MAX_DOMAIN_LEN", "MAX_LABEL_LEN",
]
