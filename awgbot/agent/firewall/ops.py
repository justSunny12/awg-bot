"""ops.py — исполнение договора модуля firewall на сервере: таблица файервола хоста и фильтр входа.

Что должно стоять в таблице, решает сборка спецификации (`spec/`) по фактам соседей и настройкам; ставит
таблицу служба хоста (`fw.host_put`). Постоянное правило входа по SSH из туннеля держит любая форма
таблицы, поэтому правка списка ставит таблицу и при выключенном фильтре, если список изменился: туннельный
адрес списка действует при любом положении фильтра.

Соседи после действий: список входа сменился — документ шлюзам сразу (`slots.channel_touch`), фильтр
включён или выключен — ещё и записи «SMB в туннеле» за ним (`slots.smb_sync`); отказ соседа действие не
отменяет (строка журнала, сосед досведёт своим тактом).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.firewall._core import Core, failed
from awgbot.agent.firewall.model import (ABSENT, ENTRY, LAST_ADDRESS, NO_ADDRESS, PORT, PORT_DRIFT, Added, Entries,
                                         Filter, HostTable, Off, Removed, Resolved, Rivals, Synced)
from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec.build import ports
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw.model import HostPut, HostSpec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Net4, Port

log = logging.getLogger("awgbot.agent.firewall")

ADMIN_SET: Final = "tunnel_admin4"                     # набор устройств администратора в таблице хоста


def checked(entries: list[str]) -> list[str]:
    """Записи списка по форме, без повторов, в порядке ввода; запись не по форме — отказ с её родом."""
    out: list[str] = []
    for raw in entries:
        got = spec_allow.shape(raw)
        if got is None and ":" in str(raw):
            got = "ipv6"                                 # IPv6 к SSH не пускается никто: запись по форме, но не принята
        if got is not None:
            raise failed(ENTRY, entry=raw, shape=got)
        if str(raw) not in out:
            out.append(str(raw))
    return out


class Firewall:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    # ── общее ────────────────────────────────────────────────────────────────
    def _spec(self, allow: list[str] | None = None, filter: bool | None = None) -> HostSpec:
        return self._core.spec(allow, filter).host

    def _put(self, allow: list[str] | None = None, filter: bool | None = None) -> HostPut:
        return self._core.host.put(self._spec(allow, filter))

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
        return Resolved(allow4=list(a.v4), tunnel4=list(a.tunnel4), unresolved=list(a.bad),
                        held=list(a.held), open_to_all=self._core.enabled() and not a.v4)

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
        listening = self._sshd_matches()
        # одна сборка на действие: та же таблица проверена и ставится, порты sshd прочитаны один раз
        spec = self._core.spec(None, True, listening=listening).host
        c.put(enabled=True)
        try:
            self._core.host.put(spec)
        except BaseException:
            c.put(enabled=False)                         # таблица не встала — и настройки этого не говорят
            raise
        self._touch(moved=True)

    def _sshd_matches(self) -> list[Port]:
        """Фильтр пускает снаружи только на порт таблицы: sshd на другом порту — включение заперло бы вход. Порт sshd
        не узнан — не включать: «не узнать» — не «расхождения нет». sshd не запущен — запирать нечего."""
        sshd = self._core.sshd.get()
        if sshd.changing():
            raise ApiError("busy", {"why": "job", "kind": "sshdport"})
        got = sshd.listening()
        if got is None:
            raise ApiError("unavailable", {"why": "sshd"})
        ports = sorted({int(p) for p in got})
        table = self._core.ssh_port()
        if ports and table not in ports:
            raise failed(PORT_DRIFT, table=table, listening=ports)
        return [Port(p) for p in ports]

    def disable(self) -> Off:
        c = self._core
        # сначала настройка: не записалась — отказ, и фильтр стоит, как говорит экран. Записалась — выключен по решению
        # человека и при отказе постановки
        c.put(enabled=False)
        applied = True
        try:
            self._put(filter=False)                      # NAT и правило входа из туннеля таблица держит дальше
        except (HostRefused, ApiError) as e:
            log.warning("файервол: таблица без фильтра не поставлена (доставит сверка): %s", e)
            applied = False
        self._touch(moved=True)
        return Off(applied=applied)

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

    def allow_remove(self, entries: Entries) -> Removed:
        c = self._core
        cur = c.allow()
        gone = [e for e in entries if e in cur]
        if not gone:
            raise failed(ABSENT)
        rest = [e for e in cur if e not in gone]
        spec: HostSpec | None = None
        if c.enabled():
            if not rest:
                raise failed(LAST_ADDRESS)               # пустой список открыл бы вход всем
            # таблица по оставшемуся списку — до записи: имя без адресов (не разрешалось ни разу) адресом не
            # считается, и список из одних таких имён открыл бы вход всем. Факты не узнать — отказ, ничего не записано.
            # Проверенная таблица и ставится: одна сборка на действие
            spec = self._spec(rest)
            if spec.ssh_open:
                raise failed(LAST_ADDRESS)
        c.put(allow=rest)
        applied = True
        try:
            self._core.host.put(spec if spec is not None else self._spec())
        except (HostRefused, ApiError) as e:
            # не встала — доставит сверка, отказа человеку нет (запись из настроек уже убрана, повтор ответил бы
            # «такой нет»)
            log.warning("файервол: таблица по новому списку не поставлена (доставит сверка): %s", e)
            applied = False
        self._touch(moved=False)
        return Removed(allow=rest, applied=applied)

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
                         admins=list(spec.tunnel_admin4), admins_live=live, tunnel4=list(spec.tunnel_ssh4),
                         tunnel_ports=list(spec.tunnel_ssh_ports or (spec.ssh_port,)),
                         tunnel_nets4=[Net4(str(n)) for n in spec.tunnel_nets4], udp_ports=list(spec.udp_ports))

    # ── Table: действия ──────────────────────────────────────────────────────
    def sync(self) -> Synced:
        spec = self._spec()
        if not self._core.host.put(spec).changed:
            return "ok"
        return "applied" if spec.filter else "nat"

    def ssh_port_put(self, port: Port, settled: bool = False) -> Port:
        if not 1 <= int(port) <= 65535:
            raise failed(PORT, port=int(port))
        c = self._core
        old = Port(c.ssh_port())
        if int(port) == int(old):
            if settled:
                # настройка уже на этом порту, а таблица, может быть, нет: её правило входа из туннеля собрано, когда
                # sshd слушал прежний порт, и держит оба. Прежний уходит, только если sshd прочитан и там его нет;
                # не узнать — остаются порты принятой таблицы
                self._put()
            return old
        c.put(ssh_port=int(port))
        try:
            self._put()
        except BaseException:
            # `settled` — sshd на этом порту (прочитано или так сказал итог задания): настройка остаётся им, таблицу
            # доведёт сверка. Без него шаг вперёд не встал — ничего не изменилось. Догадки по фактам здесь нет:
            # при лежащей службе хоста она превращала «не узнал» в «sshd там нет»
            if not settled:
                c.put(ssh_port=int(old))
            raise
        return old


__all__ = ["Firewall", "checked"]
