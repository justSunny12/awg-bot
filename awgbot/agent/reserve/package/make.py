"""make.py — сборка пакета из частей: части вне базы, копия базы, при журнале — `durable()` до того, как прочитанное
уйдёт, часть интерфейса, печать, проверка предела канала, снимок слияния (без журнала), отметка «ждёт подтверждения».

Логический отпечаток содержимого — по частям вне базы, поколениям ключей, форме пакета, признаку журнала и
отпечатку конверта DNS (смена правила, провайдера или имени записи — новый пакет и по сроку; токен в отпечаток пакета
открытым не идёт); без журнала — ещё по реплике и части интерфейса. При журнале решить «снимок не нужен» — до копии
базы (срок раз в `reserve.pkg_minutes` делал бы её впустую): база едет событиями.

Сброс у второй стороны (`reset` отметок снимка) — когда о нём просит журнал (`snap_need`) или подтверждённого снимка
этой линии нет либо он под другим `K` (записи под прежним ключом новым не открыть).

Части — чтениями соседей; сосед отказал («не узнать» образ интерфейсов, файлы настроек, списки) — сборка не прошла
кодом `parts`: пакет без части выглядел бы полным, а гость поднялся бы без пользователей или настроек.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from typing import Callable, Final, Mapping, TypeVar

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.journal.store.model import SnapMarks
from awgbot.agent.reserve.package import confparts, records, vpn
from awgbot.agent.reserve.package.api import Keys
from awgbot.agent.reserve.package.disk import Bases
from awgbot.agent.reserve.package.model import MAX_SIZE, RECORD, PkgBuilt, PkgFailed
from awgbot.agent.reserve.package.ports import (BotToken, ConfFiles, Devices, Peers, Resolver, Routing, Telegram,
                                                read_fd)
from awgbot.agent.reserve.package.records import Built, Sent
from awgbot.agent.reserve.package.replica import CopyMarks, Replica
from awgbot.agent.reserve.package.seal import Seal, digest
from awgbot.agent.reserve.record.api import Record
from awgbot.agent.wire.pair.words import chunks
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes

log = logging.getLogger("awgbot.agent.reserve.package")

VPN: Final = "vpn"
LISTS: Final = "lists"
JRN: Final = "jrn"
DB: Final = "db"
UI: Final = "ui"
LISTS_MAX: Final = 200_000               # строк одного вида списка в пакете — потолок части

T = TypeVar("T")


def _read(what: str, fn: Callable[[], T]) -> T:
    """Чтение соседа для части: его отказ — `PkgFailed("parts", "<часть>: <код>")` (без данных отказа)."""
    try:
        return fn()
    except ApiError as e:
        raise PkgFailed("parts", f"{what}: {e.name}") from None


class Maker:
    def __init__(self, *, keys: Keys, journal: JournalStore, record: Record, peers: Peers, devices: Devices,
                 resolver: Resolver, telegram: Telegram, conf: Conf, settings: ConfFiles, routing: Routing,
                 token: BotToken, replica: Replica, seal: Seal, state: State, clock: Clock, bases: Bases) -> None:
        self._keys: Final = keys
        self._journal: Final = journal
        self._record: Final = record
        self._peers: Final = peers
        self._devices: Final = devices
        self._resolver: Final = resolver
        self._telegram: Final = telegram
        self._conf: Final = conf
        self._settings: Final = settings
        self._routing: Final = routing
        self._token: Final = token
        self._replica: Final = replica
        self._seal: Final = seal
        self._state: Final = state
        self._clock: Final = clock
        self._bases: Final = bases
        self._ui_last: bytes | None = None        # бот не ответил на выгрузку — прежняя часть
        # снимок журнала собирается (с начала, до копии базы): журнал не сворачивает пачки счётчиков
        self.snapping: int | None = None

    # ── части вне базы ───────────────────────────────────────────────────────
    def capture(self) -> bool:
        """Пакет — снимок журнала: захват событий включён (таблиц журнала нет — без журнала)."""
        meta = self._journal.meta()
        return bool(meta.capture) and not meta.absent

    def _vpn(self) -> dict[str, object]:
        images = _read(VPN, self._peers.package_image)
        # DNS зоны: адрес основного интерфейса (резолвер пользователей), резолвер двойников окна переезда, если он
        # назначен, и резолвер администратора, если стоит
        dns = [str(images[0].addr).split("/", 1)[0]] if images else []
        moving = _read(VPN, self._resolver.moving_addr)
        if moving:
            dns.append(str(moving))
        admin = _read(VPN, self._resolver.admin)
        if admin.installed:
            dns.append(str(admin.addr))
        return vpn.part(images, lambda iface: _read(VPN, lambda: self._peers.addrs(iface)),
                        admin=[str(a) for a in _read(VPN, self._devices.admin_addresses)],
                        dns=[a for a in dict.fromkeys(dns) if a],
                        upstreams=[str(a) for a in _read(VPN, self._resolver.upstreams)], tz=self._conf.tz())

    def _lists_part(self) -> dict[str, list[str]]:
        got = _read(LISTS, self._routing.lists_export)
        return {str(k): [str(x) for x in v][:LISTS_MAX] for k, v in got.items()}

    def _conf_parts(self) -> dict[str, dict[str, object]]:
        files = _read("conf", self._settings.files)
        broken = _read("conf", self._settings.broken)
        return confparts.build(files, broken, _read("conf", self._token.bot_token))

    def _ui(self) -> bytes | None:
        try:
            self._ui_last = read_fd(self._telegram.ui_export("menus"), MAX_SIZE)
        except Exception:                                 # noqa: BLE001 — бота нет или не ответил: прежняя часть
            pass
        return self._ui_last

    def reset(self, line: str, sent: Sent) -> bool:
        ok = sent.ok
        return ok is None or ok.marks is None or ok.marks.line != line or ok.k_gen != self._keys.gens()[1]

    def marks(self, cm: CopyMarks, sent: Sent, reset: bool) -> SnapMarks:
        """Отметки снимка: копии базы, номер пачек счётчиков (строки по `cs` в снимке учтены), сброс."""
        return SnapMarks(line=cm.line, e=cm.e, i=cm.i, cs=cm.cs, cb=self._journal.counts_bn(), month=cm.month,
                         reset=reset or self.reset(cm.line, sent), moved_e=cm.moved_e, moved_upto=cm.moved_upto)

    # ── сборка ───────────────────────────────────────────────────────────────
    def make(self, *, force: bool, reset: bool) -> tuple[PkgBuilt, bytes] | None:
        """Собрать и запечатать; без `force` и с прежним содержимым — `None`; ключей нет — `None`. Отказ —
        `PkgFailed`. `reset` — журнал просил снимок со сбросом. Отметка «ждёт подтверждения» — после проверки
        предела и снимка слияния."""
        k, m = self._keys.k(), self._keys.m()
        if not k or not m:
            return None
        journal = self.capture()
        sent = records.load_sent(self._state)
        gen = max(sent.ok.gen if sent.ok else 0, sent.pending.gen if sent.pending else 0) + 1
        if journal:
            self.snapping = gen
        try:
            return self._make(k, m, gen, sent, journal=journal, force=force, reset=reset)
        finally:
            self.snapping = None

    def _make(self, k: bytes, m: bytes, gen: int, sent: Sent, *, journal: bool, force: bool,
              reset: bool) -> tuple[PkgBuilt, bytes] | None:
        vpn_part = self._vpn()
        conf = self._conf_parts()
        lists = self._lists_part()
        m_gen, k_gen = self._keys.gens()
        dns = self._record.envelope()
        dns_print = hashlib.blake2b(json.dumps(dataclasses.asdict(dns) if dns is not None else {},
                                               sort_keys=True).encode(), digest_size=8).hexdigest()
        outside = json.dumps([vpn_part, *(conf[p] for p in confparts.PARTS), lists, m_gen, k_gen, RECORD,
                              journal, dns_print], sort_keys=True).encode()

        def logical(extra: bytes) -> str:
            return hashlib.blake2b(extra + outside, digest_size=16).hexdigest()

        known = {b.logical for b in (sent.ok, sent.pending) if b is not None}
        fp_logical = logical(b"")
        if journal and not force and fp_logical in known:
            return None                                   # по сроку без изменений — не уходит
        db, cm = self._replica.make(marks=journal)
        marks: SnapMarks | None = None
        if journal:
            self._journal.durable()                       # что прочитано в снимок — на диск раньше, чем оно уйдёт
        ui = self._ui()
        if journal and cm is not None:
            marks = self.marks(cm, sent, reset)
        self._replica.assert_clean(db)
        if not journal:
            fp_logical = logical(db + (ui or b""))
            if not force and fp_logical in known:
                return None
        parts: dict[str, object] = {VPN: vpn_part, **conf, LISTS: lists}
        if marks is not None:
            parts[JRN] = dataclasses.asdict(marks)
        blobs: Mapping[str, bytes] = {DB: db, **({UI: ui} if ui is not None else {})}
        # реплика — двоичной частью, не hex внутри JSON: процесс открытия распаковывает её ступенями
        blob = self._seal.seal(parts, blobs, k=k, m=m, gen=gen, m_gen=m_gen, dns=dns)
        try:
            n = len(chunks(blob.hex()))
        except Exception:                                 # noqa: BLE001 — потолок канала: узнать при подготовке
            raise PkgFailed("size") from None
        if not journal:
            try:
                self._bases.put(gen, db)                  # снимок слияния возврата — только пути без журнала
            except OSError as e:
                raise PkgFailed("store", f"base: {type(e).__name__}") from None
        fp = digest(blob)
        records.save_sent(self._state, dataclasses.replace(
            sent, pending=Built(gen=gen, fp=fp, logical=fp_logical, at=str(self._clock.moment()), k_gen=k_gen,
                                marks=marks)))
        return PkgBuilt(gen=gen, fp=fp, mf=self._keys.m_print(m), size=Bytes(len(blob)), db_size=Bytes(len(db)),
                        chunks=n, jrn=records.jrn_of(marks)), blob

    def replica(self, *, marks: bool, base: int, reset: bool) -> tuple[bytes, SnapMarks | None]:
        db, cm = self._replica.make(marks=marks)
        self._replica.assert_clean(db)
        if base > 0:
            try:
                self._bases.put(base, db)                 # финальная реплика передачи: с неё стартует гость
            except OSError as e:
                log.warning("резерв: снимок слияния %d не сохранён: %s", base, type(e).__name__)
        if not marks or cm is None:
            return db, None
        self._journal.durable()
        return db, self.marks(cm, records.load_sent(self._state), reset)


__all__ = ["DB", "JRN", "LISTS", "LISTS_MAX", "Maker", "UI", "VPN"]
