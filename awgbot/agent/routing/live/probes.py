"""probes.py — зонды слотов: тем путём, которым ходит трафик пользователей.

Меряем проходимость наружу (TCP с меткой ко всем целям разом, первый успех — ответ, две попытки), а не
возраст рукопожатия: тот говорит, поднят ли туннель, а не ходит ли через него трафик. Не прошли — где
чинить, уточняет рукопожатие линка: свежее — шлюз отвечает, а наружу нет (`path`), иначе — молчит.

Несущий трафик слот сначала судится уликами (вернувшийся через линк трафик пользователей сильнее зонда),
между зондами — свежестью рукопожатия; запасной — редким зондом со сдвигом (строго периодический коннект с
адреса шлюза — сигнатура) и свежестью рукопожатия между зондами. Запасные слоты порта `Spare` мерит резерв.
Все слоты — разом: зонды независимы.
"""
from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from typing import Callable, Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import PROBE_TRY_S, Verdict
from awgbot.agent.wire.live.evidence import EvidenceProbe
from awgbot.core.route.model import PROBE_TARGETS, ProbeTarget
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Port

log = logging.getLogger("awgbot.agent.routing")

STANDBY_TRY_S: Final = 2                 # с на попытку зонда запасного: он трафик не держит
HANDSHAKE_MAX_S: Final = 180             # свежесть рукопожатия линка (keepalive 25–35 с)
RETURN_BYTES: Final = 4096               # рост приёма за такт, который служебным трафиком не подделать
ATTEMPTS: Final = 2


def _age(c: Core, handshake: str | None) -> float | None:
    if not handshake:
        return None
    try:
        return max(0.0, c.clock.now().timestamp() - datetime.fromisoformat(handshake).timestamp())
    except ValueError:
        return None


def link_age(c: Core, cand: Cand) -> float | None:
    """Возраст рукопожатия линка слота, с; не узнать или его не было — `None`."""
    if cand.spare:
        return link_live_age(c, cand.link)
    try:
        return _age(c, c.slots.link_state(cand.slot).handshake)
    except (HostRefused, ApiError) as e:
        log.info("routing: рукопожатие линка %s не узнано: %s", cand.link, e)
        return None


def link_live_age(c: Core, link: str) -> float | None:
    """Возраст рукопожатия линка с одним пиром (линки запасных слотов) со слов ядра."""
    try:
        return _age(c, c.peers.link_live(IfName(link)).handshake)
    except (HostRefused, ApiError) as e:
        log.info("routing: рукопожатие линка %s не узнано: %s", link, e)
        return None


def tcp(c: Core, mark: int, timeout: int) -> tuple[bool, int | None]:
    targets = [ProbeTarget(host=t, port=Port(c.probe_port())) for t in c.probe_targets()]
    for i in range(0, len(targets), PROBE_TARGETS):
        try:
            got = c.host.probe(targets[i:i + PROBE_TARGETS], max(1, int(timeout)), int(mark))
        except HostRefused as e:
            log.warning("routing: зонд наружу не выполнен: %s", e)
            continue
        if got.ok:
            return True, got.ms
    return False, None


def probe(c: Core, mark: int, timeout: int, age: Callable[[], float | None]) -> tuple[Verdict, int | None]:
    """Зонд: вердикт и задержка (`None` — соединения не было); `age` — возраст рукопожатия линка."""
    for _ in range(ATTEMPTS):
        ok, ms = tcp(c, mark, timeout)
        if ok:
            return "ok", ms
    seen = age()
    return ("path" if seen is not None and seen <= HANDSHAKE_MAX_S else "down"), None


def slot_probe(c: Core, cand: Cand, *, active: bool) -> Verdict:
    """Слот шлюза: несущий — путём пользователей (метка доступа), запасной — через таблицу своего слота."""
    mark, timeout = (c.fwmark(), PROBE_TRY_S) if active else (cand.mark, STANDBY_TRY_S)
    return probe(c, mark, timeout, lambda: link_age(c, cand))[0]


def standby(c: Core, cand: Cand) -> Verdict:
    every = c.standby_minutes()
    now = c.monotonic()
    last, nxt = c.mem.standby_last, c.mem.standby_next
    if every <= 0 or cand.slot not in last or now >= nxt.get(cand.slot, 0.0):
        last[cand.slot] = slot_probe(c, cand, active=False)
        nxt[cand.slot] = now + c.spread(every * 60)
    # рукопожатие — всегда: пройденный зонд без свежего рукопожатия значит, что путь ушёл не через линк
    age = link_age(c, cand)
    if age is None or age > HANDSHAKE_MAX_S:
        return "down"
    got = last[cand.slot]
    return "ok" if got == "ok" else "path" if got == "path" else "down"


def carrying(c: Core, cand: Cand) -> Verdict:
    """Несущий трафик слот: улики по счётчикам линка (за вычетом канала конфигурации), затем зонд."""
    try:
        st = c.slots.link_state(cand.slot)
    except (HostRefused, ApiError) as e:                               # без счётчиков — зонд
        log.info("routing: счётчики линка слота %s не узнаны: %s", cand.slot, e)
        c.mem.evidence.pop(cand.slot, None)
        return slot_probe(c, cand, active=True)
    ep = c.mem.evidence.get(cand.slot)
    if ep is None:
        ep = c.mem.evidence[cand.slot] = EvidenceProbe[Verdict](c.spread, RETURN_BYTES)
    age = _age(c, st.handshake)
    fresh = age is not None and age <= HANDSHAKE_MAX_S
    result, src = ep.verdict(c.monotonic(), int(st.rx), int(st.tx), minus=lambda rx, tx: (rx, tx),
                             probe=lambda: slot_probe(c, cand, active=True), every=c.idle_seconds(),
                             on_traffic=lambda _prev: "ok", back_is_rx=True, fresh=fresh)
    if src == "cache" and not fresh:
        return "down"                     # кэш «в порядке» живёт, пока жив рукопожатие: молчащий шлюз проявится сам
    return result


def all_slots(c: Core, found: list[Cand], act: Cand | None) -> dict[int, Verdict]:
    def one(g: Cand) -> Verdict:
        is_active = act is not None and act.slot == g.slot
        if g.spare:
            return c.spare.get().verdict(g.slot, is_active)
        return carrying(c, g) if is_active else standby(c, g)
    if len(found) == 1:
        return {found[0].slot: one(found[0])}
    with ThreadPoolExecutor(max_workers=len(found)) as pool:
        futs: dict[int, Future[Verdict]] = {g.slot: pool.submit(one, g) for g in found}
        return {sid: f.result() for sid, f in futs.items()}


__all__ = ["HANDSHAKE_MAX_S", "STANDBY_TRY_S", "all_slots", "carrying", "link_age", "link_live_age", "probe",
           "slot_probe", "standby", "tcp"]
