"""_poll.py — такт опроса: дамп пиров → дельты с обработкой отката счётчика и
перезагрузки хоста → месяц и период, отметки связи, онлайн, трафик через шлюзы."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.traffic import _rf
from awgbot.agent.traffic.model import PollReport
from awgbot.agent.traffic.store import Store
from awgbot.agent.access.model import DeviceId

if TYPE_CHECKING:
    from awgbot.agent.traffic.ops import Peer, Ports, RfState

# Опрос зовут такт, кнопка «🔄», передача резерву и гость — из разных потоков.
# Дамп и сравнение с базой — под одним замком: иначе дамп, снятый раньше, мог
# записаться после более позднего, дельта выходила отрицательной и принималась
# за перезапуск awg — весь счётчик интерфейса уходил в месяц. Замок — уровня
# модуля, не экземпляра: два собранных агента над одной базой не опрашивают
# одновременно.
_POLL_LOCK: Final = threading.Lock()

# Номер загрузки хоста, при котором сняты базы дельт. Перезагрузка обнуляет
# счётчики пиров: базы прежней загрузки читаются как нулевые — иначе счётчик,
# успевший до первого опроса перерасти прежнюю базу, дал бы «новое − база», и
# объём терялся бы на её величину.
BOOT: Final = "traffic_boot_id"


def poll(store: Store, ports: "Ports", clock: Clock) -> PollReport:
    """Второй вызывающий ждёт конца первого и снимает свой дамп уже после его записи."""
    with _POLL_LOCK:
        return _locked(store, ports, clock)


def on_air(handshake: int | None, at: float, limit: int) -> bool:
    """Правило «на связи» — одно на счётчик такта, перечень и поле устройства:
    рукопожатие (unix) не старше порога `limit` секунд на момент `at`, ровно порог —
    ещё на связи; рукопожатия нет или оно из будущего — не на связи."""
    return bool(handshake) and 0 <= at - int(handshake or 0) <= limit


def _online(peers: "dict[str, Peer]", at: float, limit: int) -> int:
    """Устройств на связи; зонды кворума — не устройства."""
    return sum(1 for p in peers.values() if on_air(p.last_handshake, at, limit) and not p.probe)


def _locked(store: Store, ports: "Ports", clock: Clock) -> PollReport:
    """Вся запись — одна транзакция: упади процесс между накоплением и записью
    баз дельт, при раздельных коммитах дельта посчиталась бы дважды; и один
    fsync вместо нескольких на устройство.

    Опрашиваются все задействованные интерфейсы: счётчики и рукопожатия живут в
    ядре по интерфейсам, и во время переезда опрос одного не увидел бы пиров
    другого. Нечитаемый интерфейс пропущен — его пиры ждут следующего такта."""
    migrating = ports.migration.running()
    peers = {p.public_key: p for p in ports.host.peers()}
    # учёт через шлюзы: чтение таблицы — вне транзакции, накопление — внутри той же
    links = ports.links.rf_links()
    rf_state: RfState | None = None
    rf_err = ""
    if links:
        rf_state, rf_err = ports.host.rf_read()
    conf = ports.conf()
    boot = ports.host.boot_id()
    polled_at = clock.now()
    online = _online(peers, polled_at.timestamp(), conf.online_seconds)
    first_seen: list[DeviceId] = []
    with store.tx():
        if store.state_get("online_count") != str(online):
            store.state_put("online_count", str(online))
        # момент опроса: «онлайн» в списках и карточках считается на него, а не на
        # «сейчас» — иначе цифра в панели и список по ссылке расходятся на возраст опроса
        store.state_put("online_polled_at", str(int(polled_at.timestamp())))
        # строку базы переписываем только при изменении счётчиков: устройство не на
        # связи не должно давать записи каждые пять минут
        samples = store.samples()
        deltas: list[tuple[int, int, int]] = []
        bases: list[tuple[int, int, int]] = []
        # номер не прочитан или ещё не записан (первый опрос) — не перезагрузка:
        # обнулить базы вслепую значило бы посчитать весь счётчик ещё раз
        prev_boot = store.state_get(BOOT) or ""
        stale = set(samples) if boot and prev_boot and prev_boot != boot else set()
        if stale:
            samples = {d: (0, 0) for d in samples}
        seen: list[tuple[str, int, int]] = []           # отметки связи по порядку: (вид, устройство, unix)
        for dev in ports.devices.all():
            p = peers.get(dev.public_key)
            if p is None:
                continue                                 # состав пиров — забота сверки
            sample = samples.get(dev.device)
            if sample is None:
                bases.append((dev.device, p.rx, p.tx))   # первая база
            else:
                drx, dtx = p.rx - sample[0], p.tx - sample[1]
                if drx < 0:                              # счётчик упал (перезапуск awg)
                    drx = p.rx
                if dtx < 0:
                    dtx = p.tx
                if drx or dtx:
                    deltas.append((dev.device, drx, dtx))
                    bases.append((dev.device, p.rx, p.tx))
                    stale.discard(dev.device)
            if p.last_handshake and p.last_handshake != dev.last_handshake:
                # первое рукопожатие в окне переезда — за него тянет жребий и
                # частый такт переезда: поздравить должен один
                kind = "first" if not dev.last_handshake and migrating else "put"
                seen.append((kind, dev.device, p.last_handshake))
        _handshakes(ports, seen, first_seen)
        # база прежней загрузки, которую этот опрос не переписал (пир не прочитан,
        # счётчики нулевые), — нулём: следующий опрос не сравнит с ней новый счётчик
        bases.extend((d, 0, 0) for d in sorted(stale))
        store.add(deltas)
        store.samples_put(bases, clock.moment(polled_at))
        if boot and boot != prev_boot:
            store.state_put(BOOT, boot)
        if links and rf_state is not None:
            _rf.accumulate(store, ports, rf_state, clock.moment())
    if links:
        # состав счётчиков — после коммита: сначала снять показания, потом снимать
        # счётчики ушедших устройств. Чтение отказало — состав не известен, писать
        # вслепую поверх живой таблицы нельзя
        if not rf_err:
            rf_err = ports.host.rf_sync(rf_state, links, ports.devices.rf_devices(), ports.links.pair_peer4())
        _rf.note_error(store, rf_err)
    else:
        _rf.note_error(store, "")                        # шлюзов нет — и учёта нет, прежняя ошибка не висит
    return PollReport(online=online, first_seen=first_seen)


def _handshakes(ports: "Ports", seen: list[tuple[str, int, int]], first_seen: list[DeviceId]) -> None:
    """Отметки связи — в порядке устройств; подряд идущие обычные — одной пачкой."""
    run: list[tuple[int, int]] = []
    for kind, device, value in seen:
        if kind == "put":
            run.append((device, value))
            continue
        if run:
            ports.devices.handshakes_put(run)
            run = []
        if ports.migration.first_handshake(device, value):
            first_seen.append(device)
    if run:
        ports.devices.handshakes_put(run)
