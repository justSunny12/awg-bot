"""Стенд модуля копий агента: пустая база ядра с таблицами состояния, часы под рукой
теста, файлы — во временном каталоге, подставные соседи — слоты, резерв, почта, метка
копии, выпуск копии, шифрование, служба хоста, настройки и шаги, которые прежний слой
даёт подменить.

Соседи пишут в общий журнал `calls` (что и в каком порядке звал модуль). Шифрование —
подставное: подпись, режим и метка фразы (отпечаток, не сама фраза), чужая фраза —
отказ расшифровки. Исход правила приёма кодом — `World.verdict`, его слова —
`DUMMY-<код>`; код отказа перехода по словам — `World.release_why`.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, NoReturn, Sequence

from awgbot.agent.backups._accept import Verdict
from awgbot.agent.backups.live import Live
from awgbot.agent.backups.ops import Backups, Ports
from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.util import dbnames

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)
MAGIC = b"DUMMYBK"


class MailDown(Exception):
    """Отказ «почты» — класс соседа, не модуля."""


class ReleaseDown(Exception):
    """Отказ «выпуска» — класс соседа, не модуля."""


@dataclass
class Gw:
    id: int
    link_if: str
    label: str = ""
    name: str = ""


@dataclass
class Account:
    login: str = "box@example.org"


@dataclass
class World:
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    gateways: dict[int, Gw] = field(default_factory=dict)
    seen: dict[int, str] = field(default_factory=dict)
    keep: dict[int, dict[str, Any]] = field(default_factory=dict)
    sessions: set[int] = field(default_factory=set)
    caps: dict[int, list[str]] = field(default_factory=dict)
    joining: tuple[int, str] | None = None
    invite: bool = False
    rekeying: set[int] = field(default_factory=set)
    away: Exception | None = None
    account: Account | None = None
    send_fails: Exception | None = None
    check_err: str = ""
    release_plan: dict[str, Any] = field(default_factory=lambda: {"kind": "same", "error": "", "release": None})
    awg_conf: str | None = "[Interface]\nPrivateKey = DUMMY\n"
    snapshot: Callable[[Path], bytes | None] = lambda path: b"DUMMY-DB"
    enabled: bool = True
    channel: Any = "telegram"
    settle: int = 600
    wait_min: int = 15
    verdict: Verdict = field(default_factory=Verdict)
    release_why: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    fetch_fails: Exception | None = None
    bots: dict[int, str] = field(default_factory=dict)
    no_bots: set[int] = field(default_factory=set)
    refusal: dict[str, Any] | None = None
    waits: Exception | None = None                         # ждём правки журнала: отказ словами
    waiting: dict[str, Any] | None = None                  # он же данными договора
    install_busy: bool = False
    spawn_fails: Exception | None = None
    guest: bool = False
    planned: bool = True
    running: bool = False
    mail_fails: Exception | None = None
    mail_said: str = ""                                  # копия кнопкой письмом: слова отказа почты (пусто — ушло)


def _tag(kw: dict[str, Any]) -> bytes:
    return hashlib.sha256(str(kw.get("passphrase") or "").encode()).digest()[:8]


class _Slots:
    def __init__(self, w: World) -> None:
        self.w = w

    def gateways(self) -> list[Gw]:
        return [self.w.gateways[n] for n in sorted(self.w.gateways)]

    def gateway(self, slot: int) -> Gw | None:
        return self.w.gateways.get(int(slot))

    def name(self, gw: Gw) -> str:
        return gw.name or f"gw{gw.id}"

    def seen(self, slot: int) -> str:
        return self.w.seen.get(slot, "")

    def keep(self, slot: int) -> dict[str, Any]:
        return dict(self.w.keep.get(slot, {}))

    def session(self, slot: int) -> bool:
        return slot in self.w.sessions

    def caps(self, slot: int) -> list[str]:
        return self.w.caps.get(slot, [])

    def join_busy(self) -> tuple[int, str] | None:
        self.w.calls.append(("join_busy",))
        return self.w.joining

    def rekey_active(self, slot: int) -> bool:
        self.w.calls.append(("rekey_active", slot))
        return slot in self.w.rekeying

    def bot(self, slot: int) -> str:
        return self.w.bots.get(slot, "")

    def no_bot(self, slot: int) -> bool:
        return slot in self.w.no_bots


class _Reserve:
    def __init__(self, w: World) -> None:
        self.w = w

    def peer(self) -> dict[str, Any] | None:
        return None

    def invite_live(self) -> bool:
        self.w.calls.append(("invite_live",))
        return self.w.invite

    def refuse_if_away(self) -> None:
        if self.w.away is not None:
            raise self.w.away

    def refusal(self) -> dict[str, Any] | None:
        return self.w.refusal

    def refuse_if_waiting(self) -> None:
        if self.w.waits is not None:
            raise self.w.waits

    def waiting(self) -> dict[str, Any] | None:
        return self.w.waiting


class _Mail:
    def __init__(self, w: World) -> None:
        self.w = w

    def account(self) -> Account | None:
        return self.w.account

    def send(self, account: Any, to: str, subject: str, body: str, attachments: list[tuple[str, bytes]]) -> None:
        if self.w.send_fails is not None:
            raise self.w.send_fails
        self.w.calls.append(("send", to, subject, body, [n for n, _ in attachments]))

    def mark_ok(self) -> None:
        self.w.calls.append(("mark_ok",))

    def refuse(self, text: str) -> NoReturn:
        raise MailDown(text)


class _Label:
    def __init__(self, st: "Stand") -> None:
        self.st = st

    def build(self, role: str) -> dict[str, Any]:
        return {"schema": 2, "role": role}

    def read(self, plain: bytes) -> dict[str, Any] | None:
        try:
            got = json.loads(plain)
        except ValueError:
            return None
        return got if isinstance(got, dict) else None

    def check(self, label: dict[str, Any] | None, *, admin_id_copy: str, chat: bool, db: bytes | None = None) -> str:
        return self.st.w.check_err

    def verdict(self, label: dict[str, Any] | None, *, admin_id_copy: str, chat: bool,
                db: bytes | None = None) -> Verdict:
        self.st.w.calls.append(("verdict", chat))
        return self.st.w.verdict

    def words(self, verdict: Verdict) -> str:
        return "" if verdict.ok else f"DUMMY-{verdict.why}"

    def step_refused(self, why: str, detail: str, keys: Sequence[str] = ()) -> str:
        return f"DUMMY-step-{why}"

    def env_admin_id(self, raw_env: bytes | None) -> str:
        return ""

    def installed_digest(self) -> str:
        return ""

    def root_dir(self) -> str:
        return str(self.st.root / "root")


class _Release:
    def __init__(self, w: World) -> None:
        self.w = w

    def meta_cache(self) -> Any:
        return None

    def plan(self, label: dict[str, Any], *, meta_cache: Any, installed_release: bool) -> dict[str, Any]:
        self.w.calls.append(("release_plan", dict(label)))
        return dict(self.w.release_plan)

    def public(self, rel: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in rel.items() if k != "release"}

    def same(self) -> str:
        return "same"

    def fetch(self, rel: dict[str, Any]) -> str:
        self.w.calls.append(("fetch",))
        if self.w.fetch_fails is not None:
            raise self.w.fetch_fails
        return "/nonexistent/DUMMY-release.tgz"

    def refuse(self, text: str) -> NoReturn:
        raise ReleaseDown(text)

    def why(self, text: str, version: str) -> tuple[str, dict[str, Any]] | None:
        return self.w.release_why.get(text)


class _Crypt:
    def magic(self) -> bytes:
        return MAGIC

    def mode(self, blob: bytes) -> str:
        if not blob.startswith(MAGIC):
            raise ValueError("DUMMY")
        mode = blob[len(MAGIC):len(MAGIC) + 1]
        if mode == b"R":
            return "random"
        if mode == b"P":
            return "passphrase"
        raise ValueError("DUMMY")

    def encrypt(self, raw: bytes, kwargs: dict[str, Any]) -> bytes:
        return MAGIC + b"P" + _tag(kwargs) + raw

    def decrypt(self, blob: bytes, kwargs: dict[str, Any]) -> bytes:
        head = len(MAGIC) + 1
        if blob[head:head + 8] != _tag(kwargs):
            raise ValueError("DUMMY wrong key")
        return blob[head + 8:]


class _Files:
    def read(self, path: Path) -> bytes:
        return Path(path).read_bytes()

    def read_text(self, path: Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    def glob(self, folder: Path, pattern: str) -> list[Path]:
        return list(Path(folder).glob(pattern))

    def conf_yamls(self, conf_dir: Path) -> list[str]:
        return sorted(str(p) for p in Path(conf_dir).glob("*.yaml") if not p.name.startswith("."))

    def mtime(self, path: Path) -> float:
        return Path(path).stat().st_mtime

    def exists(self, path: str | Path) -> bool:
        return os.path.exists(path)

    def mkdir(self, path: Path, mode: int | None = None) -> None:
        Path(path).mkdir(parents=True, exist_ok=True)

    def write_new(self, path: Path, data: bytes) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)

    def write_text(self, path: Path, text: str) -> None:
        Path(path).write_text(text, encoding="utf-8")

    def write_private(self, path: Path, data: bytes) -> None:
        self.write_new(path, data)

    def chmod(self, path: Path, mode: int) -> None:
        Path(path).chmod(mode)

    def unlink(self, path: Path) -> None:
        Path(path).unlink()

    def open_read(self, path: Path) -> int:
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW)


class Host:
    def __init__(self, w: World, root: Path) -> None:
        self.w = w
        self.root = root

    def backup_files(self, main: str, links: Sequence[str], pair: str | None) -> list[tuple[str, bytes]]:
        """Как выгрузка службы хоста: конфиг сервера — из мира (`awg_conf`, `None` — его нет),
        стороны линков и линк пары — файлами каталогов стенда; файла нет — его нет в ответе."""
        out: list[tuple[str, bytes]] = []
        if self.w.awg_conf is not None:
            out.append((f"awg/{main}.conf", self.w.awg_conf.encode("utf-8")))
        names = [x for link in links for x in ((f"root/gw-{link}.conf", self.root / "root" / f"gw-{link}.conf"),
                                                (f"awg/{link}.conf", self.root / "awg" / f"{link}.conf"))]
        if pair is not None:
            names.append((f"awg/{pair}.conf", self.root / "awg" / f"{pair}.conf"))
        out += [(name, path.read_bytes()) for name, path in names if path.exists()]
        return out

    def restore(self, copy: str, release: str, version: str) -> None:
        if self.w.spawn_fails is not None:
            raise self.w.spawn_fails
        self.w.calls.append(("restore", copy, release, version))

    def install_busy(self) -> bool:
        return self.w.install_busy


class _Setup:
    def __init__(self, st: "Stand") -> None:
        self.st = st

    def db_path(self) -> Path:
        return self.st.root / "bot.db"

    def db_file(self) -> str | None:
        return str(self.st.root / "bot.db")

    def conf_dir(self) -> Path:
        return self.st.root / "conf"

    def env_path(self) -> Path | None:
        return self.st.root / "env"

    def backup_dir(self) -> Path:
        return self.st.root / "backups"

    def data_dir(self) -> Path:
        return self.st.root / "data"

    def base_dir(self) -> Path:
        return self.st.root / "base"

    def awg_dir(self) -> str:
        return str(self.st.root / "awg")

    def awg_interface(self) -> str:
        return "awg0"

    def backup_enabled(self) -> bool:
        return self.st.w.enabled

    def backup_channel(self) -> Any:
        return self.st.w.channel

    def event_settle_s(self) -> int:
        return self.st.w.settle

    def restore_wait_min(self) -> int:
        return self.st.w.wait_min

    def guest(self) -> bool:
        return self.st.w.guest

    def planned_passed(self) -> bool:
        return self.st.w.planned


class _Hooks:
    def __init__(self, st: "Stand") -> None:
        self.st = st

    def snapshot(self, path: Path) -> bytes | None:
        return self.st.w.snapshot(path)

    def make(self) -> list[str]:
        self.st.w.calls.append(("make",))
        return self.st.bk._make_paths()

    def rekey_busy(self) -> Any:
        return self.st.bk.rekey_busy()

    def wait(self) -> dict[str, Any]:
        return self.st.bk.restore_wait()

    def channel(self) -> str:
        return self.st.bk.channel()

    def event_take(self) -> dict[str, Any] | None:
        return self.st.bk.event_take()

    def event_paths(self, due: dict[str, Any]) -> list[str]:
        return self.st.bk.event_paths(due)

    def event_done(self, at: str) -> None:
        self.st.w.calls.append(("event_done", at))
        self.st.bk.event_done(at)

    def event_covered(self, made_at: str) -> None:
        self.st.w.calls.append(("event_covered", made_at))
        self.st.bk.event_covered(made_at)

    def mail_copy(self, paths: list[str], due: dict[str, Any] | None) -> None:
        if self.st.w.mail_fails is not None:
            raise self.st.w.mail_fails
        self.st.w.calls.append(("mail_copy", [os.path.basename(p) for p in paths], due is not None))

    def mail_now(self, paths: list[str]) -> str:
        self.st.w.calls.append(("mail_now", [os.path.basename(p) for p in paths]))
        return self.st.w.mail_said

    def running(self) -> bool:
        return self.st.w.running

    def running_set(self, on: bool) -> None:
        self.st.w.calls.append(("running", on))
        self.st.w.running = on


class Stand:
    def __init__(self, root: Path, *, live: Live | None = None) -> None:
        self.root = root
        for d in ("conf", "data", "awg", "root"):
            (root / d).mkdir(parents=True, exist_ok=True)
        self.db = root / "state.db"
        self.kernel = Kernel(self.db, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.kinds: list[str] = []
        self.kernel.on_commit(self.kinds.append)
        self.w = World()
        self.host = Host(self.w, root)
        self.files = _Files()
        self.ports = Ports(slots=_Slots(self.w), reserve=_Reserve(self.w), mail=_Mail(self.w), label=_Label(self),
                           release=_Release(self.w), crypt=_Crypt(), files=self.files, host=self.host,
                           setup=_Setup(self), hooks=_Hooks(self), site=_NoSite(), live=live or Live(), rows=dbnames)
        self.bk = Backups(self.kernel, clock=self.clock, ports=self.ports)

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def plant(self, key: str, value: str) -> None:
        with self.kernel.tx():
            state.put(self.kernel.conn(), key, value)

    def close(self) -> None:
        self.kernel.close()


class _NoSite:
    """Плана в тестах модуля не строим: осмотр до плана доходит только через прежний слой."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"план восстановления не нужен стенду: {name}")
