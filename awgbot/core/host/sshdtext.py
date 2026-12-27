"""sshdtext.py — разбор вывода `ss`, `sshd -T`, `systemctl show` и текст конфигов sshd и
drop-in'а ssh.socket: чистые функции без хоста, их зовёт `sshd.py`."""
from __future__ import annotations

import re
from typing import Callable, Final

from awgbot.core.host.model import PROC, PortHolder

# шапка, которую служба хоста пишет в главный файл sshd один раз: порт правят в боте
OUR_HEAD: Final = ("# Port managed by awg-bot (Telegram bot: «🛡 SSH-доступ» → «🅿️ Порт»).\n"
                   "# Change the SSH port in the bot, not here: it keeps the host firewall on this port.\n"
                   "# Other settings in this file are not touched by awg-bot.\n")

_PORT_RE: Final = re.compile(r"^(\s*)Port\s+\S+", re.IGNORECASE)
_PROC_RE: Final = re.compile(r'users:\(\("([^"]+)"')
# все держатели сокета в `users:(("sshd",pid=…),("systemd",pid=1,…))`
_HOLDER_RE: Final = re.compile(r'\("([^"]+)",pid=(\d+)')
# `systemctl show -p Listen`: строка на адрес, `Listen=[::]:22 (Stream)`
_LISTEN_RE: Final = re.compile(r"^Listen=(\S+) \(Stream\)$")
# состояния, при которых `systemctl is-active` / `is-enabled` отвечают нулём
_ACTIVE: Final = frozenset({"active", "reloading"})
_ENABLED: Final = frozenset({"enabled", "enabled-runtime", "alias", "static", "indirect", "generated", "transient"})
INIT_PID: Final = 1                                  # сокеты socket-юнитов держит systemd — процесс 1
HEAD_LINES: Final = 5


def busy_of(out: str) -> PortHolder | None:
    """Кто держит порт по первой строке `ss`: имя из `users:(("nginx",pid=…))`; сокет
    есть, а имени не видно (сокет ядра) — `PortHolder(None)`; строк нет — `None`."""
    lines = out.strip().splitlines()
    if not lines:
        return None
    m = _PROC_RE.search(lines[0])
    return PortHolder(m.group(1)[:PROC] if m else None)


def effective_of(out: str) -> list[int]:
    """Порты из вывода `sshd -T` (строки `port N`), в его порядке."""
    ports = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) == 2 and parts[0] == "port" and parts[1].isdigit() and 1 <= int(parts[1]) <= 65535:
            ports.append(int(parts[1]))
    return ports


def listening_of(out: str, real: Callable[[int], bool]) -> list[int]:
    """Порты сокетов из `ss -Hltnp`, среди держателей которых есть процесс
    `sshd`, признанный настоящим (`real(pid)`): сокеты socket-юнитов держит
    systemd, а имя процесса выставляет кто угодно. Держателей у сокета бывает
    несколько (унаследованный дескриптор) — в счёт идёт любой из них."""
    ports: list[int] = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) < 4:
            continue
        holders = [(name, int(pid)) for name, pid in _HOLDER_RE.findall(ln)]
        if not any(name == "sshd" and real(pid) for name, pid in holders):
            continue
        port = parts[3].rsplit(":", 1)[-1]
        if port.isdigit() and 1 <= int(port) <= 65535 and int(port) not in ports:
            ports.append(int(port))
    return sorted(ports)


def heard_of(out: str) -> set[int]:
    """Порты всех слушающих сокетов из `ss -Hltnp`, чьи бы они ни были."""
    got = (ln.split()[3].rsplit(":", 1)[-1] for ln in out.splitlines() if len(ln.split()) >= 4)
    return {int(p) for p in got if p.isdigit()}


def socket_up_of(show: str) -> bool:
    """ssh.socket запущен или включён — по строкам `ActiveState=` и `UnitFileState=` вывода
    `systemctl show`, теми же состояниями, что у `is-active` и `is-enabled`."""
    for ln in show.splitlines():
        key, _, value = ln.strip().partition("=")
        if (key == "ActiveState" and value in _ACTIVE) or (key == "UnitFileState" and value in _ENABLED):
            return True
    return False


def socket_ports_of(listen: str, ss_out: str) -> list[int]:
    """Порты ssh.socket, которые сейчас держит systemd: потоковые адреса из
    `systemctl show -p Listen` (это конфиг юнита — после daemon-reload он может
    ещё не стоять), подтверждённые сокетом процесса 1 в `ss -Hltnp` (имя
    `systemd` выставляет кто угодно, номер 1 — нет)."""
    want: set[int] = set()
    for ln in listen.splitlines():
        m = _LISTEN_RE.match(ln.strip())
        if m:
            port = m.group(1).rsplit(":", 1)[-1].split("%", 1)[0]     # `0.0.0.0:22%eth0` — сокет на интерфейсе
            if port.isdigit() and 1 <= int(port) <= 65535:
                want.add(int(port))
    held: set[int] = set()
    for ln in ss_out.splitlines():
        parts = ln.split()
        if len(parts) < 4 or not any(int(pid) == INIT_PID for _name, pid in _HOLDER_RE.findall(ln)):
            continue
        port = parts[3].rsplit(":", 1)[-1]
        if port.isdigit() and int(port) in want:
            held.add(int(port))
    return sorted(held)


def ipv4_of(out: str) -> bool:
    """Есть ли среди слушателей `ss -Hltn` сокет, принимающий IPv4: адрес IPv4
    (`0.0.0.0:N`, `192.0.2.1:N`, `127.0.0.53%lo:N`) или `*:N` — так `ss` пишет
    сокет IPv6 без ipv6-only, он принимает и IPv4. `[::]:N` — только IPv6."""
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) < 4:
            continue
        addr = parts[3].rsplit(":", 1)[0].split("%", 1)[0]
        if addr and not addr.startswith("[") and ":" not in addr:     # `*` — тоже не в скобках и без `:`
            return True
    return False


def dropin_of(port: int) -> str:
    """drop-in к ssh.socket: оба семейства явно, как их выводит генератор Ubuntu, и
    ipv6-only — у сокета без него `[::]` занял бы и IPv4, и `0.0.0.0` не встал бы."""
    return (f"[Socket]\nListenStream=\nBindIPv6Only=ipv6-only\n"
            f"ListenStream=0.0.0.0:{port}\nListenStream=[::]:{port}\n")


def rewrite_port(text: str, port: int, primary: bool) -> str:
    """Текст конфига с одним `Port`. primary — главный файл: первая строка
    `Port` (или закомментированная `#Port`) становится `Port N`, остальные
    гасятся; ни одной нет — `Port N` встаёт после блока `Include` в начале
    (Include в Debian стоит первым, и drop-in'ы с портом иначе перекрыли бы
    нас). В drop-in'ах все `Port` только гасятся."""
    out: list[str] = []
    done = False
    for ln in text.splitlines():
        m = _PORT_RE.match(ln)
        if m and primary and not done:
            out.append(f"{m.group(1)}Port {port}")
            done = True
            continue
        if m:
            out.append(f"{m.group(1)}# {ln.strip()}  # выключено awg-bot: порт задаётся кнопкой")
            continue
        if primary and not done and re.match(r"^\s*#\s*Port\s+\d+\s*$", ln, re.IGNORECASE):
            out.append(f"Port {port}")
            done = True
            continue
        out.append(ln)
    if primary and not done:
        at = 0
        for i, ln in enumerate(out):
            if re.match(r"^\s*Match\b", ln, re.IGNORECASE):
                break                                # дальше — условные блоки: `Port` в них sshd не примет
            if re.match(r"^\s*Include\b", ln, re.IGNORECASE):
                at = i + 1
        out.insert(at, f"Port {port}")
    res = "\n".join(out)
    res = res + "\n" if text.endswith("\n") or not text else res
    if primary and not any("managed by awg-bot" in ln for ln in res.splitlines()[:HEAD_LINES]):
        res = OUR_HEAD + res                              # один раз, в первых строках
    return res
