"""legacy.py — прежняя обвязка транзита: что из неё взять и как её снять.

До этой таблицы транзит держался на ipset и iptables: наборы `vpn_u<N>` и
`rt_src_u<N>`, цепочка `AWGBOT_RT` в mangle с переходами из PREROUTING,
правила TCPMSS в mangle FORWARD. После обновления всё это ещё стоит в ядре.

Взять нужно одно — наученное: состав прежних наборов назначений. Резолвер
вернул бы его не сразу (из своего кэша он в набор не пишет), и транзит на
это время «остыл» бы. Прежде набор назначений был у каждого профиля свой и
вмещал общий список вместе с личным; теперь общий список учится в один
общий набор, а у профиля остаётся только личное. Поэтому наученное делится:
адреса, что есть во всех прежних наборах, — это общий список, они достаются
набору, у которого прежнего тёзки нет; остаток прежнего набора — личное
своего профиля, оно достаётся одноимённому набору.

Снять — всё остальное, но только когда маркировка уже встала в новой
таблице: два набора правил ставят одну и ту же метку, так что работать
одновременно им не вредно, а окна без маркировки при таком порядке нет.
Чужие правила иной формы не трогаются.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Callable, Collection, Final, Sequence

from awgbot.core.os import xtables
from awgbot.core.os.host import Done, Host
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

CHAIN: Final = "AWGBOT_RT"
PROBE_SET: Final = "awgbot_rt_probe"
MAX_DUPES: Final = 32                             # дублей одного прежнего правила больше не бывает
_HOOK: Final = re.compile(rf"-A PREROUTING -s (\S+) -j {CHAIN}")
_OLD_DST: Final = re.compile(r"vpn_u[0-9]{1,10}")
_OLD_ANY: Final = re.compile(rf"(?:vpn_u|rt_src_u)[0-9]{{1,10}}(?:_tmp)?|{PROBE_SET}")
_CLAMP: Final = ("-p", "tcp", "--tcp-flags", "SYN,RST", "SYN", "-j", "TCPMSS", "--clamp-mss-to-pmtu")


def learned(old: dict[str, list[str]], names: Sequence[str]) -> dict[str, list[str]]:
    """Что из наученного прежними наборами (`old_sets`) достаётся наборам
    `names`: одноимённому — его прежний состав без общего для всех; набору без
    прежнего тёзки — общее для всех прежних наборов назначений.

    Общее можно назвать общим, только прочитав ВСЕ прежние наборы. Если хоть
    один не прочитался (`old_sets` отдаёт под ключом `""` пустой список), общего
    нет: иначе личный список единственного прочитанного профиля ушёл бы в общий
    набор и метился бы у всех, а адреса в наборе без срока лежат до
    перезагрузки. Тогда одноимённые наборы получают свой прежний состав
    целиком, а общий набор научит резолвер."""
    sets = {k: v for k, v in old.items() if k}
    if not sets:
        return {}
    common = set.intersection(*(set(v) for v in sets.values())) if "" not in old else set()
    out: dict[str, list[str]] = {}
    for name in names:
        addrs = sorted(set(sets[name]) - common) if name in sets else sorted(common)
        if addrs:
            out[name] = addrs
    return out


OLD_SETS_RESERVE_S: Final = 5.0                   # столько срока команды чтение прежних наборов оставляет постановке


def old_sets(host: Host, timeout: float, left: Callable[[], float] | None = None) -> dict[str, list[str]]:
    """Прежние наборы назначений (`vpn_u<N>`) с адресами — только отдельные
    адреса IPv4. Нет программы или наборов — пусто. Набор не прочитался —
    строка в журнал и отметка: ключ `""` с пустым списком («прочитаны не все»).
    `left` — остаток срока команды, с: кончается — остальные наборы не
    читаются, отметка та же."""
    try:
        listed = host.run(["ipset", "list", "-n"], timeout=timeout, ok=range(256))
    except ApiError as e:
        if e.name == "unavailable":
            return {}
        raise
    if listed.code != 0:
        return {}
    out: dict[str, list[str]] = {}
    for name in listed.out.split():
        if _OLD_DST.fullmatch(name) is None:
            continue
        if left is not None and left() < timeout + OLD_SETS_RESERVE_S:
            out[""] = []
            log.warning("прежние наборы транзита прочитаны не все (срок команды) — общий набор научит резолвер")
            break
        done = host.run(["ipset", "save", name], timeout=timeout, ok=range(256))
        if done.code != 0:
            out[""] = []
            log.warning("прежний набор транзита %s не прочитан (код %d) — наученное им не перенесено, "
                        "общий набор научит резолвер", name, done.code)
            continue
        out[name] = [a for a in (_member(line, name) for line in done.out.splitlines()) if a is not None]
    return out


def _member(line: str, name: str) -> str | None:
    parts = line.split()
    if len(parts) < 3 or parts[0] != "add" or parts[1] != name:
        return None
    text = parts[2][:-3] if parts[2].endswith("/32") else parts[2]
    try:
        return str(ipaddress.IPv4Address(text))
    except ValueError:
        return None                               # подсеть или не адрес — в набор адресов не годится


def unhook(host: Host, timeout: float, left: Callable[[], float] | None = None) -> None:
    """Снять только прежние переходы в `AWGBOT_RT`: прежняя маркировка перестаёт
    действовать, наборы и цепочка остаются (их уберёт `sweep`). Нет iptables —
    снимать нечего. `left` — остаток срока команды, с: кончился — отказ
    `failed{why: timeout}`, недоснятое доберёт следующий вызов."""
    if left is not None and left() < timeout:
        raise ApiError("failed", {"cmd": "iptables", "why": "timeout"})     # на чтение цепочки срока уже нет
    try:
        hooks = _ipt(host, ["-S", "PREROUTING"], timeout, ok=(0, 1)).out
    except ApiError as e:
        if e.name == "unavailable":
            return
        raise
    for subnet in dict.fromkeys(_HOOK.findall(hooks)):
        _delete(host, ["PREROUTING", "-s", subnet, "-j", CHAIN], timeout, left)
        log.info("прежний переход в маркировку iptables снят: %s", subnet)


def sweep(host: Host, clamps: Sequence[str], timeout: float) -> None:
    """Снять прежнюю обвязку: переходы в `AWGBOT_RT`, саму цепочку, правила
    TCPMSS на линках из `clamps`, прежние наборы ipset транзита. Нет
    iptables — правил нет; нет ipset — наборов нет."""
    try:
        hooks = _ipt(host, ["-S", "PREROUTING"], timeout, ok=(0, 1)).out
    except ApiError as e:
        if e.name != "unavailable":
            raise
        hooks = None
    if hooks is not None:
        for subnet in dict.fromkeys(_HOOK.findall(hooks)):
            _delete(host, ["PREROUTING", "-s", subnet, "-j", CHAIN], timeout)
            log.info("прежний переход в маркировку iptables снят: %s", subnet)
        _ipt(host, ["-F", CHAIN], timeout)
        _ipt(host, ["-X", CHAIN], timeout)
        for link in clamps:
            _delete(host, ["FORWARD", "-o", link, *_CLAMP], timeout)
    drop_sets(host, timeout)


def drop_sets(host: Host, timeout: float) -> None:
    """Прежние наборы ipset транзита — прочь: `vpn_u<N>`, `rt_src_u<N>`, их
    временные двойники и пробный набор самопроверки. Чужие наборы не трогаются."""
    try:
        listed = host.run(["ipset", "list", "-n"], timeout=timeout, ok=range(256))
    except ApiError as e:
        if e.name == "unavailable":
            return
        raise
    for name in listed.out.split() if listed.code == 0 else ():
        if _OLD_ANY.fullmatch(name) is not None:
            host.run(["ipset", "destroy", name], timeout=timeout, ok=range(256))


def _ipt(host: Host, args: list[str], timeout: float, ok: Collection[int] = range(256)) -> Done:
    """`iptables` по таблице mangle. Занятый замок xtables — отказ `busy`, а не код,
    который здесь читается как «правила нет»: уборка, не снявшая правило из-за замка,
    не должна считаться сделанной — её повторит следующее включение или такт."""
    return xtables.run(host, ["-t", "mangle", *args], timeout=timeout, ok=ok)


def _delete(host: Host, spec: list[str], timeout: float, left: Callable[[], float] | None = None) -> None:
    for _ in range(MAX_DUPES):
        if left is not None and left() < timeout:
            raise ApiError("failed", {"cmd": "iptables", "why": "timeout"})
        if _ipt(host, ["-D", *spec], timeout).code != 0:
            return
