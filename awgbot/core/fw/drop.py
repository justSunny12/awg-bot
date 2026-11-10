"""drop.py — блокировки устройств: набор адресов в своей таблице nftables.

Таблица `inet awg_bot_drop`: набор `blocked4` и одно правило — пакет с адреса
из набора на пересылке отбрасывается. Отдельная таблица, а не таблица
файервола хоста: ту пересобирают целиком и могут выключить, а блокировки
действуют всегда. Отказ в любой таблице окончателен, так что порядок таблиц
на исход не влияет; цепочка стоит раньше остальных, чтобы отброшенное не
считалось дальше.

Список ставится одной операцией ядра — таблица целиком либо новая, либо
прежняя: ни окна без блокировок, ни дублей, ни гонки «проверил — вставил».

Прежде блокировки были правилами iptables — по правилу `-s адрес/32 -j DROP`
в цепочке FORWARD. После обновления они ещё стоят в ядре до перезагрузки, и
адрес, разблокированный позже, остался бы закрыт таким правилом. Поэтому, как
только набор встал, прежние правила этой формы снимаются — после набора, не
до: окна без блокировок нет. Так же, как прежняя сверка, уборка считает
своим любое правило ровно этой формы.

Первый запуск после обновления: принятого списка ещё нет, а заблокированные
стоят прежними правилами. Они и есть исходный список — core принимает их
поколением 1 раньше любой команды. Иначе первая же команда с одним адресом
сняла бы уборкой правила всех остальных, и те ходили бы свободно, пока агент
не досверит свой список.

Пока прежние правила не прочитались, команды блокировок отказывают: без
исходного списка их исполнять нельзя. Но не вечно: iptables, который раз за
разом не отдаёт цепочку (таблица несовместима с оболочкой над nftables, нет
модуля ядра), не мог и поставить в неё правила — после нескольких отказов
подряд принимать считается нечего, об этом строка в журнале. Занятый замок
xtables (`busy`) в этот счёт не идёт: цепочка читается, просто не сейчас.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
from typing import Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired, Image
from awgbot.core.fw.model import DropImage
from awgbot.core.os import xtables
from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Applied

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "fw.drop"
FAMILY: Final = "inet"
TABLE: Final = "awg_bot_drop"
SET: Final = "blocked4"
APPLY_S: Final = timeouts.LOCAL_APPLY / 2       # программе — меньше класса операции: отказ успевает уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0
SWEEP_MAX: Final = 32                           # дублей одного прежнего правила больше не бывает
ADOPT_TRIES: Final = 5                          # столько раз подряд прежние правила могут не прочитаться

_LEGACY: Final = re.compile(r"-A FORWARD -s (\d{1,3}(?:\.\d{1,3}){3})/32 -j DROP")


def canonical(addrs: Sequence[str]) -> list[str]:
    """Список без повторов, по возрастанию адреса — один образ у одного набора."""
    return [str(a) for a in sorted({ipaddress.IPv4Address(a) for a in addrs})]


def render(addrs: Sequence[str]) -> str:
    """Текст для `nft -f -`: таблица целиком, одной операцией вместо прежней."""
    lines = [f"add table {FAMILY} {TABLE}",
             f"delete table {FAMILY} {TABLE}",
             f"table {FAMILY} {TABLE} {{",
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
        self._swept = False                      # прежние правила iptables в этой жизни процесса уже сняты
        self._standing = False                   # набор в ядре стоит: поставлен этим процессом или сверен тактом
        self._adopted = False                    # прежние правила приняты исходным списком (или принимать нечего)
        self._adopt_failed = 0                   # отказов чтения прежних правил подряд
        self._guard: Final = threading.Lock()
        self._sweeping: Final = threading.Lock()  # уборка прежних правил — свой замок: команды её не ждут

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        body = canonical(addrs)
        self._adopt()
        # уборка прежних правил iptables — не здесь: на хосте с сотнями блокировок это минуты,
        # а у команды класс «применение»; её ведут `settle` и такт
        return self._desired.put(RESOURCE, body, gen, lambda _held: self._apply(body))

    def get(self) -> DropImage:
        held = self._desired.get(RESOURCE)
        if held is None:
            return DropImage(0, ())
        return DropImage(held.gen, tuple(Addr4(a) for a in _addrs(held)))

    def live(self) -> tuple[Addr4, ...]:
        done = self._host.run(["nft", "-j", "list", "set", FAMILY, TABLE, SET], timeout=READ_S, ok=(0, 1))
        if done.code != 0:
            return ()                            # таблицы нет — в ядре не заблокирован никто
        try:
            found = [item["set"].get("elem", []) for item in json.loads(done.out)["nftables"] if "set" in item]
            return tuple(Addr4(a) for a in canonical([e for elems in found for e in elems if isinstance(e, str)]))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ApiError("failed", {"cmd": "nft", "why": "output"}) from None

    # ── старт и такт ─────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт core: принятый список — в ядро, до первой команды агента."""
        held = self._desired.get(RESOURCE)
        if held is None:
            self._adopt()                        # принятого нет: исходный список — прежние правила, если они стоят
        else:
            self._apply(_addrs(held))
        # уборка прежних правил iptables — не здесь: она идёт после открытия сокета (`settle`)

    def settle(self) -> None:
        """После открытия сокета: уборка прежних правил iptables. До сокета она
        не делается — на хосте с сотнями прежних блокировок это минуты, а бот
        ждёт core секунды; набор к этому моменту уже стоит, так что прежние
        правила ничего не решают."""
        if self._desired.get(RESOURCE) is not None:
            self._sweep()

    def check(self) -> None:
        """Такт: ядро разошлось с принятым (таблицу снесли, набор правили руками) —
        вернуть. Под замком ресурса: команда агента, пришедшая посреди сверки,
        ждёт её конца, а не получает поверх своего списка прежний."""
        self._adopt()                            # не удалось на старте — пробуем, пока не выйдет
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
            self._standing = True                # сверено или возвращено; отказ выше сюда не доходит
        self._sweep()                            # не доделана на старте (замок xtables был занят) — добираем

    # ── хост ─────────────────────────────────────────────────────────────────
    def _apply(self, addrs: Sequence[str]) -> None:
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=render(addrs).encode("ascii"))
        self._standing = True

    def _legacy(self) -> list[str]:
        """Адреса прежних правил iptables. Нет iptables на хосте — нет и правил."""
        try:
            rules = xtables.run(self._host, ["-S", "FORWARD"], timeout=READ_S).out
        except ApiError as e:
            if e.name == "unavailable":
                return []
            raise
        found = (_LEGACY.fullmatch(line.strip()) for line in rules.splitlines())   # правило целиком, а не начало:
        return list(dict.fromkeys(m.group(1) for m in found if m is not None))     # `-j DROP_LOG` — чужое

    def _adopt(self) -> None:
        """Принятого списка нет, а прежние правила стоят — принять их поколением 1.
        Раз за жизнь процесса; не прочитались правила — отказ, и следующая
        команда или такт пробуют снова: без исходного списка команды не идут.
        `ADOPT_TRIES` отказов подряд — принимать нечего."""
        if self._adopted:                        # до замка: принятое давно принято — команда никого не ждёт
            return
        with self._guard:
            if self._adopted:
                return
            if self._desired.get(RESOURCE) is None:
                try:
                    found = [a for a in self._legacy() if _is_addr(a)]
                except ApiError as e:
                    # замок xtables занят — цепочка читается, просто не сейчас: в счёт «принимать нечего»
                    # не идёт, иначе пять занятых замков подряд оставили бы исходный список пустым, а уборка
                    # потом сняла бы прежние правила
                    if e.name == "busy":
                        raise
                    self._adopt_failed += 1
                    if self._adopt_failed < ADOPT_TRIES:
                        raise
                    log.error("прежние правила блокировок iptables не читаются (%s %r) — считаю, что их нет",
                              e.name, e.data)
                    found = []
                self._adopt_failed = 0                   # цепочка прочиталась (или сдались): счёт — отказов подряд
                if found:
                    body = canonical(found)
                    self._desired.put(RESOURCE, body, 1, lambda _held: self._apply(body))
                    log.info("прежние блокировки iptables приняты исходным списком: %d", len(body))
            self._adopted = True

    def _sweep(self) -> None:
        """Снять прежние правила iptables — раз за жизнь процесса и только после
        того, как набор встал (`_standing`: старт мог его не поставить — тогда
        прежние правила единственное, что держит блокировки). Нет iptables на
        хосте — снимать нечего. Под своим замком и без ожидания: уборка уже идёт
        (старт) — такт её не дублирует."""
        if self._swept or not self._standing or not self._sweeping.acquire(blocking=False):
            return
        try:
            if self._swept:
                return
            try:
                for addr in self._legacy():
                    for _ in range(SWEEP_MAX):
                        gone = xtables.run(self._host, ["-D", "FORWARD", "-s", f"{addr}/32", "-j", "DROP"],
                                           timeout=READ_S, ok=(0, 1))
                        if gone.code != 0:
                            break
                    log.info("прежнее правило блокировки iptables снято: %s", addr)
            except ApiError as e:
                if e.name != "unavailable":
                    log.warning("прежние правила блокировок iptables не сняты: %s %r", e.name, e.data)
                    return                       # попробуем следующим тактом
            self._swept = True
        finally:
            self._sweeping.release()


def _is_addr(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True


def _addrs(held: Image) -> list[str]:
    """Адреса принятого образа; образ не той формы — пуст (следующая команда положит верный)."""
    try:
        return canonical([a for a in held.body if isinstance(a, str)])
    except (TypeError, ValueError):
        return []
