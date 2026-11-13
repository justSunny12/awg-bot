"""model.py — виды экранов раздела «🛟 Резерв» и экрана администратора второго сервера (роль сервера).

Виды — как есть: ровно те поля, что читают тексты и клавиатуры экрана, под прежними именами, значения — из
того же состояния пары, что у прежней сборки экранов, без пересчёта (причины неготовности в нём — уже
словами: кодами они заговорят, когда состояние пары перейдёт к автоматам резерва). Поле-словарь, которого
прежде могло не быть (пусто), — `None`.

Отдельно от `model.py` модуля: договор соседям своего процесса и виды экранов растут порознь.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Max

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
class DnsScreen:
    """«🌐 DNS-запись» и её строка в карточке пары: запись по настройке (как `DnsLine`), доменное имя
    (пусто — вместо имени IP), адрес записи по последней проверке, свой адрес (резолвом через системный
    резолвер, из памяти процесса не старше её срока) и указывает ли запись сюда."""
    provider: Word
    provider_label: Name
    has_token: bool
    check_ok: bool | None
    checked_at: Iso
    check_why: Why
    ttl: int
    addrs: list[Host]
    ttl_warn: int
    name: Host
    current: Host
    own_ip: Host
    points_here: bool


# ── блок голосов карточки ────────────────────────────────────────────────────
Node = Annotated[str, Max(64)]                           # узел голосования: сторона или шлюз стороны
QuorumWhy = Annotated[str, Max(512)]                     # код причины, почему голосование не включено (`keys`, `slot:7` …)


@dataclass(frozen=True)
class Voter:
    """Голосующий о моём сервере: узел и имя, его слово, с какого момента, возраст пробы (с; −1 — нет) и
    молчит ли он."""
    node: Node
    name: Name
    w: Word
    since: Iso
    age: int
    silent: bool


@dataclass(frozen=True)
class Correlation:
    """Голосующие, которые выходят в интернет из одной сети."""
    names: list[Name]
    net: Host


@dataclass(frozen=True)
class QuorumMine:
    """Голоса о моём сервере: голосующих и порог, лидер ли здесь, сколько видят (`None` — счёта нет),
    роль лидера и с какого момента без кворума, ничья, взгляд при возврате, голосующие и общие сети."""
    v: int
    t: int
    leader_here: bool
    y: int | None
    role: Word
    fenced_since: Iso
    tie_since: Iso
    back: bool
    voters: list[Voter]
    correlation: list[Correlation]


@dataclass(frozen=True)
class GwVoice:
    """Шлюз второй линии и его слово о втором сервере."""
    node: Node
    name: Name
    w: Word
    since: Iso


@dataclass(frozen=True)
class QuorumCand:
    """Счёт кандидата о втором сервере: ничья, видят и не видят, срок переезда, мой взгляд."""
    tie: bool
    see: int
    no: int
    deadline_at: Iso
    own: Word


@dataclass(frozen=True)
class QuorumPeer:
    """Голоса о втором сервере: идёт ли голосование его линии, голосующих, моё слово и с какого
    момента, его счёт по моему взгляду, слова его шлюзов, слепота своего зонда, счёт кандидата, ничья."""
    active: bool
    v: int
    my_w: Word
    my_since: Iso
    y: int
    yv: int
    gw_views: list[GwVoice]
    blind_since: Iso
    cand: QuorumCand | None
    tie_since: Iso


@dataclass(frozen=True)
class QuorumBlock:
    """Блок голосов карточки: включено ли голосование и почему нет (коды), имя второго сервера, меняется
    ли состав, голоса о моём сервере и о втором (`None` — строк нет)."""
    on: bool
    why: list[QuorumWhy]
    peer_name: Name
    pending: bool
    mine: QuorumMine | None
    peer: QuorumPeer | None


@dataclass(frozen=True)
class Card:
    """Карточка пары: второй сервер и его `st`, тумблеры и рычаг, связь, направления, переезды в обе
    стороны, данные для переезда, шлюзы, РФ-доступ через второй сервер, журнал, пульт, ожидания и
    запреты действий кнопками (пусто — можно), можно ли вернуть пользователей кнопкой, строка
    DNS-записи и блок голосов (`None` — блока нет)."""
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
    dns: DnsScreen
    quorum: QuorumBlock | None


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
    "AdminRf", "C9Line", "Card", "CardPeer", "CodePrompt", "Correlation", "Direction", "DnsLine", "DnsScreen",
    "Emergency", "Follow", "GuestGw", "GuestRo", "GwLink", "GwVoice", "Host", "Iso", "KeepLine", "Name", "Node",
    "PairWait", "Pairing", "PeerAdmin", "PeerQuorum", "PeerRef", "PeerSide", "PkgMem", "PultLine", "QuorumBlock",
    "QuorumCand", "QuorumMine", "QuorumPeer", "QuorumWhy", "RetHold", "RfPeer", "RfPeerUse", "RfUse", "Section",
    "SectionGateway", "TgPool", "Traffic", "TrafficIn", "Voter", "Why", "Word",
]
