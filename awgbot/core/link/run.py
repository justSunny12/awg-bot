"""run.py — прогон скрипта поставки стороны сервера под core: общее для линка
слота (`slot.py`) и линка пары (`pair.py`).

Окружение скрипта — только то, что назвал агент, и только по перечню ключей
своего скрипта с формой значения на каждый ключ: скрипт работает от root и
пишет значения в конфиги AWG, строка не по форме стала бы там лишней строкой
(`PostUp` исполняет awg-quick). Своего окружения core скрипту не отдаёт —
хост запускает программу с чистым (`core/os/host.py`), а сверх названного
идут только константы core (каталог конфигов).

Сроки: класс операции — «скрипт» (120 с). Замок своего скрипта ждут не дольше
`LOCK_WAIT_S`, скрипту — `SCRIPT_S`; снятый по сроку скрипт хост добивает ещё
до трёх секунд — всё вместе укладывается в класс, и ответ успевает уйти.
Сами скрипты своих замков не берут: кроме замка core, ждать им нечего.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Callable, Final, Iterable, Mapping

from awgbot.common import timeouts
from awgbot.core.link.model import HOW_TIMEOUT, OUT_MAX, Script
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, scrub
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, IfName, WgKey

SCRIPT_S: Final = timeouts.LOCAL_SCRIPT - 10.0        # скрипту — 110 с из 120 класса
LOCK_WAIT_S: Final = 5.0                              # замок своего скрипта ждут столько; не дождались — `busy`

Form = Callable[[str], bool]

_HOST: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_PORT: Final = re.compile(r"[1-9][0-9]{0,4}")
_KEEPALIVE: Final = re.compile(r"[0-9]{1,5}(-[0-9]{1,5})?")
_OBF: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?")
_ID: Final = re.compile(r"[0-9a-f]{16}")
_NET: Final = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}")
_LINE: Final = re.compile(r"[\x20-\x7e]{1,8192}")
NETS_MAX: Final = 64


def ifname(v: str) -> bool:
    return SHAPES[IfName](v)


def wgkey(v: str) -> bool:
    return SHAPES[WgKey](v)


def port(v: str) -> bool:
    return _PORT.fullmatch(v) is not None and int(v) <= 65535


def link_net(v: str) -> bool:
    """Подсеть линка: сеть IPv4 без битов хоста, не уже /30 — скрипт выводит из
    неё адреса сторон арифметикой (первый и второй после адреса сети)."""
    if _NET.fullmatch(v) is None:
        return False
    try:
        net = ipaddress.IPv4Network(v)
    except ValueError:
        return False
    return str(net) == v and net.prefixlen <= 30


def nets(v: str) -> bool:
    """Подсети через пробел (соседи слота) — каждая разбирается как сеть IPv4."""
    parts = v.split(" ")
    if not 1 <= len(parts) <= NETS_MAX:
        return False
    for part in parts:
        if _NET.fullmatch(part) is None:
            return False
        try:
            ipaddress.IPv4Network(part, strict=False)
        except ValueError:
            return False
    return True


def host(v: str) -> bool:
    return _HOST.fullmatch(v) is not None


def endpoint(v: str) -> bool:
    name, sep, number = v.rpartition(":")
    return bool(sep) and host(name) and port(number)


def keepalive(v: str) -> bool:
    return _KEEPALIVE.fullmatch(v) is not None


def obf(v: str) -> bool:
    return _OBF.fullmatch(v) is not None


def ident(v: str) -> bool:
    return _ID.fullmatch(v) is not None


def flag(v: str) -> bool:
    return v in ("0", "1")


def line(v: str) -> bool:
    """Одна строка печатных знаков ASCII (I1: теги и hex) — без переводов строк и управляющих."""
    return _LINE.fullmatch(v) is not None


def env_of(pairs: Iterable[tuple[str, str]], forms: Mapping[str, Form]) -> dict[str, str]:
    """Окружение по перечню своего скрипта: ключ вне перечня, повтор ключа,
    значение не по форме ключа — `invalid` до замка и до запуска."""
    out: dict[str, str] = {}
    for key, value in pairs:
        form = forms.get(key)
        if form is None:
            raise invalid(f"env.{key[:16]}", "unknown")
        if key in out:
            raise invalid(f"env.{key}", "twice")
        if not form(value):
            raise invalid(f"env.{key}", "shape")
        out[key] = value
    return out


def run(on: Host, scripts: str | None, script: str, mode: str, env: Mapping[str, str], gate: Gate,
        how: "re.Pattern[str]") -> tuple[Script, Done | None]:
    """Режим скрипта под замком своего скрипта. Итог — `Script` (вывод вычищен
    от ключей до обрезки хвоста, `how` — слово последней строки-итога) и сам
    исход программы (вызывающему, которому нужны значения из вывода; срок вышел
    — `None`, а `how` — `HOW_TIMEOUT`). Отказ скрипта — не отказ операции: `ok=False`, решает агент."""
    if scripts is None:
        raise ApiError("unavailable", {"why": "scripts"})
    with gate:
        try:
            done = on.run([scripts + script, f"--{mode}"], timeout=SCRIPT_S, env=env, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, HOW_TIMEOUT, f"скрипт {script} не отработал за {int(SCRIPT_S)} с"), None
            raise
    out = scrub((done.out + done.err).strip())
    m = None
    for m in how.finditer(out):
        pass
    word = m.group(2).strip()[:64] if m else ""
    return Script(done.code == 0, word, out[-OUT_MAX:]), done
