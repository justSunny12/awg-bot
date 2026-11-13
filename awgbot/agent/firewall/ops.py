"""ops.py — исполнение договора модуля firewall: фильтр входа хоста.

Что должно стоять в таблице, решает сборка спецификации (`spec/`) по фактам
порта `Sources` и настройкам; ставит таблицу служба хоста — одной функцией
постановки (`_put`), которая заодно закрывает запись пробы, если застала её
конец. Политика пробы — `_trial`. Настройки установки модулю закрыты: их
читает и пишет порт прежнего слоя.

Без фильтра устройства администратора в таблицу не идут: набор «вход из
туннеля» нужен только фильтру, а форма без него — NAT пользователей и то, что
закрыто и так.

Гостевой экземпляр файерволом хоста не управляет: его сборка этот модуль не
собирает.
"""
from __future__ import annotations

import contextlib
import secrets

from datetime import timedelta
from typing import Callable, ContextManager, Final, Mapping, Sequence

from awgbot.agent.firewall import _put, _tell, _trial
from awgbot.agent.firewall._ports import Around, Conf, Core, Host, Ports, Refused, Settings
from awgbot.agent.firewall.model import (ABSENT, ADMIN_SET, ENTRY, LAST_ADDRESS, NO_ADDRESS, Added, By, Channel,
                                         Entries, FwState, HostRefusal, Off, OpenPorts, Preview, Removed, RolledBack,
                                         Synced, Trial, TrialEnd)
from awgbot.agent.firewall.spec import build
from awgbot.agent.firewall.spec.sources import Facts, Sources
from awgbot.agent.firewall.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.common.nets import classify
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Moment, Port

__all__ = ["Around", "Conf", "Core", "Firewall", "Host", "Ports", "Refused", "Settings", "call_actor"]

DUE_SLACK_S: Final = 2                                   # будильник такта — через столько после срока пробы

_CHANNELS: Final[Mapping[str, Channel]] = {"telegram": "chat", "cli": "terminal", "apikey": "api"}




def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


class _NoAdmin:
    """Те же факты без устройств администратора — для формы без фильтра."""

    def __init__(self, src: Sources) -> None:
        self._src: Final = src

    def facts(self) -> Facts:
        return self._src.facts()

    def admin_addrs(self) -> Sequence[str]:
        return ()

    def transit_links(self) -> Sequence[str]:
        return self._src.transit_links()

    def channel_extra(self) -> Sequence[int]:
        return self._src.channel_extra()

    def held_hosts(self) -> Mapping[str, Sequence[str]]:
        return self._src.held_hosts()


class _Alone:
    """Действия без соседей (сборка их не назвала)."""

    def own(self) -> ContextManager[object]:
        return contextlib.nullcontext()

    def admin_ips(self) -> None:
        return None

    def filter_moved(self) -> None:
        return None


class Firewall:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports,
                 actor: Callable[[], str | None] = call_actor) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self._actor: Final = actor
        self.token: Final = secrets.token_hex(4)         # экземпляр модуля: чья аренда итога на время доставки
        self._around: Final[Around] = ports.around if ports.around is not None else _Alone()
        # итоги проб, снятых выключением фильтра, которые такт ещё не выпустил: выключивший получил итог
        # в ответе (запись закрыта сказанным), а слово в чат — за тактом. Память процесса, как и прежде:
        # после перезапуска такой итог не повторяется
        self._off: Final[list[TrialEnd]] = []

    # ── общее ────────────────────────────────────────────────────────────────
    def refusal(self, e: Refused) -> ApiError:
        """Отказ службы хоста — отказом модуля: она не ответила или не приняла просьбу."""
        return ApiError("unavailable", {"via": "core", "op": e.op, "code": e.code, "why": e.why, "detail": e.detail})

    @staticmethod
    def _refused(e: Refused) -> HostRefusal:
        return HostRefusal(op=e.op[:32], code=e.code[:32], why=e.why[:64], detail=e.detail[:1000])

    def by(self, user: str = "") -> By:
        """Кто действует: канал — по актору вызова; имя — только с терминала и только для слов итога.
        Актор не назван или не из известных — терминал: от канала зависит, сузится ли список сразу
        или пробой, и безопасная ветка — проба."""
        kind = (self._actor() or "").partition(":")[0]
        channel = _CHANNELS.get(kind, "terminal")
        return By(channel=channel, user=user[:32] if channel == "terminal" else "")

    def spec(self, allow: Sequence[str] | None = None, filter: bool | None = None) -> build.Spec:
        """Спецификация по фактам и настройкам; `allow` и `filter` — вместо настроек."""
        on = self.p.settings.enabled() if filter is None else bool(filter)
        src: Sources = self.p.sources if on else _NoAdmin(self.p.sources)
        if self.p.resolve is None:
            return build.build(src, allow, filter)
        return build.build(src, allow, filter, self.p.resolve)

    @staticmethod
    def _checked(entries: Sequence[str]) -> list[str]:
        """Записи списка по форме, без повторов, в порядке ввода."""
        out: list[str] = []
        for raw in entries:
            try:
                classify(raw)
            except ValueError as e:
                raise failed(ENTRY, entry=str(raw), detail=str(e)) from None
            if raw not in out:
                out.append(str(raw))
        return out

    # ── чтение ──────────────────────────────────────────────────────────────
    def state(self) -> FwState:
        spec = self.spec()
        host = spec.host
        try:
            st = self.p.core.host_state()
            live = self.p.core.host_set(ADMIN_SET) if st.table else None
        except Refused as e:
            raise self.refusal(e) from None
        return FwState(enabled=self.p.settings.enabled(), present=bool(st.table), in_file=self.p.host.in_file(host),
                       allow=self.p.settings.allow(), allow4=list(host.ssh_allow4), allow6=list(host.ssh_allow6),
                       unresolved=list(spec.unresolved), held=list(spec.held), ssh_port=Port(int(host.ssh_port)),
                       admin_addrs=[Addr4(a) for a in host.tunnel_admin4], nat=bool(st.nat),
                       trial_left_s=max(0, int(st.try_left)), ufw=self.p.host.ufw(), firewalld=self.p.host.firewalld(),
                       tunnel_nets4=[str(n) for n in host.tunnel_nets4], udp_ports=list(host.udp_ports),
                       open_tcp=list(host.open_tcp), open_udp=list(host.open_udp),
                       # без фильтра таблица их не держит, а знать, кому из туннеля откроется вход, нужно и тогда
                       admins=[Addr4(a) for a in build.admin4(self.p.sources.admin_addrs())],
                       admins_live=None if live is None or not live.present else sorted({str(x) for x in live.elems}))

    def preview(self, allow: Entries | None = None, filter: bool | None = None) -> Preview:
        spec = self.spec(None if allow is None else self._checked(allow), filter)
        host = spec.host
        return Preview(allow4=list(host.ssh_allow4), allow6=list(host.ssh_allow6), unresolved=list(spec.unresolved),
                       filter=bool(host.filter), table=self.p.host.table(host), ssh_port=Port(int(host.ssh_port)),
                       admin_addrs=[Addr4(a) for a in host.tunnel_admin4],
                       tunnel_nets4=[str(n) for n in host.tunnel_nets4], udp_ports=list(host.udp_ports))

    def trial(self) -> Trial | None:
        with self.store.snapshot():
            rec = _trial.live(self)
        return None if rec is None else _trial.trial_of(self, rec)

    def last(self) -> TrialEnd | None:
        with self.store.snapshot():
            done = self.store.last()
        return None if done is None else _trial.end_of(done)

    def enabled(self) -> bool:
        return self.p.settings.enabled()

    def due(self) -> Moment | None:
        with self.store.snapshot():
            rec = _trial.live(self)
        if rec is None:
            return None
        until = self.clock.parse(_trial.trial_of(self, rec).until)
        return self.clock.moment(until + timedelta(seconds=DUE_SLACK_S))

    # ── действия ────────────────────────────────────────────────────────────
    def sync(self) -> Synced:
        host = self.spec().host
        if not _put.put_or_refuse(self, host).changed:
            return "ok"
        return "applied" if host.filter else "nat"

    def enable(self) -> None:
        settings = self.p.settings
        if not settings.allow():
            raise failed(NO_ADDRESS)
        settings.put(enabled=True)
        try:
            _put.put(self, self.spec().host)
        except Refused as e:
            settings.put(enabled=False)                  # таблица не встала — и настройки этого не говорят
            raise self.refusal(e) from None
        self._around.filter_moved()

    def disable(self, user: str = "") -> Off:
        # шла проба — она снята первой: выключают то, что пробовали
        ended = _trial.cancel(self, self.by(user))
        refused: HostRefusal | None = None
        try:
            _put.put(self, self.spec(filter=False).host)   # NAT пользователей таблица держит дальше
        except Refused as e:
            refused = self._refused(e)
        # настройка — и при отказе постановки: фильтр выключен по решению человека, форму
        # без фильтра доставит сверка
        self.p.settings.put(enabled=False)
        if ended is not None:
            self._off.append(ended)                      # её итог в чат выпустит ближайший такт
        self._around.filter_moved()
        return Off(trial=ended, refused=refused)

    def allow_add(self, entries: Entries) -> Added:
        settings = self.p.settings
        cur = settings.allow()
        new = [e for e in self._checked(entries) if e not in cur]
        if new:
            settings.put(allow=cur + new)
        refused: HostRefusal | None = None
        if settings.enabled():
            # и когда добавлять нечего: повтор после отказа службы хоста доставляет таблицу
            try:
                _put.put(self, self.spec().host)
            except Refused as e:
                refused = self._refused(e)
        self._around.admin_ips()                         # и при отказе постановки: список в настройках уже новый
        return Added(entries=new, refused=refused)

    def open_ports_put(self, tcp: OpenPorts, udp: OpenPorts) -> None:
        # как названы: числа вне портов и повторы таблица отбросит сама, в настройках они остаются
        self.p.settings.put(open_tcp=[int(p) for p in tcp], open_udp=[int(p) for p in udp])

    def allow_remove(self, entries: Entries, seconds: int | None = None, user: str = "") -> Removed:
        settings = self.p.settings
        cur = settings.allow()
        gone = [e for e in entries if e in cur]
        if not gone:
            raise failed(ABSENT)
        rest = [e for e in cur if e not in gone]
        on = settings.enabled()
        if on and not rest:
            raise failed(LAST_ADDRESS)                   # пустой список открыл бы вход всем
        by = self.by(user)
        if on and by.channel != "chat":
            # кроме этого входа другого у вызывающего может не быть: сужение — пробой
            term = int(seconds) if seconds is not None else int(self.p.conf().trial_seconds)
            return Removed(allow=rest, trial=_trial.start(self, rest, term, by))
        settings.put(allow=rest)
        if on:
            _put.put_or_refuse(self, self.spec().host)
        self._around.admin_ips()
        return Removed(allow=rest, trial=None)

    def trial_start(self, allow: Entries, seconds: int, user: str = "") -> Trial:
        return _trial.start(self, self._checked(allow), int(seconds), self.by(user))

    def trial_attach(self, trial: int, msg: int) -> bool:
        return _trial.attach(self, trial, msg)

    def confirm(self, trial: int = 0) -> TrialEnd:
        with self._around.own():
            end = _trial.confirm(self, trial)
        if end.outcome == _trial.CONFIRMED:
            self._around.filter_moved()
        return end

    def rollback(self, trial: int = 0, user: str = "") -> RolledBack:
        return _trial.rollback(self, trial, self.by(user))

    # ── для модулей агента ──────────────────────────────────────────────────
    def tick(self) -> list[TrialEnd]:
        return _tell.tick(self)

    def told(self, trial: int) -> bool:
        return _tell.told(self, trial)

    # ── прежнему слою в процессе (в договор не входит, на провод не идёт) ─────
    def off_pending(self) -> TrialEnd | None:
        """Первый итог пробы, снятой выключением фильтра, который такт ещё не выпустил."""
        return self._off[0] if self._off else None

    def off_told(self, end: TrialEnd) -> None:
        """Итог выпущен — такт его больше не отдаёт."""
        self._off[:] = [o for o in self._off if o is not end]

    def legacy_gate_retire(self) -> bool:
        # только когда новая таблица уже держит вход: иначе снятие открыло бы вход из туннеля всем
        if not self.p.settings.enabled():
            return False
        with self.store.snapshot():
            if self.store.gate_retired():
                return False
        try:
            removed = self.p.host.gate_retire()
        except Refused as e:
            raise self.refusal(e) from None
        with self.store.tx():
            self.store.gate_retired_put()
        return removed
