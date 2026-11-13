"""_watch.py — поздравление пользователю, тик первых хендшейков, готовность когорты.

Модуль отвечает фактами: кому сказать «переехал» (`Greeting`) и готовность, о
которой пора доложить администратору; о каждом факте он же выпускает событие
очереди (слова — шаблоны интерфейса). Адресат поздравления — участник того, у
кого конфиг на руках; кому прежде не писали, тому не пишут и теперь.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.enums import FriendStatus
from awgbot.agent.kernel.events import To
from awgbot.agent.migration._common import READY_ANNOUNCED, Greeting, MigrationProgress, log
from awgbot.agent.migration._ports import HostError
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration


def greeting(m: Migration, dev: Any) -> Optional[Greeting]:
    """Кому сказать «всё получилось» по устройству, если это уместно.

    Зовётся РОВНО в момент, когда у двойника впервые появился хендшейк —
    из тика переезда или из опроса трафика, смотря кто увидел раньше.
    Отдельного хранилища отметок для этого не нужно: переход «было пусто →
    стало значение» случается по определению один раз, и право объявить его
    своим разыгрывается атомарно (claim_first_handshake).

    Адресат — тот, у кого конфиг НА РУКАХ: для расшаренного устройства это
    друг, а не владелец. Владелец его отдал, в приложении оно у друга, и
    просьба удалить старый профиль осмысленна только для него.

    Громким не помечаем — в тихие часы уйдёт беззвучно, как и всё, что не
    требует немедленной реакции.
    """
    if dev.twin_of is None or not m.p.hooks.running():
        return None
    target = (dev.friend_tg_id
              if dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id
              else None)
    if target is None:
        client = m.p.devices.client(dev.client_id)
        target = client.tg_id if client else None
    if not target:
        return None                       # профиль без Telegram — некому
    return Greeting(to=target, device=dev.name)


def _to(m: Migration, dev: Any) -> To | None:
    """Участник того, кому `greeting` адресовал поздравление (зовётся после него, адресат у
    поздравления уже есть): держатель переданного устройства, иначе владелец; участника
    нет — некому."""
    if dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id:
        pid = m.p.participant(getattr(dev, "holder_client_id", None))
        return To("holder", pid) if pid > 0 else None
    pid = m.p.participant(dev.client_id)
    return To("user", pid) if pid > 0 else None


def hello(m: Migration, dev: Any) -> None:
    """Событие «устройство переехало» по устройству, о котором `greeting` сказал «уместно»
    (только после него)."""
    to = _to(m, dev)
    if to is None:
        return
    m.events.emit(ev.evt_migration_device_moved, "", {"device": {"id": int(dev.id), "name": str(dev.name or "")}},
                  to=[to])


def greet(m: Migration, dev: Any) -> Optional[Greeting]:
    """Поздравление по устройству, если оно уместно, — событием; ответ — тот же факт."""
    note = greeting(m, dev)
    if note is not None:
        hello(m, dev)
    return note


def watch(m: Migration) -> list[Greeting]:
    """Частый тик: кому сказать «переехал» (см. `moved`)."""
    return [note for _dev, note in moved(m)]


def moved(m: Migration) -> list[tuple[Any, Greeting]]:
    """Частый тик: кто из двойников подключился впервые прямо сейчас — парами
    (устройство, кому сказать): прежнему слою нужен адресат, договору — профиль,
    у кого конфиг на руках.

    ЗАЧЕМ ОТДЕЛЬНО ОТ ОПРОСА ТРАФИКА. Ядро о хендшейках не уведомляет —
    узнать можно только спросив, и «сразу» упирается в частоту вопроса.
    Опрос трафика ходит раз в пять минут, и учащать его ради этого нельзя:
    он читает ВСЕ интерфейсы и на каждом устройстве считает дельты одной
    длинной транзакцией. Здесь же работы ровно на один вопрос — и только
    пока есть кого ждать.

    Поэтому: список ждущих сначала, dump потом. Когда переехали все (а это
    нормальное состояние почти всего окна переезда), тик не делает ни
    одного exec — выходит на первой строке. Переехавших не перепроверяем в
    принципе: у них хендшейк уже записан, и в выборку они не попадают.

    Считать здесь потребление незачем — это забота опроса, и пересечься мы
    можем только на одном поле, за которое честно тянем жребий.
    """
    if not m.p.hooks.running() or not m.p.setup.migration_interface():
        return []
    pending = m.p.devices.pending_twins()                 # фильтр в SQL, не в Python
    if not pending:
        return []
    iface = m.p.peers.iface_of(m.p.setup.migration_interface())
    try:
        peers = {p["public_key"]: p for p in m.p.peers.dump(iface)}
    except HostError as e:
        log.warning("migration_watch: %s не опрошен: %s", iface, e)
        return []
    notes: list[tuple[Any, Greeting]] = []
    for dev in pending:
        p = peers.get(dev.public_key)
        if p is None or not p["last_handshake"]:
            continue
        if not m.p.devices.claim_first_handshake(dev.id, p["last_handshake"]):
            continue                      # опрос трафика успел раньше
        note = greet(m, dev)
        if note is not None:
            notes.append((dev, note))
    return notes


def ready(m: Migration) -> Optional[MigrationProgress]:
    """Все живые пиры переехали — сказать один раз: готовность, о которой пора
    доложить, иначе `None`.

    Та же дисциплина, что у докладов об источниках списков: доклад на СМЕНУ
    состояния, не на тик. Иначе «готово» приходило бы каждые три минуты, а
    флаг сбрасывается при следующем включении рычага — следующий переезд
    сообщит о своей готовности сам.

    Доклад ничего не завершает: снести старый интерфейс и переключить
    дефолт — решение админа, и принимать его за него нельзя.
    """
    if not m.p.hooks.running():
        if m.store.get(READY_ANNOUNCED):
            m.store.put(READY_ANNOUNCED, "")
        return None
    p = m._progress()
    if p.clients_total == 0 or not p.complete:
        return None
    if m.store.get(READY_ANNOUNCED) == "1":
        return None
    with m.kernel.tx():                   # отметка «доложено» и сам доклад — одним шагом
        m.store.put(READY_ANNOUNCED, "1")
        m.events.emit(ev.evt_migration_ready, "", {
            "profiles_done": int(p.clients_done), "profiles_total": int(p.clients_total),
            "devices_done": int(p.devices_done), "devices_total": int(p.devices_total)})
    return p
