"""Подъём пакета второму серверу и реплики (`reserve/package`) для тестов.

Договор (`package/api.py`, раздел «Сборка»): `build(kernel, registry, keys, session, journal, record, engine, peers,
devices, resolver, telegram, conf, *, settings, routing, token, clock, mono, data_dir)` — `build.py` подпакета. Сюда
собрано то, чего договор не называет, а тестам нужно:

1. Часы — подставные часы стенда (`clock`), монотонные — их `monotonic` (`mono`). Сдвиг ± 40 % срока — случайный;
   тесты сверяют границы, а не значение.
2. `Seal` — `build.seal()` того же файла, без аргументов.
3. Каталог данных агента (`data_dir`, там `reserve/guest.pkg` и `reserve/out/base-*.db`) — каталог файла базы
   (`kernel.path`): база агента — `<каталог данных>/bot.db`.
4. Соседи: `keys` — `fake(package.api.Keys)`, `session` — `fake(package.api.Session)`, `record` —
   `fake(record.api.Record)` (только `envelope`), `engine` — `fake(fsm.engine.Engine)` (`view` — проекции из
   словаря стенда, `send` — в журнал стенда, `due` — от подставных часов, `executor` — принимается молча), `peers`,
   `devices`, `telegram` — `fake(<модуль>.api.Api)`; `resolver`, `routing`, `token` — `fake` узких протоколов
   `package/ports.py` (операций у владельцев нет); `journal` — настоящее хранилище журнала (`journal.store.build`)
   над той же базой, обёрнутое записью порядка вызовов; `conf` и `settings` — настоящий `kernel.conf.Files` над
   временным каталогом с объявлениями резерва.
5. Признаки — проекциями движка по договору: «пара есть» — `PairView.state == "linked"` и ключи у `keys`; «журнал
   есть» — захват хранилища включён (`capture_put(True)`) и `JrnView.capture`; «мой гость её пользователей» —
   `InView.state == "serving"`; `st` второй стороны — `SessionView.peer_st` с моментом `peer_st_at` (`peer_put`).
6. Часть `ui` в запечатанном пакете — двоичная часть `ui` (`Seal.open_blob(..., "ui")`).
7. Разовый ключ процесса открытия (`seal_k_to`, `open_sealed_k`) — пара X25519 (`nacl.public.PrivateKey`), 32 байта.
8. Реестр — настоящий (записи таблиц — только тех, что есть в базе стенда: схема ядра и журнал) и по игрушечной
   таблице на каждое правило реплики (`toy_*`, владелец `agent.toy`), таблица состояния `st_toy`.
9. Ключ переезда `M` — 16 байт, ключ пакета `K` — 32 (`pair.keys.model.M_LEN`, `K_LEN`); отпечаток `M` — 16 знаков
   hex.
"""
from __future__ import annotations

import base64
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import IfaceImage, ImagePeer, Opt
from awgbot.agent.reserve.fsm import engine as engine_api
from awgbot.agent.reserve.fsm.table import Due, Event
from awgbot.agent.reserve.fsm.views import BackView, InView, JrnView, OutView, PairView, SessionView
from awgbot.agent.reserve.journal.store.api import Counters
from awgbot.agent.reserve.journal.store.schema import TABLES as JRN_DDL
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.package import api as package_api
from awgbot.agent.reserve.package import ports
from awgbot.agent.reserve.record import api as record_api
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.resolver.model import Admin
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.agent.wire.pair.words import Pkg, PkgBad, PkgOk
from awgbot.proto import owners
from awgbot.proto.types import Fd
from tests5.kit import FakeClock, fake, kernel_db

# ── заглушки секретов: собраны в коде, не настоящие ─────────────────────────
M1 = b"\x11" * 16                      # ключ переезда, поколение 1
K1 = b"\x22" * 32                      # ключ пакета, поколение 1
M2 = b"\x33" * 16
K2 = b"\x44" * 32
ALIEN = b"\x99" * 32                   # чужой ключ пакета
ALIEN_M = b"\x99" * 16                 # чужой ключ переезда
MF1 = "00000000000000f1"               # отпечаток `M` — заглушка
MF2 = "00000000000000f2"
DNS_TOKEN = "DUMMY-dns-token-0123456789"
DNS = DnsConf(provider="cloudflare", name="vpn.example.org", token=DNS_TOKEN)   # type: ignore[arg-type]
SECRET_COL = "DUMMY-device-private-key"
UI1 = b"DUMMY-ui-part-1"
UI2 = b"DUMMY-ui-part-2"
EPISODE = "0123456789abcdef"

IFACE_PRIV = base64.b64encode(b"\xab" * 32).decode()
PEER_PUB = base64.b64encode(b"\xbc" * 32).decode()
PEER_PSK = base64.b64encode(b"\xcd" * 32).decode()
ADMIN_ADDRS = ["198.51.100.2"]
RESOLVER = Admin(addr="198.51.100.53", installed=True, serving=True)               # type: ignore[arg-type]
BOT_TOKEN = "DUMMY:bot-token-0123456789"


def image(name: str = "awg0", peers: int = 1, opts: Sequence[tuple[str, str]] = (("Jc", "4"), ("I1", "DUMMY"))
          ) -> IfaceImage:
    """Образ интерфейса основы (заглушки ключей, адреса пиров из документационной сети)."""
    users = tuple(ImagePeer(pub=PEER_PUB, psk=PEER_PSK, ip=f"198.51.100.{10 + i}")      # type: ignore[arg-type]
                  for i in range(peers))
    return IfaceImage(name=name, addr="198.51.100.1/24", port=51820, priv=IFACE_PRIV,     # type: ignore[arg-type]
                      mtu=None, opts=tuple(Opt(key=k, value=v) for k, v in opts), peers=users)


# ── игрушечный реестр: по таблице на каждое правило реплики ─────────────────
TOY_REGISTRY = """
[db.toy_dec]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 10 }

[db.toy_out]
owner = "agent.toy"
jrn = "местное"
backup = "out"
replica = { pkg = "out", merge = "cur" }
id = { column = "id", order = 20 }

[db.toy_hist]
owner = "agent.toy"
jrn = "история"
backup = "in"
replica = { pkg = "in", merge = "append" }
id = { column = "id", order = 30 }
history = { at = "archived_at" }

[db.toy_sec]
owner = "agent.toy"
jrn = { private_key = "секрет", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 40 }
hidden = ["private_key"]
trim = { private_key = "" }

[db.toy_trim]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 50 }
trim = { label = "", mode = 0 }

[db.toy_rows]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
rows = { provider = ["telegram"] }
id = { column = "id", order = 60 }

[db.toy_key]
owner = "agent.toy"
jrn = { token = "секрет", code = "секрет", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 70 }
hidden = ["token", "code"]

[state.st_toy]
owner = "agent.toy"
keys = ["toy_choice", "toy_mark"]
jrn = { toy_choice = "решение" }
replica = { toy_choice = "in" }
"""

TOY_DDL: tuple[str, ...] = (
    "CREATE TABLE toy_dec (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', data BLOB)",
    "CREATE TABLE toy_out (id INTEGER PRIMARY KEY, v TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_hist (id INTEGER PRIMARY KEY, what TEXT NOT NULL DEFAULT '',"
    " archived_at TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_sec (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '',"
    " private_key TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_trim (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', label TEXT NOT NULL DEFAULT '',"
    " mode INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE toy_rows (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_key (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', token TEXT,"
    " code TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE st_toy (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
)

def registry(present: set[str] | None = None) -> owners.Registry:
    """Настоящий реестр (записи таблиц — только тех, что есть в базе стенда: схема ядра и журнал) и игрушечные
    записи (п. 8)."""
    real = owners.load()
    toy = owners.parse(TOY_REGISTRY)
    mine = tuple(r for r in real.records if r.kind != "db" or present is None or r.name in present)
    return owners.Registry(mine + toy.records, real.state + toy.state, real.prefixes)


class Recorder:
    """Хранилище журнала, у которого записывается порядок вызовов (общий журнал стенда `order`)."""

    def __init__(self, inner: Any, order: list[str]) -> None:
        self._inner = inner
        self._order = order

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr

        def call(*args: Any, **kwargs: Any) -> Any:
            self._order.append(f"journal.{name}")
            return attr(*args, **kwargs)
        return call


def default_views() -> dict[type, Any]:
    return {
        OutView: OutView(state="home", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
                         tg_checked=False),
        InView: InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None, relay_until=None,
                       tg=None, keep=None, why=None),
        PairView: PairView(state="linked", role="inviter", id="DUMMYpair0000001", peer="Beta", expires=None,
                           sessions=1, confirmed=True),
        SessionView: SessionView(up=True, since=None, down_since=None, peer_st=None, peer_st_at=None,
                                 peer_version="4.9.0", line_peer=""),
        JrnView: JrnView(role="holder", epoch=0, holder="self", fence=(), applied=0, acked=0, capture=False),
        BackView: BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=False,
                           hold_until=None),
    }


def peer_st(pkg: StPkg = StPkg(gen=0, fp="")) -> St:
    """Последнее `st` второй стороны: на связи, готова, о моём пакете — `pkg`."""
    return St(ready=True, name="Beta", version="4.9.0", gen=2, ports=(51820,), host="beta.example.org", you="",
              admin=(), admin_opened=False, gw=False, tg_path=False, out="home", inn="idle", ep="",
              pkg=pkg, healthy=True, can_return=True, online=0, mem_free=0)


@dataclass
class Rig:
    tmp_path: Path
    name: str
    kernel: Kernel
    clock: FakeClock
    registry: owners.Registry
    journal: Any                         # настоящее хранилище журнала (без записи порядка)
    keys: Any
    session: Any
    record: Any
    engine: Any
    peers: Any
    devices: Any
    resolver: Any
    telegram: Any
    routing: Any
    token: Any
    conf: Files
    order: list[str] = field(default_factory=list)
    said: list[Any] = field(default_factory=list)
    sent_events: list[tuple[str, Event]] = field(default_factory=list)
    views: dict[type, Any] = field(default_factory=default_views)
    up: bool = True
    dns: DnsConf | None = None
    ui: bytes | None = UI1
    images: list[IfaceImage] = field(default_factory=lambda: [image()])
    lists: dict[str, list[str]] = field(default_factory=lambda: {"ru": ["198.51.100.0/24"]})
    bot_token: str | None = BOT_TOKEN
    upstreams: list[str] = field(default_factory=list)
    moving: str | None = None
    package: Any = None
    st_n: int = 0
    settings: Any = None                 # источник файлов настроек; не задан — `conf`

    # ── соседи по сценарию ──────────────────────────────────────────────────
    def set_view(self, view: type, /, **over: Any) -> None:
        from dataclasses import replace
        self.views[view] = replace(self.views[view], **over)

    def peer_put(self, st: St | None) -> None:
        """Пришло `st` второй стороны: проекция сессии с ним и моментом приёма (новое `st` — новый момент)."""
        self.st_n += 1
        self.set_view(SessionView, peer_st=st, peer_st_at=None if st is None else f"{self.clock.moment()}#{self.st_n}")

    def keys_put(self, m: bytes | None, k: bytes | None, gens: tuple[int, int], mf: str) -> None:
        for op, value in (("m", m), ("k", k), ("gens", gens)):
            self.keys.reset(op).answer(op, value)
        self.keys.reset("m_print").answer_with("m_print", lambda m: mf)

    def journal_on(self) -> None:
        """Пара с журналом: захват включён, база — держатель эпохи."""
        self.journal.capture_put(True)
        meta = self.journal.meta()
        self.set_view(JrnView, role=meta.role, epoch=meta.epoch, holder=meta.holder, capture=True)

    # ── база: запись решений своим SQL ──────────────────────────────────────
    def write(self, sql: str, args: Sequence[Any] = (), *, owner: str = "toy") -> None:
        with self.kernel.tx(owner=owner) as cur:
            cur.execute(sql, tuple(args))

    def rolled_back(self, sql: str, args: Sequence[Any] = (), *, owner: str = "toy") -> None:
        class _Back(Exception):
            pass
        try:
            with self.kernel.tx(owner=owner) as cur:
                cur.execute(sql, tuple(args))
                raise _Back()
        except _Back:
            pass

    # ── что ушло второй стороне ────────────────────────────────────────────
    def pkg_words(self, gen: int | None = None) -> list[Pkg]:
        """Части последнего (или названного) поколения, ушедшие по сессии, по порядку."""
        words = [w for w in self.said if isinstance(w, Pkg)]
        if not words:
            return []
        g = words[-1].gen if gen is None else gen
        return [w for w in words if w.gen == g]

    def blob(self, gen: int | None = None) -> bytes:
        words = self.pkg_words(gen)
        assert words, "пакет не уходил"
        return bytes.fromhex("".join(w.blob for w in words))

    def answers(self) -> list[Any]:
        return [w for w in self.said if isinstance(w, (PkgOk, PkgBad))]

    def events_of(self, kind: str) -> list[Event]:
        return [e for m, e in self.sent_events if m == "out" and e.kind == kind]

    def rebuild(self) -> Any:
        """Процесс перезапущен: новый пакет той же сборкой над той же базой и теми же соседями."""
        self.package = build_package(self)
        return self.package

    def guest_pkg(self) -> Path:
        return Path(self.kernel.path).parent / "reserve" / "guest.pkg"



def secret_texts() -> list[str]:
    """Секреты стенда во всех видах, в каких они могли бы утечь в текст."""
    out: list[str] = [DNS_TOKEN, SECRET_COL, IFACE_PRIV, PEER_PSK, BOT_TOKEN]
    for raw in (M1, K1, M2, K2):
        out += [raw.hex(), base64.b64encode(raw).decode(), repr(raw)]
    return out


def deliver(src: Rig, dst: Rig, words: Sequence[Pkg] | None = None) -> Any:
    """Части пакета `src` — слову второй стороны `dst`; ответ `dst` (`pkg_ok` / `pkg_bad`) или `None`."""
    before = len(dst.answers())
    for w in (src.pkg_words() if words is None else words):
        dst.package.word_in(w)
    got = dst.answers()[before:]
    assert len(got) <= 1, f"на один пакет — больше одного ответа: {got!r}"
    return got[0] if got else None


def seal() -> Any:
    from awgbot.agent.reserve.package import build
    return build.seal()


def ui_of(blob: bytes, k: bytes) -> bytes | None:
    """Часть `ui` запечатанного пакета (п. 6); нет — `None`."""
    from awgbot.agent.reserve.package.model import PkgFailed
    try:
        return bytes(seal().open_blob(blob, k, "ui"))
    except PkgFailed as e:
        assert e.fault == "parts", f"часть `ui` не открылась: {e.fault}"
        return None


def eph_pair() -> tuple[bytes, bytes]:
    """(закрытый, открытый) разовый ключ процесса открытия (п. 7)."""
    from nacl.public import PrivateKey
    sk = PrivateKey.generate()
    return bytes(sk), bytes(sk.public_key)


def build_package(rig: Rig) -> Any:
    from awgbot.agent.reserve.package import build
    return build.build(rig.kernel, rig.registry, rig.keys, rig.session, Recorder(rig.journal, rig.order), rig.record,
                       rig.engine, rig.peers, rig.devices, rig.resolver, rig.telegram, rig.conf,
                       settings=rig.conf if rig.settings is None else rig.settings,
                       routing=rig.routing, token=rig.token, clock=rig.clock.clock, mono=rig.clock.monotonic,
                       data_dir=str(Path(rig.kernel.path).parent))


def _ui_fd(rig: Rig) -> Callable[..., Any]:
    def export(scope: str) -> Fd:
        rig.order.append(f"telegram.ui_export:{scope}")
        if rig.ui is None:
            from awgbot.proto.errors import ApiError
            raise ApiError("failed", {"why": "no_adapter"})
        r, w = os.pipe()
        os.write(w, rig.ui)
        os.close(w)
        return Fd(r)
    return export


def make(tmp_path: Path, name: str = "a", *, keys: bool = True, journal: bool = False,
         defaults: bool = True) -> Rig:
    """Пакет над новой базой `<name>/bot.db`; соседи — по сценарию стенда (пара есть, сессия жива, дома)."""
    root = tmp_path / name
    root.mkdir()
    kernel = kernel_db(root / "bot.db")
    with kernel.tx(immediate=True) as cur:
        for statement in TOY_DDL:
            cur.execute(statement)
        kschema.ensure(kernel.conn(), JRN_DDL)
    reg = registry(tables(kernel.conn()))
    keep = root / "reserve-jrn"
    keep.mkdir()
    from awgbot.agent.reserve.journal.store import build as store_build
    store = store_build.build(kernel, reg, fake(Counters, "traffic"), str(keep), guest=False)
    kernel.rehook()
    # база живого агента: первая же фиксация на свежей базе заводит счётчик номеров журнала (`sqlite_sequence`), и
    # реплика до неё отличалась бы от реплики после — у агента эта фиксация давно прошла
    with kernel.tx(owner="toy") as cur:
        cur.execute("DELETE FROM toy_dec")
    clock = FakeClock()
    conf_root = root / "etc"
    conf_root.mkdir()
    conf = Files(conf_root)
    conf.declare(RESERVE_SETTINGS)
    rig = Rig(tmp_path=tmp_path, name=name, kernel=kernel, clock=clock, registry=reg, journal=store,
              keys=fake(package_api.Keys), session=fake(package_api.Session), record=fake(record_api.Record),
              engine=fake(engine_api.Engine), peers=fake(peers_api.Api), devices=fake(devices_api.Api),
              resolver=fake(ports.Resolver), telegram=fake(telegram_api.Api), routing=fake(ports.Routing),
              token=fake(ports.BotToken), conf=conf)
    if keys:
        rig.keys_put(M1, K1, (1, 1), MF1)
    else:
        rig.keys_put(None, None, (0, 0), "")

    def say(word: Any) -> bool:
        rig.order.append(f"session.say:{type(word).KIND}")
        if not rig.up:
            return False
        rig.said.append(word)
        return True

    rig.session.answer_with("say", say)
    rig.session.answer_with("alive", lambda: rig.up)
    rig.record.answer_with("envelope", lambda: rig.dns)

    def view(kind: type, cur: sqlite3.Cursor | None = None) -> Any:
        if kind not in rig.views:
            raise AssertionError(f"стенд не знает проекцию {kind.__name__}")
        return rig.views[kind]

    def send(machine: str, event: Event, cur: sqlite3.Cursor | None = None) -> str:
        rig.sent_events.append((machine, event))
        return "T"

    def due(seconds: float) -> Due:
        from datetime import timedelta
        at = (clock.now() + timedelta(seconds=seconds)).isoformat(timespec="seconds")
        return Due(at=at, mono=clock.monotonic() + seconds, boot="DUMMYboot")

    rig.engine.answer_with("view", view)
    rig.engine.answer_with("send", send)
    rig.engine.answer_with("due", due)
    rig.engine.answer("executor", None)
    if defaults:
        rig.peers.answer_with("package_image", lambda: list(rig.images))
        rig.devices.answer("admin_addresses", ADMIN_ADDRS)
        rig.peers.answer_with("addrs", lambda iface: [i.addr for i in rig.images if i.name == iface])
        rig.resolver.answer("admin", RESOLVER)
        rig.resolver.answer_with("upstreams", lambda: list(rig.upstreams))
        rig.resolver.answer_with("moving_addr", lambda: rig.moving)
        rig.telegram.answer_with("ui_export", _ui_fd(rig))
        rig.routing.answer_with("lists_export", lambda: dict(rig.lists))
        rig.token.answer_with("bot_token", lambda: rig.bot_token)
    if journal:
        rig.journal_on()
    rig.package = build_package(rig)
    return rig


def replica_db(tmp_path: Path, raw: bytes, name: str = "replica.db") -> sqlite3.Connection:
    """Байты реплики — открытой базой для чтения."""
    path = tmp_path / name
    path.write_bytes(raw)
    return sqlite3.connect(str(path))


def tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


__all__ = ["ADMIN_ADDRS", "ALIEN", "ALIEN_M", "BOT_TOKEN", "DNS", "DNS_TOKEN", "EPISODE", "K1", "K2", "M1", "M2",
           "MF1", "MF2",
           "RESOLVER", "Recorder", "Rig", "SECRET_COL", "TOY_DDL", "TOY_REGISTRY", "UI1", "UI2", "build_package",
           "default_views", "deliver", "eph_pair", "image", "make", "peer_st", "registry", "replica_db", "seal",
           "secret_texts",
           "tables", "ui_of"]
