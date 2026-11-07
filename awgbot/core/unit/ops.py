"""ops.py — исполнение команд модуля unit.

Юниты — только из реестра core (`UNITS`): состояние и перезапуск — любого из
них, правка строк окружения — только юнита обвязки шлюза: настройки,
пришедшие каналом, лежат ПРЯМО В ЮНИТЕ, а не отдельным файлом рядом — юнит
единственный источник, из которого скрипт обвязки стартует при загрузке, и
он же переписывает юнит при каждом применении; файл рядом переживал бы
применение прежнего бандла руками и тихо возвращал бы значения, которые
человек только что заменил. Правка атомарна (запись 0600 и подмена), затем
`daemon-reload`; не перечитались — прежний текст назад: иначе «не
применилось» при новых значениях в файле — худший исход, следующая доставка
увидела бы «совпало» и ничего бы не перезапустила.
"""
from __future__ import annotations

import logging
import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.os.host import Host, tail
from awgbot.core.unit.model import UnitEnvLine, UnitEnvPut, UnitState
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

UNIT_DIR: Final = "/etc/systemd/system"
GW_UNIT: Final = "awg-link-gw.service"             # юнит обвязки шлюза: его строки правит агент
UNITS: Final = frozenset({GW_UNIT, "awg-bot-routing.service", "awgbot-admin-dns.service", "awg-pair.service",
                          "awg-rsv-gw.service", "nftables.service", "dnsmasq.service"})
_KEY: Final = re.compile(r"[A-Z][A-Z0-9_]{0,47}")
_PUBKEY_KEYS: Final = frozenset({"GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY"})
_PUBKEY: Final = re.compile(r"(?:[A-Za-z0-9+/]{43}=)?")
_PLAIN: Final = re.compile(r"[0-9./ ]*")
SHOW_S: Final = timeouts.LOCAL_READ - 1.0
RELOAD_S: Final = 30.0
RESTART_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4   # прогон скрипта обвязки — до 90 с, меньше класса операции
READ_MAX: Final = 256 << 10


def _unit(name: str) -> str:
    if name not in UNITS:
        raise invalid("name", "unknown")
    return name


def env_lines(text: str) -> list[UnitEnvLine]:
    out: list[UnitEnvLine] = []
    for m in re.finditer(r'^Environment="?([A-Z][A-Z0-9_]*)=([^"\n]*)"?$', text, re.M):
        out.append(UnitEnvLine(m.group(1), m.group(2).strip(), True))
    return out


def rewrite(text: str, lines: tuple[UnitEnvLine, ...]) -> str:
    """Текст юнита с переписанными строками; форма значений проверена вызывающим.
    Стоящая строка сохраняет свой вид — с кавычками или без (генератор пишет
    часть строк без них): откат прежними значениями возвращает текст байт в
    байт, а правка теми же значениями текст не меняет. Новая строка — в кавычках."""
    new = text
    for line in lines:
        pat = re.compile(rf'^Environment=("?){re.escape(line.key)}=[^\n]*\n?', re.M)
        if not line.present:
            new = pat.sub("", new, count=1)
            continue
        m = pat.search(new)
        if m:
            q = m.group(1)
            new = pat.sub(f'Environment={q}{line.key}={line.value}{q}\n', new, count=1)
        else:
            put = f'Environment="{line.key}={line.value}"'
            anchor = re.search(r"^(EnvironmentFile=|ExecStart=)", new, re.M)
            if anchor is None:
                raise invalid("unit", "no_exec")       # юнит без ExecStart — не обвязка, не трогаем
            new = new[:anchor.start()] + put + "\n" + new[anchor.start():]
    return new


class Units:
    def __init__(self, host: Host, *, unit_dir: str = UNIT_DIR) -> None:
        self._host: Final = host
        self._dir: Final = unit_dir

    def state(self, name: str) -> UnitState:
        _unit(name)
        try:
            done = self._host.run(["systemctl", "show", name, "--property=ActiveState",
                                   "--property=UnitFileState", "--property=Result"], timeout=SHOW_S, ok=range(256))
        except ApiError:
            return UnitState("", "", "")
        got = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
        return UnitState(got.get("ActiveState", "")[:32], got.get("UnitFileState", "")[:32], got.get("Result", "")[:32])

    def restart(self, name: str) -> None:
        try:
            done = self._host.run(["systemctl", "restart", _unit(name)], timeout=RESTART_S, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                # юнит ещё работает, а не отказал: вызывающий обязан ждать, а не откатывать поверх
                raise ApiError("timeout", {"cmd": "systemctl", "seconds": int(RESTART_S)}) from None
            raise
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": "restart", "code": done.code,
                                      "tail": tail(done.err or done.out)})

    def env(self, name: str) -> tuple[UnitEnvLine, ...]:
        return tuple(env_lines(self._read(_unit(name)) or ""))

    def env_put(self, name: str, lines: tuple[UnitEnvLine, ...]) -> UnitEnvPut:
        if _unit(name) != GW_UNIT:
            raise invalid("name", "readonly")          # строки правятся только у юнита обвязки шлюза
        for line in lines:
            if _KEY.fullmatch(line.key) is None:
                raise invalid(f"lines.{line.key[:16]}", "shape")
            pat = _PUBKEY if line.key in _PUBKEY_KEYS else _PLAIN
            if line.present and pat.fullmatch(line.value) is None:
                raise invalid(f"lines.{line.key}", "shape")
        text = self._read(name)
        if text is None:
            raise invalid("unit", "absent")
        have = {ln.key: ln for ln in env_lines(text)}
        prev = tuple(have.get(ln.key, UnitEnvLine(ln.key, "", False)) for ln in lines)
        new = rewrite(text, lines)
        path = f"{self._dir}/{name}"
        legacy_tmp = path.rsplit(".", 1)[0] + ".tmp"            # остаток прерванной записи прежних выпусков (0644, с текстом юнита)
        if self._host.exists(legacy_tmp):
            try:
                self._host.remove(legacy_tmp)
            except (ApiError, OSError):
                pass
        if new == text:
            return UnitEnvPut(False, prev)
        self._host.write(path, new.encode("utf-8"), mode=0o600)    # права юнита — 0600, как ставит генератор
        try:
            done = self._host.run(["systemctl", "daemon-reload"], timeout=RELOAD_S, ok=range(256))
            if done.code != 0:
                raise ApiError("failed", {"cmd": "systemctl", "why": "reload", "code": done.code,
                                          "tail": tail(done.err or done.out)})
        except ApiError:
            self._host.write(path, text.encode("utf-8"), mode=0o600)
            raise
        log.info("юнит %s: строки окружения переписаны — %s", name, ", ".join(ln.key for ln in lines))
        return UnitEnvPut(True, prev)

    def _read(self, name: str) -> str | None:
        try:
            return self._host.read(f"{self._dir}/{name}", limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError:
            raise ApiError("failed", {"why": "read"}) from None
