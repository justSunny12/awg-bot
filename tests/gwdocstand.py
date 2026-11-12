"""Стенд модулей шлюза агента (документ, сопряжение, копия настроек, команда
обновления, доклад): база прежнего слоя — словарь в памяти, часы под рукой
теста, подставные соседи и хост.

Соседи ведут себя по своему договору ровно настолько, насколько их читает
модуль: прежние методы агента — атрибуты `Svc` (тест ставит свои), обвязка
шлюза — `Guard` помнит вызовы и отвечает тем, что положил тест, файлы — словарь
путей. Сопряжение — настоящими эфемерными ключами (`agent/kernel/joinsas`).
"""
from __future__ import annotations

import contextlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator

from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.cfg.ops import Ports as CfgPorts
from awgbot.agent.gw.join.ops import Join
from awgbot.agent.gw.join.ops import Ports as JoinPorts
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep.ops import Ports as KeepPorts
from awgbot.agent.gw.report.ops import Ports as ReportPorts
from awgbot.agent.gw.report.ops import Report
from awgbot.agent.gw.upd.ops import Ports as UpdPorts
from awgbot.agent.gw.upd.ops import Upd
from awgbot.agent.kernel.clock import STORE_TZ, Clock

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)


class MemDb:
    """Состояние «ключ → строка», как у прежней базы: то же значение не пишется."""

    def __init__(self) -> None:
        self.state: dict[str, str] = {}
        self.writes: list[str] = []

    def get_state(self, key: str) -> str | None:
        return self.state.get(key)

    def set_state(self, key: str, value: str) -> bool:
        if self.state.get(key) == value:
            return False
        self.state[key] = value
        self.writes.append(key)
        return True

    def get_state_json(self, key: str, default: Any) -> Any:
        try:
            data = json.loads(self.get_state(key) or "null")
        except ValueError:
            data = None
        return data if isinstance(data, type(default)) else type(default)(default)

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class Now:
    def __init__(self) -> None:
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


class Svc:
    """Прежние методы агента: всё, что модуль зовёт портом `Svc`, — атрибутом.
    Тест подменяет нужное (`stand.svc.link_text = lambda: …`)."""

    def __init__(self, db: MemDb) -> None:
        self._db = db
        self.files: dict[str, str] = {}
        self.rk: dict[str, Any] = {}
        self.calls: list[tuple[Any, ...]] = []
        self.keep_sec = ""
        self.account: Any = None

    # памятка прежним помощником
    def cfg_json(self, key: str) -> dict[str, Any]:
        return self._db.get_state_json(key, {}) or {}

    def cfg_json_set(self, key: str, value: dict[str, Any]) -> None:
        self._db.set_state(key, json.dumps(value, ensure_ascii=False) if value else "")

    def link_text(self) -> str:
        return ""

    def link_address(self) -> str:
        return ""

    def uplink_print(self, **kw: Any) -> str:
        return ""

    def uplink_apply(self, value: dict[str, Any], **kw: Any) -> dict[str, Any]:
        self.calls.append(("uplink_apply", kw))
        return {"ok": True, "error": "", "state": "applied"}

    def uplink_pending_put(self, value: dict[str, Any]) -> dict[str, Any]:
        self.files["uplink.pending"] = str(value.get("conf") or "")
        return {k: v for k, v in value.items() if k != "conf"}

    def uplink_pending_fill(self, value: dict[str, Any]) -> dict[str, Any]:
        return value if "conf" in value else {**value, "conf": self.files.get("uplink.pending", "")}

    def uplink_pending_drop(self) -> None:
        self.files.pop("uplink.pending", None)

    def rekey_state(self) -> dict[str, Any]:
        return dict(self.rk)

    def rk_save(self, st: dict[str, Any]) -> None:
        self.rk = dict(st or {})

    def rk_path(self, name: str) -> str:
        return name

    def rk_drop_files(self) -> None:
        self.files.pop("rekey.next", None)
        self.files.pop("rekey.prev", None)

    def write_private(self, path: str, text: str) -> None:
        self.files[path] = text

    def carries_traffic(self) -> bool:
        return False

    def join_next_open(self, msg: dict[str, Any]) -> dict[str, Any]:
        return msg

    def keep_section(self) -> str:
        return self.keep_sec

    def keep_question(self) -> dict[str, Any] | None:
        return None

    def email_account(self) -> Any:
        return self.account

    def email_save(self, *a: Any) -> None:
        self.calls.append(("email_save", a))

    def email_check(self) -> tuple[bool, str]:
        return True, ""

    def uplink_if(self, *a: Any) -> str:
        return "awgup"


class Guard:
    error = RuntimeError

    def __init__(self) -> None:
        self.hs: tuple[str, float | None] = ("ok", 10.0)

    def handshake_state(self, iface: str) -> tuple[str, float | None]:
        return self.hs


class Host:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.token = ""

    def apply_lock(self) -> Any:
        return self.lock

    def bot_token(self) -> str:
        return self.token

    def check_link_rekey(self, conf: str, standing: str) -> Any:
        raise AssertionError("стенд проверку ключей не зовёт")


@dataclass
class Stand:
    db: MemDb = field(default_factory=MemDb)
    now: Now = field(default_factory=Now)

    def __post_init__(self) -> None:
        self.clock = Clock(now=self.now)
        self.svc = Svc(self.db)
        self.guard = Guard()
        self.host = Host()

    def cfg(self) -> Cfg:
        return Cfg(clock=self.clock, ports=CfgPorts(db=lambda: self.db, svc=self.svc,  # type: ignore[arg-type]
                                                     guard=self.guard, host=self.host))  # type: ignore[arg-type]


# ── сопряжение ───────────────────────────────────────────────────────────────

class JoinFiles:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.status: dict[str, Any] = {}

    def read(self) -> dict[str, Any]:
        return dict(self.data)

    def write(self, data: dict[str, Any]) -> None:
        self.data = dict(data)

    def remove(self) -> None:
        self.data = {}

    def status_read(self) -> dict[str, Any]:
        return dict(self.status)

    def status_write(self, data: dict[str, Any]) -> None:
        self.status = dict(data)

    def hostname(self) -> str:
        return "gw-one.local"

    def join_finish(self, channel_port: int) -> tuple[bool, str]:
        return True, ""

    def bot_token(self) -> str:
        return ""


class JoinSession:
    def __init__(self) -> None:
        self.mem: dict[str, Any] = {}

    def eph(self) -> Any:
        return self.mem.get("eph")

    def eph_put(self, pair: Any) -> None:
        self.mem["eph"] = pair

    def kp(self) -> Any:
        return self.mem.get("kp")

    def kp_put(self, key: bytes) -> None:
        self.mem["kp"] = key

    def drop(self) -> None:
        self.mem.clear()


class JoinSvc:
    def __init__(self, files: JoinFiles) -> None:
        self.f = files
        self.env: dict[str, str] = {}
        self.first: list[Any] = []

    def join_state(self) -> dict[str, Any]:
        return self.f.read()

    def join_save(self, data: dict[str, Any]) -> None:
        self.f.write(data)

    def rekey_state(self) -> dict[str, Any] | None:
        return None

    def env_set(self, key: str, value: str) -> None:
        self.env[key] = value

    def first_start_note(self, fresh_db: bool) -> None:
        self.first.append(fresh_db)

    def installed_report_done(self) -> None:
        self.first.append("installed")

    def token_note_clear(self) -> None:
        self.first.append("note")

    def bot_username(self) -> str:
        return ""


def join(stand: Stand) -> tuple[Join, JoinFiles, JoinSession, JoinSvc]:
    files, session = JoinFiles(), JoinSession()
    svc = JoinSvc(files)
    return Join(clock=stand.clock, ports=JoinPorts(files=files, session=session, svc=svc)), files, session, svc


# ── команда обновления, копия настроек, доклад ───────────────────────────────

class UpdHost:
    update_error = RuntimeError

    def __init__(self) -> None:
        self.version = "4.2.0"
        self.proc_id = "aaaa0000"
        self.busy = False
        self.rolled: Any = None

    def installed(self) -> str:
        return self.version

    def parse_version(self, ver: str) -> Any:
        parts = str(ver or "").lstrip("v").split(".")
        try:
            return tuple(int(x) for x in parts) if len(parts) >= 3 else None
        except ValueError:
            return None

    def proc(self) -> str:
        return self.proc_id

    def install_busy(self) -> bool:
        return self.busy

    def pop_rolled_mark(self) -> Any:
        return self.rolled

    def agent_silent(self) -> str:
        return "SILENT"

    def default_note(self) -> Any:
        return "DEFAULT"

    def updated_note(self, pending: str) -> Any:
        return ("UPDATED", pending)


class UpdSvc:
    def __init__(self) -> None:
        self.rk: dict[str, Any] = {}

    def rekey_state(self) -> dict[str, Any]:
        return self.rk


def upd(stand: Stand) -> tuple[Upd, UpdHost, UpdSvc]:
    host, svc = UpdHost(), UpdSvc()
    return Upd(clock=stand.clock, ports=UpdPorts(db=lambda: stand.db, svc=svc, host=host)), host, svc  # type: ignore[arg-type]


class KeepSvc:
    def __init__(self) -> None:
        self.items: dict[str, Any] = {"conf": {}, "fw": {}, "mail": None}

    def keep_collect(self) -> dict[str, Any]:
        from awgbot.common.gwchan import gwkeep
        return gwkeep.clean(self.items)


def keep(stand: Stand) -> tuple[Keep, KeepSvc]:
    svc = KeepSvc()
    return Keep(clock=stand.clock, ports=KeepPorts(db=lambda: stand.db, svc=svc, host=None)), svc  # type: ignore[arg-type]


class ReportHost:
    def server_old(self) -> str:
        return "old"

    def space_ranges(self) -> Any:
        import ipaddress
        return (ipaddress.IPv4Network("10.0.0.0/8"), ipaddress.IPv4Network("172.16.0.0/12"))


def report(stand: Stand) -> Report:
    return Report(clock=stand.clock, ports=ReportPorts(db=lambda: stand.db, svc=None, host=ReportHost()))  # type: ignore[arg-type]
