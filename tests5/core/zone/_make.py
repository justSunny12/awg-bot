"""Догадки тестов модуля `zone` — всё, чего договор не называет, а тестам нужно, в одном месте.

Договор называет режимы скрипта зоны, его окружение, пути зоны, имена юнитов, пространств и
пользователя гостевого экземпляра «закрытым службы хоста». Тесты поэтому не сверяют режимы и
имена переменных: подставной скрипт отвечает строками итога и причины в форме §14.5 договора
области (`<режим>: ok` — итог; `ОШИБКА[код]: слова` в stderr — причина; `ВНИМАНИЕ[код]: …` —
предупреждение), а тест сверяет исход `Ran`, отказ операции и то, где лежит секрет (по
содержимому файлов и аргументам программ, а не по путям).

Догадки (сверить на стыке):
- скрипт зоны — `reserve-zone-setup.sh` в каталоге скриптов; строки итога: `shell: ok`,
  `take: ok`, `serve: ok`, `relay: ok`, `teardown: ok`, `wipe: ok`, `store: tmpfs-noswap|ramfs`;
  у `relay_flush` — `relay-flush: ok`, у `guest_mem` — поставленный потолок `guest-mem: <N>M`
  (так его печатает скрипт поставки);
- юнит гостя — `awg-bot-guest.service`, его живость — `systemctl is-active`/`show`; юнит
  процесса открытия — имя с `awg-bot-rsvopen`; ответы `systemctl` — `_progs.systemctl` по картине;
- состояние зоны — `/run/awg-core/zone/state.json` (реестр: `/run/awg-core/zone/*`; каталог службы
  хоста рядом с её сокетом), JSON с ключами `phase`, `iface`, `zone_cidr` (как их писал скрипт 4.2);
  stderr процесса открытия — `rsvopen.err` там же;
- файлы гостя: снимок `rep.bin` — на диске гостя `/var/lib/awg-bot-guest/rep.bin`, файл вебхука
  `webhook.json` и `tg_pool.json` — в хранилище `/run/awg-bot-guest/`;
- пользователь гостевого экземпляра — `awg-guest` строкой `/etc/passwd` корня; в тестах его
  номер — номер процесса теста (смена владельца на себя не требует root); на хосте его заводит
  оболочка зоны (`shell`) раньше подъёма клона и процесса открытия — у тестов подъёма и
  открытия он есть с начала (`raised`);
- хранилище гостя перед процессом открытия монтирует заново пустым режим скрипта со строкой
  итога `store-fresh: <вид>` (`store_fresh`);
- память хоста служба хоста берёт из `/proc/meminfo` корня (`MemTotal`); верх потолка гостя —
  `MemTotal` без `GUEST_HOST_KEEP_MB`; потолок доходит до скрипта числом мегабайт в его
  окружении или аргументах (какое имя — тест не сверяет);
- пакеты зоны ставит `apt-get` из каталогов программ; есть ли он, служба хоста узнаёт его
  запуском до задания (ответ на шаги задания — `apt`);
- снимок реплики — файл с открытым заголовком `AWGS`, формат 2, размер базы `>Q`
  (`snapshot_head`); файл без него места не занимает;
- зонды кворума — программы `ip`, `awg`, `nft` (в пространстве зондов — через `ip netns exec`),
  без скрипта; пространство — файл `/run/netns/<имя>` корня (`_progs.ip`).
"""
from __future__ import annotations

import base64
import os
import struct
from typing import Any

from awgbot.core.iface.model import Opt
from awgbot.core.link.model import Conf, ConfLine
from awgbot.core.zone.model import Clone, ClonePeer, Probe, QuoEnv, ZoneNets

from tests5.kit.core.system import FakeSystem

SCRIPT = "reserve-zone-setup.sh"
SLOT_LINK = "awglink"                  # сторона линка первого слота в зоне (дальше — `awglink2`…)
GUEST_UNIT = "awg-bot-guest.service"
OPEN_UNIT_PREFIX = "awg-bot-rsvopen"
STATE_DIR = "/run/awg-core/zone"
STATE = f"{STATE_DIR}/state.json"
OPEN_ERR = f"{STATE_DIR}/rsvopen.err"
GUEST_DISK = "/var/lib/awg-bot-guest"
GUEST_STORE = "/run/awg-bot-guest"
GUEST_USER = "awg-guest"
SYSTEMCTL = "tests5.core.zone._progs:systemctl"
IP = "tests5.core.zone._progs:ip"
OK_LINE = {"shell": "shell: ok", "take": "take: ok", "serve": "serve: ok", "relay": "relay: ok",
           "teardown": "teardown: ok", "wipe": "wipe: ok", "relay_flush": "relay-flush: ok",
           "guest_mem": "guest-mem: 512M"}


def snapshot_head(db_bytes: int) -> bytes:
    """Открытый заголовок снимка реплики (метка, формат, размер базы — как его пишет часть
    резерва агента): без него файл снимком не считается."""
    return b"AWGS" + bytes([2]) + struct.pack(">Q", db_bytes)


def apt(system: FakeSystem, step: str, **kw: Any) -> None:
    """Ответ `apt-get` на шаг задания (`update`, `install`); проверка, что apt-get есть на хосте,
    отвечает успехом."""
    system.program("apt-get", has=[step], **kw)


def key(n: int) -> str:
    """Ключ-заглушка, собранный в коде (форма ключа, не ключ)."""
    return base64.b64encode(bytes([n]) * 32).decode()


CLONE_PRIV = key(0x61)
EXTRA_PRIV = key(0x62)
PEER_PUB = key(0x63)
PEER_PSK = key(0x64)
PROBE_PRIV = key(0x65)
LINK_PRIV = key(0x66)
SECRETS = (CLONE_PRIV, EXTRA_PRIV, PEER_PSK, PROBE_PRIV, LINK_PRIV)

NETS = ZoneNets(zone_cidr="192.0.2.0/30", rf_cidr="192.0.2.4/30", tg_cidr="192.0.2.8/30", pool="198.51.100.0/24",
                rf_table=100)


def clone(name: str = "awg0", priv: str = CLONE_PRIV, *, addr: str = "203.0.113.1/24", port: int = 51820) -> Clone:
    return Clone(name=name, addr=addr, port=port, priv=priv, mtu=1376, opts=(Opt("Jc", "4"),),
                 peers=(ClonePeer(pub=PEER_PUB, psk=PEER_PSK, ip="203.0.113.2"),))


def take_args(**over: Any) -> dict[str, Any]:
    args: dict[str, Any] = dict(nets=NETS, clone=clone(), extras=(), dns=("203.0.113.1",), upstreams=(), admin=(),
                                channel_port=None, probe_addr=None, probe_port=None, memory_mb=0, store_mb=0)
    args.update(over)
    return args


def install(system: FakeSystem) -> None:
    """Скрипт зоны в каталоге скриптов и юниты: гость стоит, процесса открытия нет."""
    system.script(SCRIPT)
    units(system)


def raised(system: FakeSystem) -> None:
    """Скрипт зоны, юниты и пользователь гостевого экземпляра (оболочка зоны уже стоит)."""
    install(system)
    guest_user(system)


def store_fresh(system: FakeSystem, kind: str = "tmpfs-noswap") -> None:
    """Хранилище гостя заново пустым перед процессом открытия удаётся (режим скрипта)."""
    system.program(SCRIPT, out=f"store-fresh: {kind}\n", args=["--store-fresh"], install=False)


def answer(system: FakeSystem, out: str = "", err: str = "", code: int = 0, **kw: Any) -> None:
    system.program(SCRIPT, out=out, err=err, code=code, install=False, **kw)


def units(system: FakeSystem, *, guest: str = "inactive", open_: dict[str, Any] | None = None,
          verbs: dict[str, int] | None = None) -> None:
    """Картина юнитов для `systemctl` (новое правило перекрывает прежнее)."""
    system.program("systemctl", handler=SYSTEMCTL,
                   state={"guest": guest, "open": open_ or {"run": "none"}, "verbs": verbs or {}})


def script_calls(system: FakeSystem) -> list[Any]:
    return system.calls(SCRIPT)


def env_text(call: Any) -> str:
    return "\n".join(f"{k}={v}" for k, v in call.env.items())


def no_secret_in_args(system: FakeSystem, *secrets: str) -> None:
    for c in system.calls():
        text = " ".join(c.argv) + "\n" + env_text(c)
        for s in secrets or SECRETS:
            assert s not in text, f"секрет в аргументах или окружении {c.prog}: {c.argv}"


def files_with(system: FakeSystem, needle: str | bytes) -> list[str]:
    raw = needle.encode() if isinstance(needle, str) else needle
    return sorted(p for p, data in system.tree("/").items() if raw in data)


def meminfo(system: FakeSystem, total_mb: int) -> None:
    system.file("/proc/meminfo", f"MemTotal:       {total_mb * 1024} kB\nMemFree:        {total_mb * 512} kB\n"
                                 f"MemAvailable:   {total_mb * 768} kB\n")


def guest_user(system: FakeSystem) -> None:
    uid, gid = os.getuid(), os.getgid()
    system.file("/etc/passwd", f"root:x:0:0:root:/root:/bin/bash\n"
                               f"{GUEST_USER}:x:{uid}:{gid}::{GUEST_DISK}:/usr/sbin/nologin\n")
    system.file("/etc/group", f"root:x:0:\n{GUEST_USER}:x:{gid}:\n")
    system.dir(GUEST_DISK, 0o750)
    system.dir(GUEST_STORE, 0o750)


def state_file(system: FakeSystem, **fields: Any) -> None:
    import json
    system.file(STATE, json.dumps(fields), 0o644)


def slot_conf(priv: str = LINK_PRIV) -> Conf:
    lines = (ConfLine("Interface", 0, "PrivateKey", priv), ConfLine("Interface", 0, "Address", "198.51.100.2/30"),
             ConfLine("Peer", 0, "PublicKey", PEER_PUB), ConfLine("Peer", 0, "AllowedIPs", "198.51.100.1/32"),
             ConfLine("Peer", 0, "Endpoint", "203.0.113.1:51001"))
    return Conf(kind="link", lines=lines)


QUO = QuoEnv(role="server", port=8789)


def probe(**over: Any) -> Probe:
    args: dict[str, Any] = dict(addr="198.51.100.5", priv=PROBE_PRIV, opts=(Opt("Jc", "4"), Opt("H1", "100-200")),
                                peer_pub=PEER_PUB, psk=PEER_PSK, allowed="198.51.100.1", endpoint="203.0.113.5:51820")
    args.update(over)
    return Probe(**args)


def quo_programs(system: FakeSystem) -> None:
    """Программы зондов есть: `ip` — по картине интерфейсов и пространств (`_progs.ip`, в том
    числе `ip netns exec`, запускающая названную программу), остальные отвечают успехом без
    вывода."""
    for name in ("awg", "nft", "modprobe", "sysctl"):
        system.install(name)
    netns_ip(system)


def netns_ip(system: FakeSystem) -> None:
    """`ip` по картине интерфейсов и пространств; `ip netns exec` запускает названную программу."""
    system.program("ip", handler=IP, state={"root": str(system.root), "world": str(system.base / "ip_world.json")})
