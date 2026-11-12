"""_i1.py — I1 живым линкам: значение I1 интерфейса AWG сервера, автоматическая
смена ключей `auto=i1`, когда I1 шлюзовой стороны линка (/root/gw-<линк>.conf) не
тот, что у интерфейса AWG сервера, — и когда его там нет, и когда I1 сервера
сменили на хосте.

Бот этот I1 не создаёт и не меняет: его задают на хосте руками, генератор
конфигов берёт его и из закомментированной строки. Линк берёт значение тем же
разбором и только на шлюзовую сторону (`LINK_I1` в `--rekey-stage`). Строки нет
или она пустая — линк без I1.

Условие слота: агент объявил `rekey2`, на связи, смены ключей нет ни у кого,
ход набора обновлений не идёт, сопряжения нет. Попытка — в случайный момент
окна 30 мин…6 ч от того, как слот попал в план; по одному слоту за раз,
резервные раньше активного (следующий ждёт, пока предыдущий не встал).
Не встало (переход снят: отказ, срок, возврат) — прежние ключи, как у любой
смены; повтор через 24 ч ±40 %; после трёх неудач — строка карточки «не встало трижды»
(повторы идут и дальше, раз в сутки). Цена — секунда без линка на слот.

Состояние слота — `gwlink_i1_<слот>`: {"want": I1, ради которого план,
"next_at", "tries", "rid": id смены ключей, начатой планом}.
"""
from __future__ import annotations

import json
import random
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.agent.slots.link._ports import Rec, log
from awgbot.proto import events as ev
from awgbot.render.gateway import server as _words

if TYPE_CHECKING:
    from awgbot.agent.slots.rekey.ops import Rekey

READ_FAIL_BACKOFF_S = 600      # не прочитался — такт не зовёт exec снова раньше

WINDOW_S = (30 * 60, 6 * 3600)     # первая попытка — в случайный момент окна
RETRY_S = 24 * 3600                # повтор после неудачи
RETRY_JITTER = 0.4
TRIES_WARN = 3                     # столько неудач — строка карточки «не встало трижды»
NONE_TOLD_KEY = "gw_i1_none_told"  # «у пользователей нет I1» сказано (один раз, пока его нет)
I1_KEY = "gwlink_i1"

T_L1 = "⚠️ Новые ключи и обфускация линка не встали трижды — линк на прежних, повторю через сутки"
T_L2 = _words.LINK_I1_MISSING


def client_i1(m: Rekey, cached: bool = False) -> tuple[bool, str]:
    """(прочитано, значение) I1 интерфейса AWG сервера; пусто — строки нет
    или она пустая. Не прочитано (интерфейс не отвечает) — (False, "").
    cached (такт живости) — после неудачи чтения READ_FAIL_BACKOFF_S
    секунд без exec: интерфейс, который не отвечает, такт иначе дёргал бы
    каждые 30 с."""
    failed = m.i1_failed_at
    if cached and failed is not None and time.monotonic() - failed < READ_FAIL_BACKOFF_S:
        return False, ""
    try:
        params = m.p.host.read_server_params()
    except Exception as e:                            # noqa: BLE001 — нет интерфейса, exec, права
        if failed is None or time.monotonic() - failed >= READ_FAIL_BACKOFF_S:
            log.info("I1 интерфейса AWG сервера не прочитан: %s", e)
        m.i1_failed_at = time.monotonic()
        return False, ""
    m.i1_failed_at = None
    return True, str((params.get("obfuscation") or {}).get("I1") or "").strip()


def later(m: Rekey, seconds: float) -> str:
    # сдвиг — по абсолютному времени: сложение с датой в поясе показа врёт на час через переход
    return m.clock.moment(datetime.fromtimestamp(m.clock.now().timestamp() + int(seconds), timezone.utc))


def due(m: Rekey, iso: str) -> bool:
    try:
        return m.clock.now().timestamp() - m.clock.parse(iso).timestamp() >= 0
    except (ValueError, TypeError):
        return True


def plan(m: Rekey, slot_id: int) -> Rec:
    raw = m.store.get(m.slot_key(I1_KEY, slot_id)) or ""
    try:
        data = json.loads(raw) if raw.startswith("{") else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def plan_save(m: Rekey, slot_id: int, p: Rec) -> None:
    m.store.put(m.slot_key(I1_KEY, slot_id), json.dumps(p, ensure_ascii=False) if p else "")


def blocked(m: Rekey) -> bool:
    """Переход на I1 не начинать: идёт ход набора обновлений, команда
    обновления шлюзу вне хода ещё в пути или идёт сопряжение."""
    nb = m.p.nb
    in_flight = nb.fleet_in_flight()
    if nb.fleet_running():
        return True
    if any(nb.fleet_slot(g.id).get("state") in in_flight for g in m.p.rows.gateways()):
        return True
    return nb.gwjoin_active()


def failed(m: Rekey, gw: Any, p: Rec, why: str) -> None:
    """Попытка не встала (или не начата) — неудача в счёт, повтор через сутки."""
    p["tries"] = int(p.get("tries") or 0) + 1
    p["rid"] = ""
    p["next_at"] = later(m, m.p.host.jitter(RETRY_S, RETRY_JITTER))
    m.plan_save(gw.id, p)
    log.info("I1 линка: слот %s — %s (%s), повтор через сутки", gw.id, why, p["tries"])


def tick(m: Rekey) -> tuple[list[int], list[Notification]]:
    """Такт живости: ([слот, которому начата смена ключей], уведомления).
    Ничего в сеть — только план и стадия; link_next доставит слушатель."""
    nb, h = m.p.nb, m.p.h
    out: list[Notification] = []
    ok, want = m.client_i1(cached=True)
    if not ok:
        return [], out
    gws = sorted(m.p.rows.gateways(), key=lambda g: (m.i1_is_active(g), g.id))   # резервные, активный последним
    busy = any(h.gateway_rekey_active(g.id) for g in gws)   # смена ключей идёт (своя или ручная) — ждём итога
    started: list[int] = []
    bare = False                                      # у какого-то линка I1 фактически нет
    queued = False                                    # слот раньше по порядку ждёт своей попытки
    for gw in gws:
        p = m.plan(gw.id)
        if p.get("rid") and h.gateway_rekey_active(gw.id):
            # смена, начатая планом, ещё идёт (в том числе после переключения
            # ВПС, до hello новым ключом): сравнивать рано — итог решит фиксация
            continue
        got, cur = h.gateway_link_i1(gw)
        if not got or not gw.device_id:
            continue
        if not cur:
            bare = True
        if cur == want:
            if p:
                m.plan_save(gw.id, {})
                if p.get("rid"):
                    log.info("I1 линка: слот %s на I1 интерфейса AWG сервера", gw.id)   # после фиксации
            continue
        if "rekey2" not in nb.gwlink_agent_caps(gw.id):
            continue                                  # агент без смены ключей без вопроса — попыток нет
        if p.get("want") != want:
            # новый план (или I1 сервера сменили — прежние неудачи не о нём)
            p = {"want": want, "next_at": later(m, random.uniform(*WINDOW_S)), "tries": 0}
            m.plan_save(gw.id, p)
        if p.get("rid"):
            if nb.gwjoin_slot_busy(gw.id):
                # смену сняло сопряжение этого слота (замена устройства) — не неудача линка
                p.pop("rid", None)
                m.plan_save(gw.id, p)
                continue
            # смена, начатая планом, закончилась, а I1 у линка прежний — не встало
            m.i1_failed(gw, p, "смена ключей не встала")
        if not nb.gwlink_session(gw.id):
            continue                                  # не на связи — никого не держит
        if queued or busy:
            continue                                  # по одному слоту: следующий ждёт
        queued = True
        if not due(m, str(p.get("next_at") or "")) or m.i1_blocked():
            continue
        try:
            st = h.gateway_rekey_stage(gw.id, auto="i1")
        except ServiceError as e:
            m.i1_failed(gw, p, f"смена ключей не начата: {e}")   # отказ стадии — тоже неудача
            continue
        p["rid"] = st.get("id", "")
        m.plan_save(gw.id, p)
        started.append(gw.id)
        busy = True
        log.info("I1 линка: слот %s — смена ключей ради I1 начата", gw.id)
    out += m.i1_none_note(want, bare)
    return started, out


def is_active(m: Rekey, gw: Any) -> bool:
    active = m.p.h.active_gateway()
    return active is not None and active.id == gw.id


def none_note(m: Rekey, want: str, bare: bool) -> list[Notification]:
    """Событие «у пользователей нет I1» один раз без звука: у интерфейса AWG сервера нет I1, и у линков
    его фактически нет (bare — у кого-то из линков с устройством строки I1
    нет). Пока у линка ещё стоит прежний I1 — молчим: его снимет смена ключей."""
    told = bool(m.store.get(NONE_TOLD_KEY))
    if want:
        if told:
            m.store.put(NONE_TOLD_KEY, "")
        return []
    if told or not bare:
        return []
    with m.store.tx():                                # отметка «сказано» и событие — одной записью
        m.store.put(NONE_TOLD_KEY, "1")
        m.events.emit(ev.evt_gateway_link_i1_missing, "", {})
    return []


def line(m: Rekey, slot_id: int) -> Optional[str]:
    """Строка карточки слота: «не встало трижды»; иначе None. Без сети.
    «Нет I1 у пользователей» строкой карточки не бывает: линк без I1, когда его нет и у
    пользователей, — не ошибка, а «как у пользователей»; о нём — одно уведомление."""
    p = m.plan(slot_id)
    if int(p.get("tries") or 0) >= TRIES_WARN:
        return T_L1
    return None
