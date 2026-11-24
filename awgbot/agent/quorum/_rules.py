"""_rules.py — связка цифр времени кворума и правило зондов блока 169.254.88.0/24 на интерфейсе пользователей.

Связка держит главное свойство «лидер останавливается раньше, чем кандидат начинает»: нарушена — кворум линии не
включается. Доли от интервалов считаются в целых секундах с округлением вверх, а нужное целое в отказе — наименьшее,
при котором правило уже не нарушено.

Зонд — пир, у которого все значения `AllowedIPs` лежат в блоке: пир с адресом блока и ещё чем-то (адрес
пользователей, `0.0.0.0/0`) — чужой. Подсеть пользователей, пересекающая блок (экзотический префикс `169.254.88`),
правило выключает целиком: устройства там — настоящие. Подсети пользователей интерфейса — его адреса вне блока;
если все в блоке — это и есть подсеть пользователей (правило тогда не действует).
"""
from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Sequence

from awgbot.agent.wire.quorum.addrs import PROBE_NET, in_block, is_probe

if TYPE_CHECKING:
    from awgbot.agent.quorum.model import Timing, TimingFault


def fault(t: "Timing") -> "TimingFault | None":
    """Первое нарушенное правило связки или `None`."""
    from awgbot.agent.quorum.model import TimingFault
    # лидер огорожен раньше самого раннего решения кандидата: его «да» живут окно, срок лишения идёт следом, срок
    # исполняет в худшем случае такт; запас — на путь пробы и оборот слов
    need_up = t.yes_window_s + t.down_s + t.tick_s + 7
    if t.up_s < need_up:
        return TimingFault("up", "up_seconds", t.up_s, need_up)
    # «да» узла доживает до следующей плановой пробы: самый длинный интервал, ответ, запас
    need_w = _spread_top(t.probe_s) + t.reply_s + 3
    if t.yes_window_s < need_w:
        return TimingFault("yes_window", "yes_window_seconds", t.yes_window_s, need_w)
    # один потерянный круг опроса не рвёт окно узла: два самых длинных круга и ответ
    need_vote = 2 * _spread_top(t.ask_repeat_s) + t.reply_s
    if t.vote_s < need_vote:
        return TimingFault("vote", "vote_seconds", t.vote_s, need_vote)
    # обязательство покрывает годность голоса и срок подтверждения: пока кандидат вправе решить по этому «нет»,
    # лидеру «вижу» не уходит
    need_pledge = t.vote_s + t.confirm_s + 5
    if t.pledge_s < need_pledge:
        return TimingFault("pledge", "pledge_seconds", t.pledge_s, need_pledge)
    if t.tie_s <= t.up_s:
        return TimingFault("tie", "tie_seconds", t.tie_s, t.up_s + 1)
    if t.probe_s < 5:
        return TimingFault("probe_port", "probe_seconds", t.probe_s, 5)
    if t.port <= 0 or t.port > 65535:
        return TimingFault("probe_port", "port", t.port, 1 if t.port <= 0 else 65535)
    for key, v in (("down_seconds", t.down_s), ("unfence_seconds", t.unfence_s), ("pause_seconds", t.pause_s),
                   ("tie_clear_seconds", t.tie_clear_s)):
        if v < t.tick_s:
            return TimingFault("below_tick", key, v, t.tick_s)
    return None


def _spread_top(seconds: int) -> int:
    """⌈1,4·x⌉ — верх разброса ± 40 %; в целых: 1.4 * 15 в плавающей точке — 21.000…04."""
    return (14 * int(seconds) + 9) // 10


def _value(v: str) -> str:
    """Значение конфига без комментария в конце строки (`… # кворум`) и пробелов."""
    return str(v or "").split("#", 1)[0].strip()


def user_nets(addrs: Sequence[str]) -> list[str]:
    """Адреса интерфейса вне блока; все в блоке — все (это и есть подсеть пользователей)."""
    vals = [_value(a) for a in addrs if _value(a)]
    out = [a for a in vals if not is_probe(a)]
    return out or vals


def overlaps(cidrs: Sequence[str]) -> bool:
    """Подсеть пользователей (любая) пересекает блок зондов."""
    for c in cidrs:
        try:
            net = ipaddress.ip_interface(_value(c)).network
        except ValueError:
            continue
        if net.version == 4 and net.overlaps(PROBE_NET):
            return True
    return False


def rule_on(addrs: Sequence[str]) -> bool:
    return not overlaps(user_nets(addrs))


def probe_peer(addrs: Sequence[str], allowed: Sequence[str]) -> bool:
    return in_block(list(allowed)) and rule_on(addrs)


def first_user_net(addrs: Sequence[str]) -> str | None:
    """Сеть первого адреса вне блока строкой CIDR; такого нет или не разобрать — `None`."""
    for a in addrs:
        if is_probe(a):
            continue
        try:
            return str(ipaddress.IPv4Interface(_value(a)).network)
        except ValueError:
            continue
    return None


__all__ = ["fault", "first_user_net", "overlaps", "probe_peer", "rule_on", "user_nets"]
