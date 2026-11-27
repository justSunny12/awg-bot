"""_script.py — прогон скрипта поставки линка под службой хоста и его исход `Ran[H]`.

Окружение скрипта — только то, что модуль вывел из типов договора, и константы службы
хоста (каталог конфигов): скрипт работает от root и пишет значения в конфиги AWG, строка не
по форме стала бы там лишней строкой (`PostUp` исполняет awg-quick). Своего окружения
служба хоста скрипту не отдаёт — хост запускает программу с чистым (`core/os/host.py`).

Исход: код 0 и слово итога (`<имя>: <слово>`) из перечня операции — `ok`; иначе —
`refused` с кодом причины из строки `ОШИБКА[код]` (`core/os/scriptout.py`); снят по сроку —
`timeout` (что успел — осталось на хосте). Вывод вычищается от ключей до обрезки хвоста.
Отказ операции — только когда прогон не начат: каталога скриптов нет —
`unavailable{why: scripts}`, замок не дождались — `busy`.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Collection, Final, Mapping, TypeVar

from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host
from awgbot.proto.errors import ApiError, invalid

H = TypeVar("H")

LOCK_WAIT_S: Final = 5.0                 # замок своего скрипта ждут столько; не дождались — `busy`
_ANY: Final = range(256)
_HOST: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_KEEPALIVE: Final = re.compile(r"[0-9]{1,5}(-[0-9]{1,5})?")
_OBF: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?")
_ID: Final = re.compile(r"[0-9a-f]{16}")
_LINE: Final = re.compile(r"[\x20-\x7e]{1,8192}")


def link_net(path: str, net: str) -> str:
    """Подсеть линка: сеть IPv4 не уже /30 — скрипт выводит из неё адреса сторон арифметикой."""
    if ipaddress.IPv4Network(net).prefixlen > 30:
        raise invalid(path, "shape")
    return net


def net(path: str, value: str) -> str:
    """Сеть IPv4 в записи CIDR без битов хоста — одной строкой в `AllowedIPs` шлюзовой стороны."""
    try:
        if str(ipaddress.IPv4Network(value)) == value:
            return value
    except ValueError:
        pass
    raise invalid(path, "shape")


def host_name(path: str, value: str) -> str:
    if _HOST.fullmatch(value) is None:
        raise invalid(path, "shape")
    return value


def endpoint(path: str, value: str) -> str:
    """`хост:порт` — хост по форме имени или адреса IPv4, порт 1–65535."""
    name, sep, number = value.rpartition(":")
    if not sep or _HOST.fullmatch(name) is None or not (number.isascii() and number.isdigit()) \
            or not 0 < int(number) <= 65535 or number.startswith("0"):
        raise invalid(path, "shape")
    return value


def keepalive(path: str, value: str) -> str:
    if _KEEPALIVE.fullmatch(value) is None:
        raise invalid(path, "shape")
    return value


def obf(path: str, value: str) -> str:
    if _OBF.fullmatch(value) is None:
        raise invalid(path, "shape")
    return value


def ident(path: str, value: str) -> str:
    if _ID.fullmatch(value) is None:
        raise invalid(path, "shape")
    return value


def line(path: str, value: str) -> str:
    """Одна строка печатных знаков ASCII (I1: теги и hex) — без переводов строк и управляющих."""
    if _LINE.fullmatch(value) is None:
        raise invalid(path, "shape")
    return value


def run(host: Host, scripts: str | None, script: str, args: list[str], env: Mapping[str, str], *,
        timeout: float) -> Done | None:
    """Прогон скрипта; снят по сроку — `None`. Каталога скриптов нет — `unavailable{why: scripts}`."""
    if scripts is None:
        raise ApiError("unavailable", {"why": "scripts"})
    try:
        return host.run([scripts + script, *args], timeout=timeout, env=env, ok=_ANY)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == "timeout":
            return None
        raise


def outcome(done: Done | None, label: str, hows: Collection[H] | Mapping[str, H], *, where: str) -> Ran[H]:
    """Исход по слову итога `<label>: <слово>`."""
    if done is None:
        return scriptout.timed_out()
    return scriptout.ran(done, label=label, hows=hows, where=where)


def plain(done: Done | None, how: H, *, where: str) -> Ran[H]:
    """Исход режима без строки итога: код 0 — `how`, иначе причина строки `ОШИБКА[код]`."""
    if done is None:
        return scriptout.timed_out()
    if done.code == 0:
        both = "\n".join(x for x in (done.out, done.err) if x)
        return scriptout.ok(how, warns=scriptout.warns_of(both, where=where), text=done.out)
    return scriptout.refused(scriptout.why_of(done.out + "\n" + done.err, where=where),
                             text=done.err.strip() or done.out)


__all__ = ["LOCK_WAIT_S", "link_net", "host_name", "endpoint", "keepalive", "obf", "ident", "line", "run",
           "outcome", "plain"]
