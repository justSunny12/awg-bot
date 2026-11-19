"""proc.py — процесс открытия целиком: пакет второй стороны → хранилище и база гостя → клон → DNS-запись → отметка
«ставить вебхук».

Порядок шагов: [`eph`] → `key` → `parts` → [`journal`] → `store` → `clone_up` → [`record_try` → [`record_wait`] →
`record_set` → `record_fact`] → `done`; отказ — `fail{code, pre_m, record_changed}` и код выхода 1. Пакет — того
поколения, что видел агент, иначе отказ до ключа. Хранилище монтируется под базу до записи в него и растёт под базу
после журнала при подъёме клона; итог сборки по журналу (разрыв, хвосты) — полями шагов `clone_up` и `done`. Номер
администратора — по базе гостя после журнала: привязки Telegram нет — отказ до подъёма зоны. Аварийный путь (`M`
собран здесь) записи без провайдера не пропускает — проверка после подъёма клона, как и прежде: зона уже стоит, агент
её снимет.

Секреты (`M`, `K`, код, точки, ящики, конверт, токены, части пакета) не выходят ни в шаги, ни в текст отказа:
непредвиденный сбой — `other` с именем типа исключения, без его текста.
"""
from __future__ import annotations

import json
import secrets
from dataclasses import replace
from typing import Callable, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.guest import layout
from awgbot.agent.reserve.journal.store.model import Opened, OpenerFailed, SnapMarks
from awgbot.agent.reserve.model import OpenFail
from awgbot.agent.reserve.package.api import Seal
from awgbot.agent.reserve.package.model import MAX_SIZE, PkgFailed
from awgbot.agent.reserve.pair.keys.api import Boxes
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.reserve.take.proc import files, keys, record, store
from awgbot.agent.reserve.take.proc.api import GuestDb, Intake, ProcDns, ProcHost, ProcRefused, Steps
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import Exit, OpenData, ProcPaths, TakeSpec
from awgbot.agent.wire.pair.pkg import PARTS, PARTS_OPTIONAL, VpnPart, VpnPartError, vpn_decode
from awgbot.core.zone.model import DB_SIZE_CEIL, guest_memory_mb, store_mb
from awgbot.proto.types import Moment, Port

BINARY: Final = frozenset({"db", "ui"})     # двоичные части пакета: не словари частей
M_PATHS: Final = frozenset({"shares", "code", "none", "many"})   # пути, где ключ основы собирается здесь


class _Run:
    """Ход одного открытия: путь ключа, собран ли `M`, сменена ли запись."""

    def __init__(self, path: keys.Path) -> None:
        self.path = path
        self.m = False
        self.changed = False

    def m_known(self) -> None:
        self.m = True

    def record_changed(self) -> None:
        self.changed = True

    @property
    def pre_m(self) -> bool:
        return self.path in M_PATHS and not self.m


class Proc:
    def __init__(self, *, intake: Intake, steps: Steps, host: ProcHost, dns: ProcDns, boxes: Boxes, seal: Seal,
                 guest: GuestDb, clock: Clock, mono: Callable[[], float], sleep: Callable[[float], None],
                 paths: ProcPaths) -> None:
        self._intake: Final = intake
        self._steps: Final = steps
        self._host: Final = host
        self._dns: Final = dns
        self._boxes: Final = boxes
        self._seal: Final = seal
        self._guest: Final = guest
        self._clock: Final = clock
        self._mono: Final = mono
        self._sleep: Final = sleep
        self._paths: Final = paths

    def run(self, data: OpenData) -> Exit:
        started = self._clock.moment()                    # момент старта: у открытия по коду — граница `cut`
        st = _Run(keys.path_of(data))
        try:
            self._open(data, st, started)
            return 0
        except Fail as e:
            self._fail(st, e.code, e.detail)
        except Exception as e:                            # noqa: BLE001 — непредвиденный сбой: код и имя типа, не текст
            self._fail(st, "other", type(e).__name__)
        return 1

    def _fail(self, st: _Run, code: OpenFail, detail: str) -> None:
        fail = Fail(code, detail)
        self._steps.step(OpenStep(kind="fail", fail=fail.code, pre_m=st.pre_m, record_changed=st.changed,
                                  detail=fail.detail))

    def _open(self, data: OpenData, st: _Run, started: Moment) -> None:
        p = self._paths
        try:
            blob = files.read_data(p.pkg, MAX_SIZE)
        except OSError:
            raise Fail("pkg_missing") from None
        try:
            gen = self._seal.header(blob)[0]
        except PkgFailed as e:
            raise Fail("pkg_form", e.fault) from None
        if gen != data.pkg_gen:
            raise Fail("pkg_form", "gen")                 # пакет сменился после решения агента: открывать не тот
        got = keys.take(data, blob, gen, st, intake=self._intake, steps=self._steps, boxes=self._boxes,
                        seal=self._seal)
        k, dns, by = got.k, got.dns, got.by
        del got
        self._steps.step(OpenStep(kind="key", pkg_gen=gen, by=by))
        parts, vpn = self._parts(blob, k, by)
        self._steps.step(OpenStep(kind="parts", pkg_gen=gen, ifaces=tuple(str(i.name) for i in vpn.ifaces)))
        marks = _marks(parts.get("jrn"))
        db, db_at, ui = (None, "", None) if marks is not None else self._snapshot(k, gen)
        if db is None:
            db = self._blob(blob, k, "db", "replica")
            ui = self._optional(blob, k, "ui")
        del blob
        if not db:
            raise Fail("replica")
        token = store.token_of(parts)
        self._mount(data, len(db))
        self._write(layout.DB, db)
        del db
        for name, body in {**store.conf_files(parts, vpn, p.store), **store.list_files(parts.get("lists"))}.items():
            self._write(name, body)
        if ui is not None:
            self._write(layout.UI, ui)
        self._write(layout.K, k.hex().encode())
        self._write(layout.PKG_META, store.meta_file(gen=gen, opened_at=str(started), db_at=db_at, ttl=data.ttl))
        self._webhook(data)
        self._write(layout.TG_POOL, json.dumps({"pool": [str(n) for n in data.tg_pool]}).encode(), mode=0o644)
        for mark in layout.STALE_MARKS:
            try:
                files.drop(p.store, mark)
            except OSError:
                raise Fail("store") from None
        db_file = f"{p.store}/{layout.DB}"
        opened: Opened | None = None
        if marks is not None:
            try:
                opened = self._guest.opener(db_file, p.guest_jrn).build(
                    db_file, k, marks, p.keep_jrn, p.guest_jrn, button=data.await_k,
                    cut=started if data.kind == "code" else None)
            except OpenerFailed as e:
                raise Fail("journal", e.why) from None
            self._steps.step(OpenStep(kind="journal", pkg_gen=gen))
        del k
        try:
            admin = self._guest.admin(db_file)
        except Exception as e:                            # noqa: BLE001 — база не прочиталась: администратора не узнать
            raise Fail("no_admin", type(e).__name__) from None
        if admin is None:
            raise Fail("no_admin")
        self._write(layout.ENV, store.env_file(token))
        del token
        self._steps.step(OpenStep(kind="store", pkg_gen=gen))
        self._take(data, parts, vpn)
        self._steps.step(_jinfo(OpenStep(kind="clone_up", pkg_gen=gen, ifaces=tuple(str(i.name) for i in vpn.ifaces)),
                                opened))
        del parts
        self._finish(data, st, dns, opened)

    # ── шаги ─────────────────────────────────────────────────────────────────
    def _parts(self, blob: bytes, k: bytes, by: keys.By) -> tuple[Mapping[str, object], VpnPart]:
        try:
            parts = self._seal.open_parts(blob, k)
        except PkgFailed as e:
            # `K` из входа или конверта, не снявший части, — не тот ключ; `K` из-под `M` снят этим же пакетом — порча
            raise Fail("wrong_key" if by != "m" and e.fault == "seal" else "pkg_form", e.fault) from None
        try:
            vpn = vpn_decode(parts.get("vpn"))
        except VpnPartError as e:
            raise Fail("pkg_part", f"vpn: {e.code}") from None
        for name in PARTS:
            if name not in PARTS_OPTIONAL and name not in BINARY and not isinstance(parts.get(name), dict):
                raise Fail("pkg_part", name)
        return parts, vpn

    def _blob(self, blob: bytes, k: bytes, name: str, code: OpenFail) -> bytes:
        try:
            return self._seal.open_blob(blob, k, name)
        except PkgFailed as e:
            raise Fail(code, e.fault) from None

    def _optional(self, blob: bytes, k: bytes, name: str) -> bytes | None:
        try:
            return self._seal.open_blob(blob, k, name)
        except PkgFailed:
            return None                                       # части нет — бот нарисует меню заново

    def _snapshot(self, k: bytes, gen: int) -> tuple[bytes | None, str, bytes | None]:
        """Снимок `rep.bin` не старше пакета (перезагрузка резерва посреди обслуживания) — (база, момент снимка, часть
        интерфейса гостя из него); нет, не открылся или старее — (None, "", None)."""
        try:
            raw = files.read_data(self._paths.rep, DB_SIZE_CEIL)
        except OSError:
            return None, "", None
        try:
            meta, db = self._seal.snapshot_open(k, raw)
        except PkgFailed:
            return None, "", None
        snap_gen = meta.get("pkg_gen")
        if not isinstance(snap_gen, int) or snap_gen < gen:
            return None, "", None
        ui = meta.get("ui")
        part: bytes | None = None
        if isinstance(ui, str):
            try:
                part = bytes.fromhex(ui)
            except ValueError:
                part = None
        return db, str(meta.get("at") or ""), part

    def _mount(self, data: OpenData, db_bytes: int) -> None:
        try:
            self._host.store_mount(data.nets, store_mb(db_bytes))
        except (HostRefused, ProcRefused) as e:
            raise Fail("store", _host_why(e)) from None

    def _write(self, name: str, body: bytes, mode: int = 0o600) -> None:
        try:
            files.write(self._paths.store, name, body, mode)
        except OSError as e:
            raise Fail("store", type(e).__name__) from None

    def _webhook(self, data: OpenData) -> None:
        host = data.self_host or "awg-bot"
        try:
            cert = self._host.webhook_cert(host)
        except (HostRefused, ProcRefused) as e:
            raise Fail("zone", _host_why(e)) from None
        hook = {"port": int(data.webhook_port or 0), "path": secrets.token_urlsafe(24),
                "secret": secrets.token_urlsafe(32), "key": cert.key, "cert": cert.cert, "host": data.self_host}
        self._write(layout.WEBHOOK, json.dumps(hook).encode())

    def _take(self, data: OpenData, parts: Mapping[str, object], vpn: VpnPart) -> None:
        try:
            size = files.read_size(f"{self._paths.store}/{layout.DB}")
        except OSError:
            size = 0
        first, extra = vpn.ifaces[0], vpn.ifaces[1:]
        port = store.probe_port(parts)
        spec = TakeSpec(clone=store.clone_of(first), extras=tuple(store.clone_of(x) for x in extra),
                        dns=vpn.dns, upstreams=vpn.upstreams, admin=vpn.admin, channel_port=data.channel_port,
                        probe_addr=first.probe_resp, probe_port=Port(port) if first.probe_resp and port else None,
                        memory_mb=guest_memory_mb(size), store_mb=store_mb(size))
        try:
            self._host.take(data.nets, spec)
        except (HostRefused, ProcRefused) as e:
            raise Fail("zone", _host_why(e)) from None

    def _finish(self, data: OpenData, st: _Run, conf: DnsConf | None, opened: Opened | None) -> None:
        target = data.target
        if st.path in ("shares", "code") and data.set_record and target and (conf is None or conf.provider == "manual"):
            raise Fail("dns_manual")                      # аварийный путь: запись меняю я — без провайдера нельзя
        if not (data.set_record and target and conf is not None):
            if data.tg_take:
                self._tg_take()
            self._steps.step(_jinfo(OpenStep(kind="done", record_skipped=True), opened))
            return
        record.change(conf, target, st, dns=self._dns, steps=self._steps, mono=self._mono, sleep=self._sleep)
        del conf
        self._tg_take()
        self._steps.step(_jinfo(OpenStep(kind="done"), opened))

    def _tg_take(self) -> None:
        try:
            self._host.guest_put("tg_take", b"1")
        except (HostRefused, ProcRefused) as e:
            raise Fail("zone", _host_why(e)) from None


def _marks(raw: object) -> SnapMarks | None:
    """Отметки снимка журнала из части `jrn`; части нет — `None` (база — репликой); не по форме — `pkg_part`."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise Fail("pkg_part", "jrn")
    try:
        return SnapMarks(**raw)
    except TypeError:
        raise Fail("pkg_part", "jrn") from None


def _jinfo(step: OpenStep, opened: Opened | None) -> OpenStep:
    """Итог сборки по журналу — полями шагов `clone_up` и `done` (разрыв не молча); база не по журналу — нули."""
    if opened is None:
        return step
    return replace(step, jgap=opened.gap_n, jlost=opened.lost, jtail=opened.guest_tail, jbtail=opened.base_tail,
                   jggap=opened.guest_gap_n)


def _host_why(e: Exception) -> str:
    if isinstance(e, HostRefused):
        r = e.refusal
        return f"{r.op}: {r.code}" + (f" ({r.why})" if r.why else "") + (f" {r.detail}" if r.detail else "")
    if isinstance(e, ProcRefused):
        return f"{e.code}: {e.detail}" if e.detail else e.code
    return type(e).__name__


__all__ = ["Proc"]
