"""Как тесты поднимают модуль `configs` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `configs/build.py::build(base, …) -> Built[Api]`; нужды — `devices.secret`,
`users.get`, `peers.params`, `peers.ifaces`, `resolver.dns_for`, `resolver.admin`; порты у себя — `Lan`
(слоты), `Generation` (переезд); своей стороны хоста, тактов и событий нет.

Догадки (на стыке правится только этот файл):
- `configs.build.build(base, *, devices, users, peers, resolver, lan, generation)`; места портов — `Bind`;
- ссылка `vpn://` — форма приложения AmneziaVPN: base64url без выравнивания от «4 байта длины (big-endian) +
  zlib» над JSON (`containers[0].awg.last_config` — JSON со встроенным конфигом `config`);
- общий ключ пира в конфиге — `devices.secret(...).preshared_key`; у подставного соседа он совпадает с
  `peers.params(...).psk`, так что тест не зависит от того, какой из двух берёт тело.
"""
from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path
from typing import Any

from awgbot.agent.configs import needs as configs_needs
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Secret
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface, Opt, Params
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Admin, Dns
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from tests5.kit import FakeClock, Stand, bound, fake, stand

MAIN, MOVING = "awg0", "awg1"
HOST = "203.0.113.10"
ADMIN_DNS = "10.255.53.53"


def key(n: int) -> str:
    return base64.b64encode(bytes([n % 256]) * 32).decode()


SERVER_PUB, MOVING_PUB, PSK = key(0x01), key(0x02), key(0xAB)
OPTS = (Opt("Jc", "4"), Opt("Jmin", "10"), Opt("Jmax", "50"), Opt("H1", "11"), Opt("I1", "<r 2>"), Opt("I2", ""))


def secret(device: int = 5, *, address: str = "10.8.1.5", iface: str = MAIN, profile: int = 2,
           gateway: bool = False, keyed: bool = True, holder: int | None = None) -> Secret:
    # общий ключ записи устройства нарочно не тот, что у интерфейса: в конфиг идёт ключ интерфейса пира
    return Secret(device=device, private_key=key(0xC0 + device) if keyed else None, public_key=key(0x40 + device),
                  preshared_key=key(0x99), address=address, iface=iface, profile=profile, gateway=gateway,
                  holder=holder)


def a_profile(pid: int = 2, *, admin: bool = False) -> Profile:
    return Profile(id=pid, name="Проба", kind="owner", service=False, admin=admin, state="active",
                   participant=pid, device_limit=0, created_at="2026-01-15T12:00:00+03:00")


class Ports:
    """Подставные соседи и порты configs одного стенда."""

    def __init__(self) -> None:
        self.devices = fake(devices_api.Api)
        self.users = fake(users_api.Api)
        self.users.answer_with("get", lambda profile: a_profile(profile))
        self.peers = fake(peers_api.Api)
        self.peers.answer_with("params", lambda iface: {
            MAIN: Params(iface=MAIN, pub=SERVER_PUB, psk=PSK, port=51820, opts=OPTS),
            MOVING: Params(iface=MOVING, pub=MOVING_PUB, psk=PSK, port=51821, opts=OPTS[:4]),
        }[iface])
        self.peers.answer("ifaces", [Iface(name=MAIN, role="main", subnet="10.8.1.0/24", port=51820, declared=None),
                                     Iface(name=MOVING, role="moving", subnet="10.8.2.0/24", port=51821,
                                           declared=None)])
        self.peers.answer("former", [])
        self.resolver = fake(resolver_api.Api)
        self.resolver.answer_with("dns_for", lambda iface: Dns(dns1="1.1.1.1", dns2="1.0.0.1"))
        self.resolver.answer("admin", Admin(addr=ADMIN_DNS, installed=True, serving=True))
        self.lan = fake(configs_needs.Lan)
        self.lan.answer("nets", ["10.88.0.0/16"])
        self.generation = fake(configs_needs.Generation)
        self.generation.answer("protocol_id", None)

    def device(self, s: Secret) -> "Ports":
        self.devices.reset("secret").answer("secret", s)
        return self


def configs_stand(tmp_path: str | Path, *, ports: Ports | None = None, settings: dict[str, object] | None = None,
                  role: str = "server", clock: FakeClock | None = None,
                  admin_profile: int | None = None, host: str | None = HOST) -> tuple[Stand, Ports]:
    """Модуль configs своей сборкой над подставными соседями; `admin_profile` — номер профиля администратора;
    `host=None` — ключа адреса сервера в настройках нет."""
    from awgbot.agent.configs import build as configs_build
    ports = ports or Ports()
    if admin_profile is not None:
        ports.users.reset("get").answer_with(
            "get", lambda profile: a_profile(profile, admin=profile == admin_profile))
    conf = {**({} if host is None else {"app.network.server_host": host}), **(settings or {})}
    Path(tmp_path).mkdir(parents=True, exist_ok=True)          # стенды одного теста — в своих подкаталогах
    st = stand(configs_build.build, "configs", tmp_path, role=role, settings=conf, clock=clock,  # type: ignore[arg-type]
               devices=ports.devices, users=ports.users, peers=ports.peers, resolver=ports.resolver,
               lan=bound(ports.lan, "configs.lan"), generation=bound(ports.generation, "configs.generation"))
    return st, ports


# ── чтение выданного ─────────────────────────────────────────────────────────

def lines(conf: str, name: str) -> list[str]:
    """Значения строк `name = …` конфига по порядку."""
    out = []
    for ln in conf.splitlines():
        k, sep, v = ln.partition("=")
        if sep and k.strip() == name:
            out.append(v.strip())
    return out


def decode_vpn(link: str) -> dict[str, Any]:
    assert link.startswith("vpn://"), "ссылка не vpn://"
    body = link[len("vpn://"):]
    raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    doc: dict[str, Any] = json.loads(zlib.decompress(raw[4:]))
    return doc


def embedded(link: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    """(документ ссылки, `last_config`, встроенный текст конфига)."""
    doc = decode_vpn(link)
    last = json.loads(doc["containers"][0]["awg"]["last_config"])
    return doc, last, last["config"]


__all__ = ["ADMIN_DNS", "HOST", "MAIN", "MOVING", "MOVING_PUB", "OPTS", "PSK", "Ports", "SERVER_PUB", "configs_stand",
           "a_profile", "decode_vpn", "embedded", "key", "lines", "secret"]
