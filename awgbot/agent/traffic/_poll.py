"""_poll.py — такт опроса: пиры интерфейсов → дельты с откатом счётчика, перезагрузкой хоста и сменой
ключа пира → месяц и период, отметки связи, опорный момент «на связи», трафик через шлюзы.

Чтения хоста (пиры, таблица учёта, загрузка) — до транзакции, вся запись — одна транзакция: упади
процесс между накоплением и записью баз дельт, при раздельных коммитах дельта посчиталась бы дважды; и
один fsync вместо нескольких на устройство. Состав таблицы учёта — после коммита: сначала снять
показания, потом снимать счётчики ушедших устройств.
"""
from __future__ import annotations

import logging
import threading
from typing import Final, Sequence

from awgbot.agent.devices.model import Wire
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Live as Peer
from awgbot.agent.traffic import _rf, _time
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import ONLINE_AFTER, RfFault
from awgbot.core.fw.model import AcctImage
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Net4, sys_text

log = logging.getLogger("awgbot.agent.traffic")

# Чтение пиров и сравнение с базой — под одним замком: иначе показания, снятые раньше, могли записаться после более поздних, дельта
# выходила отрицательной и принималась за перезапуск — весь счётчик уходил в месяц. Замок — уровня
# модуля, не экземпляра: два собранных агента над одной базой не опрашивают одновременно.
_POLL_LOCK: Final = threading.Lock()

# Номер загрузки хоста, при котором сняты базы дельт. Перезагрузка обнуляет счётчики пиров: базы
# прежней загрузки читаются как нулевые — иначе счётчик, успевший до первого опроса перерасти прежнюю
# базу, дал бы «новое − база», и объём терялся бы на её величину.
BOOT: Final = "traffic_boot_id"
POLLED_AT: Final = "online_polled_at"
# Опрос моложе этого — внеочередной не опрашивает: экран, который зовёт его перед каждым чтением (листание
# страниц плана), не гоняет опрос по кругу
FRESH_S: Final = 10


def on_air(handshake: int | None, at: float, limit: int) -> bool:
    """Правило «на связи» — одно на перечень, счётчик главной и поле устройства: рукопожатие (unix)
    не старше порога `limit` секунд на момент `at`, ровно порог — ещё на связи; рукопожатия нет или
    оно из будущего — не на связи."""
    return bool(handshake) and 0 <= at - int(handshake or 0) <= limit


def reference(ctx: Ctx) -> float:
    """Опорный момент «на связи» (unix): момент последнего опроса; опрос старше порога, его не было
    или он из будущего — «сейчас». Рукопожатия в базе свежее опроса не бывают, и сравнение с часами
    гасило бы тех, кто был на связи в момент опроса, с каждой минутой после него — счётчик главной и
    перечень по ссылке расходились бы."""
    limit = int(ctx.conf.get(ONLINE_AFTER))
    now = ctx.clock.now().timestamp()
    raw = ctx.store.state(POLLED_AT) or ""
    return float(raw) if raw.isdigit() and 0 <= now - int(raw) <= limit else now


def _read(ctx: Ctx) -> dict[str, Peer]:
    """Пиры всех интерфейсов устройств по открытому ключу. Интерфейс, который не прочитался, пропущен:
    его пиры ждут следующего такта. Прежний основной после финала переезда не опрашивается: не интерфейс
    сервера, а хвост к уборке (служба хоста о нём не спрашивается); перечень имён и подсеть не читает."""
    peers: dict[str, Peer] = {}
    for name in ctx.peers.iface_names():
        try:
            shown = ctx.peers.show(IfName(name))
        except (HostRefused, ApiError) as e:
            log.warning("опрос трафика: интерфейс %s не прочитан: %s", name, e)
            continue
        for p in shown:
            peers[str(p.pub)] = p
    return peers


def _boot(ctx: Ctx) -> str:
    """Номер загрузки хоста; не прочитан — пусто (не перезагрузка)."""
    try:
        return str(ctx.health.boot().id)
    except (HostRefused, ApiError) as e:
        log.warning("опрос трафика: загрузка хоста не прочитана: %s", e)
        return ""


def poll(ctx: Ctx) -> None:
    """Второй вызывающий ждёт конца первого и снимает свои показания уже после его записи."""
    with _POLL_LOCK:
        _locked(ctx)


def poll_fresh(ctx: Ctx) -> bool:
    """Внеочередной опрос: последний опрос моложе `FRESH_S` — ничего (`False`), иначе опрос. Порог сверяется под
    замком: вызов, ждавший конца такта, видит уже его отметку и второй раз не опрашивает."""
    with _POLL_LOCK:
        raw = ctx.store.state(POLLED_AT) or ""
        if raw.isdigit() and 0 <= ctx.clock.now().timestamp() - int(raw) < FRESH_S:
            return False
        _locked(ctx)
        return True


def _locked(ctx: Ctx) -> None:
    peers = _read(ctx)
    wire = ctx.devices.wire()
    links_port = ctx.links.get()
    links = list(links_port.rf_links())
    image: AcctImage | None = None
    fault: RfFault | None = None
    if links:
        try:
            image = ctx.host.acct_get()
        except HostRefused as e:
            fault = _rf.fault_of("read", e.refusal)
    boot = _boot(ctx)
    polled = ctx.clock.now()
    at = polled.timestamp()
    stamp = ctx.clock.moment(polled)
    with ctx.store.tx(counters=True):
        ctx.store.state_put(POLLED_AT, str(int(at)))
        _counters(ctx, peers, wire, boot, stamp)
        if links and image is not None and boot:
            # загрузка хоста не прочитана — поколение таблицы не назвать: такт учёта через шлюзы пропускается
            # целиком (базы и поколение не переписываются), иначе всё показание счётчиков легло бы в месяц
            _rf.accumulate(ctx.store, image, boot, _rf.counted(wire), stamp)
    if links:
        # чтение отказало — состав не известен: писать вслепую поверх живой таблицы нельзя
        if fault is None:
            fault = _apply(ctx, list(links_port.subnets()), links, wire)
        _rf.note(ctx.store, fault)
    else:
        _rf.note(ctx.store, None)                        # шлюзов нет — и учёта нет, прежний отказ не висит


def _hs(ctx: Ctx, p: Peer) -> int | None:
    return _time.unix(ctx.clock, p.handshake) if p.handshake else None


def _counters(ctx: Ctx, peers: dict[str, Peer], wire: Sequence[Wire], boot: str, stamp: str) -> None:
    """Дельты пиров и отметки связи."""
    store = ctx.store
    samples = store.samples()
    held = store.counters(int(w.device) for w in wire)
    # номер не прочитан или ещё не записан (первый опрос) — не перезагрузка: обнулить базы вслепую
    # значило бы посчитать весь счётчик ещё раз
    prev_boot = store.state(BOOT) or ""
    stale = set(samples) if boot and prev_boot and prev_boot != boot else set()
    deltas: list[tuple[int, int, int]] = []
    bases: list[tuple[int, int, int, str]] = []
    seen: list[tuple[int, int]] = []
    for w in wire:
        dev, key = int(w.device), str(w.public_key)
        p = peers.get(key)
        if p is None:
            continue                                     # состав пиров — забота сверки
        rx, tx = int(p.rx), int(p.tx)
        drx = dtx = 0
        sample = samples.get(dev)
        if sample is None:
            bases.append((dev, rx, tx, key))             # первая база
        else:
            # база прежней загрузки — нулём; база другого ключа (новый пир после перевыпуска ключей) —
            # тоже: всё текущее значение — прирост. Ключ базы не известен — база как есть
            zero = dev in stale or (sample.public_key != "" and sample.public_key != key)
            brx, btx = (0, 0) if zero else (sample.rx, sample.tx)
            drx, dtx = rx - brx, tx - btx
            if drx < 0:                                  # счётчик упал (перезапуск службы AWG)
                drx = rx
            if dtx < 0:
                dtx = tx
            # строку базы переписываем только при изменении счётчиков: устройство не на связи не
            # должно давать записи каждый такт
            if drx or dtx:
                deltas.append((dev, drx, dtx))
                bases.append((dev, rx, tx, key))
                stale.discard(dev)
        hs = _hs(ctx, p)
        had = held.get(dev)
        fresh = hs if hs and hs != (had.handshake if had is not None else None) else None
        if fresh is not None:
            seen.append((dev, fresh))
    # база прежней загрузки, которую этот опрос не переписал (пир не прочитан, счётчики нулевые), —
    # нулём: следующий опрос не сравнит с ней новый счётчик
    bases.extend((d, 0, 0, samples[d].public_key) for d in sorted(stale))
    store.add(deltas)
    store.handshakes_put(seen)
    store.samples_put(bases, stamp)
    if boot and boot != prev_boot:
        store.state_put(BOOT, boot)


def _apply(ctx: Ctx, subnets: list[Net4], links: list[IfName], wire: Sequence[Wire]) -> RfFault | None:
    """Состав таблицы учёта; отказ — код `apply`."""
    try:
        members = _rf.members(wire)
    except ValueError as e:
        return _rf.fault_of("apply", detail=sys_text(e))
    try:
        ctx.host.acct_put(tuple(links), _rf.subnets(subnets), members)
    except HostRefused as e:
        return _rf.fault_of("apply", e.refusal)
    return None


__all__ = ["BOOT", "FRESH_S", "POLLED_AT", "on_air", "poll", "poll_fresh", "reference"]
