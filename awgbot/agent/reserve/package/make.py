"""make.py — сборка пакета из частей: части вне базы, копия базы, при журнале — `durable()` до того, как прочитанное
уйдёт, часть интерфейса, печать, проверка предела канала, отметка «ждёт подтверждения».

Логический отпечаток содержимого — по частям вне базы, поколениям ключей, форме пакета, признаку журнала и
отпечатку конверта DNS (смена правила, провайдера или имени записи — новый пакет и по сроку; токен в отпечаток пакета
открытым не идёт); без журнала — ещё по реплике и части интерфейса. При журнале решить «снимок не нужен» — до копии
базы (срок раз в `reserve.pkg_minutes` делал бы её впустую): база едет событиями.

Сброс у второй стороны (`reset` отметок снимка) — когда подтверждённого снимка этой линии нет или он под другим `K`
(записи под прежним ключом новым не открыть).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from typing import Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.journal.store.model import SnapMarks
from awgbot.agent.reserve.package import confparts, records, vpn
from awgbot.agent.reserve.package.api import Keys
from awgbot.agent.reserve.package.model import MAX_SIZE, RECORD, PkgBuilt, PkgFailed
from awgbot.agent.reserve.package.ports import Devices, Lists, Peers, Resolver, Telegram, Token, read_fd
from awgbot.agent.reserve.package.records import Built, Sent
from awgbot.agent.reserve.package.replica import CopyMarks, Replica
from awgbot.agent.reserve.package.seal import Seal, digest
from awgbot.agent.reserve.record.api import Record
from awgbot.agent.wire.pair.words import chunks
from awgbot.proto.types import Bytes

VPN: Final = "vpn"
LISTS: Final = "lists"
JRN: Final = "jrn"
DB: Final = "db"
UI: Final = "ui"


class Maker:
    def __init__(self, *, keys: Keys, journal: JournalStore, record: Record, peers: Peers, devices: Devices,
                 resolver: Resolver, telegram: Telegram, conf: Files, replica: Replica, seal: Seal, state: State,
                 clock: Clock, lists: Lists | None, token: Token | None) -> None:
        self._keys: Final = keys
        self._journal: Final = journal
        self._record: Final = record
        self._peers: Final = peers
        self._devices: Final = devices
        self._resolver: Final = resolver
        self._telegram: Final = telegram
        self._conf: Final = conf
        self._replica: Final = replica
        self._seal: Final = seal
        self._state: Final = state
        self._clock: Final = clock
        self._lists: Final = lists
        self._token: Final = token
        self._ui_last: bytes | None = None        # бот не ответил на выгрузку — прежняя часть

    # ── части вне базы ───────────────────────────────────────────────────────
    def capture(self) -> bool:
        """Пакет — снимок журнала: захват событий включён (таблиц журнала нет — без журнала)."""
        meta = self._journal.meta()
        return bool(meta.capture) and not meta.absent

    def _vpn(self) -> dict[str, object]:
        images = self._peers.package_image()
        dns = [str(images[0].addr).split("/", 1)[0]] if images else []
        dns += [str(i.addr).split("/", 1)[0] for i in images[1:]]
        admin = self._resolver.admin()
        if admin.installed:
            dns.append(str(admin.addr))
        return vpn.part(images, self._peers.addrs, admin=[str(a) for a in self._devices.admin_addresses()],
                        dns=[a for a in dict.fromkeys(dns) if a], upstreams=[], tz=self._conf.tz())

    def _lists_part(self) -> dict[str, list[str]]:
        if self._lists is None:
            return {}
        return {str(k): [str(x) for x in v] for k, v in self._lists().items()}

    def _ui(self) -> bytes | None:
        try:
            self._ui_last = read_fd(self._telegram.ui_export("menus"), MAX_SIZE)
        except Exception:                                 # noqa: BLE001 — бота нет или не ответил: прежняя часть
            pass
        return self._ui_last

    def reset(self, line: str, sent: Sent) -> bool:
        ok = sent.ok
        return ok is None or ok.marks is None or ok.marks.line != line or ok.k_gen != self._keys.gens()[1]

    def marks(self, cm: CopyMarks, sent: Sent) -> SnapMarks:
        """Отметки снимка: копии базы, номер пачек счётчиков (строки по `cs` в снимке учтены), сброс."""
        return SnapMarks(line=cm.line, e=cm.e, i=cm.i, cs=cm.cs, cb=self._journal.counts_bn(), month=cm.month,
                         reset=self.reset(cm.line, sent), moved_e=cm.moved_e, moved_upto=cm.moved_upto)

    # ── сборка ───────────────────────────────────────────────────────────────
    def make(self, *, force: bool) -> tuple[PkgBuilt, bytes] | None:
        """Собрать и запечатать; без `force` и с прежним содержимым — `None`; ключей нет — `None`. Отказ —
        `PkgFailed`. Отметка «ждёт подтверждения» — после проверки предела."""
        k, m = self._keys.k(), self._keys.m()
        if not k or not m:
            return None
        journal = self.capture()
        vpn_part = self._vpn()
        conf = confparts.build(self._conf.files(), self._conf.broken(), self._token() if self._token else None)
        lists = self._lists_part()
        m_gen, k_gen = self._keys.gens()
        dns = self._record.envelope()
        dns_print = hashlib.blake2b(json.dumps(dataclasses.asdict(dns) if dns is not None else {},
                                               sort_keys=True).encode(), digest_size=8).hexdigest()
        outside = json.dumps([vpn_part, *(conf[p] for p in confparts.PARTS), lists, m_gen, k_gen, RECORD,
                              journal, dns_print], sort_keys=True).encode()

        def logical(extra: bytes) -> str:
            return hashlib.blake2b(extra + outside, digest_size=16).hexdigest()

        sent = records.load_sent(self._state)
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
            marks = self.marks(cm, sent)
        self._replica.assert_clean(db)
        if not journal:
            fp_logical = logical(db + (ui or b""))
            if not force and fp_logical in known:
                return None
        gen = max(sent.ok.gen if sent.ok else 0, sent.pending.gen if sent.pending else 0) + 1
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
        fp = digest(blob)
        records.save_sent(self._state, dataclasses.replace(
            sent, pending=Built(gen=gen, fp=fp, logical=fp_logical, at=str(self._clock.moment()), k_gen=k_gen,
                                marks=marks)))
        return PkgBuilt(gen=gen, fp=fp, mf=self._keys.m_print(m), size=Bytes(len(blob)), db_size=Bytes(len(db)),
                        chunks=n, jrn=records.jrn_of(marks)), blob

    def replica(self, *, marks: bool) -> tuple[bytes, SnapMarks | None]:
        db, cm = self._replica.make(marks=marks)
        self._replica.assert_clean(db)
        if not marks or cm is None:
            return db, None
        self._journal.durable()
        return db, self.marks(cm, records.load_sent(self._state))


__all__ = ["DB", "JRN", "LISTS", "Maker", "UI", "VPN"]
