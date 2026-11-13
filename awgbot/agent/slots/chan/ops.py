"""ops.py — канал конфигурации слотов на сервере: приём того, что привёз канал линка.

Тела — функциями по частям в пакетах слотов: `session` (сессия, карточка,
пометка по каналу), `snapshot` (снимок, сверка выданного с установленным),
`svc` (сервисы соседних сетей), `own` (свои списки), `feeds` (фиды локальной
сети), `keep` (копия настроек шлюза), `cfg` (документ конфигурации и порт
канала — исполнитель `cfg`), `smb` («SMB в туннеле» и резолвер администратора —
исполнитель `smb`). Здесь — исполнитель с прежними именами для прежнего слоя
(ответы — прежние словари, отказы — `ServiceError` прежними словами,
уведомления — `Notification` прежних текстов) и операции договора слотов в его
типах.

Здесь хранение, сверка и решение, что доставить шлюзу. Снимок рисуется на
экранах и сравнивается с тем, что сервер сам же выдал в конфигурации;
расхождение определяет, какие настройки уйдут каналом. В автомат
переключения слотов снимок не входит: данные приехали с чужой машины, и
доверять им выбор пути было бы странно.
"""
from __future__ import annotations

from typing import Any, Callable, Final, Iterable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.cfg.ops import Cfg
from awgbot.agent.slots.chan import _acks
from awgbot.agent.slots.chan._ports import (Account, Backups, Dev, Dns, DnsError, Gw, Host, Hooks, Mail, Ports,
                                            Reserve, Site, Slots, Updates)
from awgbot.agent.slots.chan.live import ERROR, key
from awgbot.agent.slots.chan.store import State, Store
from awgbot.agent.slots.feeds import _feeds
from awgbot.agent.slots.keep import _keep
from awgbot.agent.slots.model import NO_SLOT, SMB, Adapter, CfgAck, ChannelState, Failed, SlotId
from awgbot.agent.slots.own import _own
from awgbot.agent.slots.session import _card, _session
from awgbot.agent.slots.smb.ops import Smb
from awgbot.agent.slots import _srvep
from awgbot.agent.slots.snapshot import _drift, _snapshot
from awgbot.agent.slots.svc import _svc
from awgbot.common.gwchan import gwsnapshot
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

__all__ = ["Account", "Backups", "Chan", "Dev", "Dns", "DnsError", "Gw", "Hooks", "Host", "Mail", "Ports",
           "Reserve", "Site", "Slots", "Updates"]

Rec = dict[str, Any]


class Chan:
    """`store` — хранилище не над ядром: объекту прежнего слоя без агента
    (примесь на заглушке базы) сборка отдаёт хранилище над его базой. `events` — очередь
    событий сборки; у объекта без агента очереди нет — выпуск строкой журнала."""

    def __init__(self, kernel: Kernel | None, *, clock: Clock, ports: Ports, store: State | None = None,
                 events: Emitter | None = None) -> None:
        if store is None:
            assert kernel is not None
            store = Store(kernel)
        self.store: Final[State] = store
        self.clock: Final = clock
        self.events: Final[Emitter] = events if events is not None else LogEmitter()
        self.p: Final = ports
        # память процесса: отпечаток файла фидов по его отметке
        self.feeds_cache: tuple[tuple[int, int, int], str] | None = None
        self.cfg: Final = Cfg(self)
        self.smb: Final = Smb(self)
        # правка адреса сервера в настройках снимает подставленные адреса шлюзов — сразу, а не сверкой
        ports.site.on_host_change(self._host_changed)

    def _host_changed(self) -> None:
        """Реакция настроек на правку адреса сервера: подстановки адреса, доказанные шлюзами при
        прежнем собственном адресе, снимаются (источник снова один), документы уходят сразу — у
        слота, чей шлюз уже на новом записанном адресе, текст тот же, и ему ничего не едет."""
        _srvep.reset(self)
        self.p.slots.channel_touch()

    # ── время ───────────────────────────────────────────────────────────────
    def now_iso(self) -> Moment:
        return self.clock.moment()

    def age(self, iso: str) -> float:
        """Секунд от момента хранения до «сейчас» по абсолютному времени; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(iso).timestamp()

    def armer(self, k: str, value: str) -> Callable[[], None]:
        """Отложенная отметка «тревога сказана» — её ставит рассылка по факту доставки."""
        def mark() -> None:
            self.store.put(k, value)
        return mark

    # ── сессия и карточка ───────────────────────────────────────────────────
    def session_opened(self, slot_id: int, agent: str, proto: int, caps: Iterable[str] = ()) -> None:
        _session.opened(self, slot_id, agent, proto, caps)

    def seen_touch(self, slot_ids: Iterable[int]) -> None:
        _session.seen_touch(self, slot_ids)

    def session_closed(self, slot_id: int) -> None:
        _session.closed(self, slot_id)

    def agent_caps(self, slot_id: int) -> list[str]:
        return _session.agent_caps(self, slot_id)

    def agent_outdated(self, slot_id: int) -> bool:
        return _session.agent_outdated(self, slot_id)

    def sessions_reset(self) -> None:
        _session.sessions_reset(self)

    def note_error(self, slot_id: int, reason: str) -> None:
        _session.note_error(self, slot_id, reason)

    def session(self, slot_id: int) -> Rec:
        return _session.session(self, slot_id)

    def card(self, gw: Gw, handshake_age: int | None) -> Rec:
        return _card.card(self, gw, handshake_age)

    def claim_in(self, slot_id: int, token: str) -> None:
        _card.claim_in(self, slot_id, token)

    # ── снимок и сверка ─────────────────────────────────────────────────────
    def snapshot_in(self, slot_id: int, patch: Rec, rev: int, full: bool) -> bool:
        return _snapshot.snapshot_in(self, slot_id, patch, rev, full)

    def snapshot(self, slot_id: int) -> Rec:
        return _snapshot.snapshot(self, slot_id)

    def snapshot_age(self, slot_id: int) -> int | None:
        return _snapshot.snapshot_age(self, slot_id)

    def forget(self, slot_id: int) -> None:
        _snapshot.forget(self, slot_id)

    def drift_items(self, gw: Gw, cut: bool = True) -> list[tuple[str, str, str, str]]:
        return _drift.drift_items(self, gw, cut)

    def issued_env(self, gw: Gw) -> dict[str, str]:
        return _drift.issued_env(self, gw)

    # ── ответы шлюза на доставку ────────────────────────────────────────────
    def hello_ack_in(self, name: str, slot_id: int, digest: str) -> None:
        _acks.hello_ack_in(self, name, slot_id, digest)

    # ── сервисы соседних сетей ──────────────────────────────────────────────
    def services_in(self, slot_id: int, items: Any) -> bool:
        return _svc.services_in(self, slot_id, items)

    def services(self, slot_id: int) -> list[Rec]:
        return _svc.services(self, slot_id)

    def seen_recent(self, slot_id: int, within_s: int) -> bool:
        return _svc.seen_recent(self, slot_id, within_s)

    def peer_services_for(self, gw: Gw, allowed: list[str] | None = None) -> tuple[str, list[Rec]]:
        return _svc.peer_services_for(self, gw, allowed)

    def peer_services_ack_in(self, slot_id: int, body: Rec) -> None:
        _svc.peer_ack_in(self, slot_id, body)

    def peer_services_ack(self, slot_id: int) -> Rec:
        return _svc.peer_ack(self, slot_id)

    def peer_services_hello_ack(self, slot_id: int, digest: str) -> None:
        _svc.peer_hello_ack(self, slot_id, digest)

    def services_card(self, gw: Gw) -> Rec:
        return _svc.card(self, gw)

    # ── свои списки ─────────────────────────────────────────────────────────
    def own_hello_in(self, slot_id: int, capable: bool) -> None:
        _own.hello_in(self, slot_id, capable)

    def own_canon(self) -> Rec:
        return _own.canon(self)

    def own_upto(self, slot_id: int) -> list[Any]:
        return _own.upto(self, slot_id)

    def own_in(self, slot_id: int, run: str, events: Iterable[Any]) -> bool:
        return _own.own_in(self, slot_id, run, events)

    def own_for(self, gw: Gw) -> tuple[str, Rec]:
        return _own.own_for(self, gw)

    def own_ack_in(self, slot_id: int, body: Rec) -> None:
        _own.ack_in(self, slot_id, body)

    def own_hello_ack(self, slot_id: int, digest: str) -> None:
        _own.hello_ack(self, slot_id, digest)

    def own_ack(self, slot_id: int) -> Rec:
        return _own.ack(self, slot_id)

    def own_card(self, gw: Gw) -> Rec:
        return _own.card(self, gw)

    # ── фиды локальной сети ─────────────────────────────────────────────────
    def feeds_digest(self) -> str:
        return _feeds.digest(self)

    def feeds_update(self, force: bool = False) -> bool:
        return _feeds.update(self, force)

    def feeds_checked(self) -> str:
        return _feeds.checked(self)

    def lists_ack_in(self, slot_id: int, body: Rec) -> None:
        _feeds.lists_ack_in(self, slot_id, body)

    def lists(self, slot_id: int) -> Rec:
        return _feeds.lists(self, slot_id)

    # ── копия настроек шлюза ────────────────────────────────────────────────
    def keep(self, slot_id: int) -> Rec:
        return _keep.get(self, slot_id)

    def keep_save(self, slot_id: int, block: Rec) -> None:
        _keep.save(self, slot_id, block)

    def keep_same_device(self, slot_id: int, dev_pub: str) -> bool:
        return _keep.same_device(self, slot_id, dev_pub)

    def keep_device_moved(self, slot_id: int, old_pub: str, new_pub: str) -> None:
        _keep.device_moved(self, slot_id, old_pub, new_pub)

    def keep_hello(self, slot_id: int, keep_hash: str, keep_new: bool, keep_fresh: bool) -> tuple[str, Rec]:
        return _keep.hello(self, slot_id, keep_hash, keep_new, keep_fresh)

    def keep_in(self, slot_id: int, body: Rec) -> str:
        return _keep.keep_in(self, slot_id, body)

    def keep_card(self, slot_id: int, agent_caps: Iterable[str] | None = None, online: bool = False) -> Rec:
        return _keep.card(self, slot_id, agent_caps, online)

    # ── договор ─────────────────────────────────────────────────────────────
    def channel(self, slot: SlotId) -> ChannelState:
        """Канал конфигурации слота в типах договора — из тех же записей, что читает
        карточка: сессия, возможности, возраст снимка, бот шлюза из снимка, ответ на
        документ, причина последнего обрыва с моментом. Значения длиннее полей
        договора обрезаются: записи пишет прежний слой, и он их не мерил."""
        if self.p.slots.gateway(int(slot)) is None:
            raise ApiError("failed", {"why": NO_SLOT})
        sess = self.p.hooks.session(slot)
        snap = self.p.hooks.snapshot(slot)
        bot = gwsnapshot.bot_of(snap)                     # снимок любой формы канала
        adapters = ([Adapter(p="telegram", handle=str(bot.get("username") or "")[:64],
                             name=str(bot.get("name") or "")[:64])] if bot and bot.get("username") else [])
        got = self.cfg.ack(slot)
        ack = None
        if got:
            ack = CfgAck(gen=_int(got.get("gen")), digest=str(got.get("hash") or "")[:64],
                         applied=[str(s)[:32] for s in got.get("applied") or []],
                         wait=[str(s)[:32] for s in got.get("wait") or {}],
                         declined=[str(s)[:32] for s in got.get("declined") or {}],
                         failed=[Failed(section=str(s)[:32], why=str(w)[:200])
                                 for s, w in (got.get("failed") or {}).items()],
                         retry=bool(got.get("retry")))
        error = self.store.get(key(ERROR, slot)) or ""
        return ChannelState(since=Moment(str(sess["since"])) if sess.get("since") else None,
                            agent=str(sess.get("agent") or "")[:24], proto=_int(sess.get("proto")),
                            caps=[x[:16] for x in self.agent_caps(slot)], snapshot_age=self.snapshot_age(slot),
                            adapters=adapters, ack=ack, error=error[:240] or None)

    def smb_tunnel_put(self, on: bool) -> bool:
        """Резолвер администратора — служба хоста основы: гостю отказ до тела.
        Отказ записи настроек — той же причиной, что отказ тела без своей
        (`smb` со словами отказа): тумблер не переставлен, записи не тронуты."""
        host_only(self.p.site.guest())
        try:
            return self.smb.put(on)
        except ServiceError as e:
            data: dict[str, object] = dict(getattr(e, "data", None) or {})
            raise ApiError("failed", {"why": str(getattr(e, "why", "") or SMB), "detail": str(e), **data}) from None
        except self.p.site.settings_error as e:
            raise ApiError("failed", {"why": SMB, "detail": str(e)}) from None


def _int(raw: object) -> int:
    """Неотрицательное целое из записи прежнего слоя; не число — 0."""
    try:
        return max(0, int(str(raw or 0)))
    except ValueError:
        return 0
