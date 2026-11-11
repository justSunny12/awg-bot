"""ops.py — исполнение команд модуля dns на хосте.

Таблицу собирает и ставит генератор обвязки поставки (режим `--dns-table`:
только таблица, резолвер и прочая обвязка не трогаются).

Держать ли таблицу на этом хосте, core сам не решает и у себя не помнит:
признак один — обвязка маршрутизации закреплена на хосте своим юнитом
(`awg-bot-routing.service`: его ставит развёртывание после удачного прогона
обвязки, он же ставит таблицу при каждой загрузке). Есть юнит — таблице
положено стоять: core ставит её при своём старте, если её нет (так живой хост
получает её сразу после обновления, без перезагрузки), и возвращает тактом,
если снесли. Нет юнита — обвязку не разворачивали или откатили: core таблицу
не ставит и не возвращает. Своя отметка «перехват заказан» здесь была бы
вторым источником истины: откат обвязки скриптом о ней не знает, и core вернул
бы перехват на адрес, где резолвера уже нет, — DNS пропал бы у всех.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.common import timeouts
from awgbot.core.dns.local import Local
from awgbot.core.dns.model import MdnsService, Qclass, Qtype, ResolverMode, SmbService
from awgbot.core.dns.records import Records
from awgbot.core.dns.setup import Setup
from awgbot.core.job.model import Started
from awgbot.core.link.model import Script
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.proto.types import Addr4, Net4
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

FAMILY: Final = "inet"
TABLE: Final = "awg_bot_dns"
SCRIPT: Final = "routing-host-setup.sh"
UNIT: Final = "/etc/systemd/system/awg-bot-routing.service"   # обвязка закреплена на хосте
READ_S: Final = timeouts.LOCAL_READ - 1.0
SCRIPT_S: Final = timeouts.LOCAL_SCRIPT / 2
LOCK_WAIT_S: Final = SCRIPT_S / 3            # из срока генератора — на ожидание его замка


class Dns:
    def __init__(self, host: Host, scripts: str | None, records: Records | None = None,
                 setup: Setup | None = None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        генератора нет. `records` — файл записей резолвера администратора;
        `setup` — резолверы хоста скриптами поставки."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._records: Final = records
        self._setup: Final = setup
        self._local: Final = Local(host)
        self._lock: Final = Gate("dns", gate.SCRIPT)   # ожидание 40 с + генератор до 64 с — в классе «скрипт»

    def records_put(self, services: tuple[SmbService, ...], nets: tuple[Net4, ...], digest: str) -> bool:
        if self._records is None:
            raise ApiError("unavailable", {"why": "admin_dns"})
        return self._records.put(services, nets, digest)

    # ── резолверы хоста скриптами поставки ───────────────────────────────────
    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Script:
        return self._setup_or_refuse().admin_ensure(upstream, addr)

    def users_resolver(self, mode: ResolverMode, addr: Addr4 | None) -> Started:
        return self._setup_or_refuse().users_resolver(mode, addr)

    def _setup_or_refuse(self) -> Setup:
        if self._setup is None:                       # собран без реестра заданий
            raise ApiError("unavailable", {"why": "jobs"})
        return self._setup

    # ── свой резолвер и локальная сеть ───────────────────────────────────────
    def query_local(self, name: str, qtype: Qtype, qclass: Qclass) -> tuple[str, ...]:
        return self._local.query(name, qtype, qclass)

    def mdns_ready(self) -> bool:
        return self._local.ready()

    def mdns_browse(self, service: MdnsService) -> str:
        return self._local.browse(service)

    # ── команды ──────────────────────────────────────────────────────────────
    def intercept_present(self) -> bool:
        return self._host.run(["nft", "list", "table", FAMILY, TABLE], timeout=READ_S, ok=(0, 1)).code == 0

    def intercept_apply(self) -> None:
        with self._lock:
            if not self._host.exists(UNIT):
                raise ApiError("unavailable", {"why": "not_deployed"})
            self._generate()

    # ── старт и такт ─────────────────────────────────────────────────────────
    def settle(self) -> None:
        """После открытия сокета: таблица, если ей положено стоять, а её нет
        (первый старт после обновления, перезагрузка). До сокета генератор не
        запускается — он идёт до минуты, а бот ждёт core секунды."""
        self.check()

    def check(self) -> None:
        """Обвязка закреплена, а таблицы нет — поставить; файл записей
        резолвера администратора разошёлся с принятым — вернуть."""
        if self._records is not None:
            self._records.check()
        with self._lock.idle() as free:              # занят командой — она и ставит таблицу
            if not free or not self._host.exists(UNIT) or self.intercept_present():
                return
            # штатно на каждой загрузке (таблица в ядре не живёт между ними) — не предупреждение
            log.info("таблицы перехвата DNS в ядре нет — ставлю")
            self._generate()

    # ── хост ─────────────────────────────────────────────────────────────────
    def _generate(self) -> None:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        # свой замок генератор ждёт не дольше, чем ему отведено здесь: иначе core снял бы его
        # посреди ожидания чужого прогона, а чистый отказ «замок занят» не дошёл бы
        self._host.run([self._scripts + SCRIPT, "--dns-table"], timeout=SCRIPT_S,
                       env={"AWG_ROUTING_LOCK_WAIT": str(int(LOCK_WAIT_S))})
