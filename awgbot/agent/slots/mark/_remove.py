"""_remove.py — снятие слота: трафик на другой слот, журнал снятых, ключи и память
слота, линк, политика, адреса в туннеле; предпочтительный слот и подпись."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import _awaited
from awgbot.agent.slots.link._ports import HostError, log

if TYPE_CHECKING:
    from awgbot.agent.slots.mark.ops import Mark

REMOVED_KEY = "gw_removed"
REMOVED_KEEP_DAYS = 183
REMOVED_MAX = 32


def slot_forget(m: Mark, slot_id: int) -> None:
    """Всё состояние слота — в БД и в памяти. Ключи БД — по реестру
    slotkeys: без него их чистили три ручных перечня, и новый слот с тем
    же номером наследовал хвосты: ложное «снова отвечает», «лежит» до 5
    минут, ложное «конфигурация актуализирована». Здесь — помеченные
    «со слотом», ключи устройства снимает gwlink_forget."""
    nb, h = m.p.nb, m.p.h
    sid = int(slot_id)
    h.slot_keys_forget(sid)
    if (m.store.get(nb.rt_hold_key()) or "") == str(sid):
        m.store.put(nb.rt_hold_key(), "")
    h.gw_ping_forget(sid)
    nb.standby_forget(sid)
    nb.rt_window_reset(sid)                            # окно замеров живости
    nb.gwlink_forget(sid)                              # снимок и сессия канала
    # токен бота снятого устройства: новый слот с тем же номером иначе увёз
    # бы его в файл первого применения — два агента на одном токене
    h.forget_gw_bot_token(sid)
    # о снятом слоте человеку на шлюзе ждать нечего: ни вопросов, ни непрочитанного
    _awaited.withdraw_slot(m.events, sid)


def smb_tunnel_after_remove(m: Mark, last: bool) -> None:
    """Снятый шлюз уносит свои SMB из резолвера админа сразу; снят
    последний — «SMB в туннеле» выключается молча: показывать нечего, и
    включённый тумблер без шлюзов только путал бы."""
    if not m.p.nb.has("smb_tunnel_sync"):
        return
    try:
        if last and m.p.setup.smb_tunnel():
            m.p.setup.smb_tunnel_off()
            log.info("gateway_remove: снят последний шлюз — «SMB в туннеле» выключен")
        m.p.nb.smb_tunnel_sync(force=True)
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway_remove: записи резолвера админа не подтянуты: %s", e)


def removed_journal_add(m: Mark, gw: Any, dev: Any) -> None:
    """Журнал снятых слотов — для одного различения при восстановлении:
    «слотов нет, потому что сервер новый» против «потому что все сняли».
    Полгода, не больше 32 записей."""
    now = m.clock.now()
    raw = m.store.get_json(REMOVED_KEY, [])
    items = []
    for r in raw if isinstance(raw, list) else []:
        try:
            if isinstance(r, dict) and m.age(str(r.get("at"))) < REMOVED_KEEP_DAYS * 86400:
                items.append(r)
        except ValueError:
            continue
    link_gw_pub, _vps = m.p.host.link_pubs(gw.link_if)
    items.append({"slot": gw.id, "link_gw_pub": link_gw_pub,
                  "device_pub": dev.public_key if dev is not None else "", "at": m.clock.moment(now)})
    m.store.put(REMOVED_KEY, json.dumps(items[-REMOVED_MAX:], ensure_ascii=False))


def remove(m: Mark, slot_id: Optional[int] = None) -> Optional[object]:
    """Убрать слот: активный при живом другом слоте — трафик на него;
    последний — условную маршрутизацию выключить. Линк слота: первый —
    смена ключей (обвязка остаётся), прочие — снимается целиком.
    Возвращает бывшее устройство слота (None — слота не было)."""
    rows, nb, h = m.p.rows, m.p.nb, m.p.h
    gw = rows.gateway(slot_id) if slot_id else h.gateway_first_slot()
    if gw is None:
        return None
    prev: Optional[object] = rows.get_device(gw.device_id)
    others = [g for g in rows.gateways() if g.id != gw.id]
    active = h.active_gateway()
    # трафик — на другой слот ДО удаления строки: иначе «активный» уже
    # вычислится как первый оставшийся, и маршрут в ядре не переложится.
    # На живой резерв, если такой есть: мёртвый держался бы удержанием.
    if others and active is not None and active.id == gw.id:
        target = next((g for g in others if not nb.rt_unavailable(g.id)), others[0])
        h.gateway_switch(target.id, manual=True, wait=True)   # такт автомата — переждать, не отказывать
    h.backup_event(gw.id, "remove")               # имя — пока слот есть
    m.removed_journal_add(gw, prev)               # до смены ключей и снятия линка
    nb.reserve_after_gateway_change("после снятия шлюза")   # доля ключа переезда у него была
    h.gateway_rekey_abort(gw)                     # .next/.prev смены ключей — прочь вместе со слотом
    rows.gateway_delete(gw.id)
    m.slot_forget(gw.id)
    if not others:
        try:
            m.p.setup.routing_off()
        except Exception as e:                            # noqa: BLE001
            log.warning("gateway_remove: маршрутизация не выключена: %s", e)
    m.smb_tunnel_after_remove(last=not others)
    try:
        if gw.id == 1:
            h.run_link_script("--rekey", h.slot_env(gw))
        else:
            h.run_link_script("--rollback", h.slot_env(gw))
            m.p.host.drop_slot_policy(gw.id, gw.link_if)
            h.firewall_refresh()
        m.p.host.invalidate_self_check()
    except (ServiceError, HostError) as e:
        log.warning("gateway_remove: линк слота %s не снят: %s", gw.id, e)
    try:
        h.lan_map_ensure()                             # адреса в туннеле слота — из таблицы
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway_remove: адреса в туннеле: %s", e)
    try:
        nb.reconcile_routing()
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway_remove: реконсиляция: %s", e)
    return prev


def set_preferred(m: Mark, slot_id: Optional[int]) -> None:
    if slot_id is not None and m.p.rows.gateway(slot_id) is None:
        raise ServiceError("Такого шлюза нет")
    m.p.rows.gateway_set_preferred(slot_id)


def set_label(m: Mark, slot_id: int, label: str) -> None:
    label = " ".join(str(label).split())[:20].strip()
    if label in ("-", "—"):                           # «—» — убрать подпись
        label = ""
    m.p.h.gw_slot(slot_id)
    m.p.rows.gateway_update(slot_id, label=label)
