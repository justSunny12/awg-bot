"""bind.py — привязка своего экземпляра резолвера сервера по факту: вердикт, тревога тактом, замечание при старте.

Судятся все адреса экземпляра — резолвера пользователей и перехвата обвязки — в любом режиме выдачи: перехват
слушает тот же процесс, и в режиме `public` пользователи, у которых в конфиге чужой резолвер, остаются без DNS,
когда его порт держит не он. Проба «адрес отвечает» этого не видит: системная служба dnsmasq на всех адресах отвечает
и на нашем. Поэтому судим по факту привязки (`dns.resolver_bind`), и сначала — чужих держателей при любом состоянии
юнита: свой при занятом адресе не поднимается и крутится в перезапуске, и «юнит не запущен» спрятало бы держателя.
Своим считается и держатель в группе своего юнита (главный процесс на перезапуске не узнан). Дальше: юнит не
запущен — беда; запущен, а адрес не держит никто — тоже беда (экземпляр с bind-interfaces без адреса не стартует,
значит не прошёл перезапуск после смены файлов), кроме первых `RESOLVER_GRACE_S` секунд после запуска юнита: systemd
считает его запущенным раньше, чем dnsmasq займёт адреса, и после перезагрузки или обновления агент и резолвер
стартуют вместе. Это окно — «ждём»: тревога не копит такт, замечание при старте не пишется — ни о привязке, ни о молчании
резолвера пользователей (проба молчит по той же причине, и её такт тоже не в счёт); сколько юнит запущен, не
узнать — льготы нет. Все адреса держит свой — работает.
Замечание при старте молчит и о юните, который ещё поднимается (запуск идёт или он ждёт перезапуска): после загрузки
экземпляр стартует раньше, чем встанут адреса интерфейсов, падает на чужом для него адресе и перезапускается, пока
адрес не появится. Такт этого не прощает: «поднимается» два такта подряд — беда «юнит не запущен», как и прежде.
Системную службу dnsmasq монитор не выключает и свой юнит не перезапускает — только называет, что сделать; если
системная служба — DNS самого сервера, совета выключить её нет.

Тревога — по образцу соседней тревоги резолвера пользователей: та же беда два такта подряд (перезапуск экземпляра
на одном такте выглядит как «юнит не запущен»), одно слово на беду, восстановление — одно слово. Беда «юнит не
запущен» не идёт вторым словом, только когда тревога резолвера пользователей сказана с той же подсказкой в режиме
`private` и адреса беды — её адреса: о перехвате та тревога не говорит.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final, Literal

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.resolver._host import Host
from awgbot.agent.resolver.model import BindWhy
from awgbot.agent.resolver.store import Store
from awgbot.core.dns.model import RESOLVER_GRACE_S, DnsBind
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.resolver")

ALL: Final = "0.0.0.0"
THREAD: Final = "dns_bind"


@dataclass(frozen=True)
class Problem:
    """Беда привязки: вид, адреса экземпляра, которых она касается, имя держателя (не узнать — `None`)."""
    why: BindWhy
    addrs: tuple[str, ...]
    proc: str | None

    def mark(self) -> str:
        return f"{self.why}:{','.join(self.addrs)}:{self.proc or ''}"


# «ok» — все адреса держит свой; «idle» — у экземпляра нет адресов; «wait» — юнит только что запущен, адреса ещё
# занимаются, или (только в суде для старта) юнит ещё поднимается; None — не узнать (systemd промолчал)
Verdict = Problem | Literal["ok", "idle", "wait"] | None


def addrs_of(b: DnsBind) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(a) for a in (*b.users, *b.intercept)))


def judge(b: DnsBind, *, start: bool = False) -> Verdict:
    """`start` — суд для замечания при старте: юнит, который поднимается (`starting` — запуск или пауза перед
    перезапуском), там «ждём», а не «не запущен». Такт судит без него: долгое «поднимается» — та же беда «юнит не
    запущен» по прежним срокам тревоги."""
    addrs = addrs_of(b)
    if not addrs:
        return "idle"
    own = {str(a) for a in b.own} | {str(h.addr) for h in b.holders if h.group == "own_unit"}
    free = () if ALL in own else tuple(a for a in addrs if a not in own)
    for holder in b.holders:                      # держатель своей группы уже в `own`: его адреса не в `free`
        hit = tuple(a for a in free if str(holder.addr) in (a, ALL))
        if hit:
            if holder.group == "system_dnsmasq":
                return Problem("host_dns" if b.host_dns else "system_dnsmasq", hit, holder.proc)
            return Problem("taken", hit, holder.proc)
    if b.active is None:
        return None
    if b.active is False:
        return "wait" if start and b.starting else Problem("unit_inactive", addrs, None)
    if not free:
        return "ok"
    if b.up_s is not None and b.up_s < RESOLVER_GRACE_S:
        return "wait"
    return Problem("not_bound", free, None)


def covered(problem: Problem, down: tuple[str, ...]) -> bool:
    """Беду «юнит не запущен» уже назвала тревога (или замечание) резолвера пользователей об адресах `down`."""
    return problem.why == "unit_inactive" and bool(down) and set(problem.addrs) <= set(down)


class BindWatch:
    def __init__(self, *, store: Store, host: Host, events: Emitter,
                 told_down: Callable[[], tuple[str, ...]]) -> None:
        """`told_down` — адреса, о которых тревога резолвера пользователей сказала «служба не активна»."""
        self._store: Final = store
        self._host: Final = host
        self._events: Final = events
        self._told_down: Final = told_down

    def fact(self) -> DnsBind | None:
        """Привязка со слов хоста — одно чтение на такт и на замечания; отказ — `None`."""
        try:
            return self._host.resolver_bind()
        except HostRefused as e:
            log.info("резолвер: привязка экземпляра не прочитана: %s", e)
            return None

    def tick(self, fact: DnsBind | None) -> None:
        """`fact` — привязка, прочитанная в начале такта (`fact()`)."""
        if fact is None:
            return
        verdict = judge(fact)
        if verdict is None or verdict == "wait":      # ни такта беды, ни восстановления: судить рано
            return
        with self._store.snapshot():
            told, seen = self._store.bind_told(), self._store.bind_seen()
        if isinstance(verdict, Problem):
            mark = verdict.mark()
            if mark == told:
                self._store.bind_seen_put("")
                return
            if seen != mark:
                self._store.bind_seen_put(mark)
                log.warning("резолвер: привязка экземпляра — %s (%s), проверю на следующем такте", verdict.why,
                            ", ".join(verdict.addrs))
                return
            if covered(verdict, self._told_down()):
                return
            fields: dict[str, object] = {"addresses": list(verdict.addrs)}
            if verdict.proc:
                fields["proc"] = verdict.proc
            with self._store.tx():
                self._store.bind_told_put(mark)
                self._store.bind_seen_put("")
                self._events.emit(ev.evt_dns_bind_failed, verdict.why, fields)
            return
        self._store.bind_seen_put("")
        if not told:
            return
        with self._store.tx():
            self._store.bind_told_put("")
            if verdict == "ok":
                self._events.emit(ev.evt_dns_bind_restored, "", {"addresses": list(addrs_of(fact))})
            else:                                       # адресов не осталось: беда кончилась без слов
                self._events.withdraw(THREAD)


__all__ = ["ALL", "BindWatch", "Problem", "THREAD", "Verdict", "addrs_of", "covered", "judge"]
