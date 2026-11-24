"""_ctx.py — общий контекст исполнения подпакета пары: соседи из сборки, память сопряжения, транзакция вокруг
перехода, линк пары по нынешнему состоянию, адрес подключившегося, запись пары и её снятие одной фиксацией.

Записи вне строки автомата (строка пары, первое поколение ключей, роль администратора второго сервера, уборка
соседей при удалении) делаются в транзакции вызывающего вокруг `engine.send(…, cur=cur)`; пустой ответ движка
(«не мой переход») — `NotMine`: откат всей транзакции. Сеть и служба хоста — вне транзакции.
"""
from __future__ import annotations

import base64
import logging
import sqlite3
from dataclasses import dataclass
from typing import Callable, Final, Sequence, cast

from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event, Row
from awgbot.agent.reserve.model import PAIR_PORT
from awgbot.agent.reserve.pair import linkof
from awgbot.agent.reserve.pair.api import LinkRefused, PairHost
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.facts import Reader
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.linkof import LINK_IF
from awgbot.agent.reserve.pair.memory import Memory
from awgbot.agent.reserve.pair.model import AdminPut, AdminSeen, Linked, PairData
from awgbot.agent.reserve.pair.needs import Configs, Firewall, Identity, LinkLive, Say, Slots, Telegram, Unpaired
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Invitation, Role
from awgbot.agent.reserve.rfpeer.api import RfPeer
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.wire import ident
from awgbot.core.link.model import PairLink
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4, Port

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"
# ни строки пары, ни идущего приглашения (или линк по ним не вывести): шагу над живым линком не над чем
NO_LINK: Final = "no_link"
ANY_INVITE: Final = ("waiting", "connected", "accepted", "closing")
ZONE_BUSY: Final = ("taking", "serving", "relay")   # зона держит гостя второй стороны или пересылку его хвоста


class NotMine(Exception):
    """Движок не нашёл перехода: транзакция вызывающего откатывается целиком."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def key_bytes(key: str) -> bytes:
    """Ключ WireGuard строкой base64 — 32 байта; не по форме — `ValueError`."""
    raw = base64.b64decode(str(key), validate=True)
    if len(raw) != 32:
        raise ValueError("key")
    return raw


def sent(rid: str) -> str:
    """Ответ движка внутри своей транзакции: пусто — откат (`NotMine`)."""
    if not rid:
        raise NotMine("")
    return rid


@dataclass
class Ctx:
    engine: Engine
    kernel: Kernel
    store: PairStore
    compat: Compat
    keys: Keys
    host: PairHost
    identity: Identity
    telegram: Telegram
    settings: Conf
    configs: Configs
    slots: Slots
    zone: Zone
    rfpeer: RfPeer
    clock: Clock
    firewall: Firewall
    say: Say
    leftovers: Sequence[Unpaired]
    memory: Memory
    reader: Reader
    link_live: LinkLive | None = None

    # ── строка автомата ──────────────────────────────────────────────────────
    def row(self) -> Row:
        return self.engine.row("pair")

    @staticmethod
    def data(row: Row) -> PairData:
        return cast(PairData, row.data)

    def invitation(self, row: Row | None = None) -> Invitation | None:
        r = self.row() if row is None else row
        inv = self.data(r).invite
        return inv if inv is not None and r.state in ANY_INVITE else None

    def send(self, kind: str, body: object = None, cur: sqlite3.Cursor | None = None) -> str:
        return self.engine.send("pair", Event(kind, body), cur=cur)

    def settle(self) -> None:
        """Память — только идущего сопряжения: приглашение закрыто, пара встала или снята — секреты прочь."""
        try:
            inv = self.invitation()
        except Exception as e:                            # noqa: BLE001 — строка не прочиталась: память остаётся
            log.info("резерв: строка сопряжения не прочитана: %s", e)
            return
        self.memory.keep_only(inv.id if inv is not None else "")

    # ── линк пары ────────────────────────────────────────────────────────────
    def own_port(self) -> Port:
        return Port(int(self.settings.get(PAIR_PORT)))

    def link(self) -> PairLink:
        """Линк для шага над живым линком: по строке пары либо идущему приглашению (его номер — в штамп). Ни того,
        ни другого или не вывести — отказ шага кодом: линк по настройкам мог бы оказаться чужим. Снятию линка этот
        ход не нужен — снимаемый линк называет само действие (`LinkRollback.link`)."""
        now = self.link_now()
        if now is None:
            raise LinkRefused(NO_LINK)
        return now

    def link_now(self) -> PairLink | None:
        """Линк по строке пары либо идущему приглашению; нет ни того, ни другого или не вывести — `None`."""
        peer = self.store.peer()
        if peer is not None:
            return linkof.peer_link(peer)
        row = self.row()
        inv = self.invitation(row)
        return self.invite_link(inv, row) if inv is not None else None

    def invite_link(self, inv: Invitation, row: Row | None = None) -> PairLink | None:
        """Линк приглашения — описание из данных строки автомата (кладётся с приглашением или подключением и
        переживает перезапуск); описания этого приглашения нет — `None`."""
        kept = self.data(self.row() if row is None else row).link
        return kept if kept is not None and kept.pair_id == inv.id else None

    def peer_addr(self) -> str:
        """Адрес, с которого ядро видит вторую сторону линка приглашения, без порта. Чтения нет, оно отказало, пира
        или рукопожатия ещё нет — пусто: сопряжению адрес не нужен, он — для глаз администратора («с каких адресов
        подключались») и запасным собственным адресом второго сервера."""
        if self.link_live is None:
            return ""
        try:
            got = self.link_live.link_live(LINK_IF)
        except Exception as e:                            # noqa: BLE001 — не узнать: сопряжение идёт без адреса
            log.info("резерв: адрес подключившегося к линку приглашения не прочитан: %s", type(e).__name__)
            return ""
        if got.endpoint is None or got.handshake is None:
            log.info("резерв: адрес подключившегося к линку приглашения ядру ещё не известен")
            return ""
        return linkof.endpoint_host(got.endpoint)

    def zone_busy(self) -> bool:
        """Зона держит гостя второй стороны или пересылку его хвоста — снять её вместе с парой. Состояние зоны не
        прочиталось — зону не трогать (оболочку снимать нельзя: она нужна готовности быть резервом)."""
        try:
            got = self.zone.state()
        except Exception as e:                            # noqa: BLE001 — не узнать: зона не снимается
            log.warning("резерв: состояние зоны не прочитано при удалении пары: %s", e)
            return False
        return got is not None and got.phase in ZONE_BUSY

    def fw(self) -> None:
        """Пересборка таблицы файервола не строго: отказ — строка журнала (свой такт файервола догонит)."""
        try:
            self.firewall.sync()
        except Exception as e:                            # noqa: BLE001
            log.warning("резерв: файервол после смены линка пары не перерисован: %s", e)

    # ── пара встаёт и снимается одной фиксацией ──────────────────────────────
    def admin_seen(self, descriptor: list[ident.Entry], *, told: bool = False) -> AdminSeen:
        """Описатель администратора второй стороны — в роль (`identity.peer_admin_put`, в транзакции вызывающего);
        исход — тело события автомату `peer_admin`. `told` — об отказе этому описателю уже сказано: повторная проба
        (она идёт на каждом `st`) журнал не засыпает."""
        refs = tuple(BindingRef(provider="telegram", subject=e["s"], label="", handle=e.get("h", ""))
                     for e in descriptor)
        fp = ident.descriptor_print(descriptor) if descriptor else ""
        if not descriptor:
            return AdminSeen(print="", refs=(), put="empty", same=False)
        put: AdminPut = "applied"
        same = False
        try:
            who = self.identity.peer_admin_put(list(refs))
            same = who is not None and "admin" in who.roles
        except ApiError as e:
            put = "elsewhere" if str(e.data.get("why") or e.name) == BOUND_ELSEWHERE else "over"
            log.log(logging.DEBUG if told else logging.WARNING,
                    "резерв: администратор второго сервера не применён (%s) — роль прежняя", put)
        return AdminSeen(print=fp, refs=refs, put=put, same=same)

    def link_pair(self, *, role: Role, kind: str, linked: Linked, descriptor: list[ident.Entry], cidr: Net4) -> str:
        """Пара встаёт у этой стороны одной фиксацией: строка пары, первое поколение ключей, роль администратора
        второго сервера, переходы `pair` и `peer_admin`. Пустой ответ движка — откат всего, ответ пустой."""
        def step(cur: sqlite3.Cursor) -> str:
            self.store.peer_new(cur, name=linked.peer, host=linked.host, link=LINK_IF, cidr=cidr,
                                pair_port=self.own_port(), peer_port=Port(linked.peer_port), role=role, bot=linked.bot)
            self.keys.init(cur)
            seen = self.admin_seen(descriptor)
            rid = sent(self.send(kind, linked, cur))
            sent(self.engine.send("peer_admin", Event(kind, seen), cur=cur))
            self.kernel.after_commit(self.fw)
            return rid
        rid = self.in_tx(step)
        if rid:
            log.info("резерв: пара с «%s» записана (%s)", linked.peer, role)
        return rid

    def drop_pair(self, cur: sqlite3.Cursor) -> None:
        """Удаление пары в транзакции перехода `pair`: строка пары, ключи переезда, роль администратора второго
        сервера, состояние соседей (кроме настройки DNS-записи), строки всех автоматов. После фиксации — РФ-доступ
        через второй сервер (до снятия линка: его снимает действие автомата) и файервол не строго (разделы сменились
        уже с удалением строки пары, каким бы ни вышло снятие линка)."""
        self.store.peer_drop(cur)
        self.keys.drop(cur)
        try:
            self.identity.peer_admin_put([])
        except ApiError as e:
            log.warning("резерв: роль администратора второго сервера не снята: %s", e.name)
            raise
        for one in self.leftovers:
            one.unpaired(cur)
        self.engine.clear_pair(cur)
        self.kernel.after_commit(self._rf_drop)
        self.kernel.after_commit(self.fw)

    def _rf_drop(self) -> None:
        try:
            self.rfpeer.drop()
        except Exception as e:                            # noqa: BLE001 — удаление пары важнее
            log.warning("резерв: РФ-доступ через второй сервер не снят при удалении пары: %s", e)

    def in_tx(self, fn: Callable[[sqlite3.Cursor], str]) -> str:
        """Своя транзакция вокруг перехода; `NotMine` — откат и пустой ответ."""
        try:
            with self.kernel.tx(immediate=True, owner=OWNER) as cur:
                return fn(cur)
        except NotMine:
            return ""


__all__ = ["ANY_INVITE", "Ctx", "NO_LINK", "NotMine", "OWNER", "ZONE_BUSY", "b64", "key_bytes", "sent"]
