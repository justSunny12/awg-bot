"""_card.py — строка канала в карточке слота, расхождение часов, пометка слота по каналу."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.chan.live import ERROR, GWLINK_FRESH_HANDSHAKE_S, SEEN, SNAP_AT, SNAP_TS, key, log
from awgbot.agent.slots.mark._claim import SlotHeldByAnother

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def card(c: "Chan", gw: Gw, handshake_age: int | None) -> Rec:
    """Что карточка слота знает о канале: связь, код на той стороне, сверка
    конфигурации, взгляд шлюза на выход наружу. Без единого exec и без
    запросов к шлюзу — только то, что уже лежит в state.

    «На связи» — конъюнкция: сессия открыта И хендшейк линка свежий.
    Heartbeat'а в канале нет намеренно, поэтому полуоткрытая сессия (у
    шлюзу выдернули питание, RST не дошёл) перестаёт врать не позже, чем
    протухнет хендшейк.
    """
    sess = c.p.hooks.session(gw.id)
    fresh = handshake_age is not None and handshake_age <= GWLINK_FRESH_HANDSHAKE_S
    snap = c.p.hooks.snapshot(gw.id)
    seen = c.store.get(key(SEEN, gw.id)) or ""
    try:
        mine_gen = c.p.host.awg_generation()
    except Exception:                                     # noqa: BLE001
        mine_gen = None
    return {
        "online": bool(sess) and fresh,
        "ever": bool(seen or snap),
        "link_fresh": fresh,            # линк жив: канала нет по вине агента, а не линка
        "seen": seen,
        "age": c.snapshot_age(gw.id),
        "agent": snap.get("agent_version", ""),
        "awg_gen": snap.get("awg_generation"),
        "awg_gen_mine": mine_gen,
        "has_snap": bool(snap),
        "egress_gw": snap.get("egress_ok") if snap else None,
        # агент ниже 3.3.0 (не принимает документ конфигурации): конфигурация
        # до него не дойдёт, пока его не обновят
        "outdated": c.agent_outdated(gw.id),
        "clock_skew": clock_skew(c, gw.id),
        "lists": c.lists(gw.id) if gw.lan_mode else {},
        "error": (c.store.get(key(ERROR, gw.id)) or "").partition(" ")[2],
        "peer_nets": snap.get("peer_nets") if snap else None,
        # адрес шлюза в локальной сети — в настройку роутера вместо плейсхолдера
        "lan_addr": str(snap.get("lan_addr") or "") if snap else "",
        "cfg": c.cfg.card(gw, snap),
    }


def clock_skew(c: "Chan", slot_id: int) -> int | None:
    """Насколько часы шлюза расходятся с часами сервера, секунд: `ts` снимка по
    часам шлюза против времени приёма по нашим. Доставка внутри линка —
    доли секунды, так что разница и есть расхождение часов. None — нечем
    мерить. Канал от часов не зависит (повтор отсекают нонсы сессии), но
    часы нужны TLS, расписаниям и срокам — строка на экране говорит о них
    раньше, чем сломается что-то ещё."""
    ts = c.store.get(key(SNAP_TS, slot_id)) or ""
    at = c.store.get(key(SNAP_AT, slot_id)) or ""
    if not ts or not at:
        return None
    try:
        return int(c.clock.parse(ts).timestamp() - c.clock.parse(at).timestamp())
    except ValueError:
        return None


def claim_in(c: "Chan", slot_id: int, token: str) -> None:
    """Агент прислал токен пометки своим каналом. Разбор — пометка слота,
    включая список нонсов."""
    try:
        res = c.p.slots.claim(token)
    except SlotHeldByAnother as e:
        if e.slot_id == slot_id:
            # свой же слот: подключён заново другим устройством, а аплинк шлюза ещё на прежнем —
            # отказ ручной пересылки («уже назначен шлюз …») здесь назвал бы шлюз им самим
            log.info("канал линка: слот %s не отмечен — аплинк шлюза на устройстве, которое слоту уже "
                     "не назначено; отметка придёт, когда шлюз примет аплинк из документа", slot_id)
        else:
            log.info("канал линка: claim слота %s не принят: %s", slot_id, e)
        return
    except (ValueError, ServiceError) as e:
        log.info("канал линка: claim слота %s не принят: %s", slot_id, e)
        return
    # Токен подписан ключом линка — значит, своего слота; но проверим явно:
    # сообщение из сессии слота 1 не должно метить устройство слота 2.
    got = res.get("gateway") if isinstance(res, dict) else None
    if got is not None and getattr(got, "id", slot_id) != slot_id:
        log.warning("канал линка: claim из сессии слота %s пометил слот %s", slot_id, got.id)
