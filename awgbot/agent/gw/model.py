"""model.py — типы договора модуля gw (роль шлюза).

Шлюз ведётся с сервера документом конфигурации. То, что на шлюзе стоит своё и
отличается от присланного, сервер молча не меняет: это вопрос человеку на
шлюзе — защита шлюза от ошибки на сервере и от взломанного сервера. Отвечают
только привязки администратора шлюза: он сам в чате бота шлюза или root в
терминале шлюза. Сервер на свои вопросы не отвечает.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Min, Moment

# раздел вопроса: ключи линка, аплинк, администратор, почта, копия настроек шлюза (три её вида)
Section = Literal["link", "uplink", "admin", "mail", "keep", "keep_dev", "keep_same"]
Print = Annotated[str, Max(64)]                          # отпечаток серверного значения; у вопроса без него — пусто
KeyPrint = Annotated[str, Max(16)]                       # отпечаток ключей для человека: «ab12 cd34»
Subject = Annotated[str, Min(1), Max(20)]                # номер аккаунта Telegram
Handle = Annotated[str, Max(32)]
MailPart = Literal["box", "servers"]                     # что отличается в почте: ящик / серверы
Detail = Annotated[str, Max(500)]


@dataclass(frozen=True)
class Binding:
    """Привязка администратора в вопросе: номер — то, что будет сверяться; имя —
    как его прислал сервер (не доверенное, может быть пустым)."""
    subject: Subject
    handle: Handle


@dataclass(frozen=True)
class Question:
    """Висящий вопрос. Что именно отличается — по разделу: `link` — отпечаток
    новых ключей и несёт ли линк трафик; `uplink` — отпечаток и начало ключа
    устройства; `admin` — какие привязки добавятся и уберутся; `mail` — что
    отличается, без значений; копия настроек — причина, чья копия, группы
    отличий. Значений секретов в вопросе нет."""
    section: Section
    server_print: Print
    key_print: KeyPrint = ""
    carries: bool = False
    device: Annotated[str, Max(8)] = ""
    adds: tuple[Binding, ...] = ()
    drops: tuple[Binding, ...] = ()
    mail: tuple[MailPart, ...] = ()
    keep_why: Annotated[str, Max(32)] = ""
    keep_other: bool = False
    keep_from: Annotated[str, Max(64)] = ""
    keep_at: Moment | None = None
    keep_groups: tuple[Annotated[str, Max(32)], ...] = ()


AnswerState = Literal["ok", "stale", "busy", "failed"]


@dataclass(frozen=True)
class Answer:
    """Исход ответа: `ok` — решено; `stale` — вопроса уже нет или он о другом
    значении (уже решено другим клиентом, сервер прислал новое); `busy` —
    обвязка занята, ничего не тронуто, вопрос остаётся; `failed` — принять не
    удалось (`why`), вопрос остаётся либо снят с прежним значением на месте.
    `ok` с непустым `why` — принято и записано, но проверка после применения не
    прошла (почта сохранена, вход в ящик не вышел). Аплинк, который не встал, — ещё и
    как кончилось (`how`: reverted — прежний на месте, revert_failed — и прежний не
    вернулся, refused — скрипт отказал, ничего не тронуто) и почему не вернулся прежний
    (`back_why`): итог в чате говорит их разными словами."""
    state: AnswerState
    section: Section
    accepted: bool
    why: Detail = ""
    how: Annotated[str, Max(32)] = ""
    back_why: Detail = ""


@dataclass(frozen=True)
class Repaired:
    ok: bool
    why: Detail = ""


@dataclass(frozen=True)
class Check:
    """Проверка здоровья: `ok` — `None`, когда проверить нечем: это не успех."""
    name: Annotated[str, Max(64)]
    ok: bool | None
    detail: Detail
    group: Annotated[str, Max(16)]


@dataclass(frozen=True)
class Health:
    """Здоровье шлюза по живому снимку: линк до сервера, выход наружу, проверки
    обвязки. `handshake_age_s` — `None`, если рукопожатия нет; `egress_ok` —
    `None`, если проверить нечем."""
    link_up: bool
    handshake_age_s: Annotated[int, Min(0)] | None
    egress_ok: bool | None
    checks: list[Check]
    at: Moment


# ── экраны бота шлюза ──────────────────────────────────────────────────────────
# Виды ровно с теми полями, которые читают тексты и клавиатуры экранов; имена — как у
# прежних словарей и снимка панели. Дробных на проводе нет: замер, который хост отдаёт
# дробью, идёт целым в своих долях, и имя поля называет доли (`cpu_deci` — десятые
# доли процента, как замер его и округляет). Текст с хоста (имена, детали, адреса) —
# строкой без своего предела: обрезка поменяла бы экран.

Deci = Annotated[int, Min(0)]                            # десятые доли: замер их так и округляет


@dataclass(frozen=True)
class StatusCheck:
    """Строка монитора здоровья: `ok` — `None`, когда проверить нечем (это не успех);
    `off` — функция выключена на шлюзе (sshd в OMV): строка на экран не идёт и не в счёт."""
    name: str
    ok: bool | None
    detail: str
    group: str
    off: bool


@dataclass(frozen=True)
class Throttled:
    """Питание платы: что сейчас и что было с загрузки."""
    now: tuple[str, ...]
    ever: tuple[str, ...]


@dataclass(frozen=True)
class DiskUse:
    """Носитель: занято и всего — в десятых долях гигабайта; точка монтирования."""
    used_deci: Deci
    total_deci: Deci
    mount: str


@dataclass(frozen=True)
class SshLine:
    """SSH-доступ строкой панели: порт (факт), владелец конфига, фильтр снаружи и
    число адресов в нём, sshd не запущен, обвязка нового образца."""
    port: int
    owner: str
    filter: bool
    allow: Annotated[int, Min(0)]
    sshd_down: bool
    new_plumbing: bool


@dataclass(frozen=True)
class Smb:
    """SMB в туннеле: свои ресурсы и ресурсы соседних сетей (имена), присылал ли
    сервер хоть раз."""
    active: bool
    peer: tuple[str, ...]
    own: tuple[str, ...]
    ever: bool


@dataclass(frozen=True)
class Rejected:
    """Домен своих списков, который сервер не принял, и причина кодом."""
    domain: str
    why: str


@dataclass(frozen=True)
class OwnState:
    """Свои списки, общие для всех шлюзов: синхронизация включена (`active`), её
    состояние (synced, pending, no_link, stale_server, failed, rejected, old_script,
    off), правок в очереди, ошибка применения, что сервер не принял. `err_os` —
    слово errno, если применение сорвала запись файла на шлюзе (`ENOSPC` — нет
    места): причину показывающий узнаёт по нему, а не по словам `err`."""
    active: bool
    state: str
    pending: Annotated[int, Min(0)]
    err: str
    rej: tuple[Rejected, ...]
    err_os: str = ""


@dataclass(frozen=True)
class LanBlock:
    """VPN-транзит в снимке: интерфейс и адрес в локальной сети, резолвер и аплинк,
    списки (доменов, подсетей, когда обновлены), свои списки (в туннель, напрямую),
    пакеты с роутера, SMB и синхронизация своих списков (раздела нет — `None`)."""
    iface: str
    addr: str
    resolver: str
    uplink: str
    domains: Annotated[int, Min(0)]
    nets: Annotated[int, Min(0)]
    updated_at: str
    own_vpn: Annotated[int, Min(0)]
    own_ru: Annotated[int, Min(0)]
    lan_pkts: Annotated[int, Min(0)]
    svc: Smb | None
    own: OwnState | None


@dataclass(frozen=True)
class ReserveLine:
    """Резерв серверов строкой панели: имя своего сервера AWG и резерва, связь с
    резервом и с какого момента, пользователи на резерве (с какого момента, счётчики
    резервного линка), часть ключа, обход прямого канала через резерв (`tg_via`, с какого
    момента), аплинк на адресе вместо имени."""
    name: str
    peer_name: str
    seen: str
    since: str
    open: bool
    since_open: str
    rx: Annotated[int, Min(0)]
    tx: Annotated[int, Min(0)]
    share: bool
    tg_via: bool
    tg_since: str
    uplink_ip: str


@dataclass(frozen=True)
class QuorumLine:
    """Голос шлюза о своём сервере AWG: взгляд (`w`), с какого момента, на связи ли
    резерв, сколько видят из скольких (ответа нет — нули)."""
    name: str
    w: str
    since: str
    reserve_online: bool
    y: Annotated[int, Min(0)]
    v: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Status:
    """Снимок шлюза для панели, «🩺 Здоровье» и «🔀 VPN-транзит». Раздела нет —
    `None` (`lan`, `ssh`, `rsv`, `quo`); величины нет — `None`. `handshake_age_ms` —
    возраст рукопожатия в миллисекундах (дробь отброшена), `temp_milli` — тысячные
    доли градуса, `cpu_deci`, `ram_deci` — десятые доли процента, `disk_free_deci` —
    десятые доли гигабайта. `ts` — когда снят (пусто — живой)."""
    link_up: bool
    handshake_age_ms: Annotated[int, Min(0)] | None
    checks: list[StatusCheck]
    temp_milli: int | None
    throttled: Throttled | None
    cpu_deci: Deci | None
    ram_deci: Deci | None
    ram_free_mb: Annotated[int, Min(0)] | None
    ram_used_mb: Annotated[int, Min(0)] | None
    ram_total_mb: Annotated[int, Min(0)] | None
    disk_free_deci: Deci | None
    disks: list[DiskUse]
    smart: str | None
    uptime_seconds: Annotated[int, Min(0)] | None
    hostname: str
    server_name: str
    module_version: str
    srcversion: str
    kernels_missing: list[str]
    kernels_total: Annotated[int, Min(0)]
    month_rx: Annotated[int, Min(0)]
    month_tx: Annotated[int, Min(0)]
    mark_status: str
    lan: LanBlock | None
    ssh: SshLine | None
    rsv: ReserveLine | None
    quo: QuorumLine | None
    ts: str


@dataclass(frozen=True)
class SshScreen:
    """Раздел «🛡 SSH-доступ»: порт (факт; sshd не запущен — порт из файла или 22),
    все порты sshd и порты в его конфиге, владелец конфига (код, его порт, найденная
    строка и файлы), фильтр снаружи и список адресов, имена без адреса и их прошлые
    адреса, устройства администратора, сервер снаружи, подсети локальной сети и
    других шлюзов, обвязка нового образца, ufw, правила файервола OMV."""
    port: int
    sshd_down: bool
    ports: list[int]
    conf_ports: list[int]
    owner: str
    owner_port: int | None
    owner_detail: str
    owner_files: list[str]
    filter: bool
    allow: list[str]
    unresolved: list[str]
    held: list[str]
    admin_ips: list[str]
    server: str
    lan: list[str]
    peer_nets: list[str]
    new_plumbing: bool
    ufw: bool
    omv_rules: Annotated[int, Min(0)]


OwnKind = Literal["vpn", "ru"]                           # свой домен: в туннель / напрямую
LanCmd = Literal["add", "ru", "del"]                     # в туннель, напрямую, убрать
DOMAINS_MAX: Final = 500                                 # доменов за одну правку: потолок канона своих списков
Domains = Annotated[list[str], Min(1), Max(DOMAINS_MAX)]
SyncTail = Literal["", "online", "offline"]              # куда уйдёт правка: хвоста нет / сразу / при связи


@dataclass(frozen=True)
class OwnItem:
    """Свой домен VPN-транзита."""
    kind: OwnKind
    domain: str


@dataclass(frozen=True)
class Router:
    """Для рецепта роутера: подсеть локальной сети и адрес шлюза в ней (не узнать — пусто)."""
    net: str
    addr: str


@dataclass(frozen=True)
class LanResult:
    """Итог правки своих списков: удалось ли и вывод скрипта (строки «домен: исход»)."""
    ok: bool
    out: Annotated[str, Max(1 << 19)]


@dataclass(frozen=True)
class Link:
    """Что шлюз знает о сервере AWG из канала: бот сервера (`username`; не знает —
    пусто), есть ли другие шлюзы (`None` — сервер не говорил), имя слота, адреса в
    туннеле своей сети, несёт ли шлюз трафик пользователей сейчас."""
    server_bot: dict[str, str]
    standby_known: bool | None
    slot_name: str
    lan_virtual: list[str]
    carries_traffic: bool


@dataclass(frozen=True)
class Channel:
    """Канал конфигурации глазами панели: открыта ли сессия с сервером и роль шлюза по
    последнему слову сервера (`active`, `standby`; сессии нет — пусто)."""
    online: bool
    role: str


UpdState = Literal["", "updating", "failed"]


@dataclass(frozen=True)
class UpdPanel:
    """Команда обновления с сервера AWG строкой панели: идёт (цель) или не удалась
    (цель, прежняя версия, ошибка, как кончилась, причина кодом, попыток, бот сервера
    для ссылки); пусто — строки нет."""
    state: UpdState
    target: str = ""
    prev: str = ""
    error: str = ""
    how: str = ""
    why: str = ""
    tries: Annotated[int, Min(0)] = 0
    server_bot: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Done:
    """Итог действия на хосте: удалось ли и ответ (причина отказа или слово успеха)."""
    ok: bool
    detail: str


# причины отказов `failed{why}`
NO_QUESTION: Final = "no_question"                       # такого раздела среди вопросов нет
OFF: Final = "off"                                       # части шлюза для операции в этой сборке нет
# SSH-доступ шлюза
BAD_PORT: Final = "bad_port"                             # не порт: число от 1 до 65535
SSHD: Final = "sshd"                                     # sshd или служба хоста не ответили (`data.detail`)
FOREIGN_OWNER: Final = "foreign_owner"                   # конфигом sshd владеет другая программа (`data`: kind, where,
                                                         # port, detail, files — владелец; listening — порт sshd)
SSHD_DOWN: Final = "sshd_down"                           # sshd не запущен — менять порт нечему
SAME: Final = "same"                                     # этот порт уже выбран (`data.port`)
BUSY: Final = "busy"                                     # порт занят процессом (`data.port`, `data.by`)
REASSERT: Final = "reassert"                             # таблица не перевыставлена (`data.detail`), файл возвращён
TIMEOUT: Final = "timeout"                               # обвязка перевыставляется дольше обычного (`data.on` — включали)
GUARD: Final = "guard"                                   # таблица обвязки не прочитана (`data.detail`)
OLD_PLUMBING: Final = "old_plumbing"                     # обвязка старого образца: цепочки ssh_in нет
NOT_ADDRESS: Final = "not_address"                       # не адрес, не подсеть и не имя (`data.token`)
IPV6: Final = "ipv6"                                     # IPv6, а фильтр на шлюзе только IPv4 (`data.token`)
EMPTY: Final = "empty"                                   # адресов во вводе нет
