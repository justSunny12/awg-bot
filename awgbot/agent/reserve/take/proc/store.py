"""store.py — содержимое хранилища гостя из частей пакета: настройки, списки, токен бота основы, клоны.

Настройки частей `conf.agent`, `conf.bot`, `app_guest` раскладываются таблицей пакета обратно (`confparts.back`:
только ключи таблицы), чистятся от путей и запрещённых ключей и на приёме тоже (пакет собирала вторая сторона — её
отсев её слово, а не моя проверка), дополняются ключами гостя (признак гостя, интерфейс клона и каталог его
конфигов, интерфейс окна переезда профилей, резолвер зоны, пояс) и ложатся файлами раскладки частей
(`common/conflayout`): имя файла из пакета путём не становится. Цифры кворума основы — разбором известных ключей
(`confparts.guest_reserve`): ими гость ведёт её линию, порт её ответчика — второй адрес клона.
"""
from __future__ import annotations

import io
import ipaddress
import json
from typing import Any, Mapping

from ruamel.yaml import YAML

from awgbot.agent.reserve.guest import layout
from awgbot.agent.reserve.package import confparts, conftable
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import TOKEN_MAX
from awgbot.agent.wire.pair.pkg import VpnIface, VpnPart
from awgbot.common import conflayout
from awgbot.core.iface.model import Opt
from awgbot.core.zone.model import Clone, ClonePeer


def token_of(parts: Mapping[str, object]) -> str:
    """Токен бота основы из части `conf.bot`: одна строка без пробелов не длиннее `TOKEN_MAX` (ложится строкой в файл
    окружения бота гостя); нет или не того вида — `Fail("token")`."""
    env = confparts.back(parts, conftable.BOT).get(conftable.ENV)
    token = env.get("BOT_TOKEN") if isinstance(env, dict) else None
    if not isinstance(token, str) or not token:
        raise Fail("token")
    if any(ch.isspace() for ch in token) or len(token) > TOKEN_MAX:
        raise Fail("token")
    return token


def guest_reserve(parts: Mapping[str, object]) -> dict[str, Any]:
    rsv = confparts.back(parts, conftable.GUEST).get("reserve.yaml")
    return confparts.guest_reserve(rsv if isinstance(rsv, dict) else {})


def probe_port(parts: Mapping[str, object]) -> int:
    """Порт ответчика кворума основы (цифры её линии из пакета; нет — умолчание)."""
    port = guest_reserve(parts)["quorum"]["port"]
    return port if isinstance(port, int) and 1 <= port <= 65535 else 0


def conf_files(parts: Mapping[str, object], vpn: VpnPart, store: str) -> dict[str, bytes]:
    """Файлы настроек гостя по раскладке частей: {файл части: YAML}."""
    agent = confparts.back(parts, conftable.AGENT)
    bot = confparts.back(parts, conftable.BOT)
    guest = confparts.back(parts, conftable.GUEST)
    views: dict[str, Any] = {}
    for sfile, vals in {**agent, **bot}.items():
        if sfile.endswith(".yaml") and sfile not in ("app.yaml", "reserve.yaml") and isinstance(vals, dict):
            views[sfile] = confparts.clean(vals)
    agent_app = agent.get("app.yaml")
    guest_app = guest.get("app.yaml")
    views["app.yaml"] = _app(agent_app if isinstance(agent_app, dict) else {},
                             guest_app if isinstance(guest_app, dict) else {}, vpn, store)
    views["reserve.yaml"] = guest_reserve(parts)
    out: dict[str, dict[str, Any]] = {}
    for sfile, data in views.items():
        placed, _rest = conflayout.split(sfile[:-len(".yaml")], data)   # без строки раскладки — не кладётся
        for name, sub in placed.items():
            _merge(out.setdefault(name, {}), sub)
    return {name: _yaml(data) for name, data in out.items()}


def _yaml(data: Mapping[str, Any]) -> bytes:
    dumper = YAML(typ="safe", pure=True)
    dumper.default_flow_style = False
    dumper.allow_unicode = True
    buf = io.StringIO()
    dumper.dump(dict(data), buf)
    return buf.getvalue().encode()


def _app(agent_app: Mapping[str, Any], guest_app: Mapping[str, Any], vpn: VpnPart, store: str) -> dict[str, Any]:
    app: dict[str, Any] = {str(k): confparts.clean(v) for k, v in agent_app.items()}
    for sec, vals in guest_app.items():
        if sec == "reserve" or not isinstance(vals, dict):
            continue                                      # цифры кворума — файлом `reserve` гостя
        picked = {k: v for k, v in vals.items() if isinstance(v, (str, int, float, bool))
                  and not confparts.looks_like_path(v)}
        cur = app.setdefault(str(sec), {})
        if isinstance(cur, dict):
            cur.update(picked)
    app["guest"] = True
    app["role"] = "client"
    awg = app.get("awg")
    awg = awg if isinstance(awg, dict) else {}
    awg.update({"interface": str(vpn.ifaces[0].name), "conf_dir": f"{store}/{layout.CLONES}"})
    for x in vpn.ifaces[1:2]:
        # второй интерфейс основы (окно переезда профилей) — интерфейсом переезда гостя: он ведёт устройства на обоих
        prefix = ".".join(str(ipaddress.IPv4Interface(str(x.addr)).ip).split(".")[:3])
        awg.update({"migration_interface": str(x.name), "migration_subnet_prefix": prefix})
    app["awg"] = awg
    routing = app.get("routing")
    routing = routing if isinstance(routing, dict) else {}
    routing.update({"dnsmasq_conf": f"{store}/{layout.DNSMASQ_RF}", "dnsmasq_service": layout.DNSMASQ_UNIT})
    app["routing"] = routing
    if vpn.tz:
        app["timezone"] = vpn.tz
    return app


def _merge(into: dict[str, Any], add: Mapping[str, Any]) -> None:
    for k, v in add.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            _merge(into[k], v)
        else:
            into[k] = v


def list_files(lists: object) -> dict[str, bytes]:
    """Кэш списков РФ-доступа гостю (источники списков ему недоступны): {файл: строки}; вид не по форме — мимо."""
    out: dict[str, bytes] = {}
    for kind, lines in (lists.items() if isinstance(lists, dict) else ()):
        name = layout.list_name(kind) if isinstance(kind, str) else None
        if name is not None and isinstance(lines, list):
            out[name] = ("\n".join(str(x) for x in lines) + "\n").encode()
    return out


def env_file(token: str) -> bytes:
    return f"BOT_TOKEN={token}\n".encode()


def meta_file(*, gen: int, opened_at: str, db_at: str, ttl: int) -> bytes:
    return json.dumps({"pkg_gen": gen, "opened_at": opened_at, "db_at": db_at, "ttl": ttl}).encode()


def clone_of(iface: VpnIface) -> Clone:
    """Клон интерфейса основы параметрами службы хоста; пиры-зонды кворума — на клон, когда есть адрес ответчика."""
    probes = iface.probes if iface.probe_resp is not None else ()
    return Clone(name=iface.name, addr=iface.addr, port=iface.port, priv=iface.priv, mtu=iface.mtu,
                 opts=tuple(Opt(key=p.key, value=p.value) for p in iface.obf),
                 peers=tuple(ClonePeer(pub=p.pub, psk=p.psk, ip=p.ip) for p in (*iface.peers, *probes)))


__all__ = ["clone_of", "conf_files", "env_file", "guest_reserve", "list_files", "meta_file", "probe_port", "token_of"]
