"""_tick.py — такт живости: зонды, окно и стрики, решение о переключении, рубильник."""
from __future__ import annotations

import time as _time
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.routing import _announce, _probes, _window
from awgbot.agent.routing.live import log

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def routing_liveness_tick(self: "Routing") -> list[Notification]:
    """Замер живости шлюзов, деградация и переключение. Тикает часто
    (десятки секунд).

    Метрика — проходимость наружу, а не возраст хендшейка: тот говорит,
    поднят ли туннель, а не ходит ли через него трафик.

    Одно понятие «недоступен» на все решения — скользящее окно замеров
    в окне неуспешных не меньше, чем допускает порог доступности.
    Порядок такта: 1) не задействовано — маркировка снята сразу;
    2) окно и стрик хороших каждого слота; 3) недоступен и есть кандидат
    (три хороших подряд, сам доступен) → переключение; 4) недоступен без
    кандидата → гашение, три хороших подряд → возврат; 5) объявления — в
    том же такте, что и действие. Липкость — следствие шага 3.
    """
    routing = self.p.routing
    if not routing.available():
        self.p.slots.lan_map_tick()            # адреса в туннеле — от РФ-доступа не зависят
        return []
    engaged = self.routing_engaged()
    # задействован РФ-доступ — политику слотов утверждает он сам (ниже, по
    # тому же ритму), второй раз за такт не надо
    self.p.slots.lan_map_tick(slot_policy=not engaged)
    slots = self.p.slots.rt_slots()
    # активный — из того же прочитанного состава: второе чтение могло
    # увидеть первый шлюз или слот 29, которых нет в slots (ups[akey] ниже)
    active = self.p.slots.active(slots)
    raw_active = str(self.store.get_state(self._RT_ACTIVE_KEY) or "")   # записанный активный — для слота 29 (пропал?)
    # Зонды СНАРУЖИ замка и до транзакции: они длятся секунды (сеть), и
    # держать на это время БД или реконсиляцию значило бы менять один отказ
    # на другой.
    results: dict[Any, str] = {}
    first_tick = self.live.tick is None
    if engaged and slots and first_tick:
        # ПЕРВЫЙ такт: таблицы и правила слотов — до зондов. Без правила по
        # метке зонд резерва ушёл бы через основную таблицу ВПС и «прошёл»,
        # даже если линк мёртв.
        try:
            self.p.slots.ensure_policy()
        except routing.RoutingError as e:
            log.warning("routing_liveness_tick: обвязка слотов на старте: %s", e)
    if engaged:
        results = _probes._probe_slots(self, slots, active) if slots else {None: self.routing_probe()}
    akey = active.id if active is not None else None
    prev_akey = akey                                      # активный на входе такта (для объявлений)
    verdict = results.get(akey, routing.PROBE_DOWN) if engaged else routing.PROBE_DOWN
    # Обвязку утверждаем по событию — смена вердикта, первый тик после
    # старта — и страховочно каждый 10-й тик (5 мин): утверждать маршрут и
    # правила каждые 30 с значило ~14 000 exec/сутки ради состояния,
    # которое меняется раз в неделю.
    self.live.tick = (-1 if self.live.tick is None else self.live.tick) + 1
    last_verdict = self.live.last_verdict
    self.live.last_verdict = verdict                  # ДО вызова: отказ ниже не должен повторяться каждый такт
    if engaged and not first_tick and (verdict != last_verdict or self.live.tick % 10 == 0):
        try:
            self.p.slots.ensure_policy()
        except routing.RoutingError as e:
            # линк одного слота опущен — обвязка слотов не доведена, но такт
            # (окно, стрики, переключение, алерты) обязан идти дальше
            log.warning("routing_liveness_tick: обвязка слотов не доведена: %s", e)

    was_on = self.store.get_state(self._RT_LINK_KEY) == "1"
    ups: dict[Any, int] = {}                # ключ слота → хороших подряд
    # Решение и переключение — под замком переключения (общим с рукой:
    # кнопка карточки, снятие активного слота): иначе маршрут и запись
    # активного двух переключений ложились вразнобой. Рука переключила,
    # пока шли зонды (активный на входе такта уже не тот), — решение по
    # прежнему активному устарело: этим тактом автомат не переключает,
    # следующий замерит новые роли.
    with routing.switch_lock:
        raw_now = str(self.store.get_state(self._RT_ACTIVE_KEY) or "")
        hand_moved = raw_now != raw_active
        if hand_moved:
            log.info("routing: активный слот сменили рукой во время замера — автомат этим тактом не переключает")
            # Решение, рубильник и объявления — по активному ПОСЛЕ зондов (по
            # факту смены): прежний активный уже резерв, и добранный этим
            # тактом порог его окна дал бы «шлюз недоступен» об аварии, которую
            # админ только что обошёл, и погасил бы маркировку живого
            raw_active = raw_now
            active = self.p.slots.active(slots)
            akey = prev_akey = active.id if active is not None else None
            verdict = results.get(akey, routing.PROBE_DOWN) if engaged else routing.PROBE_DOWN
        switched_to, refused, ok = _rt_decide(self, slots, engaged, results, akey, verdict, ups, was_on,
                                              hand_moved)
        if switched_to is not None:
            akey = switched_to.id
            verdict = results.get(akey, routing.PROBE_DOWN)
            try:
                routing.switch_active(switched_to.link_if)
            except routing.RoutingError as e:
                log.warning("routing: переключение на слот %s не удалось: %s", switched_to.id, e)
            active = switched_to
    try:
        # ПОД ЗАМКОМ: реконсиляция под ним же пересобирает ту цепочку, чей
        # рубильник мы дёргаем.
        with routing.mutation_lock:
            routing.set_marking_enabled(ok)
    except routing.RoutingError as e:
        log.warning("routing_liveness_tick: %s", e)
        return []
    self.store.set_state(self._RT_LINK_KEY, "1" if ok else "0")
    if not engaged:
        return []
    return _announce._rt_announce(self, slots, results, active, akey, prev_akey, raw_active, ups, verdict,
                                  switched_to, refused, ok)


def _rt_decide(self: "Routing", slots: list[Any], engaged: bool, results: dict[Any, str], akey: Any,
               verdict: str, ups: dict[Any, int], was_on: bool, hand_moved: bool) -> tuple[Any, bool, bool]:
    """Стрики и окно по замерам, решение о переключении — одной транзакцией
    (зовётся под routing.switch_lock). Возвращает (новый активный или None,
    отказ по интервалу, рубильник ok)."""
    routing = self.p.routing
    switched_to = None
    refused = False
    active = next((g for g in slots if g.id == akey), None) if slots else None
    with self.store.tx():
        keys = [g.id for g in slots] if slots else [None]
        if not engaged:
            # РЕШЕНИЕ, а не измерение: выключение фичи админом — не дребезг,
            # и ждать окно тут значит не выполнить прямое указание.
            for k in keys:
                self.store.set_state(self._rt_keys(k)[0], "0")
                ups[k] = 0
            self._rt_window_reset()
            ok = False
        else:
            # Окно — в памяти; стрик хороших — с потолком: в установившемся
            # состоянии такт не пишет на диск вовсе.
            for k in keys:
                up_k, _a = self._rt_keys(k)
                good = results.get(k) == routing.PROBE_OK
                self._rt_window_push(k, good)
                up = min(int(self.store.get_state(up_k) or 0) + 1, self._RT_UP_STREAK) if good else 0
                self.store.set_state(up_k, str(up))
                ups[k] = up
                if k is not None and self._rt_unavailable(k):
                    self.p.slots.ping_forget(k)      # хост недоступен — пинг устарел
                    # момент падения — в state: окно замеров помнит только
                    # минуты, а «не отвечает 5 мин» вторую неделю — ложь
                    if not self.store.get_state(f"routing_gw_{k}_down_since"):
                        self.store.set_state(f"routing_gw_{k}_down_since", str(int(_time.time())))
                elif k is not None and up >= self._RT_UP_STREAK:
                    self.store.set_state(f"routing_gw_{k}_down_since", "")
            a_up = ups[akey]
            # Ручное удержание: админ сам переложил трафик на лежащий шлюз —
            # значит, так надо, и автомат его не перекладывает обратно.
            # Ожил (три хороших) — удержание снято: упадёт снова, автомат
            # переключит, как обычно.
            hold = self.store.get_state(self._RT_HOLD_KEY) or ""
            if hold and hold == str(akey) and a_up >= self._RT_UP_STREAK:
                self.store.set_state(self._RT_HOLD_KEY, "")
                hold = ""
            # ПЕРЕКЛЮЧЕНИЕ: активный недоступен, есть кандидат (три хороших
            # подряд), интервал с прошлого автоматического прошёл.
            unavailable = self._rt_unavailable(akey)
            if self.p.reserve.spare_yields(akey, ups):
                unavailable = True                       # запасной слот не липкий: слот основы ожил
            if (slots and len(slots) > 1 and unavailable and not hand_moved
                    and _window._rt_failover_enabled(self) and hold != str(akey)):
                cand = next((g for g in slots if g.id != akey
                             and ups[g.id] >= self._RT_UP_STREAK), None)
                if cand is not None:
                    if _window._rt_switch_interval_ok(self):
                        switched_to = cand
                        self.store.set_state(self._RT_ACTIVE_KEY, str(cand.id))
                        self.store.set_state(self._RT_SWITCHED_KEY, self.clock.moment())
                        # об отвале прежнего активного сообщает само
                        # переключение — его «снова в строю» придёт с
                        # хвостом «остаётся в резерве»
                        self.store.set_state(self._rt_keys(akey)[1], "1")
                        if self.p.reserve.is_peer_slot(active):
                            # возврат со «шлюзов второго сервера» объявляет rfpeer (Т-РТ7): обычного
                            # «снова в строю» у своего слота не будет
                            self.store.set_state(self._rt_keys(cand.id)[1], "0")
                        # оба — с чистого листа: у нового активного в окне
                        # могли остаться неудачи со времён резерва, и они
                        # тут же потянули бы его обратно
                        self._rt_window_reset(akey)
                        self._rt_window_reset(cand.id)
                        # и память зондов: роли поменялись, а кэш вердикта
                        # и базовые счётчики сняты для прежней
                        self._standby_forget(akey)
                        self._standby_forget(cand.id)
                        akey = cand.id
                        a_up = ups[akey]
                        unavailable = False
                        verdict = results.get(akey, routing.PROBE_DOWN)
                    else:
                        refused = True
            if verdict == routing.PROBE_OK:
                ok = True if (was_on or switched_to is not None) else a_up >= self._RT_UP_STREAK
            else:
                # окно после переключения свежее: отметка падения (снята только тремя
                # хорошими) держит рубильник выключенным, пока слот не ожил по-настоящему
                fell = akey is not None and bool(self.store.get_state(f"routing_gw_{akey}_down_since"))
                ok = was_on and not unavailable and not fell
    return switched_to, refused, ok


__all__ = ["routing_liveness_tick", "_rt_decide"]
