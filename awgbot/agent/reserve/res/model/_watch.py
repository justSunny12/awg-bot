"""_watch.py — ресурсы наблюдения: журнал данных, кворум, DNS-запись, данные для переезда, РФ-доступ через второй
сервер, аварийный код, приглашение. Импорт — через `reserve.res.model`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.quorum.model import Off
from awgbot.agent.reserve.model import Count, Epoch, FenceWhy, Host, PeerName, Version
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Addr4, Bytes, Max, Moment, Net4, SysText

# ── reserve.journal ──────────────────────────────────────────────────────────
JrnRole = Literal["holder", "following", "fenced"]
# почему данные отстают: lag — дольше минуты не догоняют; halt —
# следование остановлено сторожем (само не возобновится)
FollowWhy = Literal["lag", "halt"]


@dataclass(frozen=True)
class Follow:
    """Данные здесь следуют за держателем: отстают ли, на какой момент актуальны, почему отстают."""
    lag: bool
    at: Moment | None
    why: FollowWhy | None


@dataclass(frozen=True)
class C9Wait:
    """Ожидание правок бота на резерве после «вернуть без …»: с какого момента, на связи ли второй сервер, сколько
    перенесено, вышел ли срок."""
    since: Moment
    online: bool
    down_since: Moment | None
    moved: Count
    overdue: bool


@dataclass(frozen=True)
class Journal:
    on: bool                               # пара с журналом данных
    moved: bool                            # переезд шёл журналом (а не репликой)
    role: JrnRole
    epoch: Epoch
    fence: tuple[FenceWhy, ...]
    follow: Follow | None
    wait: C9Wait | None
    own_tail: bool                         # мой хвост ещё переносится к держателю


# ── reserve.quorum ───────────────────────────────────────────────────────────
Node = Annotated[str, Max(3)]
ViewWord = Literal["see", "sus", "uns", "new", "held"]


@dataclass(frozen=True)
class Voter:
    """Голосующий о моём сервере: узел (сервер или слот шлюза), взгляд, с какого момента, возраст пробы, с."""
    node: Node
    slot: SlotId | None                    # шлюз — номер слота (имя бот берёт у `slots`); второй сервер — `None`
    view: ViewWord
    since: Moment | None
    age: Count | None                      # `None` — проб не было
    silent: bool


@dataclass(frozen=True)
class SharedNet:
    """Голосующие, которые выходят в интернет из одной сети."""
    nodes: tuple[Node, ...]
    net: Net4


@dataclass(frozen=True)
class QuorumMine:
    voters: Count
    threshold: Count
    leader_here: bool
    yes: Count | None                      # `None` — счёта нет
    role: Literal["lead", "fenced", "follow"]
    fenced_since: Moment | None
    tie_since: Moment | None
    back: bool                             # счёт для возврата «сразу» (мои пользователи у второго сервера)
    members: tuple[Voter, ...]
    shared: tuple[SharedNet, ...]


@dataclass(frozen=True)
class GatewayVoice:
    node: Node
    slot: int                              # слот шлюза второго сервера (его номер у него); подпись — дело бота
    view: ViewWord
    since: Moment | None
    silent: bool                           # слова нет: гостевой канал шлюза не жив либо он ещё не говорил


@dataclass(frozen=True)
class CandidateCount:
    tie: bool
    see: Count
    no: Count
    deadline: Moment | None
    own: ViewWord


@dataclass(frozen=True)
class QuorumPeer:
    active: bool
    voters: Count
    my_view: ViewWord
    my_since: Moment | None
    yes: Count
    yes_of: Count
    gateways: tuple[GatewayVoice, ...]
    blind_since: Moment | None             # свой зонд не уходит из сокета с этого момента
    candidate: CandidateCount | None
    tie_since: Moment | None


@dataclass(frozen=True)
class Quorum:
    """Голосование: включено ли и почему нет, меняется ли состав, голоса о моём сервере и о втором."""
    on: bool
    off: tuple[Off, ...]
    pending: bool
    mine: QuorumMine | None
    peer: QuorumPeer | None
    guest_phase: Literal["", "waiting", "voting"]   # гостевой экземпляр: ждёт ли состав голосующих


# ── reserve.record ───────────────────────────────────────────────────────────
Provider = Literal["manual", "cloudflare", "duckdns", "dyndns2", "digitalplat"]
# код провайдера (`record.model.API_FAULT`), код чтения у авторитетного сервера (`record.model.AUTH_FAULT`) и запись у
# авторитетного сервера не в порядке при годной настройке — итог «🧪 Проверить»: no_record — записи нет;
# many_records — A-записей несколько (часть пользователей уходит мимо); ttl_high — TTL выше `record.model.TTL_WARN_S`
# (пользователи переходят на новый адрес медленно)
DnsFault = Literal["silent", "refused", "not_supported", "not_ipv4", "bad_name", "server_silent", "server_mismatch",
                   "server_rcode", "server_truncated", "no_resolver", "no_ns", "cname", "unknown_provider", "token",
                   "no_record", "many_records", "ttl_high"]


@dataclass(frozen=True)
class Record:
    """DNS-запись сервера: провайдер, задан ли токен, итог последней проверки (`None` — не проверялась), адреса и TTL по
    последней пробе авторитетного сервера, свой адрес и указывает ли запись сюда. Чтение ничего не сохраняет."""
    name: Host                             # пусто — вместо имени адрес
    provider: Provider
    has_token: bool
    check_ok: bool | None
    checked_at: Moment | None
    check_fault: DnsFault | None
    check_detail: SysText
    addrs: tuple[Addr4, ...]
    current: Addr4 | None
    ttl: Count | None
    ttl_warn: Count
    own: Addr4 | None                      # `None` — свой адрес не определился (не «нет»)
    points_here: bool | None               # `None` — не узнать


# ── reserve.package ──────────────────────────────────────────────────────────
PkgFault = Literal["parts", "size", "print", "format", "store", "seal", "other"]


@dataclass(frozen=True)
class Package:
    """Данные для переезда: когда отправлены второму серверу и итог, что принято от него, память под его гостя, итог
    трафика через резерв за месяц."""
    sent_at: Moment | None
    fault: PkgFault | None
    fault_detail: SysText
    received_at: Moment | None
    peer_db: Bytes | None
    need_mb: Count | None
    free_mb: Count | None                  # `None` — не прочитано
    peer_free_mb: Count | None
    month: Annotated[str, Max(7)]          # «ГГГГ-ММ»
    out_up: Bytes
    out_down: Bytes
    in_up: Bytes
    in_down: Bytes


# ── reserve.rf: РФ-доступ через шлюзы второго сервера ────────────────────────
NoBackupWhy = Literal["off", "no_gw", "rt_off", "down", "peer", "wait"]   # = routing.model.NoBackupCode


@dataclass(frozen=True)
class Rf:
    using_since: Moment | None             # мои пользователи ходят через его шлюзы с этого момента
    no_backup: NoBackupWhy | None          # почему запасного пути через него нет
    probe_down_since: Moment | None        # его шлюзы молчат
    peer_since: Moment | None              # его пользователи ходят через мои шлюзы
    peer_up: Bytes
    peer_down: Bytes
    offer: bool                            # я сейчас согласен пускать его пользователей


# ── reserve.code: аварийный код ──────────────────────────────────────────────
# почему приём кода открыт: quorum — кандидат не набрал большинства
# «нет»; link — кворум линии не включён, связь потеряна; tie — ничья
CodeBy = Literal["quorum", "link", "tie"]


@dataclass(frozen=True)
class Code:
    """Аварийный код: есть ли, когда показан; открыт ли приём кода здесь (для администратора второго сервера), с
    какого момента авария, почему приём открыт, сколько попыток осталось, запись основы."""
    paired: bool
    has_code: bool
    shown_at: Moment | None
    mail: bool                             # ящик почты подключён
    open: bool
    since: Moment | None
    by: CodeBy | None
    left: Count
    peer: PeerName
    me: PeerName
    record: Host


# ── reserve.invite ───────────────────────────────────────────────────────────
InviteState = Literal["waiting", "connected", "accepted", "closing"]
InviteRole = Literal["inviter", "acceptor"]


@dataclass(frozen=True)
class Invite:
    """Идущее приглашение или подключение: номер (ключ живого сообщения `invite:<id>`), роль, состояние, срок, сколько
    сессий подключалось, можно ли вводить код; сервер другой линии, который пытался подключиться, и его выпуск."""
    id: Annotated[str, Max(16)]
    role: InviteRole
    state: InviteState
    expires: Moment | None
    endpoints: tuple[Host, ...]
    sessions: Count
    code_ready: bool
    refused_peer: PeerName
    refused_version: Version


__all__ = ["C9Wait", "CandidateCount", "Code", "CodeBy", "DnsFault", "Follow", "FollowWhy", "GatewayVoice", "Invite",
           "InviteRole", "InviteState", "Journal", "JrnRole", "NoBackupWhy", "Node", "Package", "PkgFault", "Provider",
           "Quorum", "QuorumMine", "QuorumPeer", "Record", "Rf", "SharedNet", "ViewWord", "Voter"]
