"""_rksearch.py — смена ключей линка: отсчёт после переключения и поиск рабочего конфига.

Поиск: линк мёртв по тому же признаку, что у монитора (хендшейк старше
app.gateway.handshake_max_age, два замера подряд) — пробуем второй конфиг,
шаг удваивается до 30 минут; сутки вышли — закрываемся, только если линк
явно жив, иначе ищем дальше.
"""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Final

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.cfg._rekey import RK_LOCK
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

SWITCH_SECONDS: Final = 90             # после переключения ждём подписанный ответ сервера столько
SEARCH_SECONDS: Final = 24 * 3600      # сутки после перехода держим второй конфиг и ищем
SEARCH_FIRST: Final = 180              # первый шаг поиска; дальше удваивается
SEARCH_MAX_INTERVAL: Final = 1800      # шаг поиска удваивается до 30 минут
DEAD_CONFIRM_SECONDS: Final = 30       # «линк мёртв» — два замера подряд не ближе этого
DECLINED_KEEP: Final = 24 * 3600       # метка отказа держится столько: повтор того же id — отказ без вопроса
TICK_SWITCHED: Final = 10              # с — такт, пока ждём ответа сервера после переключения
TICK_SEARCH: Final = 30                # с — такт поиска (шаги — по next_try)


def apply_file(c: "Cfg", name: str) -> bool:
    path = c.p.svc.rk_path(name)
    if not c.p.host.exists(path):
        return False
    with c.p.host.apply_lock():
        ok, out = link_apply(c, path)
    if not ok:
        log.warning("gateway: конфиг линка %s не встал: %s", name, out[-200:])
    return ok


def link_apply(c: "Cfg", path: str) -> tuple[bool, str]:
    """--link-apply конфига перехода. Шлюз в сопряжении (юнита обвязки ещё
    нет): подсеть пользователей, соседи и резолвер для проверки скрипта — из
    самого конфига; конфиг по токену — проверкой вида join."""
    extra = {}
    if c.p.svc.join_active():
        try:
            extra = gwcfg.join_link_env(c.p.host.read(path))
        except OSError:
            extra = {}
    return c.p.guard.link_apply(path, iface_nets=c.p.svc.iface_nets(), env_extra=extra)


def live_is_next(c: "Cfg") -> bool | None:
    """Живой конфиг линка — новый (rekey.next)? По приватному ключу: запись
    состояния после сбоя посреди применения может врать. None — не знать."""
    try:
        live = wgconf.parse(c.p.svc.link_text()).get("Interface", "PrivateKey")
        nxt = wgconf.parse(c.p.host.read(c.p.svc.rk_path("rekey.next"))).get("Interface", "PrivateKey")
    except (OSError, wgconf.WgConfError):
        return None
    if not live or not nxt:
        return None
    return bool(live == nxt)


def link_alive(c: "Cfg") -> bool:
    """Линк явно жив: хендшейк есть и моложе порога монитора."""
    state, age = c.p.guard.handshake_state(c.p.host.link_if())
    return state == "ok" and age is not None and age <= c.p.host.handshake_max_age()


def link_dead(c: "Cfg", st: Rec, now: float) -> bool | None:
    """Мёртв ли линк — тем же признаком, что у монитора, и двумя замерами
    подряд (первый ставит dead_seen в состоянии). None — не знаем
    (`awg show` не ответил): ничего не решаем."""
    state, age = c.p.guard.handshake_state(c.p.host.link_if())
    if state == "unknown":
        return None
    dead = state in ("never", "absent") or (age is not None and age > c.p.host.handshake_max_age())
    if not dead:
        st.pop("dead_seen", None)
        return False
    seen = st.get("dead_seen")
    if seen is None:
        st["dead_seen"] = now
        return False
    return now - float(seen) >= DEAD_CONFIRM_SECONDS


def start_search(st: Rec, current: str, now: float) -> None:
    st.update(state="back", current=current, search_until=now + SEARCH_SECONDS,
              interval=SEARCH_FIRST, next_try=now + SEARCH_FIRST)
    st.pop("dead_seen", None)


def tick(c: "Cfg") -> Rec:
    """Такт: сроки и поиск. {"say": итог человеку («expired» — запрос снят за
    сроком, «failed» — новые ключи не поднялись) или "", "msg": сообщение
    приглашения или None}. Замок занят (идёт link_go, ответ сервера) —
    такт пропускается, не ждёт."""
    quiet: Rec = {"say": "", "msg": None}
    if not RK_LOCK.acquire(blocking=False):
        return quiet
    try:
        s = c.p.svc
        st = s.rekey_state()
        before = json.dumps(st, sort_keys=True)
        res = _tick(c, st, time.time())
        if st and json.dumps(st, sort_keys=True) != before and s.rekey_state():
            s.rk_save(st)                              # писать на карту — только изменившееся
        return res
    finally:
        RK_LOCK.release()


def _tick(c: "Cfg", st: Rec, now: float) -> Rec:
    s = c.p.svc
    state = st.get("state")
    quiet: Rec = {"say": "", "msg": None}
    if state == "declined":
        if now - float(st.get("at") or now) > DECLINED_KEEP:
            s.rk_save({})
        return quiet
    if state in ("asked", "ready"):
        if now - float(st.get("at") or now) > SEARCH_SECONDS:
            # сервер так и не повёл переход (через сутки он снимает его и сам) —
            # снимаем и правим приглашение: иначе в чате висели бы живые кнопки
            s.rk_save({})
            if state == "asked":
                _question.withdraw(c.events, "link")
            if st.get("auto"):
                log.info("gateway: смена ключей без вопроса снята — сервер её не повёл")
                return quiet                           # запроса человек не видел — только журнал
            return {"say": "expired", "msg": st.get("msg"), "fp": str(st.get("fp") or "")}
        return quiet
    if state == "switched" and now - float(st.get("switched_at") or now) > SWITCH_SECONDS:
        # ответа сервера нет — назад на прежние и ищем
        s.rk_apply_file("rekey.prev")
        start_search(st, "prev", now)
        s.rk_save(st)
        if st.get("auto"):
            log.warning("gateway: новые ключи линка (без вопроса) не поднялись — вернул прежние")
            return quiet
        return {"say": "failed", "msg": st.get("msg"), "fp": str(st.get("fp") or "")}
    if state == "back":
        if now > float(st.get("search_until") or 0) and link_alive(c):
            s.rk_save({})                              # сутки вышли, линк явно жив — второй конфиг не нужен
            return quiet
        dead = link_dead(c, st, now)
        if dead and now >= float(st.get("next_try") or 0):
            other = "next" if st.get("current") == "prev" else "prev"
            interval = min(int(st.get("interval") or SEARCH_FIRST) * 2, SEARCH_MAX_INTERVAL)
            if s.rk_apply_file(f"rekey.{other}"):
                st.update(current=other, interval=interval, next_try=now + interval)
                st.pop("dead_seen", None)
                log.info("gateway: линк молчит — пробую %s конфиг", "новый" if other == "next" else "прежний")
            else:
                st["next_try"] = now + int(st.get("interval") or SEARCH_FIRST)   # не дёргать линк каждый такт
    return quiet


def tick_every(c: "Cfg") -> int:
    """Сколько секунд до следующего такта перехода; 0 — переход не идёт
    (хватит такта монитора)."""
    state = c.p.svc.rekey_state().get("state")
    return TICK_SWITCHED if state == "switched" else TICK_SEARCH if state == "back" else 0


def pending_section(c: "Cfg") -> list[str]:
    """«link» в очереди вопросов, пока приглашение ждёт человека."""
    return ["link"] if c.p.svc.rekey_state().get("state") == "asked" else []
