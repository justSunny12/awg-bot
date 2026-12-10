"""Обработчики подставных программ картины хоста (`ss`, `sshd`, `systemctl`) для `handler=` правил.

Подставная программа грузит их по имени `hostprog`: каталог обвязки у неё в пути, как для `rules`.
Не `tests5.kit.core.hostprog` — пакет `tests5.kit` тянет pytest и ядро агента, и под сжатыми сроками
(`AWG_CORE_TIME_SCALE`) такой импорт не укладывается в срок программы. Поэтому — только стандартная
библиотека."""
from __future__ import annotations

import re
from typing import Any, Sequence

SSHD_PID = 812                       # процесс настоящего sshd в картине хоста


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


def _socket_listen(root: str) -> list[list[Any]]:
    """Адреса ssh.socket, как у Ubuntu 24.04: без drop-in'а — `0.0.0.0:22` и `[::]:22` (вывод
    генератора); drop-in'ы по имени, пустой `ListenStream=` сбрасывает перечень; голый
    `ListenStream=N` у сокета с `BindIPv6Only=ipv6-only` слушает только `[::]:N`."""
    import glob
    found: list[list[Any]] = [["0.0.0.0", 22], ["[::]", 22]]
    for path in sorted(glob.glob(root + SSHD_SOCKET_DROPIN + "/*.conf")):
        with open(path, encoding="utf-8") as f:
            for value in re.findall(r"(?m)^ListenStream=(\S*)", f.read()):
                if not value:
                    found = []
                elif value.isdigit():
                    found.append(["[::]", int(value)])
                else:
                    addr, _, port = value.rpartition(":")
                    found.append([addr, int(port)])
    return found


def _socket_port(root: str) -> int:
    return min(p for _, p in _socket_listen(root)) if _socket_listen(root) else 22


def world_ss(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    world = _load(state)
    pairs = world["addrs"] if world.get("addrs") is not None else [["0.0.0.0", p] for p in world["listening"]]
    table = [sock(p, "systemd", pid=1, addr=a) if world["socket"] else sock(p, addr=a) for a, p in pairs]
    table += [sock(int(p), name or None, pid=4242) for p, name in world["busy"].items()]
    return ss(args, stdin, table)


RUN_DIR = "/run/sshd"


def _no_run_dir(world: dict[str, Any], state: Any) -> bool:
    """`privsep`: как настоящий sshd, без каталога разделения привилегий проверки отказывают."""
    import os
    return bool(world.get("privsep")) and not os.path.isdir(state["root"] + RUN_DIR)


def _run_dir(world: dict[str, Any], state: Any, up: bool) -> None:
    """Каталог юнита службы sshd (`RuntimeDirectory=sshd`): заводится её запуском, уходит с остановкой."""
    import os
    path = state["root"] + RUN_DIR
    if not world.get("privsep"):
        return
    if up and not os.path.isdir(path):
        os.mkdir(path, 0o755)
    elif not up and os.path.isdir(path):
        os.rmdir(path)


def world_sshd(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    world = _load(state)
    if ("-t" in args or "-T" in args) and _no_run_dir(world, state):
        return "", f"Missing privilege separation directory: {RUN_DIR}\n", 255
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
    if verb == "stop" and names and names[-1] in ("ssh.service", "sshd.service"):
        _run_dir(world, state, False)
        return "", "", 0
    if verb == "restart":
        world["restarts"].append(names[-1] if names else "")
        if world["fail_restart"] > 0:
            world["fail_restart"] -= 1
            _save(state, world)
            return "", f"Job for {names[-1] if names else '?'} failed.\n", 1
        world["addrs"] = None
        if world["silent"]:
            world["listening"] = []
        elif names and names[-1] == "ssh.socket":
            world["addrs"] = _socket_listen(state["root"])
            world["listening"] = sorted({p for _, p in world["addrs"]})
        else:
            world["listening"] = _config_ports(state["root"])
            _run_dir(world, state, True)
        if world.get("only6"):
            world["addrs"] = [["[::]", p] for p in world["listening"]]
        _save(state, world)
        return "", "", 0
    if verb in ("is-enabled", "is-active") and "ssh.socket" in names:
        # `socket_enabled` / `socket_active` — сокет только включён или только запущен; нет — как `socket`
        on = world.get("socket_enabled" if verb == "is-enabled" else "socket_active", world["socket"])
        return ("enabled\n" if verb == "is-enabled" else "active\n", "", 0) if on \
            else ("disabled\n" if verb == "is-enabled" else "inactive\n", "", 1)
    if verb == "list-unit-files":
        return "".join(f"{u} enabled enabled\n" for u in names if u in world["units"]), "", 0
    if verb == "show" and "ssh.socket" in names:
        if world.get("socket_show_fail"):
            return "", "Failed to connect to bus\n", 1
        lines = []
        if "ActiveState" in args:
            lines.append("ActiveState=" + ("active" if world.get("socket_active", world["socket"]) else "inactive"))
        if "UnitFileState" in args:
            lines.append("UnitFileState=" + ("enabled" if world.get("socket_enabled", world["socket"]) else "disabled"))
        if "Listen" in args:
            lines += [f"Listen={a}:{p} (Stream)" for a, p in _socket_listen(state["root"])]
        return "".join(ln + "\n" for ln in lines), "", 0
    if verb == "show":
        return "ActiveState=active\nUnitFileState=enabled\nResult=success\n", "", 0
    return "", "", 0
