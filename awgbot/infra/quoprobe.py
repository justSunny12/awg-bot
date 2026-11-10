"""
quoprobe.py — зонды кворума резерва: пространство `awg-quo` и интерфейсы
зондов; обе роли (сервер AWG и шлюз).

Скрипт зондов (install/quorum-probe-setup.sh) запускает core
(`zone.quo_up/down/wipe/status`, конфиг зонда — параметрами), модуль зовёт и
читает состояние (как infra/rsvzone). От агента core получает только сторону
(сервер или шлюз) и порт ответчика (`QuoEnv`): каталог конфигов зондов и
пространство он знает по стороне сам. `conf_dir()` здесь — тот же каталог для
чтения состояния агентом. Имена интерфейсов — `awgq<линия><цель>`. Сокет пробы
процесс пока открывает в пространстве сам (`util/netns.listen_in`) — переедет
к core вместе с `net.socket`.
"""
from __future__ import annotations

import os
from pathlib import Path

from awgbot.common import config

NS = os.environ.get("QUO_NS", "awg-quo")


class QuoError(RuntimeError):
    """Скрипт зондов отказал; текст — его последние строки."""


def conf_dir() -> Path:
    env = os.environ.get("QUO_CONF_DIR")
    if env:
        return Path(env)
    if config.ROLE == "gateway":
        return Path("/var/lib/awg-gw/quorum")
    return Path(config.DATA_DIR) / "quorum"


def port() -> int:
    """Порт ответчика — `reserve.quorum.port`; настройки недоступны — умолчание."""
    from awgbot.util.quorum.timing import DEFAULT_PORT
    try:
        from awgbot.common import settings
        return int((settings.get("reserve.quorum", {}) or {}).get("port") or DEFAULT_PORT)
    except Exception:                                     # noqa: BLE001 — настройки недоступны
        return DEFAULT_PORT


GUEST_REFUSED = "гостевой экземпляр зондами кворума не управляет"


def _env():
    """Сторона зондов (каталог и пространство core знает по роли) и порт ответчика."""
    from awgbot.core.zone.model import QuoEnv
    return QuoEnv("gateway" if config.ROLE == "gateway" else "server", int(port()))   # type: ignore[arg-type]


def _call(what: str, call):
    """Вызов core; отказ — `QuoError` словами. Ветка гостя — у вызывающих."""
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    try:
        return call(coreclient.zone())
    except RemoteError as e:
        text = corewords.refusal(what, e)
        if e.data.get("tail"):
            text += f" — {e.data.get('tail')}"
        raise QuoError(text) from None
    except ValueError as e:
        raise QuoError(f"{what}: {e}") from None


def _result(got) -> str:
    if not got.ok:
        raise QuoError("\n".join(got.out.splitlines()[-3:]) or "скрипт зондов отказал")
    return got.out


def status() -> dict:
    """{ns: present|absent, ifaces: [...], hs: {имя: секунд | None}}; core не ответил — пусто."""
    if config.GUEST:
        return {}
    try:
        kv = {ln.key: ln.value for ln in _call("зонды", lambda z: z.quo_status(_env()))}
    except QuoError:
        return {}
    ifaces = [i for i in str(kv.get("ifaces") or "").split() if i]
    hs: dict = {}
    for i in ifaces:
        v = str(kv.get(f"hs_{i}") or "never")
        hs[i] = int(v) if v.isdigit() else None
    return {"ns": kv.get("ns", "absent"), "ifaces": ifaces, "hs": hs}


def probe_of(conf_text: str):
    """Зонд параметрами core из текста конфига (как его собирает сервер:
    `reserve_probe_conf`); не по форме — `QuoError`."""
    from awgbot.common import wgconf
    from awgbot.core.iface.model import Opt
    from awgbot.core.zone.model import Probe
    try:
        conf = wgconf.parse(conf_text)
    except wgconf.WgConfError as e:
        raise QuoError(f"конфиг зонда: {e}") from None
    iface = dict(next((items for section, items in conf.sections if section == "Interface"), []))
    peer = dict(next((items for section, items in conf.sections if section == "Peer"), []))
    opts = tuple(Opt(k, v) for k, v in iface.items() if k not in ("Address", "PrivateKey", "ListenPort", "MTU", "DNS", "Table"))
    try:
        return Probe(str(iface["Address"]).split("/", 1)[0], iface["PrivateKey"], opts, peer["PublicKey"],
                     peer.get("PresharedKey") or None, str(peer["AllowedIPs"]).split("/", 1)[0], peer["Endpoint"])
    except KeyError as e:
        raise QuoError(f"конфиг зонда без {e.args[0]}") from None


def up(name: str, conf_text: str, port: int = 0) -> str:
    """Интерфейс зонда поднят или обновлён — у core (`zone.quo_up`, конфиг параметрами).
    `port` — порт ответчика той линии (правило output таблицы awg_quo), иначе свой."""
    if config.GUEST:
        raise QuoError(GUEST_REFUSED)
    probe = probe_of(conf_text)
    return _result(_call("зонды", lambda z: z.quo_up(_env(), str(name), probe, int(port or 0) or None)))


def down(name: str) -> str:
    if config.GUEST:
        raise QuoError(GUEST_REFUSED)
    return _result(_call("зонды", lambda z: z.quo_down(_env(), str(name))))


def wipe() -> str:
    if config.GUEST:
        raise QuoError(GUEST_REFUSED)
    return _result(_call("зонды", lambda z: z.quo_wipe(_env())))


def ns_path() -> str:
    from awgbot.util import netns
    return netns.path_of(NS)


def present(name: str) -> bool:
    return (conf_dir() / f"{name}.conf").exists()


def conf_text(name: str) -> str:
    try:
        return (conf_dir() / f"{name}.conf").read_text(encoding="utf-8")
    except OSError:
        return ""


def standing() -> list[str]:
    """Имена зондов, чьи конфиги лежат в каталоге (без вызова скрипта)."""
    try:
        return sorted(p.stem for p in conf_dir().glob("awgq*.conf"))
    except OSError:
        return []
