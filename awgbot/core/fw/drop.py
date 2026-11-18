"""drop.py — блокировки устройств: набор адресов в своей таблице nftables.

Таблица `inet awg_bot_drop`: набор `blocked4` и одно правило — пакет с адреса
из набора на пересылке отбрасывается. Отдельная таблица, а не таблица
файервола хоста: ту пересобирают целиком и могут выключить, а блокировки
действуют всегда. Отказ в любой таблице окончателен, так что порядок таблиц
на исход не влияет; цепочка стоит раньше остальных, чтобы отброшенное не
считалось дальше.

Список ставится одной операцией ядра — таблица целиком либо новая, либо
прежняя: ни окна без блокировок, ни дублей, ни гонки «проверил — вставил».
Принятого списка ещё нет — таблица не ставится: исходный список приносит агент
первой командой.
"""
from __future__ import annotations

import ipaddress
import json
import logging
from typing import Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired, Image
from awgbot.core.fw._res import DROP, FAMILY
from awgbot.core.fw.model import DropImage
from awgbot.core.fw.nftjson import output_failed
from awgbot.core.os.host import Host
from awgbot.core.os.nftread import listed
from awgbot.proto.errors import invalid
from awgbot.proto.types import Addr4, Applied

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "fw.drop"
SET: Final = "blocked4"
APPLY_S: Final = timeouts.LOCAL_APPLY / 2       # программе — меньше класса операции: отказ успевает уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0


def canonical(addrs: Sequence[str]) -> list[str]:
    """Список без повторов, по возрастанию адреса — один образ у одного набора."""
    return [str(a) for a in sorted({ipaddress.IPv4Address(a) for a in addrs})]


def render(addrs: Sequence[str]) -> str:
    """Текст для `nft -f -`: таблица целиком, одной операцией вместо прежней."""
    lines = [f"add table {FAMILY} {DROP}",
             f"delete table {FAMILY} {DROP}",
             f"table {FAMILY} {DROP} {{",
             f"    set {SET} {{",
             "        type ipv4_addr"]
    if addrs:
        lines.append("        elements = { " + ", ".join(addrs) + " }")
    lines += ["    }",
              "    chain forward {",
              "        type filter hook forward priority filter - 10; policy accept;",
              f"        ip saddr @{SET} drop",
              "    }",
              "}", ""]
    return "\n".join(lines)


class Drop:
    def __init__(self, host: Host, desired: Desired) -> None:
        self._host: Final = host
        self._desired: Final = desired

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        # по сокету форму адреса проверяет провод; сборка для зоны зовёт тело мимо провода, и
        # ответ у неё должен быть тот же — `invalid`, а не сбой исполнителя
        try:
            body = canonical(addrs)
        except ValueError:
            raise invalid("addrs", "shape") from None
        return self._desired.put(RESOURCE, body, gen, lambda _held: self._apply(body))

    def get(self) -> DropImage:
        held = self._desired.get(RESOURCE)
        if held is None:
            return DropImage(0, ())
        return DropImage(held.gen, tuple(Addr4(a) for a in _addrs(held)))

    def live(self) -> tuple[Addr4, ...]:
        done = listed(self._host, ["-j", "list", "set", FAMILY, DROP, SET], timeout=READ_S)
        if done is None:
            return ()                            # таблицы нет — в ядре не заблокирован никто
        try:
            found = [item["set"].get("elem", []) for item in json.loads(done.out)["nftables"] if "set" in item]
            return tuple(Addr4(a) for a in canonical([e for elems in found for e in elems if isinstance(e, str)]))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise output_failed() from None

    # ── старт и такт ─────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста: принятый список — в ядро, до первой команды агента."""
        held = self._desired.get(RESOURCE)
        if held is not None:
            self._apply(_addrs(held))

    def check(self) -> None:
        """Такт: ядро разошлось с принятым (таблицу снесли, набор правили руками) —
        вернуть. Под замком ресурса: команда агента, пришедшая посреди сверки,
        ждёт её конца, а не получает поверх своего списка прежний."""
        with self._desired.hold(RESOURCE) as free:
            if not free:
                return                           # ресурс у команды — сверка следующим кругом
            held = self._desired.get(RESOURCE)
            if held is None:
                return
            want = _addrs(held)
            if list(self.live()) != want:
                log.warning("блокировки в ядре разошлись с принятыми — возвращаю")
                self._apply(want)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _apply(self, addrs: Sequence[str]) -> None:
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=render(addrs).encode("ascii"))


def _addrs(held: Image) -> list[str]:
    """Адреса принятого образа; образ не той формы — пуст (следующая команда положит верный)."""
    try:
        return canonical([a for a in held.body if isinstance(a, str)])
    except (TypeError, ValueError):
        return []
