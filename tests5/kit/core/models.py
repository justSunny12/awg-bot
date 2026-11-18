"""Подставные программы с поведением (обработчики `handler=` правил) и готовые картины хоста.

Обработчик исполняется в процессе подставной программы: `(args, stdin, state) -> (out, err, code)`,
`state` — данные правила (JSON).
"""
from __future__ import annotations

import re
from typing import Any, Sequence

from tests5.kit.core.system import FakeSystem

SS = "tests5.kit.core.models:ss"
SSHD_PID = 812                       # процесс настоящего sshd в картине хоста
SSHD_BIN = "/usr/sbin/sshd"


def sock(port: int, proc: str | None = "sshd", *, pid: int = SSHD_PID, proto: str = "tcp",
         addr: str = "0.0.0.0") -> dict[str, Any]:
    """Слушающий сокет для `ss`: `proc=None` — сокет есть, а имени процесса не видно."""
    return {"proto": proto, "port": port, "addr": addr, "proc": proc, "pid": pid}


def ss(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    """`ss -H…` по таблице сокетов `state`: `-t`/`-u` — вид, фильтр `sport = :N` — порт.
    Колонка вида (`tcp`/`udp`) печатается, когда видов больше одного, как у настоящего."""
    letters = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
    rest = " ".join(a for a in args if not a.startswith("-"))
    want = {p for p, flag in (("tcp", "t"), ("udp", "u")) if flag in letters} or {"tcp", "udp"}
    m = re.search(r"sport\s*(?:=|eq)\s*:(\d+)", rest)
    port = int(m.group(1)) if m else None
    lines = []
    for s in state:
        if s["proto"] not in want or (port is not None and s["port"] != port):
            continue
        status = "LISTEN" if s["proto"] == "tcp" else "UNCONN"
        who = f' users:(("{s["proc"]}",pid={s["pid"]},fd=3))' if s["proc"] is not None else ""
        head = f'{s["proto"]} ' if len(want) > 1 else ""
        lines.append(f'{head}{status} 0 128 {s["addr"]}:{s["port"]} 0.0.0.0:*{who}\n')
    return "".join(lines), "", 0


def listening(system: FakeSystem, sockets: Sequence[dict[str, Any]]) -> None:
    """`ss` отвечает по таблице `sockets` на любой вызов."""
    system.program("ss", handler=SS, state=list(sockets))


def process(system: FakeSystem, pid: int, *, exe: str, uid: int, name: str | None = None) -> None:
    """Процесс в `/proc` корня: `exe` — ссылка на бинарь, `status` — имя и `Uid:`."""
    system.link(f"/proc/{pid}/exe", exe)
    proc_name = name or exe.rsplit("/", 1)[-1]
    system.file(f"/proc/{pid}/status", f"Name:\t{proc_name}\nPid:\t{pid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    system.file(f"/proc/{pid}/comm", proc_name + "\n")


def real_sshd(system: FakeSystem, pid: int = SSHD_PID) -> None:
    """Настоящий sshd: его бинарь и uid 0."""
    process(system, pid, exe=SSHD_BIN, uid=0, name="sshd")


# ── sshd хоста: конфиги файлами корня, `ss`, `sshd`, `systemctl` по одной картине ──
SSHD_MAIN = "/etc/ssh/sshd_config"
SSHD_DROPINS = "/etc/ssh/sshd_config.d"
SSHD_SOCKET_DROPIN = "/etc/systemd/system/ssh.socket.d"
WORLD = "sshd_world.json"


def _world_path(state: Any) -> str:
    import os
    return os.path.join(state["state"], WORLD)


def _load(state: Any) -> dict[str, Any]:
    import json
    with open(_world_path(state), encoding="utf-8") as f:
        found: dict[str, Any] = json.load(f)
        return found


def _save(state: Any, world: dict[str, Any]) -> None:
    import json
    import os
    tmp = _world_path(state) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(world, f)
    os.replace(tmp, _world_path(state))


def _config_ports(root: str) -> list[int]:
    """Порты, которые sshd применил бы из конфига: строки `Port` главного файла, затем
    drop-in'ов по имени; ни одной — 22."""
    import glob
    files = [root + SSHD_MAIN] + sorted(glob.glob(root + SSHD_DROPINS + "/*.conf"))
    found: list[int] = []
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        found += [int(m.group(1)) for m in re.finditer(r"(?mi)^\s*Port\s+(\d+)", text)]
    return list(dict.fromkeys(found)) or [22]


def _socket_port(root: str) -> int:
    import glob
    for path in sorted(glob.glob(root + SSHD_SOCKET_DROPIN + "/*.conf"), reverse=True):
        with open(path, encoding="utf-8") as f:
            ports = re.findall(r"(?m)^ListenStream=(?:\S*:)?(\d+)", f.read())
        if ports:
            return int(ports[-1])
    return 22


def world_ss(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    world = _load(state)
    table = [sock(p, "systemd", pid=1) if world["socket"] else sock(p) for p in world["listening"]]
    table += [sock(int(p), name or None, pid=4242) for p, name in world["busy"].items()]
    return ss(args, stdin, table)


def world_sshd(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    world = _load(state)
    if "-t" in args:
        return ("", "", 0) if world["check_ok"] else ("", "/etc/ssh/sshd_config line 3: Bad configuration option\n", 255)
    if "-T" in args:
        ports = world["effective"] if world["effective"] is not None else _config_ports(state["root"])
        return "".join(f"port {p}\n" for p in ports) + "permitrootlogin no\n", "", 0
    return "", "", 0


def world_systemctl(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    world = _load(state)
    words = [a for a in args if not a.startswith("-")]
    verb = words[0] if words else ""
    names = words[1:]
    if verb == "restart":
        world["restarts"].append(names[-1] if names else "")
        if world["fail_restart"] > 0:
            world["fail_restart"] -= 1
            _save(state, world)
            return "", f"Job for {names[-1] if names else '?'} failed.\n", 1
        if world["silent"]:
            world["listening"] = []
        elif names and names[-1] == "ssh.socket":
            world["listening"] = [_socket_port(state["root"])]
        else:
            world["listening"] = _config_ports(state["root"])
        _save(state, world)
        return "", "", 0
    if verb in ("is-enabled", "is-active") and "ssh.socket" in names:
        return ("enabled\n" if verb == "is-enabled" else "active\n", "", 0) if world["socket"] \
            else ("disabled\n" if verb == "is-enabled" else "inactive\n", "", 1)
    if verb == "list-unit-files":
        return "".join(f"{u} enabled enabled\n" for u in names if u in world["units"]), "", 0
    if verb == "show":
        return "ActiveState=active\nUnitFileState=enabled\nResult=success\n", "", 0
    return "", "", 0


class SshdWorld:
    """sshd хоста одной картиной: главный конфиг и drop-in'ы — файлы корня; `sshd -T` называет
    порты из строк `Port` (ни одной — 22) либо `effective`; `sshd -t` отказывает при
    `check_ok=False`; слушает то, что прочитал при последнем `systemctl restart` (при
    `socket=True` слушает systemd — порт drop-in'а сокета); `silent` — после перезапуска никто
    не слушает; `fail_restart` — столько ближайших перезапусков отказывают; `busy` — порт →
    имя чужого процесса (пусто — сокет без имени). Сокеты sshd держит настоящий sshd."""

    def __init__(self, system: FakeSystem, *, main: str | None = "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n",
                 socket: bool = False, check_ok: bool = True, silent: bool = False,
                 effective: Sequence[int] | None = None, units: Sequence[str] = ("ssh.service",)) -> None:
        self.system = system
        if main is not None:
            system.file(SSHD_MAIN, main)
        system.dir(SSHD_DROPINS)
        system.dir("/etc/systemd/system")             # есть на любом хосте с systemd: drop-in сокета ложится в него
        self.state ={"state": str(system.state), "root": str(system.root)}
        world = {"listening": [], "socket": socket, "check_ok": check_ok, "silent": silent,
                 "effective": list(effective) if effective is not None else None, "fail_restart": 0,
                 "units": list(units), "busy": {}, "restarts": []}
        _save(self.state, world)
        world["listening"] = [_socket_port(str(system.root))] if socket else _config_ports(str(system.root))
        _save(self.state, world)
        real_sshd(system)
        system.program("ss", handler="tests5.kit.core.models:world_ss", state=self.state)
        system.program("sshd", handler="tests5.kit.core.models:world_sshd", state=self.state)
        system.program("systemctl", handler="tests5.kit.core.models:world_systemctl", state=self.state)

    def get(self) -> dict[str, Any]:
        return _load(self.state)

    def set(self, **changes: Any) -> None:
        world = _load(self.state)
        world.update(changes)
        _save(self.state, world)

    def put(self, name: str, text: str) -> None:
        self.system.file(f"{SSHD_DROPINS}/{name}", text)

    def configs(self) -> dict[str, bytes]:
        found = self.system.tree("/etc/ssh")
        found.update(self.system.tree(SSHD_SOCKET_DROPIN))
        return found


__all__ = ["SS", "SSHD_PID", "SSHD_BIN", "sock", "ss", "listening", "process", "real_sshd", "SSHD_MAIN",
           "SSHD_DROPINS", "SSHD_SOCKET_DROPIN", "SshdWorld", "world_ss", "world_sshd", "world_systemctl"]
