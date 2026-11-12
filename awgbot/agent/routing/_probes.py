"""_probes.py — зонды слотов: активного (улики и зонд), резерва (редкий зонд и
хендшейк), всех разом; признаки «задействован» и «линк в порядке»."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing

# Зонд резерва: те же цели и две попытки, но короче таймаут — резерв не
# держит трафик, и его ответ ничего не откладывает.
_RT_STANDBY_TIMEOUT = 2.0
# Свежесть хендшейка резерва: keepalive линка — диапазон из client_config
# (по умолчанию 25–35 с, как у пиров устройств), хендшейк раз в ~2 мин.
_RT_STANDBY_HANDSHAKE_MAX = 180
# Рост rx линка за такт, который НЕ подделать служебным трафиком: keepalive
# это 32 байта, хендшейк вместе с джанком AmneziaWG (Jc ≤ 10 пакетов по
# 8–70 байт, S1/S2 ≤ 150) — меньше килобайта. Всё, что выше, прислал шлюз,
# а прислать ему нечего, кроме обратного трафика пользователей.
_RT_RETURN_BYTES = 4096


def routing_link_ok(self: "Routing") -> bool:
    """Проходит ли трафик через шлюз — по последнему замеру зонда.

    Читаем сохранённый результат, а не зондируем на месте: метод дёргают
    экраны и preflight, а зонд — это пинги с таймаутами, им в отрисовке
    интерфейса не место. Замер делает routing_liveness_tick.
    """
    return self.store.get_state(self._RT_LINK_KEY) != "0"


def routing_engaged(self: "Routing") -> bool:
    """Должна ли маркировка быть включена в принципе — до вопроса о живости.

    Один предикат на всех, кто трогает рубильник. Реконсиляция и тик живости
    уже однажды разошлись во мнениях и спорили за него: один снимал политику,
    другой немедленно возвращал. Пока условие живёт в одном месте, разойтись
    им негде. routing.available() — это здоровье ОБВЯЗА, а не выключатель
    фичи; их легко перепутать, и тут они сведены явно.
    """
    return (self.p.routing.available()
            and self.p.settings.get_bool("app.routing.enabled", False))


def routing_probe(self: "Routing") -> str:
    """Замер прямо сейчас — АКТИВНОГО шлюза, тем путём, которым ходят
    пользователи (метка фичи, таблица фичи). Отдельно от routing_link_ok, чтобы
    было видно, где реальные пинги, а где чтение кэша."""
    targets, port = _rt_probe_targets(self)
    active = self.active_gateway()
    return self.p.routing.probe_gateway(list(targets), port,
                                        iface=active.link_if if active else "")


def _rt_probe_targets(self: "Routing") -> tuple[list[Any], int]:
    # Две цели по умолчанию: один внешний хост — сам по себе точка отказа,
    # и его заминка выглядела бы как отвал шлюза.
    targets = self.p.settings.get("app.routing.probe_targets", None) or ["77.88.8.8", "8.8.8.8"]
    port = int(self.p.settings.get("app.routing.probe_port", 53))
    return list(targets), port


def _probe_slot(self: "Routing", gw: Any, *, active: bool) -> str:
    targets, port = _rt_probe_targets(self)
    if active:
        return self.p.routing.probe_gateway(targets, port, iface=gw.link_if)
    return self.p.routing.probe_gateway(targets, port, timeout=_RT_STANDBY_TIMEOUT,
                                        iface=gw.link_if, mark=gw.mark)


def _rt_standby_interval(self: "Routing") -> int:
    """Минут между зондами резерва; 0 — каждый такт (тесты)."""
    return self.p.settings.get_int("app.routing.failover.standby_probe_minutes", 5)


def _standby_verdict(self: "Routing", gw: Any) -> str:
    """Живость РЕЗЕРВА без маячка каждые полминуты: наружу зондируем редко и
    с джиттером (строго периодический коннект с адреса шлюза — сигнатура
    для ТСПУ), а между зондами живость — по свежести хендшейка линка (это
    локальный exec, наружу ничего не уходит). Резерв «в порядке» = последний
    зонд прошёл И хендшейк свежий: такой шлюз примет нагрузку."""
    import time as _time
    nxt = self.live.standby_next
    last = self.live.standby_last
    every = self._rt_standby_interval()
    now = _time.monotonic()
    if every <= 0 or gw.id not in last or now >= nxt.get(gw.id, 0.0):
        last[gw.id] = self._probe_slot(gw, active=False)
        nxt[gw.id] = now + self.p.host.jitter(every * 60)
    # Хендшейк — всегда, и в такт зонда тоже: пройденный зонд без свежего
    # хендшейка означает, что путь ушёл не через линк (обвязка слота не на
    # месте) — такой резерв нагрузку не примет.
    age = self.p.routing.link_handshake_age(gw.link_if)
    if age is None or age > _RT_STANDBY_HANDSHAKE_MAX:
        return self.p.routing.PROBE_DOWN
    return last[gw.id]


def _standby_forget(self: "Routing", slot_id: int) -> None:
    """Забыть память зондов слота — и резервную, и активную: после смены
    роли или удаления слота кэшированный вердикт относится к другому миру."""
    self.live.standby_next.pop(slot_id, None)
    self.live.standby_last.pop(slot_id, None)
    self.live.active_probe.pop(slot_id, None)


def _rt_idle_probe_interval(self: "Routing") -> float:
    """Секунд между зондами активного слота, когда через линк никто не
    ходит; 0 — каждый такт (тесты)."""
    base = self.p.settings.get_int("app.routing.probe_seconds", 30)
    return base * float(self.p.settings.get("app.routing.probe_idle_multiplier", 10) or 0)


def _active_verdict(self: "Routing", gw: Any) -> str:
    """Живость АКТИВНОГО слота: сначала бесплатные улики, потом зонд
    (улики по счётчикам линка — одна механика с агентом шлюза).

    Вернувшийся через линк трафик пользователей — прямое доказательство пути
    ВПС → линк → шлюз → интернет → обратно, и оно сильнее зонда: зонд
    проверяет одну цель на 53-м порту, а это настоящие сессии живых людей.
    Улика засчитывается только при живом хендшейке; между зондами живость
    держит свежесть хендшейка — это локальный exec, наружу не уходит ничего.
    """
    routing = self.p.routing
    probes = self.live.active_probe
    st = routing.link_peer_state(gw.link_if)
    if st is None:
        probes.pop(gw.id, None)
        return self._probe_slot(gw, active=True)
    ep = probes.get(gw.id)
    if ep is None:
        ep = probes[gw.id] = self.p.host.evidence(_RT_RETURN_BYTES)
    fresh = st["age"] is not None and st["age"] <= _RT_STANDBY_HANDSHAKE_MAX
    result, src = ep.verdict(
        st["rx"], st["tx"], minus=lambda rx, tx: self.p.slots.minus(gw.id, rx, tx),
        probe=lambda: self._probe_slot(gw, active=True), every=self._rt_idle_probe_interval(),
        on_traffic=lambda _prev: routing.PROBE_OK, back_is_rx=True, fresh=fresh)
    if src == "cache" and not fresh:
        # кэшированный «в порядке» живёт ровно до тех пор, пока жив
        # хендшейк: молчащий шлюз обязан проявиться сам, без зонда
        return routing.PROBE_DOWN
    verdict: str = result
    return verdict


def _probe_slots(self: "Routing", slots: list[Any], active: Any) -> dict[Any, str]:
    """Все слоты разом: зонды независимы, а последовательно при лежащем
    резерве такт держал бы поток ещё на 2 × 2 с."""
    if len(slots) == 1:
        g = slots[0]
        if active is not None and active.id == g.id:
            return {g.id: _active_verdict(self, g)}
        return {g.id: _standby_verdict(self, g)}
    with ThreadPoolExecutor(max_workers=len(slots)) as pool:
        futs: dict[Any, Future[str]] = {}
        for g in slots:
            is_active = active is not None and active.id == g.id
            if self.p.reserve.is_spare(g):
                futs[g.id] = pool.submit(self.p.reserve.spare_verdict, g, is_active)
            elif is_active:
                futs[g.id] = pool.submit(_active_verdict, self, g)
            else:
                futs[g.id] = pool.submit(_standby_verdict, self, g)
        return {sid: f.result() for sid, f in futs.items()}
