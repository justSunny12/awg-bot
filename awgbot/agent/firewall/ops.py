"""ops.py — исполнение договора модуля firewall на сервере: таблица файервола хоста и фильтр входа.

Что должно стоять в таблице, решает сборка спецификации (`spec/`) по фактам соседей и настройкам; ставит
таблицу служба хоста — одной функцией постановки (`put.py`), которая заодно закрывает запись пробы, если
застала её конец. Политика пробы — `trial/`. Постоянное правило входа по SSH из туннеля держит любая форма
таблицы, поэтому правка списка ставит таблицу и при выключенном фильтре, если список изменился: туннельный
адрес списка действует при любом положении фильтра.

Соседи после действий: список входа сменился — документ шлюзам сразу (`slots.channel_touch`), фильтр
включён или выключен — ещё и записи «SMB в туннеле» за ним (`slots.smb_sync`); отказ соседа действие не
отменяет (строка журнала, сосед досведёт своим тактом).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.firewall import put as fw_put
from awgbot.agent.firewall._core import Core, facts_refusal, failed
from awgbot.agent.firewall.api import FactsUnknown
from awgbot.agent.firewall.model import (ABSENT, ENTRY, LAST_ADDRESS, NO_ADDRESS, PORT, TRIAL_DEFAULT, Added, By,
                                         Entries, Filter, HostTable, Off, OsUser, Plan, Relay, Removed, Resolved,
                                         Rivals,
                                         Synced, Trial, TrialEnd, TrialId, TrialSeconds)
from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec.build import ports
from awgbot.agent.firewall.trial import end as trial_end
from awgbot.agent.firewall.trial import record
from awgbot.agent.firewall.trial import start as trial_start
from awgbot.agent.firewall.trial import tick as trial_tick
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Timer
from awgbot.core.fw.model import HostPut, HostSpec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Net4, Port, Seconds

log = logging.getLogger("awgbot.agent.firewall")

TRIAL_JOB: Final = "firewall.trial"
ADMIN_SET: Final = "tunnel_admin4"                     # набор устройств администратора в таблице хоста


def checked(entries: list[str]) -> list[str]:
    """Записи списка по форме, без повторов, в порядке ввода; запись не по форме — отказ с её родом."""
    out: list[str] = []
    for raw in entries:
        got = spec_allow.shape(raw)
        if got is not None:
            raise failed(ENTRY, entry=str(raw), shape=got)
        if str(raw) not in out:
            out.append(str(raw))
    return out


class Firewall:
    def __init__(self, core: Core, *, timer: Timer) -> None:
        self._core: Final = core
        self._timer: Final = timer

    # ── общее ────────────────────────────────────────────────────────────────
    def _spec(self, allow: list[str] | None = None, filter: bool | None = None) -> HostSpec:
        try:
            return self._core.spec(allow, filter).host
        except FactsUnknown as e:
            raise facts_refusal(e) from None

    def _put(self, allow: list[str] | None = None, filter: bool | None = None) -> HostPut:
        return fw_put.put(self._core, self._spec(allow, filter))

    def _touch(self, *, moved: bool) -> None:
        slots = self._core.slots
        try:
            slots.channel_touch()
        except (ApiError, HostRefused) as e:
            log.warning("файервол: документ шлюзам после правки входа не доставлен: %s", e)
        if moved:
            try:
                slots.smb_sync()
            except (ApiError, HostRefused) as e:
                log.warning("файервол: «SMB в туннеле» за фильтром не подтянуто: %s", e)

    # ── Inbound: чтение ──────────────────────────────────────────────────────
    def filter(self) -> Filter:
        c = self._core
        return Filter(enabled=c.enabled(), allow=c.allow(), ssh_port=Port(c.ssh_port()),
                      open_tcp=list(ports(c.open_tcp())), open_udp=list(ports(c.open_udp())))

    def enabled(self) -> bool:
        return self._core.enabled()

    def resolved(self) -> Resolved:
        a = self._core.allowed()
        return Resolved(allow4=list(a.v4), allow6=list(a.v6), tunnel4=list(a.tunnel4), unresolved=list(a.bad),
                        held=list(a.held), open_to_all=self._core.enabled() and not a.v4 and not a.v6)

    def rivals(self) -> Rivals:
        try:
            got = self._core.host.rivals()
        except HostRefused as e:
            log.info("файервол: вторые владельцы правил не узнаны: %s", e)
            return Rivals(ufw=None, firewalld=None)      # не узнать — не «их нет» и не отказ чтения
        return Rivals(ufw=got.ufw, firewalld=got.firewalld)

    # ── Inbound: действия ────────────────────────────────────────────────────
    def enable(self) -> None:
        c = self._core
        if not c.allow():
            raise failed(NO_ADDRESS)
        c.put(enabled=True)
        try:
            self._put()
        except BaseException:
            c.put(enabled=False)                         # таблица не встала — и настройки этого не говорят
            raise
        self._touch(moved=True)

    def disable(self, user: OsUser = "") -> Off:
        c = self._core
        ended = trial_end.cancel(c, c.by(user))          # шла проба — она снята первой: выключают то, что пробовали
        applied = True
        try:
            self._put(filter=False)                      # NAT и правило входа из туннеля таблица держит дальше
        except (HostRefused, ApiError) as e:
            log.warning("файервол: таблица без фильтра не поставлена (доставит сверка): %s", e)
            applied = False
        # настройка — и при отказе постановки: фильтр выключен по решению человека
        c.put(enabled=False)
        self._touch(moved=True)
        return Off(trial=ended, applied=applied)

    def allow_add(self, entries: Entries) -> Added:
        c = self._core
        cur = c.allow()
        new = [e for e in checked(list(entries)) if e not in cur]
        if new:
            c.put(allow=cur + new)
        applied = True
        if c.enabled() or new:
            # и когда добавлять нечего (фильтр включён): повтор после отказа службы хоста доставляет таблицу
            try:
                self._put()
            except (HostRefused, ApiError) as e:
                log.warning("файервол: таблица по новому списку не поставлена (доставит сверка): %s", e)
                applied = False
        if new:
            self._touch(moved=False)                     # и при отказе постановки: список в настройках уже новый
        return Added(entries=c.allow(), applied=applied)

    def allow_remove(self, entries: Entries, seconds: TrialSeconds | None = None, user: OsUser = "") -> Removed:
        c = self._core
        cur = c.allow()
        gone = [e for e in entries if e in cur]
        if not gone:
            raise failed(ABSENT)
        rest = [e for e in cur if e not in gone]
        on = c.enabled()
        if on and not rest:
            raise failed(LAST_ADDRESS)                   # пустой список открыл бы вход всем
        by = c.by(user)
        if on and by.channel != "chat":
            # кроме этого входа другого у вызывающего может не быть: сужение — пробой
            term = int(seconds) if seconds is not None else TRIAL_DEFAULT
            trial = self._start(rest, term, by)
            return Removed(allow=rest, trial=trial)
        c.put(allow=rest)
        if on:
            self._put()
        else:
            # фильтр выключен: таблица несёт только записи из туннеля; не встала — доставит сверка, отказа человеку
            # нет (запись из настроек уже убрана, повтор ответил бы «такой нет»)
            try:
                self._put()
            except (HostRefused, ApiError) as e:
                log.warning("файервол: таблица по новому списку не поставлена (доставит сверка): %s", e)
        self._touch(moved=False)
        return Removed(allow=rest, trial=None)

    def ssh_port_put(self, port: Port) -> Port:
        if not 1 <= int(port) <= 65535:
            raise failed(PORT, port=int(port))
        c = self._core
        old = Port(c.ssh_port())
        if int(port) == int(old):
            return old
        c.put(ssh_port=int(port))
        try:
            self._put()
        except BaseException:
            if not self._sshd_on(int(port)):
                c.put(ssh_port=int(old))                 # шаг вперёд не встал — ничего не изменилось
            raise
        return old

    def _sshd_on(self, port: int) -> bool:
        """sshd на этом порту на самом деле: слушает его, а не узнать — его уже держит правило входа из туннеля
        принятой таблицы (sshd слушал его при постановке). Тогда порт таблицы — его порт, и настройка остаётся им и
        при отказе постановки: возврат после отказа sshd не может «не встать» (таблицу доведёт сверка)."""
        c = self._core
        try:
            got = c.sshd.get().listening()
            if got is not None:
                return port in {int(p) for p in got}
            accepted = c.host.accepted()
        except (HostRefused, ApiError) as e:
            log.info("файервол: порт sshd не узнан: %s", e)
            return False
        return accepted is not None and port in {int(p) for p in accepted.tunnel_ssh_ports}

    # ── Table: чтение ────────────────────────────────────────────────────────
    def table(self) -> HostTable:
        c = self._core
        spec = self._spec()
        st = c.host.state()
        accepted = c.host.accepted()
        live: list[Addr4] | None = None
        if st.table:
            got = c.host.set_live(ADMIN_SET)
            live = sorted({Addr4(str(x)) for x in got.elems}) if got.present else None
        return HostTable(present=bool(st.table), current=accepted == spec, in_file=bool(st.in_file), nat=bool(st.nat),
                         trial_left=Seconds(max(0, int(st.try_left))), try_over=bool(st.try_over),
                         admins=list(spec.tunnel_admin4), admins_live=live, tunnel4=list(spec.tunnel_ssh4),
                         tunnel_ports=list(spec.tunnel_ssh_ports or (spec.ssh_port,)),
                         tunnel_nets4=[Net4(str(n)) for n in spec.tunnel_nets4], udp_ports=list(spec.udp_ports))

    def preview(self, allow: Entries | None = None, filter: bool | None = None) -> Plan:
        c = self._core
        try:
            built = c.spec(None if allow is None else checked(list(allow)), filter)
        except FactsUnknown as e:
            raise facts_refusal(e) from None
        host, a = built.host, built.allowed
        resolved = Resolved(allow4=list(a.v4), allow6=list(a.v6), tunnel4=list(a.tunnel4), unresolved=list(a.bad),
                            held=list(a.held), open_to_all=bool(host.filter) and not a.v4 and not a.v6)
        return Plan(filter=bool(host.filter), resolved=resolved, ssh_port=Port(int(host.ssh_port)),
                    admins=list(host.tunnel_admin4), tunnel_ports=list(host.tunnel_ssh_ports or (host.ssh_port,)),
                    tunnel_nets4=[Net4(str(n)) for n in host.tunnel_nets4], udp_ports=list(host.udp_ports),
                    table=c.host.render(host))

    def trial(self) -> Trial | None:
        with self._core.store.snapshot():
            rec = record.live(self._core)
        return None if rec is None else record.trial_of(rec)

    def last(self) -> TrialEnd | None:
        with self._core.store.snapshot():
            done = self._core.store.last()
        return None if done is None else record.end_of(done)

    def relay(self) -> Relay:
        got = self._core.host.relay()
        return Relay(present=bool(got.present), packets=max(0, int(got.packets)))

    # ── Table: действия ──────────────────────────────────────────────────────
    def sync(self) -> Synced:
        spec = self._spec()
        if not fw_put.put(self._core, spec).changed:
            return "ok"
        return "applied" if spec.filter else "nat"

    def open_ports_put(self, tcp: list[Port], udp: list[Port]) -> Synced:
        # как названы: числа вне портов и повторы таблица отбросит сама, в настройках они остаются
        self._core.put(open_tcp=[int(p) for p in tcp], open_udp=[int(p) for p in udp])
        return self.sync()

    def trial_start(self, allow: Entries, seconds: TrialSeconds, user: OsUser = "") -> Trial:
        return self._start(checked(list(allow)), int(seconds), self._core.by(user))

    def _start(self, allow: list[str], seconds: int, by: By) -> Trial:
        try:
            got = trial_start.start(self._core, allow, seconds, by)
        except FactsUnknown as e:
            raise facts_refusal(e) from None
        self._timer.after(TRIAL_JOB, int(seconds) + trial_tick.DUE_SLACK_S)
        return got

    def confirm(self, trial: TrialId) -> TrialEnd:
        try:
            end = trial_end.confirm(self._core, int(trial))
        except FactsUnknown as e:
            raise facts_refusal(e) from None
        if end.outcome == record.CONFIRMED:
            self._touch(moved=True)
        return end

    def rollback(self, trial: TrialId, user: OsUser = "") -> TrialEnd:
        return trial_end.rollback(self._core, int(trial), self._core.by(user))


__all__ = ["Firewall", "TRIAL_JOB", "checked"]
