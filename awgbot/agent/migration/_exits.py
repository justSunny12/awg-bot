"""_exits.py — выходы: отмена и завершение (повышение интерфейса — `_promote`)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.enums import FriendStatus
from awgbot.agent.migration._common import LEVER, STATE_KEY, STATE_OFF, log
from awgbot.agent.migration._ports import HostError

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration

Named = tuple[str, str]                                   # (имя профиля, имя устройства)


def cancel(m: Migration) -> int:
    """Отменить переезд. Возвращает число уже переехавших устройств.

    Коннекты новых пиров НЕ роняем: люди на них сидят прямо сейчас, и рвать
    связь ради отката — ровно тот вред, которого отмена должна избежать. Они
    остаются жить, но выдача возвращается на старые конфиги, а из
    пользовательского списка новые прячутся (фильтрация — в слое бота).
    С ними вопрос решается индивидуально.

    Выключение обязано быть безопасным в ЛЮБОЙ момент: это путь отката всей
    затеи, и он же страховка первого включения, когда админ проверяет
    переезд на себе. Но не поверх идущего включения или завершения (замок
    рычага) и не пока пользователи на резерве: отмена переписала бы базу,
    которой сейчас не верят.
    """
    m.p.reserve.refuse_if_away()
    with LEVER("отменяется"):
        return _cancel_locked(m)


def _cancel_locked(m: Migration) -> int:
    devices = {d.id: d for d in m.p.devices.all()}
    moved = 0
    for d in devices.values():
        if d.twin_of is None:
            continue
        if d.last_handshake:
            moved += 1
        # Невыбранный инвайт-код при рождении ПЕРЕНОСИЛИ на двойника — при
        # отмене переносим обратно: двойник прячется, и активация ссылки
        # включила бы невидимую строку, а владелец видел бы устройство
        # не-гостевым.
        if d.friend_status == FriendStatus.PENDING and d.twin_of in devices:
            m.p.devices.move_friend(d.id, d.twin_of)
    m.store.put(STATE_KEY, STATE_OFF)
    m.p.devices.cohort_clear()
    m.p.resolver.on_cancel()
    return moved


def moved_devices(m: Migration) -> list[Any]:
    """Двойники, на которых уже был хендшейк, — переехавшие. Без оглядки на
    состояние рычага: подтверждение отмены обязано знать их число, а
    orphan-список отвечает на другой вопрос и только после отмены."""
    return [d for d in m.p.devices.all()
            if d.twin_of is not None and d.last_handshake]


def finish_preview(m: Migration) -> tuple[int, list[str], list[str]]:
    """Что будет при завершении: (сколько пар закроется, кого уронит, кому
    двойник только предстоит родиться на завершении).

    Отдельно от самого завершения, потому что подтверждение обязано
    называть уронённых ДО нажатия, а не после: между решением и нажатием
    легко забыть, о ком речь, а отказ необратим.
    """
    pairs, dropped, twinless = finish_preview_named(m)
    return pairs, joined(dropped), joined(twinless)


def finish_preview_named(m: Migration) -> tuple[int, list[Named], list[Named]]:
    """То же, что `finish_preview`, — имена парами (профиль, устройство)."""
    pairs, dropped, twinless = finish_plan(m)
    return len(pairs), dropped, [owned(m, d) for d in twinless]


def owned(m: Migration, dev: Any, owners: Optional[dict[int, str]] = None) -> Named:
    """(профиль, устройство); owners — кэш имён профилей на один проход."""
    if owners is None:
        owners = {}
    if dev.client_id not in owners:
        owner = m.p.devices.client(dev.client_id)
        owners[dev.client_id] = owner.name if owner else "?"
    return owners[dev.client_id], dev.name


def joined(names: list[Named]) -> list[str]:
    """Имена так, как их показывает прежний слой: «профиль — устройство»."""
    return [f"{profile} — {device}" for profile, device in names]


def finish_plan(m: Migration) -> tuple[list[tuple[Any, Any]], list[Named], list[Any]]:
    """Пары к закрытию, имена тех, кто ещё не переехал, и исходные
    устройства БЕЗ двойника (рождение сорвалось при включении — адреса
    кончились, сервер моргнул). Общий расчёт для предпросмотра и самого
    завершения — чтобы подтверждение не могло разойтись с тем, что
    произойдёт.

    Без третьего списка устройство без пары финал не видел вовсе: «все на
    новом интерфейсе», старый гасится, его пир остаётся на погашенном, а
    сверка потом удаляет строку — устройство пропадает у человека. Его
    двойник ещё не рождён, значит и на новом интерфейсе его нет. В
    уронённые оно НЕ входит: подтверждение называет его отдельной строкой
    «без новой конфигурации», а одно имя в двух списках сбивало с толку."""
    twins = m.p.devices.twins_by_origin()
    by_id = {d.id: d for d in m.p.devices.all()}
    pairs: list[tuple[Any, Any]] = []
    dropped: list[Named] = []
    owners: dict[int, str] = {}
    for old_id, twin_id in twins.items():
        old, twin = by_id.get(old_id), by_id.get(twin_id)
        if old is None or twin is None:
            continue
        pairs.append((old, twin))
        if not twin.last_handshake:
            dropped.append(owned(m, old, owners))
    twinless = [d for d in m.migratable() if d.id not in twins]
    return pairs, dropped, twinless


def orphans(m: Migration) -> list[Any]:
    """Двойники, пережившие отмену, — те, на которых успели подключиться.

    Список нужен админу, чтобы «решать индивидуально» было где: из
    пользовательского интерфейса они скрыты, и иначе о них просто негде
    вспомнить.
    """
    if m.p.hooks.running():
        return []
    return [d for d in m.p.devices.all()
            if d.twin_of is not None and d.last_handshake]


def finish(m: Migration) -> tuple[int, list[str], list[str]]:
    """Завершить переезд — имена прежнему слою «профиль — устройство» (см. `finish_named`)."""
    removed, dropped, failed = finish_named(m)
    return removed, joined(dropped), joined(failed)


def finish_named(m: Migration) -> tuple[int, list[Named], list[Named]]:
    """Завершить переезд: снять старые пиры, слить историю, погасить рычаг.

    Возвращает (снято, уронены поимённо, НЕ закрыты из-за сервера); имена —
    парами (профиль, устройство).

    Непереехавшие теряют коннект — это цена завершения, и подтверждение
    обязано называть их поимённо ДО нажатия. Но потеря не навсегда: двойники
    у них живы, вернуть человека значит выдать ему конфиг.

    Порядок в паре — СЕРВЕР → БД, как у remove_device: снятие пира не
    удалось — пару не трогаем вовсе. Иначе пир остаётся в конфиге без строки
    в БД, и следующая сверка тащит его в карантин с тревогой. Слияние
    истории — только ПОСЛЕ успешного снятия: сделай его до, и повторное
    завершение сложило бы трафик дважды.

    Остались незакрытые пары — рычаг НЕ гасим: повторное завершение доберёт
    только их (закрытые уже без twin_of), а «завершено» при живых старых
    пирах было бы неправдой.

    Строки уходят в архив с явной причиной, а не удаляются тихо: иначе потом
    не восстановить, кто отвалился и почему.

    Под замком рычага (второе нажатие поверх идущего — отказ) и не пока
    пользователи на резерве: снятые пиры и слитая история разошлись бы с
    базой гостя.
    """
    m.p.reserve.refuse_if_away()
    with LEVER("завершается"):
        return _finish_locked(m)


def _finish_locked(m: Migration) -> tuple[int, list[Named], list[Named]]:
    pairs, dropped, twinless = finish_plan(m)
    removed = 0
    failed: list[Named] = []
    owners: dict[int, str] = {}                           # имя профиля — один запрос на профиль

    # Устройствам без двойника — родить его СЕЙЧАС, до снятия пар: иначе
    # промоушен погасит интерфейс, на котором они живут, а на новом их нет.
    # Не вышло — в failed: рычаг не гасится, промоушена нет, повтор
    # завершения попробует снова.
    for dev in twinless:
        try:
            m._birth_twin(dev)
        except Exception as e:                            # noqa: BLE001
            log.warning("migration_finish: двойник для %s (id=%s) не создан, завершение "
                        "без промоушена: %s", dev.name, dev.id, e)
            failed.append(owned(m, dev, owners))
    if twinless:
        pairs, dropped, _ = finish_plan(m)                # рождённые — тоже пары к закрытию

    for old, twin in pairs:
        try:
            m.p.peers.remove(old.public_key, m.p.peers.iface_of(old.iface))
        except HostError as e:
            log.warning("migration_finish: пир %s не снят, пара оставлена: %s",
                        old.name, e)
            failed.append(owned(m, old, owners))
            continue
        removed += 1
        if int(old.block_reason) != 0:
            try:
                m.p.gate.open(old.address)                # осиротевший DROP снять
            except HostError:
                pass
        # Всё по базе для пары — одной транзакцией: шаги отдельными
        # записями давали окно, где крах между слиянием и удалением строки
        # заставлял повторное завершение сложить трафик второй раз.
        # remove_peer уже снятого пира идемпотентен, повтор безопасен.
        with m.p.devices.transaction():
            m.p.devices.merge_traffic(old.id, twin.id)
            # слот шлюза указывает на исходную строку пары; на финале он
            # переезжает к двойнику вместе с остальным
            _slot = m.p.slots.by_device(old.id)
            if _slot is not None and _slot.device_id == old.id:
                m.p.slots.move(_slot.id, twin.id)
                m.p.slots.device_moved(_slot.id, old.public_key, twin.public_key)
            m.p.devices.delete(old.id, "миграция")
            m.p.devices.update(twin.id, twin_of=None)

    # Висячие ссылки расцепляем ЗДЕСЬ же: старую строку пары могла удалить
    # сверка ещё в окне, и finish_plan такую пару не видит. Оставь twin_of —
    # и после выключения рычага фильтр видимости спрячет двойника из всех
    # списков навсегда: пир работает, а устройства нет ни у кого.
    by_id = {d.id for d in m.p.devices.all()}
    for d in m.p.devices.all():
        if d.twin_of is not None and d.twin_of not in by_id:
            m.p.devices.update(d.id, twin_of=None)

    if not failed:
        m.store.put(STATE_KEY, STATE_OFF)
        m.p.devices.cohort_clear()
        m.p.hooks.promote()
    m.p.sshaccess.reconcile()
    return removed, dropped, failed
