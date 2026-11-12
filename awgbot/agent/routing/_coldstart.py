"""_coldstart.py — холодный старт: выбор активного слота при старте; замечания при запуске."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.routing import _texts
from awgbot.agent.routing.live import log
from awgbot.render import routing as texts

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def routing_cold_start(self: "Routing") -> Optional[Any]:
    """Выбор активного на старте. Тёплый
    старт (перезапустился только бот) — сохранённый активный, людям адрес
    не меняем. Холодный (ВПС перезагружался: аптайм хоста меньше, чем
    прошло с последнего такта; или состояния нет) — предпочтительный, если
    отвечает; иначе сохранённый, если отвечает; иначе любой отвечающий;
    иначе предпочтительный всё равно. Возвращает выбранный слот."""
    routing = self.p.routing
    slots = self.p.slots.gateways()
    if not slots:
        return None
    saved: Any = self.p.slots.active()
    if self.p.reserve.is_spare(saved):
        saved = next((g for g in slots if g.preferred), slots[0])   # виртуальный слот на холодном старте не выбирается
    preferred = self.p.slots.preferred()
    if not _rt_is_cold_start(self):
        return saved
    # Политика слотов — до зондов: после ребута правил слотов ещё нет (их
    # ставит первый такт живости, а планировщик стартует позже), и зонд
    # резерва шёл бы по основной таблице ВПС, отвечая «OK» и за мёртвый линк.
    try:
        self.p.slots.ensure_policy()
    except routing.RoutingError as e:
        log.warning("routing_cold_start: обвязка слотов: %s", e)
    if preferred is None:
        return saved
    if not self.routing_engaged():
        _rt_set_active(self, preferred)
        return preferred
    order = [preferred] + [g for g in (saved,) if g.id != preferred.id] \
        + [g for g in slots if g.id not in (preferred.id, saved.id)]
    for g in order:
        if self._probe_slot(g, active=False) == routing.PROBE_OK:
            _rt_set_active(self, g)
            return g
    _rt_set_active(self, preferred)
    return preferred


def _rt_set_active(self: "Routing", gw: Any) -> None:
    routing = self.p.routing
    cur = self.p.slots.active()
    if cur is not None and cur.id == gw.id:
        return
    self.store.set_state(self._RT_ACTIVE_KEY, str(gw.id))
    try:
        routing.switch_active(gw.link_if)
    except routing.RoutingError as e:
        log.warning("routing: холодный старт, слот %s: %s", gw.id, e)
    log.info("routing: холодный старт — трафик через слот %s (%s)", gw.id, gw.link_if)


def _rt_is_cold_start(self: "Routing") -> bool:
    """Холодный старт — хост перезагружался с прошлого запуска бота:
    boot_id ядра сменился (свой ключ, не тот, что у hostboot: там метка
    одноразовая и снимается раньше). Именно загрузка, а не последний такт:
    первый такт живости стартует вместе с планировщиком, раньше этой
    проверки, и по нему холодный старт не отличить. Нет сохранённого
    активного — тоже холодный. boot_id запоминается при каждом вызове."""
    cur = self.p.host.boot_id()
    stored = self.store.get_state(self._RT_BOOT_KEY) or ""
    if not stored and self.store.get_state("routing_host_boot_at"):
        # обновление с выпуска, где ключом была метка загрузки: хост не
        # перезагружался — не холодный, иначе трафик с удержанного резерва
        # молча уходил бы на предпочтительный слот
        stored = cur
    cold = not self.store.get_state(self._RT_ACTIVE_KEY)
    if cur:
        cold = cold or not stored or stored != cur
        self.store.set_state(self._RT_BOOT_KEY, cur)
    return cold


def _routing_startup_lines(self: "Routing") -> list[str]:
    """Замечания preflight по слотам: активный — прежний текст, резерв —
    «резерва нет». Слотов нет — один замер линка обвязки. Замечания — готовой
    разметкой: имена шлюзов экранированы, у активного — ссылка на карточку."""
    routing = self.p.routing
    slots = self.p.slots.gateways()
    if not slots:
        warn = texts.gateway_warning(self.routing_probe(), at_start=True,
                                     ok=routing.PROBE_OK, no_path=routing.PROBE_NO_PATH)
        return [warn] if warn else []
    active = self.p.slots.active()
    verdicts = {g.id: self._probe_slot(g, active=(active is not None and active.id == g.id))
                for g in slots}
    dead = [g for g in slots if verdicts[g.id] != routing.PROBE_OK]
    if not dead:
        return []
    s = self.p.slots
    if len(dead) == len(slots) and len(slots) > 1:
        names = " и ".join(s.display_h(g) for g in slots)
        return [f"Шлюзы РФ-доступа {names} не отвечают.\n"
                + _texts._rt_effect_line()]
    out = []
    for g in dead:
        if active is not None and active.id == g.id:
            warn = texts.gateway_warning(verdicts[g.id], at_start=True, gw=s.link(g),
                                         ok=routing.PROBE_OK, no_path=routing.PROBE_NO_PATH)
            if warn:
                out.append(warn)
        else:
            out.append(f"Резервный шлюз {s.display_h(g)} не отвечает на старте — "
                       "резерва сейчас нет, трафик идёт через "
                       f"{s.display_h(active) if active else 'основной'}")
    return out
