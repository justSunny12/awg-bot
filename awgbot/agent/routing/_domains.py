"""_domains.py — личный список доменов профиля: добавление пачкой с досевом набора,
удаление, очистка."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from awgbot.agent.routing import domains as domain_routing

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing

_RT_PRESEED_BUDGET = 10.0             # с на весь досев: правило «наружу ≤ 10 с»
_RT_PRESEED_ASK = 3.0                 # с на один запрос (внутри общего предела)


@dataclass
class Added:
    """Разбор пачки: что взято; что нет — (как ввёл, причина для человека, причина
    договора); сколько не влезло в потолок; потолок; из взятого — направлено сразу
    и при первом запросе устройства."""
    added: list[str] = field(default_factory=list)
    rejected: list[tuple[str, str, str]] = field(default_factory=list)
    over_limit: int = 0
    limit: int = 0
    routed_now: int = 0
    routed_later: int = 0


def routing_domains(self: "Routing", client_id: int) -> list[str]:
    return self.store.domains(client_id)


def routing_add_domains(self: "Routing", client_id: int, text: str) -> Added:
    """Добавить домены пачкой. Возвращает разбор: что взято, что отброшено.

    Пользователь вставляет списком из мессенджера, и молча проглотить часть
    нельзя — он должен видеть причину по каждой строке, иначе решит, что
    кнопка сломана.
    """
    limit = int(self.p.settings.get("app.routing.user_domains_max", 100))
    accepted, rejected = domain_routing.parse_entries(
        text, denylist=self.p.denylist())
    existing = set(self.store.domains(client_id))
    free = max(0, limit - len(existing))
    added: list[str] = []
    over = 0
    for dom in accepted:
        if dom in existing:
            rejected.append((dom, domain_routing.DUPLICATE_TEXT, "duplicate"))
            continue
        if len(added) >= free:
            over += 1
            continue
        if self.store.add(client_id, dom, self.clock.moment()):
            added.append(dom)
    routed = 0
    if added:
        self.reconcile_routing()
        routed = _routing_preseed(self, added)
    return Added(added=added, rejected=rejected,
                 over_limit=over, limit=limit,
                 routed_now=routed, routed_later=len(added) - routed)


def _routing_preseed(self: "Routing", domains: list[str]) -> int:
    """Наполнить набор адресами только что добавленных доменов: спросить о
    них dnsmasq бота. Возвращает, сколько доменов направлено сразу.

    Без этого набор для домена пуст до первого DNS-запроса пользователя, а его
    не будет, пока не истечёт кэш браузера, — со стороны выглядит как
    «добавил, но не работает; потом само заработало».

    В набор бот НИЧЕГО не пишет. Реконсиляция только что перезапустила
    dnsmasq с новыми строками `ipset=/домен/vpn_uN`, и бот задаёт ему
    A-запрос по каждому домену, как устройство: dnsmasq кладёт адреса ответа
    в набор сам — директива действует на любой ответ, кто бы ни спросил
    (man dnsmasq, --ipset: «Places the resolved IP addresses of queries for
    one or more domains in the specified Netfilter IP set»; клиента
    директива не различает, как и --nftset). Поэтому в наборе ровно то, что
    dnsmasq отдаст устройству, и расхождения с ним нет — прежний резолв
    системным резолвером его давал (CDN крутит адреса).

    Последовательно и с общим пределом на весь досев (правило «наружу
    ≤ 10 с»): пользователь ждёт ответа бота, а молчащий dnsmasq иначе
    держал бы его по таймауту на каждый домен. Домен, на котором предел
    исчерпан, и все следующие не спрашиваем — они направятся при первом
    запросе устройства. Параллельно не спрашиваем: пачка одновременных
    запросов к апстриму рискует попасть под его ограничение частоты.

    «Направлен сразу» — в ответе есть A-записи (их dnsmasq и положил в
    набор). Нет ответа, NXDOMAIN, ответ без A — направится при первом
    запросе. Ошибки досева добавление не срывают: набор всё равно наполнится
    по запросам пользователя.

    Досева нет, когда некуда спрашивать: маршрутизация недоступна или
    выключена, реконсиляция не применилась (строк `ipset=` в dnsmasq нет),
    резолвера бота на хосте нет (адресов резолвера пользователей пусто).
    """
    routing = self.p.routing
    if not domains or not routing.available():
        return 0
    if not self.p.settings.get_bool("app.routing.enabled", False) or self.store.get_state(self._RT_INFRA_BAD):
        return 0
    addrs = self.p.host.listen_addrs()
    if not addrs:
        return 0
    deadline = self.p.host.monotonic() + _RT_PRESEED_BUDGET
    routed = 0
    for dom in domains:
        left = deadline - self.p.host.monotonic()
        if left <= 0:
            break
        if routing.ask_dnsmasq(addrs[0], dom, timeout=min(_RT_PRESEED_ASK, left)):
            routed += 1
    return routed


def routing_remove_domain(self: "Routing", client_id: int, domain: str) -> bool:
    removed = self.store.remove(client_id, domain)
    if removed:
        self.reconcile_routing()
    return removed


def routing_clear_domains(self: "Routing", client_id: int) -> int:
    n = self.store.clear(client_id)
    if n:
        self.reconcile_routing()
    return n
