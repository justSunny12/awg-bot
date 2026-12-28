"""Догадки тестов модуля `iface` — всё, чего договор не называет, а тестам нужно, в одном месте.

Договор называет операции и их ответы, но не называет, какими программами и в какой форме
служба хоста спрашивает ядро и правит интерфейс. Тесты поэтому держат подставное «ядро» —
картину интерфейсов AWG и прочих интерфейсов хоста в файле состояния подставной системы — и
программы, отвечающие по ней (`awg`, `ip`, `awg-quick`, `systemctl`, скрипт `awg-server-init.sh`).
Тест сверяет не вызовы, а итог: что стало в ядре (`Kernel.peers`), в файле конфига, в ответах
чтений. Сменится форма вызова у тела — правится обработчик здесь, а не тесты.

Догадки (сверить на стыке):
- `awg`: `show interfaces`, `show <if> [dump|latest-handshakes|transfer|…]`, `show all [dump|latest-handshakes]`,
  `set <if> … peer <pub> [remove] [allowed-ips …] [endpoint …] [preshared-key <файл>]`,
  `syncconf|setconf|addconf <if> <файл>` (файл — путь, `/dev/stdin` или `/dev/fd/N`; строки
  awg-quick в файле — отказ, как у настоящего), `pubkey` (ключ на входе), `genkey`, `genpsk`;
  отказ по интерфейсу, которого нет, — код 1 и «No such device»;
- `ip`: `[-4] [-o|-j] addr show [dev X]`, `addr add|replace|del CIDR dev X`, `link show [dev] X`;
- `awg-quick up|down <имя|путь>` и `strip` (на случай, если тело ещё зовёт её);
- `systemctl stop|disable|is-active|is-enabled|show` над `awg-quick@<if>[.service]`;
- заведение интерфейса с нуля — скрипт поставки `awg-server-init.sh` каталога скриптов:
  окружение `AWG_IF`, `SUBNET_PREFIX`, `LISTEN_PORT`, вывод строками `КЛЮЧ=значение`
  (`LISTEN_PORT`, `CREATED`), отказ — `[awg-server:ОШИБКА[код]] …` в stderr;
- старт службы хоста — сборка (`LazyCore.core`: с шагами старта, как у процесса) и первое
  чтение (`job.running`: оно есть у обеих ролей);
- модель интерфейса сервера — файлы каталога состояния службы хоста; «снять модель» (как
  восстановление копии при остановленной службе хоста) — стереть каталог состояния целиком;
- роль хоста — настройка службы хоста (`AWG_CORE_ROLE`, обвязка ставит `server`): у сервера
  интерфейс сервера — конфиг, чью модель завела операция агента над именем; у шлюза
  (`core_gateway`) моделей нет.

Программы подставного ядра — `_kernel.py` (их зовёт процесс подставной программы); здесь —
сторона теста.
"""
from __future__ import annotations

import json
import os
import threading
from types import SimpleNamespace
from typing import Any, Sequence

from awgbot.core.os import fileops

from tests5.core.iface._kernel import (AWG_DIR, CORE_STATE, PSK, SERVER_INIT, SERVER_PRIV, _load, _save, key,
                                       parse_conf, priv, pub_of)

H = "tests5.core.iface._kernel"


def waiting(monkeypatch: Any) -> threading.Event:
    """Событие: длинное чтение дошло до ожидания правки — наблюдение каталога уже стоит, входное
    чтение сделано (`Watch.wait` зовётся только после него). Правка после события приходит
    побудкой, а не сравнением на входе."""
    from awgbot.core.os import watch
    seen, wait = threading.Event(), watch.Watch.wait

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen.set()
        return wait(self, *args, **kwargs)
    monkeypatch.setattr(watch.Watch, "wait", spy)
    return seen


def conf_text(*, addrs: Sequence[str] = ("192.0.2.1/24",), port: int | None = 40000,
              priv_key: str | None = SERVER_PRIV, peers: Sequence[tuple[str, str | None, str]] = (),
              extra_iface: str = "", extra: str = "") -> str:
    """Конфиг интерфейса сервера, как его кладёт установщик или человек."""
    head = "[Interface]\n"
    if priv_key is not None:
        head += f"PrivateKey = {priv_key}\n"
    head += "".join(f"Address = {a}\n" for a in addrs)
    if port is not None:
        head += f"ListenPort = {port}\n"
    head += ("Jc = 4\nJmin = 40\nJmax = 70\nS1 = 15\nS2 = 30\nH1 = 101\nH2 = 202\nH3 = 303\nH4 = 404\n"
             "# I1 = <b 0xc0ffee>\n" + extra_iface)
    body = ""
    for pub, psk, allowed in peers:
        body += f"\n[Peer]\nPublicKey = {pub}\n" + (f"PresharedKey = {psk}\n" if psk else "") + \
                f"AllowedIPs = {allowed}\n"
    return head + body + extra


class Kernel:
    """Подставное ядро над подставной системой: интерфейсы AWG и прочие интерфейсы хоста."""

    def __init__(self, system: Any) -> None:
        self.system = system
        self.state = {"state": str(system.state), "root": str(system.root)}
        _save(self.state, {"ifaces": {}, "links": {"lo": ["127.0.0.1/8"], "eth0": ["198.51.100.10/24"]},
                           "fail": [], "units": {}})
        system.program("awg", handler=f"{H}:awg", state=self.state)
        system.program("ip", handler=f"{H}:ip", state=self.state)
        system.program("awg-quick", handler=f"{H}:awg_quick", state=self.state)
        system.program("systemctl", handler=f"{H}:systemctl", state=self.state)

    def get(self) -> dict[str, Any]:
        return _load(self.state)

    def edit(self, **changes: Any) -> None:
        w = _load(self.state)
        w.update(changes)
        _save(self.state, w)

    def up(self, name: str, *, priv_key: str | None = SERVER_PRIV, port: int | None = 40000,
           addrs: Sequence[str] = ("192.0.2.1/24",), peers: dict[str, dict[str, Any]] | None = None,
           unit: bool = True) -> None:
        w = _load(self.state)
        w["ifaces"][name] = {"priv": priv_key, "port": port, "addrs": list(addrs), "peers": {
            pub: {"allowed": [], "psk": None, "endpoint": None, "hs": 0, "rx": 0, "tx": 0, "ka": None, **p}
            for pub, p in (peers or {}).items()}}
        if unit:
            w["units"][f"awg-quick@{name}.service"] = {"active": True, "enabled": True, "holds": True}
        _save(self.state, w)

    def down(self, name: str) -> None:
        w = _load(self.state)
        w["ifaces"].pop(name, None)
        _save(self.state, w)

    def peers(self, name: str) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = _load(self.state)["ifaces"][name]["peers"]
        return found

    def fail(self, verb: str, *, code: int = 1, err: str = "", iface: str | None = None) -> None:
        """Программа ядра отказывает: `verb` — подкоманда `awg` (`set`, `syncconf`, `show`, …),
        `quick-up`/`quick-down`, `ip`, `systemctl-stop`/`systemctl-disable`."""
        w = _load(self.state)
        w["fail"].append({"verb": verb, "code": code, "err": err or f"{verb}: refused by test kernel\n",
                          "iface": iface})
        _save(self.state, w)

    def heal(self) -> None:
        self.edit(fail=[])

    def quick(self) -> list[list[str]]:
        found: list[list[str]] = _load(self.state).get("quick", [])
        return found

    def units(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = _load(self.state)["units"]
        return found


def server(system: Any, name: str = "awg0", *, text: str | None = None, up: bool = True,
           peers: Sequence[tuple[str, str | None, str]] = (), mode: int = 0o600) -> Kernel:
    """Сервер AWG с интерфейсом `name`: конфиг в каталоге AWG и интерфейс в ядре по нему."""
    kernel = Kernel(system)
    body = text if text is not None else conf_text(peers=peers)
    system.file(f"{AWG_DIR}/{name}.conf", body, mode)
    system.file(f"{AWG_DIR}/wireguard_psk.key", PSK + "\n", 0o600)
    if up:
        head, file_peers = parse_conf(body)
        kernel.up(name, priv_key=head.get("privatekey"), addrs=[a for a in head.get("address", "").split(",") if a]
                  or ["192.0.2.1/24"], peers={p["publickey"]: {"allowed": p.get("allowedips", "").split(","),
                                                               "psk": p.get("presharedkey")}
                                              for p in file_peers if p.get("publickey")})
    return kernel


def model(system: Any, caller: Any, name: str = "awg0") -> SimpleNamespace:
    """Модель интерфейса сервера — файл каталога состояния службы хоста после чтения `addrs` (оно
    принимает модель из конфига, если её нет, и переносит в неё секцию `[Interface]` файла).
    Поля: `name`, `addr` (первая `Address`), `addrs`, `port`, `priv`, `mtu`, `peers` (`pub`, `psk`, `ip`)."""
    caller.call("iface.addrs", iface=name)
    raw = json.loads(system.read(f"{CORE_STATE}/iface/{name}.json"))
    return SimpleNamespace(name=name, addr=raw["addrs"][0], addrs=tuple(raw["addrs"]), port=raw["port"],
                           priv=raw["priv"], mtu=raw["mtu"],
                           peers=tuple(SimpleNamespace(pub=p, psk=s, ip=i) for p, s, i in raw["peers"]))


def conf(system: Any, name: str = "awg0") -> str:
    data: bytes = system.read(f"{AWG_DIR}/{name}.conf")
    return data.decode("utf-8")


def peer(n: int, ip4: str, *, psk: str | None = PSK) -> Any:
    """Пир устройства для `peer_put`/`rebuild`."""
    from awgbot.core.iface.model import Peer
    return Peer(pub=key(n), psk=psk, ips=(ip4,))


def boot(core: Any, caller: Any) -> None:
    """Старт службы хоста: сборка и первое чтение (см. догадки в шапке)."""
    _ = core.core
    caller.call("job.running")


def start(env: dict[str, str]) -> tuple[Any, Any]:
    """Служба хоста стартует над корнем `env` (как процесс после перезапуска): сборка и первое
    чтение. Ответ — (сборка, клиент класса agent); остановка — `close()` сборки."""
    from tests5.kit.core.client import CoreCaller
    from tests5.kit.core.fixtures import LazyCore
    lazy = LazyCore(dict(env))
    caller = CoreCaller(lazy, "agent")
    try:
        boot(lazy, caller)
    except BaseException:
        lazy.close()
        raise
    return lazy, caller


def values(text: str, key_name: str) -> list[str]:
    """Значения строк `key_name = …` конфига (не закомментированных), как записаны."""
    found = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        if k.lower() == key_name.lower():
            found.append(v)
    return found


def drop_models(system: Any) -> None:
    """Модели интерфейсов сняты (восстановление копии при остановленной службе хоста)."""
    import shutil
    real = system.path(CORE_STATE)
    if real.exists():
        shutil.rmtree(real)
    real.mkdir(parents=True)


def install_server_init(system: Any, *, fail: str | None = None) -> None:
    """Скрипт заведения интерфейса в каталоге скриптов; `fail` — код причины его отказа."""
    system.script(SERVER_INIT)
    system.program(SERVER_INIT, handler=f"{H}:server_init_run", state={"state": str(system.state),
                                                                       "root": str(system.root)}, install=False)
    if fail:
        w = _load({"state": str(system.state)})
        w["init_fail"] = fail
        _save({"state": str(system.state)}, w)


def stop_writes(system: Any, logical: str, monkeypatch: Any) -> str:
    """Запись файла `logical` службой хоста не удастся — и от root: на месте её промежуточного
    файла (`.<имя>.<pid>.<хвост>.tmp` рядом с файлом — так пишет запись подменой основания службы
    хоста; в тестах служба хоста живёт в процессе теста, хвост на время теста постоянный) лежит
    каталог. Ответ — его путь хоста (снять — `system.remove`)."""
    monkeypatch.setattr(fileops, "secrets", SimpleNamespace(token_hex=lambda n: "0" * (2 * n)))
    folder, name = os.path.split(logical)
    staged = f"{folder}/.{name}.{os.getpid()}.{'0' * 8}.tmp"
    system.dir(staged, 0o700)
    return staged


__all__ = ["AWG_DIR", "CORE_STATE", "PSK", "SERVER_INIT", "SERVER_PRIV", "H", "key", "priv", "pub_of", "parse_conf",
           "conf_text", "Kernel", "server", "model", "conf", "peer", "boot", "start", "values", "drop_models",
           "install_server_init", "stop_writes"]
