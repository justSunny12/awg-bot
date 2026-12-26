"""ops.py — исполнение операций модуля dns на хосте.

Таблицу перехвата DNS пользователей и отказа DoT собирает и ставит генератор
обвязки поставки (режим `--dns-table`: только таблица, резолвер и прочая
обвязка не трогаются).

Держать ли таблицу на этом хосте, служба хоста сама не решает и у себя не помнит:
признак один — обвязка маршрутизации закреплена на хосте своим юнитом
(`awg-bot-routing.service`: его ставит развёртывание после удачного прогона
обвязки, он же ставит таблицу при каждой загрузке). Есть юнит — таблице
положено стоять: служба хоста ставит её при своём старте, если её нет (так живой хост
получает её сразу после обновления, без перезагрузки), и возвращает тактом,
если снесли. Нет юнита — обвязку не разворачивали или откатили: таблица не
ставится и не возвращается. Своя отметка «перехват заказан» здесь была бы
вторым источником истины: откат обвязки скриптом о ней не знает, и служба хоста
вернула бы перехват на адрес, где резолвера уже нет, — DNS пропал бы у всех.

Значения таблицы (подсеть пользователей, адреса DNS, резолвер администратора) генератору
идут окружением из принятых значений обвязки хоста (их держит `route`, сборка службы хоста
отдаёт их сюда портом `Values`). Не принимали — генератор не запускается: своих умолчаний у
него нет. Новые значения — таблица ставится заново сразу; не встала — тактом.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Mapping, Protocol

from awgbot.common import timeouts
from awgbot.core.dns._res import DNS_TABLE, FAMILY, HOST_SCRIPT, ROUTING_PINNED
from awgbot.core.dns.local import Local
from awgbot.core.dns.model import AdminDns, AdminHow, DnsBind, MdnsFound, MdnsService, Qclass, Qtype, SmbService, Upstream, UsersDns
from awgbot.core.dns.records import Records
from awgbot.core.dns.setup import Setup, run_script
from awgbot.core.dns.state import Resolvers
from awgbot.core.job.model import Started
from awgbot.core.model import Ran
from awgbot.core.os import gate
from awgbot.core.os.base import each
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.os.nftread import listed
from awgbot.proto.types import Addr4, Net4
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

READ_S: Final = timeouts.LOCAL_READ - 1.0
SCRIPT_S: Final = timeouts.LOCAL_SCRIPT / 2
LOCK_WAIT_S: Final = SCRIPT_S / 3            # из срока генератора — на ожидание его замка


class Values(Protocol):
    """Принятые значения обвязки хоста — порт к их владельцу."""
    def env(self) -> Mapping[str, str] | None:
        """Окружение генератора; не принимали — `None`."""
        ...

    def listen(self, fn: Callable[[], None]) -> None:
        """`fn` — после принятия новых значений."""
        ...


class Dns:
    def __init__(self, host: Host, *, setup: Setup, records: Records, resolvers: Resolvers,
                 values: Values | None = None) -> None:
        """`setup` — резолверы хоста скриптами поставки; `records` — файл записей резолвера
        администратора; `resolvers` — чтения конфигов резолверов и их служб; `values` — значения
        обвязки хоста (нет — генератору нечего дать, таблица не ставится)."""
        self._host: Final = host
        self._setup: Final = setup
        self._records: Final = records
        self._resolvers: Final = resolvers
        self._values: Final = values
        self._local: Final = Local(host)
        self._lock: Final = Gate("dns", gate.SCRIPT)   # ожидание 40 с + генератор до 64 с — в классе «скрипт»
        self._stale = False                            # новые значения приняты, а таблица по ним не встала
        self._unvalued = False                         # «значений не принимала» уже сказано — до их появления
        self._no_nft = False                           # «программы nft нет» уже сказано — до её появления
        if values is not None:
            values.listen(self._changed)

    # ── перехват DNS пользователей ───────────────────────────────────────────
    def intercept_present(self) -> bool:
        return listed(self._host, ["list", "table", FAMILY, DNS_TABLE], timeout=READ_S) is not None

    def intercept_apply(self) -> Ran[AdminHow]:
        with self._lock:
            if not self._host.exists(ROUTING_PINNED):
                raise ApiError("unavailable", {"why": "not_deployed"})
            env = self._env()
            if env is None:
                raise ApiError("unavailable", {"why": "params"})
            return self._generate(env)

    def _changed(self) -> None:
        """Приняты новые значения обвязки: таблица называет подсеть и адреса прямо — поставить
        заново, где обвязка закреплена. Не встала — `_stale`, повторит такт."""
        # отметка — до замка: замок занят или генератор упал — исключение уйдёт вызывающему, а такт
        # всё равно поставит таблицу по новым значениям (иначе прежняя таблица стояла бы до загрузки)
        self._stale = True
        with self._lock:
            if not self._host.exists(ROUTING_PINNED):
                self._stale = False                    # обвязки нет — таблицу поставит её развёртывание
                return
            env = self._env()
            if env is None:
                return
            ran = self._generate(env)
            self._stale = ran.end != "ok"
            if self._stale:
                log.warning("таблица перехвата DNS по новым значениям не поставлена: %s %s", ran.end, ran.why or "")

    # ── записи резолвера администратора ──────────────────────────────────────
    def records_put(self, services: tuple[SmbService, ...], nets: tuple[Net4, ...], digest: str) -> bool:
        return self._records.put(services, nets, digest)

    # ── свой резолвер и локальная сеть ───────────────────────────────────────
    def query_local(self, name: str, qtype: Qtype, qclass: Qclass) -> tuple[str, ...]:
        return self._local.query(name, qtype, qclass)

    def upstreams(self) -> tuple[Upstream, ...]:
        return self._local.upstreams()

    def mdns_ready(self) -> bool:
        return self._local.ready()

    def mdns_browse(self, service: MdnsService) -> tuple[MdnsFound, ...]:
        return self._local.browse(service)

    # ── резолвер пользователей ───────────────────────────────────────────────
    def users_state(self) -> UsersDns:
        return self._resolvers.users()

    def resolver_bind(self) -> DnsBind:
        return self._resolvers.bind()

    def users_install(self, addr: Addr4) -> Started:
        return self._setup.users_install(addr)

    def users_listen_add(self, addr: Addr4) -> Started:
        return self._setup.users_add(addr)

    def users_listen_drop(self, addr: Addr4) -> Started:
        return self._setup.users_remove(addr)

    # ── резолвер администратора ──────────────────────────────────────────────
    def admin_state(self) -> AdminDns:
        return self._resolvers.admin()

    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Ran[AdminHow]:
        return self._setup.admin_ensure(upstream, addr)

    # ── старт и такт ─────────────────────────────────────────────────────────
    def settle(self) -> None:
        """После открытия сокета: таблица, если ей положено стоять, а её нет
        (первый старт после обновления, перезагрузка). До сокета генератор не
        запускается — он идёт до минуты, а агент ждёт службу хоста секунды. Где обвязка закреплена,
        таблица ставится заново один раз и при стоящей: с какими значениями она встала, в памяти прежнего
        процесса осталось, а значения могли смениться, пока его слушатель не дождался замка."""
        self._stale = True
        self.check()

    def check(self) -> None:
        """Обвязка закреплена, а таблицы нет (или она не встала по новым значениям) — поставить;
        файл записей резолвера администратора разошёлся с принятым — вернуть. Отказ одной части не
        отменяет другую; первый поднимается, когда отработали обе."""
        each(self._records.check, self._check_table)()

    def _check_table(self) -> None:
        with self._lock.idle() as free:              # занят командой — она и ставит таблицу
            if not free or not self._host.exists(ROUTING_PINNED):
                return
            present = self._present()
            if present is None or (not self._stale and present):
                return
            env = self._env()
            if env is None:
                if not self._unvalued:                 # раз до появления значений, а не каждый такт
                    log.warning("значений обвязки маршрутизации служба хоста не принимала — таблицу перехвата DNS не ставлю")
                self._unvalued = True
                return
            self._unvalued = False
            # штатно на каждой загрузке (таблица в ядре не живёт между ними) — не предупреждение
            log.info("таблица перехвата DNS — ставлю")
            ran = self._generate(env)
            self._stale = ran.end != "ok"
            if self._stale:
                log.warning("таблица перехвата DNS не поставлена: %s %s", ran.end, ran.why or "")

    def _present(self) -> bool | None:
        """Стоит ли таблица — для такта. Программы nft нет — `None`: ни проверить, ни поставить (генератор ставит её
        той же программой), строка в журнал — раз до появления программы, а не отказ на каждом такте. Иной отказ
        чтения при таблице, которая по новым значениям не встала, — ставить всё равно: стоящая таблица не в счёт."""
        try:
            present = self.intercept_present()
        except ApiError as e:
            if e.name == "unavailable" and e.data.get("why") == "program" and e.data.get("program") == "nft":
                if not self._no_nft:
                    log.warning("программы nft на хосте нет — таблицу перехвата DNS не проверяю и не ставлю")
                self._no_nft = True
                return None
            self._no_nft = False
            if not self._stale:
                raise
            return False
        self._no_nft = False
        return present

    # ── хост ─────────────────────────────────────────────────────────────────
    def _env(self) -> Mapping[str, str] | None:
        return None if self._values is None else self._values.env()

    def _generate(self, env: Mapping[str, str]) -> Ran[AdminHow]:
        # свой замок генератор ждёт не дольше, чем ему отведено здесь: иначе служба хоста сняла бы его
        # посреди ожидания чужого прогона, а чистый отказ «замок занят» не дошёл бы
        return run_script(self._host, [self._setup.path(HOST_SCRIPT), "--dns-table"], "done",
                          env={**env, "AWG_ROUTING_LOCK_WAIT": str(int(LOCK_WAIT_S))}, timeout=SCRIPT_S)
