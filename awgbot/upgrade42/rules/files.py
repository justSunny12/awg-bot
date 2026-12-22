"""files.py — прочие файлы 5.0.0: роль и каталог AWG службе хоста, токен бота, фиды локальной сети, свои списки шлюза,
конфиги линка без пояснений."""
from __future__ import annotations

import json
import re
from typing import Final, Iterable

from awgbot.proto.types import bot_token

from ..catalog import Role
from ..catalog import files as known
from ..errors import MoveError
from ..move.files import Out
from ..source.env import ENV, Env
from ..source.files import Tree
from .keys import Around, as_moment
from .settings import ETC

AWG_STATE: Final = f"{ETC}/awg.state"
FEEDS: Final = "/var/lib/awg-bot/lan-feeds.json"
OWN_WAS: Final = "/etc/dnsmasq.d"
OWN_KEPT: Final = "/var/lib/awg-gw/restore"              # здесь 4.2.0 держит их при выключенном VPN-транзите
OWN_NOW: Final = "/etc/awg-gw/dns/conf.d"
OWN: Final = ("awg-gw-vpn-user.conf", "awg-gw-ru-user.conf")
SIDE: Final = "/root/gw-{}.conf"                         # сторона шлюза, выданная сервером, — по имени линка
_DIR: Final = re.compile(r"/[A-Za-z0-9/_.-]+")
_STAMP: Final = re.compile(r"#\s*awg-bot:\s*контракт линка\s+\d+")


def core(role: Role, awg_dir: str) -> Out:
    """Роль и каталог конфигов AWG: их читают служба хоста и установщик."""
    if not _DIR.fullmatch(awg_dir) or ".." in awg_dir:
        raise MoveError("app.awg.conf_dir", "value")
    return Out(f"{ETC}/core/core.env", f"AWG_CORE_ROLE={role}\nAWG_CORE_AWG_DIR={awg_dir}\n".encode())


def bot(env: Env) -> Out:
    """Токен бота сервера. На шлюзе бота нет — звать незачем."""
    token = env.sure(ENV, "BOT_TOKEN") or ""
    if not bot_token(token):
        raise MoveError("BOT_TOKEN", "value")
    return Out(f"{ETC}/core/bot.env", f"BOT_TOKEN={token}\n".encode())


def awg_state(tree: Tree, window: bool) -> Out | None:
    """Цель переезда без заведённого окна — залежалая: равна стоящему поколению. `None` — файл остаётся, каким был."""
    text = tree.text(AWG_STATE) or ""
    applied = re.search(r"^AWG_GENERATION_APPLIED=(.*)$", text, re.MULTILINE)
    if window or not applied:
        return None
    now = re.sub(r"^AWG_GENERATION_TARGET=.*$", lambda _m: f"AWG_GENERATION_TARGET={applied[1]}", text, flags=re.MULTILINE)
    return Out(AWG_STATE, now.encode()) if now != text else None


def feeds(tree: Tree, at: str) -> Out | None:
    """Собранные фиды локальной сети. `None` — файла нет или он не по форме: 5.0.0 соберёт их заново."""
    try:
        got = json.loads((tree.raw(FEEDS) or b"").decode())
        rec = {**{k: got[k] for k in ("hash", "domains", "nets")}, "at": as_moment(got["fetched_at"], Around(at))}
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None
    if not all(isinstance(v, str) for v in rec.values()) or not re.fullmatch(r"[0-9a-f]{64}", rec["hash"]):
        return None
    return Out(FEEDS, json.dumps(rec, ensure_ascii=False).encode(), "agent")


def own_lists(tree: Tree) -> tuple[Out, ...]:
    """Свои списки шлюза — байт в байт: их отпечаток переезжает вместе с ними, и пустое место сошло бы за правку человека.
    Лежащие в `OWN_KEPT` там и остаются, 5.0.0 берёт их при включении оттуда же."""
    found = ((name, tree.raw(f"{OWN_WAS}/{name}")) for name in OWN)
    return tuple(Out(f"{OWN_NOW}/{name}", body, mode=0o644) for name, body in found if body is not None)


def links(tree: Tree, paths: Iterable[str]) -> tuple[Out, ...]:
    """Конфиги линка с пояснениями человеку: 5.0.0 терпит в них только штамп контракта, а иначе не прочтёт и ключей — шлюз
    не вышел бы на связь. Пояснений нет — файл остаётся, каким был."""
    outs = []
    for path in paths:
        was = (tree.text(path) or "").splitlines()
        now = [x for x in was if not x.lstrip().startswith("#") or _STAMP.fullmatch(x.strip())]
        if now != was:
            outs.append(Out(path, "".join(f"{x}\n" for x in now).encode()))
    return tuple(outs)


def strangers(tree: Tree, role: Role) -> tuple[str, ...]:
    """Файлы, которых программа не знает: остаются, где лежат."""
    return known.unknown(tree, role)
