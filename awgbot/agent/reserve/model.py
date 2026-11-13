"""model.py — типы договора модуля reserve (роль сервера).

Два сервера AWG держат пользователей друг друга: пока свой сервер недоступен или
обслуживается, его пользователей и бота несёт второй. Договор отвечает соседним
модулям своего процесса на то, что им нужно знать о паре: можно ли сейчас трогать
хост, что изменит обновление, какие разделы документа получает шлюз, годится ли
запасной слот. Ответы — фактами и кодовыми словами; слова для человека рисует
тот, кто их показывает.

Боту — виды экранов раздела «🛟 Резерв» и экрана администратора второго сервера:
те поля состояния пары, что читают тексты экранов, как их видит прежняя сборка
экранов (причины неготовности в ней — уже словами: кодами они заговорят, когда
состояние пары перейдёт к автоматам резерва).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment

PeerName = Annotated[str, Max(64)]                       # имя второго сервера; пусто — пары нет
Version = Annotated[str, Max(24)]                        # выпуск или линия совместимости, как их показывают; пусто — неизвестно

# ── можно ли трогать хост ────────────────────────────────────────────────────
# away — мои пользователи и бот сейчас у второго сервера: код и данные менялись бы мимо них;
# hosting — у меня пользователи и бот второго сервера: код и данные менялись бы под гостем
AwayWhy = Literal["away", "hosting"]


@dataclass(frozen=True)
class AwayVerdict:
    """Можно ли начинать действие над хостом. `why` — `None`: можно (пары нет или
    каждый дома)."""
    why: AwayWhy | None
    peer: PeerName


@dataclass(frozen=True)
class Refusal:
    """Запись решения отвергнута базой: эпоха решений сейчас у второго сервера
    (пользователи у него) — действие отложено до возврата."""
    why: Literal["away"]
    peer: PeerName


# ── обновление и пара ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AfterVersion:
    """Что перестанет работать в паре, когда этот сервер перейдёт на выпуск
    `version` с линией совместимости `floor`. `out` — «мои пользователи — ко
    второму», `inn` — «его — ко мне» (оба — только то, что работает сейчас);
    `line` — причина в разных линиях; `back` — цель старше установленного."""
    out: bool
    inn: bool
    line: bool
    back: bool
    peer: PeerName
    version: Version
    floor: Version
    peer_version: Version
    peer_floor: Version


# ── строка резерва в статусе ─────────────────────────────────────────────────
# ready — переехать можно сейчас или резерв несёт пользователей; wait — не готов или идёт ход; down — недоступен
MainDot = Literal["ready", "wait", "down"]
MainVariant = Literal[
    "leaving",               # мои пользователи переезжают
    "away",                  # второй сервер несёт моих пользователей и бот (`at` — с какого момента)
    "returning",             # мои пользователи возвращаются
    "relay_home",            # вернулись, пересылка хвоста (`at` — до какого момента)
    "hosting",               # пользователи и бот второго сервера у меня (`at` — с какого момента)
    "relay_guest",           # его пользователи вернулись, пересылка (`at` — до какого момента)
    "down",                  # линк пары молчит (`at` — с какого момента)
    "offline",               # сессия была и оборвалась
    "never",                 # связи ещё не было
    "not_ready",             # направление не готово (`why` — причина)
    "ready",                 # готов (`at` — от какого момента данные для переезда)
]


@dataclass(frozen=True)
class MainStatus:
    """Строка резерва для статуса. `why` — причина неготовности словами матрицы
    готовности: кодами она заговорит вместе с экранами резерва."""
    peer: PeerName
    dot: MainDot
    variant: MainVariant
    at: Moment | None = None
    why: Annotated[str, Max(300)] = ""


# ── шлюзы и пара ─────────────────────────────────────────────────────────────
SectionText = Annotated[str, Min(2), Max(64 * 1024)]     # раздел документа шлюза — текстом JSON, как он едет шлюзу


@dataclass(frozen=True)
class GwSections:
    """Разделы документа слота от пары: постоянный линк шлюза к зоне второго
    сервера с долей ключа переезда и зонды голосования. `None` — раздела нет:
    пары нет, стороны зоны для слота нет, шлюз не в составе голосующих."""
    reserve: SectionText | None
    quorum: SectionText | None


View = Literal["see", "sus", "uns", "new", "held"]       # взгляд шлюза на сервер своей линии


@dataclass(frozen=True)
class GwView:
    """Поле кворума из снимка шлюза: взгляд на сервер, с какого момента, поколение
    состава, известная эпоха и многочлен точки; `given` — точка отдана кандидату
    (какого многочлена и когда)."""
    view: View
    since: Annotated[str, Max(40)]
    generation: Annotated[int, Min(0)]
    epoch: Annotated[int, Min(0)]
    polynomial: Annotated[int, Min(0)]
    print: Annotated[str, Max(16)] = ""
    given_polynomial: Annotated[int, Min(0)] = 0
    given_at: Annotated[str, Max(40)] = ""
    given_print: Annotated[str, Max(16)] = ""


GatewayChange = Literal["removed", "replaced"]           # шлюз снят или в слоте другое устройство

# ── запасной слот ────────────────────────────────────────────────────────────
# guest — «шлюзы резерва» у гостевого экземпляра; host — «шлюзы второго сервера» у хоста зоны;
# peer — слот доступа через шлюзы второго сервера; none — обычный слот
SpareKind = Literal["none", "guest", "host", "peer"]
ProbeVerdict = Literal["ok", "path", "down"]             # ходит наружу / отвечает, но наружу не пройти / не отвечает
# почему запасного доступа через второй сервер нет: off — его администратор выключил; no_gw — у него нет
# шлюзов; rt_off — доступ через шлюзы у него не задействован; down — его шлюз не отвечает; peer — он сам
# ходит через шлюзы этого сервера; wait — он ещё не ответил
NoBackupWhy = Literal["off", "no_gw", "rt_off", "down", "peer", "wait"]


@dataclass(frozen=True)
class Spare:
    """Запасной слот глазами пары. `verdict` — зонд наружу через таблицу слота (у
    обычного слота — `None`: его меряет маршрутизация); запасной не липкий — уступает
    ожившему своему слоту. `no_backup` — почему запасного доступа через второй
    сервер нет (`None` — есть или говорить не о чем)."""
    kind: SpareKind
    verdict: ProbeVerdict | None
    no_backup: NoBackupWhy | None


# Причины отказа `failed` (`data.why`)
NO_PAIR: Final = "no_pair"                               # пары нет
NO_SLOT: Final = "no_slot"                               # такого слота нет


# ── экраны раздела «🛟 Резерв» ───────────────────────────────────────────────
# Виды экранов — как есть: ровно те поля, что читают тексты и клавиатуры экрана, под прежними
# именами, значения — из того же состояния пары, что у прежней сборки экранов, без пересчёта.
# Поле-словарь, которого прежде могло не быть (пусто), — `None`.
Iso = Annotated[str, Max(40)]                            # момент, как он записан в состоянии; пусто — нет
Why = Annotated[str, Max(4096)]                          # причина или текст ошибки из состояния, как есть
Name = Annotated[str, Max(256)]                          # имя сервера или шлюза, как его показывают
Word = Annotated[str, Max(32)]                           # кодовое слово состояния (`home`, `down`, `link` …)
Host = Annotated[str, Max(256)]


@dataclass(frozen=True)
class DnsLine:
    """DNS-запись по настройке «🌐 DNS-запись» без запросов в сеть: провайдер и его подпись, задан
    ли токен, итог последней проверки (`None` — не проверялась), когда и почему не прошла, адреса и
    TTL записи, порог TTL."""
    provider: Word
    provider_label: Name
    has_token: bool
    check_ok: bool | None
    checked_at: Iso
    check_why: Why
    ttl: int
    addrs: list[Host]
    ttl_warn: int


@dataclass(frozen=True)
class SectionGateway:
    """Шлюз в разделе без пары: голосует ли (агент новой линии) и версия агента."""
    name: Name
    rsv: bool
    version: Word


@dataclass(frozen=True)
class Section:
    """Раздел «🛟 Резерв» без пары: адрес сервера для пользователей (IP ли он), порт AWG, шлюзы,
    DNS-запись, готовность, выпущенное приглашение и идущее подключение к чужому."""
    host: Host
    host_is_ip: bool
    port: int
    gateways: list[SectionGateway]
    dns: DnsLine
    ready: bool
    invite_live: bool
    accepting: bool


@dataclass(frozen=True)
class CardPeer:
    """Второй сервер строкой пары."""
    name: Name
    host: Host


@dataclass(frozen=True)
class PeerSide:
    """Второй сервер о себе (последнее `st`): выпуск, готовность, база — копия этой, возможности."""
    version: Word
    ready: bool
    same_base: bool
    caps: list[Word]


@dataclass(frozen=True)
class Direction:
    """Готовность направления переезда и причина неготовности."""
    ok: bool
    why: Why


@dataclass(frozen=True)
class Follow:
    """Данные здесь следуют за гостевым экземпляром (журнал): отстают ли и на какой момент актуальны."""
    lag: bool
    at: Iso


@dataclass(frozen=True)
class PultLine:
    """Пульт у основы: с какого момента и отдаётся ли бот обратно сейчас."""
    at: Iso
    giving: bool


@dataclass(frozen=True)
class C9Line:
    """Ожидание правок бота на резерве после передачи: вышел ли срок и почему снять нельзя."""
    overdue: bool
    drop_why: Why


@dataclass(frozen=True)
class GwLink:
    """Свой шлюз и его связь с резервом из снимка."""
    name: Name
    rsv1: bool
    seen: Word
    online: bool
    since: Iso


@dataclass(frozen=True)
class RfUse:
    """Эпизод РФ-доступа через шлюзы второй стороны: с какого момента."""
    since: Iso


@dataclass(frozen=True)
class RfPeerUse:
    """РФ-доступ пользователей второго сервера через мои шлюзы: с какого момента и объём эпизода."""
    since: Iso
    up: int
    dn: int


@dataclass(frozen=True)
class RfPeer:
    """РФ-доступ через второй сервер для карточки: мой эпизод, почему запасного пути нет (и код
    причины), с какого момента молчат его шлюзы (`None` — строки нет), его эпизод через мои."""
    use: RfUse | None
    offer_missing: Why
    offer_missing_code: Word
    probe_down: Iso | None
    peer_use: RfPeerUse | None


@dataclass(frozen=True)
class KeepLine:
    """Приём сорвался после смены записи процессом открытия: что не доделано и почему."""
    k: Word
    why: Why


@dataclass(frozen=True)
class GuestRo:
    """Гостевой экземпляр только читает: эпоха, которую взяла основа, и с какого момента."""
    e: int
    at: Iso


@dataclass(frozen=True)
class PkgMem:
    """Данные для переезда второй стороны велики: объём и память на переезд сюда, словами объёма."""
    size: Word
    need: Word


@dataclass(frozen=True)
class Traffic:
    """Итог трафика через резерв за месяц: подпись месяца, моих у него и его у меня (пусто — нет)."""
    month_label: Word
    out: Annotated[str, Max(96)]
    inn: Annotated[str, Max(96)]


@dataclass(frozen=True)
class RetHold:
    """Возврат «сразу» держит интервал между переключениями: до какого момента, сегодня ли, интервал."""
    until: Iso
    today: bool
    minutes: int


@dataclass(frozen=True)
class Card:
    """Карточка пары, кроме блока голосов и DNS-записи (их сборщики пишут при чтении): второй
    сервер и его `st`, тумблеры и рычаг, связь, направления, переезды в обе стороны, данные для
    переезда, шлюзы, РФ-доступ через второй сервер, журнал, пульт, ожидания и запреты действий
    кнопками (пусто — можно), можно ли вернуть пользователей кнопкой."""
    peer: CardPeer
    peer_state: PeerSide
    ready: bool
    rf_on: bool
    has_gateway: bool
    ret_immediate: bool
    healthy_s: int
    ret_hold: RetHold | None
    online: bool
    seen: Word
    down_since: Iso
    liveness_problem: Why
    out: Word
    out_since: Iso
    inn: Word
    dir_out: Direction
    dir_in: Direction
    pkg_sent_at: Iso
    traffic: Traffic | None
    pkg_error: Why
    move_why: Why
    evict_why: Why
    in_since: Iso
    in_relay_until: Iso
    out_relay_until: Iso
    out_step: Word
    gw_links: list[GwLink]
    auto_block: Why
    code_open: bool
    code_by: Word
    mem_free: int
    here: int
    there: int
    force_why: Why
    await_merge: bool
    c9_wait: C9Line | None
    jrn_on: bool
    jrn_moved: bool
    rfpeer: RfPeer | None
    jrn_follow: Follow | None
    self_admin: bool
    pkg_mem: PkgMem | None
    in_tg_wait: Why
    in_keep: KeepLine | None
    in_ro: GuestRo | None
    in_rearm: bool
    pult: PultLine | None
    peer_pult: bool
    can_return: bool


@dataclass(frozen=True)
class Emergency:
    """«🆘 Аварийный код»: есть ли пара и код, когда код показан последний раз, имя второго сервера
    и его бота."""
    paired: bool
    has_code: bool
    shown_at: Iso
    peer_name: Name
    peer_bot: Word


PairWait = Literal["ask", "wait", "gone"]                # код вводить можно / резерв не подключился / приглашения нет


@dataclass(frozen=True)
class Pairing:
    """Идущее приглашение: его номер (пусто — нет) и можно ли вводить код."""
    id: Word
    wait: PairWait


# ── экран администратора второго сервера ─────────────────────────────────────

@dataclass(frozen=True)
class PeerRef:
    name: Name


@dataclass(frozen=True)
class AdminRf:
    """РФ-доступ его пользователей через мои шлюзы (`None` — не идёт)."""
    peer_use: RfUse | None


@dataclass(frozen=True)
class TgPool:
    """Пул адресов для управления ботом: выученных сетей и давно ли обновлялись анонсы."""
    learned: int
    stale: bool


@dataclass(frozen=True)
class GuestGw:
    """Его шлюз на гостевом канале: на связи ли, с какого момента нет и с какого не видит сервер."""
    slot: int
    name: Name
    voter: bool
    down_since: Iso
    seen: Iso


@dataclass(frozen=True)
class PeerQuorum:
    """Голоса о его сервере по моему зонду."""
    y: int
    v: int
    w: Word
    since: Iso


@dataclass(frozen=True)
class TrafficIn:
    month_label: Word
    inn: Annotated[str, Max(96)]


@dataclass(frozen=True)
class PeerAdmin:
    """Экран роли администратора второго сервера: как этот сервер страхует его сервер — без
    пользователей этого сервера."""
    peer: PeerRef
    me: Name
    version: Word
    direction_in: Direction
    my_ready: bool
    awg_ok: bool
    link_online: bool
    down_since: Iso
    has_gateway: bool
    rfpeer: AdminRf | None
    rf_via_mine: bool
    mem_free: int
    tg_pool: TgPool | None
    gw_views: list[GuestGw]
    zone_links: list[int]
    seen: Word
    quorum: PeerQuorum | None
    inn: Word
    code_needed: bool
    code_by: Word
    code_since: Iso
    in_kind: Word
    in_since: Iso
    pkg_at: Iso
    traffic: TrafficIn | None
    has_client: bool


@dataclass(frozen=True)
class CodePrompt:
    """Приглашение аварийного кода: открыт ли приём, имена, момент аварии, почему приём открыт,
    запись основы."""
    open: bool
    peer: Name
    me: Name
    since: Iso
    code_by: Word
    record: Host


__all__ = [
    "AdminRf", "AfterVersion", "AwayVerdict", "AwayWhy", "C9Line", "Card", "CardPeer", "CodePrompt", "Direction",
    "DnsLine", "Emergency", "Follow", "GatewayChange", "GuestGw", "GuestRo", "GwLink", "GwSections", "GwView",
    "KeepLine", "MainDot", "MainStatus", "MainVariant", "NO_PAIR", "NO_SLOT", "NoBackupWhy", "PairWait", "Pairing",
    "PeerAdmin", "PeerName", "PeerQuorum", "PeerRef", "PeerSide", "PkgMem", "ProbeVerdict", "PultLine", "Refusal",
    "RetHold", "RfPeer", "RfPeerUse", "RfUse", "Section", "SectionGateway", "SectionText", "SlotId", "Spare",
    "SpareKind", "TgPool", "Traffic", "TrafficIn", "Version", "View",
]
