"""st_routing.py — ключи доступа через шлюзы: выбор слота, списки, живость слотов, источники списков.

Живость 4.2.0 хранила ключами, 5.0.0 — строками: слота (`routing_slot`) и источника (`routing_source`).
"""
from __future__ import annotations

import json
from hashlib import sha256
from typing import Final

from ..errors import MoveError
from ..move.rows import Rows, Value
from ..source.conf import Conf
from ..source.state import Key, State
from .keys import Around, Fates, Rule, count, flag, iso, same, text

_ITDOG: Final = "https://raw.githubusercontent.com/itdoginfo/allow-domains/main"
# умолчание 4.2.0, когда список в настройках пуст
HOME_URLS: Final = (f"{_ITDOG}/Russia/outside-dnsmasq-ipset.lst",
                    "https://raw.githubusercontent.com/UnRKN/ru-blocklist/main/ru-blocklist.txt")


def _slot(value: str, around: Around) -> str | None:
    """Номер слота, который есть: запасные номера пары и зоны (29, 30) и снятый слот 5.0.0 не выберет."""
    if not count(value):
        raise ValueError
    return value if int(value) in around.slots else None


def _link_ok(value: str, around: Around) -> str:
    """Шлюзы ещё на 4.2.0: пока они не обновлены, ни один слот не пригоден."""
    if not flag(value):
        raise ValueError
    return "0" if around.slots else value


def _infra_bad(_value: str, _around: Around) -> str:
    """4.2.0 хранила текст отказа, 5.0.0 — операцию и код: остаётся «отказ был»."""
    return json.dumps({"code": "", "op": "", "os": ""})


def _feeds_due(value: str, around: Around) -> str | None:
    """Когда снова собирать фиды; самих фидов нет — собирать сразу."""
    if not count(value):
        raise ValueError
    return value if around.feeds else None


RULES: Final[dict[str, Rule]] = {
    "routing_active_gateway": Rule("st_routing", _slot),
    "routing_manual_hold": Rule("st_routing", _slot),
    "routing_switched_at": Rule("st_routing", same(iso)),
    "routing_link_ok": Rule("st_routing", _link_ok),
    "routing_lists_updated_at": Rule("st_routing", same(count)),
    "routing_host_boot_id": Rule("st_routing", same(text)),
    "rt_infra_bad": Rule("st_routing", _infra_bad),
    "rt_infra_announced": Rule("st_routing", same(flag)),
    "gwlink_lan_feeds_at": Rule("st_routing", _feeds_due),
    "gwlink_lan_feeds_miss": Rule("st_routing", same(count)),
}
LEFT: Final = frozenset({"routing_link_up_streak", "routing_link_announced", "routing_lists_next", "routing_host_boot_at"})
# формы, из которых складываются строки таблиц
_SLOT: Final = ("routing_gw_<N>_up_streak", "routing_gw_<N>_announced", "routing_gw_<N>_down_since")
_SOURCE: Final = ("rt_src_n:<fp>", "rt_src_bad2:<fp>", "rt_src_err:<fp>", "rt_src_fails:<fp>", "rt_src_said:<fp>")
ROWS: Final = frozenset((*_SLOT, *_SOURCE))


def sources(conf: Conf) -> tuple[str, ...]:
    """Адреса общих списков, как их читала 4.2.0: повтор адреса — один источник."""
    found = conf.get("app.routing.lists_home_urls")
    urls = [u for u in found if isinstance(u, str) and u] if isinstance(found, list) else []
    return tuple(dict.fromkeys(urls)) or HOME_URLS


def source_print(url: str) -> str:
    """Отпечаток адреса в именах ключей 4.2.0."""
    return sha256(url.encode()).hexdigest()[:12]


def _by(state: State, forms: tuple[str, ...], param: str) -> dict[str, dict[str, Key]]:
    out: dict[str, dict[str, Key]] = {}
    for form in forms:
        for key in state.of(form):
            out.setdefault(key.params[param], {})[form] = key
    return out


def _number(found: dict[str, Key], form: str) -> int:
    key = found.get(form)
    if key is None:
        return 0
    if not count(key.value):
        raise MoveError(f"server_state.{form}", "value")
    return int(key.value)


def _word(found: dict[str, Key], form: str) -> str:
    """Вид беды источника; незнакомое слово — беды нет: первый же поход по спискам скажет сам."""
    key = found.get(form)
    return key.value if key is not None and key.value in ("down", "gone", "empty") else ""


def slot_rows(state: State, around: Around, fates: Fates) -> Rows:
    """Живость слотов. О недоступности не сказано ни одному: впереди новый повод — шлюзу нужно обновление."""
    out: list[tuple[Value, ...]] = []
    for n, found in sorted(_by(state, _SLOT, "N").items(), key=lambda x: int(x[0])):
        for form in found:
            fates.add("moved" if int(n) in around.slots else "slotless", form)
        if int(n) in around.slots:
            since = _number(found, _SLOT[2])
            out.append((int(n), _number(found, _SLOT[0]), "0", str(since) if since else ""))
    return Rows("routing_slot", ("slot_id", "up_streak", "announced", "down_since"), out)


def source_rows(state: State, around: Around, fates: Fates) -> Rows:
    """Источники списков: у 4.2.0 — отпечаток адреса, у 5.0.0 — сам адрес. Источник, убранный из настроек, остаётся."""
    urls: dict[str, str] = {}
    for url in around.sources:
        print_ = source_print(url)
        if print_ in urls:
            raise MoveError("app.routing.lists_home_urls", "value")
        urls[print_] = url
    out: list[tuple[Value, ...]] = []
    for print_, found in sorted(_by(state, _SOURCE, "fp").items()):
        for form in found:
            fates.add("moved" if print_ in urls else "left", form)
        if print_ in urls:
            out.append((urls[print_], _number(found, _SOURCE[0]), _word(found, _SOURCE[1]), "",
                        _number(found, _SOURCE[3]), _word(found, _SOURCE[4])))
    return Rows("routing_source", ("url", "last_count", "bad", "err", "fails", "said"), out)
