"""conf.py — текст конфига зонда: проверка, значения ключей, текст для `awg setconf`.

Конфиг зонда — [Interface] (Address, PrivateKey, обфускация Jc…H4, I1) и один [Peer]
(PublicKey, PresharedKey, AllowedIPs — /32 ответчика, Endpoint — IP сервера:порт);
PersistentKeepalive не нужен — сессию держат пробы. Текст собирает служба хоста
(`confs.render_probe`), и проверка здесь — второй рубеж: что бы ни пришло, root не исполнит
хук и зонд не будет маршрутизировать больше ответчика.

Строки читаются так, как их читают awg-quick и `awg setconf`: ведущие пробелы оба
срезают, поэтому секция « [Peer]» и вторая строка AllowedIPs с отступом — такие же,
как без него. Пробелы — класс `[[:space:]]` локали C, регистр без `i` — точный.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.core.zone._res import QUO_PREFIX

_SP: Final = "[ \t\n\v\f\r]"
_NAME_DROP: Final = re.compile(r"[^A-Za-z0-9_]")
_NAME_MAX: Final = 15
_COMMENT: Final = re.compile(rf"{_SP}*#.*$")
_PRIV: Final = re.compile(rf"{_SP}*PrivateKey")
_PEER: Final = re.compile(rf"{_SP}*\[Peer\]")
_ALLOWED: Final = re.compile(rf"{_SP}*AllowedIPs", re.I | re.A)
_ENDPOINT: Final = re.compile(rf"{_SP}*Endpoint")
_HOOKS: Final = re.compile(rf"{_SP}*(PostUp|PostDown|PreUp|PreDown|SaveConfig|DNS|Table)", re.I | re.A)
# awg setconf не знает Address/MTU/DNS/Table: строки с ними снимаются перед ним
_QUICK: Final = re.compile(rf"{_SP}*(Address|MTU|DNS|Table){_SP}*=")
PREFIX: Final = QUO_PREFIX                            # имена зондов: их узнают снятие, стирание и поиск аплинка


def iface_name(raw: str) -> str:
    """Имя интерфейса зонда из названного: только `[A-Za-z0-9_]`, не длиннее 15 знаков."""
    return _NAME_DROP.sub("", raw)[:_NAME_MAX]


def lines(text: str) -> list[str]:
    """Строки текста, как их видят построчные программы: перевод строки в конце
    последней строки — не лишняя пустая строка."""
    got = text.split("\n")
    if got and got[-1] == "":
        got.pop()
    return got


def value(text: str, key: str) -> str:
    """Первое значение ключа (`ключ = значение`) без хвоста-комментария; ключа нет — пусто."""
    head = re.compile(rf"{_SP}*{re.escape(key)}{_SP}*={_SP}*")
    for line in lines(text):
        m = head.match(line)
        if m is not None:
            return _COMMENT.sub("", line[m.end():], count=1)
    return ""


def checked(text: str) -> bool:
    """Только известные ключи, один Peer, AllowedIPs — один /32, свой адрес — /32,
    закрытый ключ и Endpoint на месте."""
    got = lines(text)
    if not any(_PRIV.match(ln) for ln in got):
        return False
    if sum(1 for ln in got if _PEER.match(ln)) != 1 or sum(1 for ln in got if _ALLOWED.match(ln)) != 1:
        return False
    if not any(_ENDPOINT.match(ln) for ln in got) or any(_HOOKS.match(ln) for ln in got):
        return False
    allowed = value(text, "AllowedIPs")
    if "," in allowed or not allowed.endswith("/32"):
        return False
    return value(text, "Address").endswith("/32")


def for_setconf(text: str) -> str:
    """Текст для `awg setconf`/`syncconf` — без расширений awg-quick."""
    return "".join(ln + "\n" for ln in lines(text) if _QUICK.match(ln) is None)
