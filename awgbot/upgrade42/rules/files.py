"""files.py — прочие файлы 5.0.0: роль и каталог AWG службе хоста, токен бота, фиды локальной сети, свои списки шлюза."""
from __future__ import annotations

import json
import re
from typing import Final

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
OWN_NOW: Final = "/etc/awg-gw/dns/conf.d"
OWN: Final = ("awg-gw-vpn-user.conf", "awg-gw-ru-user.conf")
_DIR: Final = re.compile(r"/[A-Za-z0-9/_.-]+")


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
    При выключенном VPN-транзите 4.2.0 держит их в `/var/lib/awg-gw/restore`: там они и остаются, 5.0.0 берёт их при включении оттуда же."""
    found = ((name, tree.raw(f"{OWN_WAS}/{name}")) for name in OWN)
    return tuple(Out(f"{OWN_NOW}/{name}", body, mode=0o644) for name, body in found if body is not None)


def strangers(tree: Tree, role: Role) -> tuple[str, ...]:
    """Файлы, которых программа не знает: остаются, где лежат."""
    return known.unknown(tree, role)
