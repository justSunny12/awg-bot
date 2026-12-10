"""forward.py — разрешения пересылки подсетей пользователей в чужой цепочке `ip filter FORWARD`.

Запрет пересылки любой программы окончателен: при чужом запрете (ufw, docker, правила
администратора) своя таблица его не отменит — только разрешение в той же цепочке, выше запрета.
Хозяин этих строк один — служба хоста: вместе с таблицей защиты она ставит помеченные
`-s <подсеть> -m comment --comment awg-bot -j ACCEPT` и `-d <подсеть> …` каждой подсети
туннеля блоком в самом начале цепочки, выше любого чужого правила. Поэтому и явный запрет
администратора для пользователей VPN в этой цепочке не действует: ограничения пользователей
ведёт бот. Чужой запрет — политика DROP или безусловное правило DROP/REJECT в цепочке, прямо
или безусловным переходом в цепочку, где такое правило есть (один уровень, по форме правил, без
имён соседей: ufw в режиме reject отказывает именно так).

Читается вся таблица одной программой `iptables -t filter -S` — та форма таблицы (iptables-nft
или legacy), через которую пишут соседи. Запрета нет — новых строк нет, стоящие не трогаются:
посреди перезапуска чужого файервола политика на мгновение ACCEPT. Наши строки ниже чужих
переставляются наверх: снимаются спецификацией — не номером, номера между чтением и снятием
могли сдвинуться, — и вставляются в блок. Строки подсети, которой нет в таблице защиты,
снимаются при любом удачном чтении, с запретом и без. Программы нет — ничего; не прочиталось
(замок xtables, срок, отказ) — «не узнать»: цепочка не трогается, строка журнала одна на смену
исхода, а не на каждый такт; так же — отказ записи.

`ufw reload` чужих строк FORWARD не снимает (свои переходы ufw ставит один раз, политику
возвращает); строки снимают руки, полная перезапись таблицы соседом и перезагрузка — их
возвращает такт. Все помеченные строки этой формы снимает удаление установки, после
остановки службы хоста.
"""
from __future__ import annotations

import ipaddress
import logging
import shlex
from dataclasses import dataclass
from typing import Callable, Final, Iterable, Sequence

from awgbot.common import timeouts
from awgbot.core.os import xtables
from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

MARK: Final = "awg-bot"
READ_S: Final = timeouts.LOCAL_READ - 1.0
WRITE_S: Final = timeouts.LOCAL_READ - 1.0        # одна строка: ожидание замка xtables и запас
CHAIN: Final = "FORWARD"
_TABLE: Final = ("-t", "filter")
_DENY: Final = frozenset({"DROP", "REJECT"})

Key = tuple[str, str]                             # наша строка: (флаг, подсеть)


def rule(flag: str, net: str) -> list[str]:
    """Спецификация строки — её же печатает `iptables -S` и снимает удаление установки."""
    return [flag, net, "-m", "comment", "--comment", MARK, "-j", "ACCEPT"]


def nets4(items: Iterable[object]) -> list[str]:
    """Подсети IPv4 без повторов, в порядке спецификации; иное в аргументы iptables не идёт."""
    out: list[str] = []
    for item in items:
        try:
            net = ipaddress.IPv4Network(str(item), strict=False)
        except ValueError:
            continue
        if str(net) not in out:
            out.append(str(net))
    return out


class Blind(Exception):
    """Цепочку не прочитать: не «запрета нет» и не «строк нет»."""


@dataclass(frozen=True)
class Chain:
    """Прочитанная цепочка: есть ли чужой запрет и строки по порядку (наша — ключ, чужая — `None`)."""
    deny: bool
    rules: tuple[Key | None, ...]


def parse(text: str) -> Chain:
    """Вывод `iptables -t filter -S`: политика FORWARD, её строки и строки прочих цепочек
    (для переходов). Строку, которую не разобрать, цепочка всё равно считает — чужой."""
    policy: str | None = None
    chains: dict[str, list[list[str]]] = {}
    for line in text.splitlines():
        try:
            tok = shlex.split(line)
        except ValueError:
            tok = line.split()
        if len(tok) == 3 and tok[:2] == ["-P", CHAIN]:
            policy = tok[2].upper()
        elif len(tok) >= 2 and tok[0] == "-A":
            chains.setdefault(tok[1], []).append(tok[2:])
    forward = chains.get(CHAIN, [])
    deny = policy == "DROP" or any(_denies(spec, chains) for spec in forward)
    return Chain(deny, tuple(_ours(spec) for spec in forward))


def _target(spec: Sequence[str]) -> str | None:
    """Цель безусловного правила (`-j`/`-g`); с условием — `None`. Метка — не условие."""
    rest = list(spec)
    while len(rest) >= 4 and rest[:3] == ["-m", "comment", "--comment"]:
        rest = rest[4:]
    return rest[1] if len(rest) >= 2 and rest[0] in ("-j", "-g") else None


def _denies(spec: Sequence[str], chains: dict[str, list[list[str]]]) -> bool:
    target = _target(spec)
    if target is None:
        return False
    if target.upper() in _DENY:
        return True
    return any((_target(inner) or "").upper() in _DENY for inner in chains.get(target, []))


def _ours(spec: Sequence[str]) -> Key | None:
    if len(spec) != 8 or spec[0] not in ("-s", "-d") or list(spec[2:]) != rule("", "")[2:]:
        return None
    got = nets4([spec[1]])
    return (spec[0], got[0]) if got else None


def _top(rules: Sequence[Key | None]) -> int:
    """Длина нашего блока в начале цепочки."""
    n = 0
    while n < len(rules) and rules[n] is not None:
        n += 1
    return n


class _Left:
    """Срок команды по часам: программа запускается, только если до его конца остаётся не меньше
    её потолка (`n` подряд — не меньше суммы); `until=None` — без срока (старт, такт)."""

    def __init__(self, until: float | None, clock: Callable[[], float]) -> None:
        self._until = until
        self._clock = clock

    def fits(self, ceiling: float, n: int = 1) -> bool:
        return self._until is None or self._until - self._clock() >= ceiling * n


class ForwardPermits:
    def __init__(self, host: Host, clock: Callable[[], float]) -> None:
        self._host: Final = host
        self._clock: Final = clock
        self._blind = False                       # прошлое чтение — «не узнать»: строка журнала уже была
        self._refused = False                     # прошлая запись — отказ: строка журнала уже была

    def ensure(self, nets: Iterable[object], *, until: float | None = None) -> None:
        """Сверить наши строки цепочки с подсетями туннеля. `until` — конец срока команды по часам
        службы хоста: программы, чей потолок до него не укладывается, не запускаются — их работу
        доделает такт."""
        want = nets4(nets)
        left = _Left(until, self._clock)
        if not want or not left.fits(READ_S):
            return
        try:
            chain = self._read()
        except Blind as e:
            if not self._blind:
                log.warning("файервол хоста: чужая цепочка FORWARD не прочитана (%s) — разрешения "
                            "пользователей в ней не сверены", e)
            self._blind = True
            return
        if self._blind:
            log.info("файервол хоста: чужая цепочка FORWARD снова читается")
        self._blind = False
        if chain is not None:
            self._settle(chain, want, left)

    def _settle(self, chain: Chain, want: list[str], left: _Left) -> None:
        rules = list(chain.rules)                 # модель цепочки: правится вместе с ядром
        for key in dict.fromkeys(k for k in rules if k is not None and k[1] not in want):
            while key in rules:
                if not self._write(["-D", CHAIN, *rule(*key)], left):
                    return
                rules.remove(key)                 # `-D` спецификацией снимает первое совпадение
            log.info("файервол хоста: разрешение пересылки %s %s снято — подсети нет в таблице защиты", *key)
        if not chain.deny:
            return
        for key in [(flag, net) for net in want for flag in ("-s", "-d")]:
            moved = key in rules[_top(rules):]
            if moved:
                # все копии прочь (одна могла стоять и в блоке: `-D` снял бы её первой), затем одна — в блок
                if not left.fits(WRITE_S, rules.count(key) + 1):
                    return
                while key in rules:
                    if not self._write(["-D", CHAIN, *rule(*key)], left):
                        return
                    rules.remove(key)
            elif key in rules:
                continue
            at = _top(rules)
            if not self._write(["-I", CHAIN, str(at + 1), *rule(*key)], left):
                return
            rules.insert(at, key)
            log.info("файервол хоста: чужой запрет пересылки — разрешение %s %s %s", *key,
                     "переставлено в начало цепочки FORWARD" if moved else "поставлено")

    def _write(self, args: list[str], left: _Left) -> bool:
        if not left.fits(WRITE_S):
            return False
        try:
            xtables.run(self._host, [*_TABLE, *args], timeout=WRITE_S)
        except ApiError as e:
            if not self._refused:
                log.warning("файервол хоста: чужая цепочка FORWARD не изменена (%s %s %s): %s — "
                            "повторит такт", args[0], args[-8], args[-7], e)
            self._refused = True
            return False
        if self._refused:
            log.info("файервол хоста: чужая цепочка FORWARD снова меняется")
        self._refused = False
        return True

    def _read(self) -> Chain | None:
        """Вся таблица `filter`; `None` — программы нет (нет и чужой цепочки)."""
        try:
            done = xtables.run(self._host, [*_TABLE, "-S"], timeout=READ_S, ok=range(256))
        except ApiError as e:
            if e.name == "unavailable":
                return None
            raise Blind(e.name) from None
        if done.code != 0:
            raise Blind(f"код {done.code}")
        return parse(done.out)


__all__ = ["CHAIN", "MARK", "READ_S", "WRITE_S", "Blind", "Chain", "ForwardPermits", "nets4", "parse", "rule"]
