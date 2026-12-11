"""gw_env.py — параметры обвязки шлюза: строки `Environment=` её юнита (`awg-link-gw.service`).

Настройки, пришедшие каналом, лежат прямо в юните, а не отдельным файлом рядом: юнит —
единственный источник, из которого скрипт обвязки стартует при каждой загрузке, и он же
переписывает юнит при каждом применении. Правка строк идёт под замком обвязки (прогон юнита
иначе мог бы прочитать юнит до правки и записать после неё прежние строки); идущая
транзакция аплинка его уже держит — и правки, идущие под ним, друг друга им не исключают:
между ними — свой замок правки (иначе две правки прочли бы один текст, и вторая запись стёрла бы
первую). Стоящая строка сохраняет свой вид — с кавычками или без
(скрипт пишет часть строк без них): откат прежними значениями возвращает текст байт в байт,
а правка теми же значениями текст не меняет. Новая строка — в кавычках, перед
`EnvironmentFile=` или `ExecStart=`.

Снятое значение стоящей строки пустеет на месте, строка остаётся: скрипт сам пишет незаданные
ключи пустыми строками (`Environment=GATEWAY_PREV_PUBKEY=`), и откат, удаливший бы такую
строку, вернул бы значения, но не текст юнита. Пустое значение читается как «не задано» —
и здесь, и скриптом. Строка, которой до правки не было и которую правка поставила, после
отката остаётся пустой: значение то же.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import fields, replace
from typing import Any, Final, cast

from awgbot.core.link._res import GW_UNIT, UNIT_DIR
from awgbot.core.link.model import GwEnv, GwEnvKey, GwEnvPut
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Host, exit_failed, read_failed, write_failed
from awgbot.core.route.model import KERNEL_TABLES
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName, Net4, Port, WgKey

log = logging.getLogger("awgbot.core")

PATH: Final = f"{UNIT_DIR}/{GW_UNIT}"
RELOAD_S: Final = 30.0
LOCK_WAIT_S: Final = 5.0                 # правка строк ждёт замок обвязки не дольше (в масштабе сроков): занято —
                                         # `busy{why: script}`
READ_MAX: Final = 256 << 10
KEYS: Final[dict[str, str]] = {f.name: f.name.upper() for f in fields(GwEnv)}   # поле → строка юнита
_LINE: Final = re.compile(r'^Environment="?([A-Z][A-Z0-9_]*)=([^"\n]*)"?$', re.M)
_ANY: Final = range(256)


def value_of(name: str, raw: str) -> object:
    """Значение поля из строки юнита; пусто — не задано (`None`); не по форме — `ValueError`."""
    raw = raw.strip()
    if not raw:
        return None
    if name in ("admin_ips", "lan_subnets", "peer_lan_nets"):
        items = tuple(raw.replace(",", " ").split())
        form = Addr4 if name == "admin_ips" else Net4
        if not all(SHAPES[form](i) for i in items):
            raise ValueError(name)
        return items
    if name == "lan_mode":
        return raw == "1"
    if name in ("link_channel_port", "tg_mark", "uplink_table"):
        number = int(raw, 0)
        top = {"link_channel_port": 65535, "tg_mark": 0x7FFFFFFF, "uplink_table": 0xFFFF}[name]
        if not 1 <= number <= top:
            raise ValueError(name)
        return Port(number) if name == "link_channel_port" else number
    form_of = {"client_subnet": Net4, "link_if": IfName, "resolver": Addr4, "gateway_pubkey": WgKey,
               "gateway_prev_pubkey": WgKey}[name]
    if not SHAPES[form_of](raw):
        raise ValueError(name)
    return raw


def text_of(name: str, value: object) -> str:
    """Значение поля — строкой юнита (форма проверена кодеком договора)."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, tuple):
        return " ".join(str(v) for v in value)
    return str(value)


def env_of(text: str) -> GwEnv:
    """Строки юнита → параметры обвязки; значение не по форме — поле не задано (строка в журнал)."""
    have = {key: value for key, value in _LINE.findall(text)}
    got: dict[str, Any] = {}
    for name, key in KEYS.items():
        if key not in have:
            continue
        try:
            got[name] = value_of(name, have[key])
        except ValueError:
            log.warning("юнит обвязки: строка %s не по форме — не задана", key)
    return GwEnv(**got)


def rewrite(text: str, put: dict[str, str | None]) -> str:
    """Текст юнита с переписанными строками. `None` — снять значение: у стоящей строки оно
    пустеет на месте, строки нет — её и нет."""
    new = text
    for key, value in put.items():
        pat = re.compile(rf'^Environment=("?){re.escape(key)}=[^\n]*\n?', re.M)
        m = pat.search(new)
        if m:
            q, val = m.group(1), value or ""
            new = pat.sub(lambda _m: f'Environment={q}{key}={val}{q}\n', new, count=1)
        elif value is None:
            continue
        else:
            anchor = re.search(r"^(EnvironmentFile=|ExecStart=)", new, re.M)
            if anchor is None:
                raise invalid("unit", "no_exec")       # юнит без ExecStart — не обвязка, не трогаем
            new = new[:anchor.start()] + f'Environment="{key}={value}"\n' + new[anchor.start():]
    return new


class GwEnvFile:
    def __init__(self, host: Host, lock: ApplyLock, *, scale: float = 1.0) -> None:
        """`lock` — замок обвязки шлюза; `scale` — множитель ожидания замка."""
        self._host: Final = host
        self._lock: Final = lock
        self._wait: Final = LOCK_WAIT_S * scale
        self._edit: Final = threading.Lock()     # правки под замком идущей транзакции — по одной

    def read(self) -> str | None:
        """Текст юнита; нет — `None`; не прочитан — `failed{why: read, path}`."""
        try:
            return self._host.read(PATH, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(PATH, e) from None

    def get(self) -> GwEnv:
        text = self.read()
        return GwEnv() if text is None else env_of(text)

    def put(self, patch: GwEnv, drop: tuple[GwEnvKey, ...]) -> tuple[GwEnvPut, GwEnv]:
        """Правка строк и параметры записанного юнита: тому, кто следом пускает скрипт под тем же
        замком, юнит второй раз читать незачем."""
        named = {f.name: getattr(patch, f.name) for f in fields(GwEnv) if getattr(patch, f.name) is not None}
        for name in drop:
            if name in named:
                raise invalid(f"drop.{name}", "twice")
        if named.get("uplink_table") in KERNEL_TABLES:
            # таблицу аплинка из юнита берут начало транзакции аплинка и полная обвязка (на загрузке,
            # при перезапуске юнита): маршрут по умолчанию в аплинк в таблице 254 — весь трафик хоста
            raise invalid("uplink_table", "range")
        with self._lock.brief(self._wait):
            if not self._edit.acquire(timeout=self._wait):
                raise ApiError("busy", {"why": "script", "seconds": int(self._wait)})
            try:
                return self._put(named, drop)
            finally:
                self._edit.release()

    def _put(self, named: dict[str, object], drop: tuple[GwEnvKey, ...]) -> tuple[GwEnvPut, GwEnv]:
        text = self.read()
        if text is None:
            raise invalid("unit", "absent")
        before = env_of(text)
        prev: dict[str, Any] = {}
        dropped: list[GwEnvKey] = []
        for name in (*named, *drop):
            old = getattr(before, name)
            if old is None:
                dropped.append(cast(GwEnvKey, name))
            else:
                prev[name] = old
        put: dict[str, str | None] = {KEYS[n]: text_of(n, v) for n, v in named.items()}
        put.update({KEYS[n]: None for n in drop})
        new = rewrite(text, put)
        result = GwEnvPut(new != text, replace(GwEnv(), **prev), tuple(dropped))
        if new == text:
            return result, before
        self._write(new)
        try:
            done = self._host.run(["systemctl", "daemon-reload"], timeout=RELOAD_S, ok=_ANY)
            if done.code != 0:
                raise exit_failed("systemctl", done, "reload")
        except ApiError:
            self._write(text)
            raise
        log.info("юнит обвязки: строки окружения переписаны — %s", ", ".join(put))
        return result, env_of(new)

    def _write(self, text: str) -> None:
        try:
            self._host.write(PATH, text.encode("utf-8"), mode=0o600)    # права юнита — 0600, как ставит скрипт
        except OSError as e:
            raise write_failed(PATH, e) from None


def env_for_script(env: GwEnv) -> dict[str, str]:
    """Параметры обвязки — окружением скрипта: заданные поля строками юнита."""
    return {KEYS[f.name]: text_of(f.name, getattr(env, f.name)) for f in fields(GwEnv)
            if getattr(env, f.name) is not None and text_of(f.name, getattr(env, f.name)) != ""}


__all__ = ["PATH", "KEYS", "env_of", "rewrite", "GwEnvFile", "env_for_script", "value_of", "text_of"]
