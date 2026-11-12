"""_link.py — линк, обвязка, ядро и версии — что агент видит на хосте."""
from __future__ import annotations

import ipaddress
import time
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw.host._ports import Check, Rec
from awgbot.agent.gw.host.keys import log
from awgbot.common.gwchan import gwchecks as gc

if TYPE_CHECKING:
    from awgbot.agent.gw.host.ops import Host

# Статические пробы — modinfo, обход ядер, SMART, включённость юнита — меняются
# руками и редко; по тику берём из кэша, а «Статус»/«Монитор здоровья»/старт
# снимают живьём (кэш сбрасывает монитор). Прежний кэш убирали за то, что после
# обновления модуля он врал 10 минут; теперь у него есть сброс по кнопке.
_STATIC_TTL: Final = 45 * 60

def link_status(h: "Host") -> tuple[bool, float | None, int, int]:
    """(интерфейс поднят, возраст хендшейка в сек | None, rx, tx) — одним
    вопросом core (`iface.show`): хендшейк и счётчики в нём же."""
    return h.p.guard.link_state(h.p.conf().link_if)


def plumbing_checks(h: "Host") -> list[Check]:
    g, mem, check = h.p.guard, h.p.mem, h.p.kinds.check
    conf = h.p.conf()
    checks: list[Check] = []
    try:
        fwd = h.p.files.read("/proc/sys/net/ipv4/ip_forward").strip() == "1"
        checks.append(check(gc.CHECK_IP_FORWARD, fwd,
                            "" if fwd else "выключен — транзита пользователей нет"))
    except Exception:                                # noqa: BLE001
        checks.append(check(gc.CHECK_IP_FORWARD, None, "не прочитался"))

    # Вся обвязка — одна nft-таблица (gwguard): MASQUERADE, изоляция,
    # метки Telegram, защита самого устройства от туннеля. Одним `nft -j list table`.
    info: Rec | None
    try:
        info = g.table_info()
    except g.Error as e:
        info = None
        checks.append(check(gc.CHECK_GUARD, None, str(e)))
    else:
        if info is None:
            checks.append(check(
                gc.CHECK_GUARD, False,
                "нет — обвязка снята; «🚑 Восстановить»"))
    mem.set_attr("_guard_info", info)
    if info is not None:
        nets = info["sets"].get("tunnel_nets4", set())
        client_subnet = g.client_subnet()   # conf агента или юнит обвязки
        if client_subnet:
            ok = client_subnet in nets
            checks.append(check(
                gc.CHECK_MASQ_ISOLATION, ok,
                "" if ok else (f"{client_subnet} нет в tunnel_nets4 — сервер AWG пришлёт подсеть сам; "
                               "не приходит — проверь «🔧 Канал конфигурации» на главном экране бота шлюза")))
        else:
            checks.append(check(gc.CHECK_MASQ_ISOLATION, None,
                                "подсеть пользователей неизвестна (нет конфигурации с сервера AWG) — "
                                "проверка выключена"))
        missing_chains = [c for c in g.CHAINS if c not in info["chains"]]
        checks.append(check(gc.CHECK_CHAINS, not missing_chains,
                            "" if not missing_chains else
                            "нет: " + ", ".join(missing_chains)))
        pol = g.iptables_forward_policy()
        ok_fwd: bool | None = pol == "accept"
        if not ok_fwd:
            # чужая политика DROP; раздел 3a скрипта открывает транзит своим
            # интерфейсам в той же цепочке. Есть наши ACCEPT для линка —
            # транзит идёт, и красная проверка была бы ложной тревогой.
            acc = g.forward_accepts()
            # политика и разрешения — один ответ core: не прочитался (None) — вердикта нет, какой бы
            # ни вышла политика («цепочки нет» при отказе — не факт); красная или зелёная проверка
            # без факта — ложный ответ. Цепочки нет (pol None при прочитанном ответе) — мешать нечему
            ok_fwd = None if acc is None else (pol is None or {f"i:{conf.link_if}", f"o:{conf.link_if}"} <= acc)
        checks.append(check(gc.CHECK_FORWARD_POLICY, ok_fwd,
                            "" if ok_fwd else
                            "не проверено: цепочка FORWARD не прочиталась" if ok_fwd is None else
                            f"ip filter FORWARD: {pol} — drop чужой таблицы "
                            "перекрывает транзит пользователей"))
    # Включённость юнита меняется только руками — статический ярус (45
    # мин, кнопки «Статус»/«Монитор здоровья» сбрасывают), а не exec на тик.
    enabled = h.p.hooks._unit_enabled()
    checks.append(check(gc.CHECK_UNIT, enabled,
                        "" if enabled else
                        f"{conf.unit} не включён — перезапуск сервера не восстановит обвязку"))
    # Политика «Telegram → аплинк»: без неё метка стоит, а пакеты агента
    # уходят провайдеру локальной сети — Telegram недоступен, агент молчит.
    # Аплинк (автодетект — три exec) и состояние политики запоминаем на
    # тик: heal возьмёт их отсюда, а не снимет заново.
    uplink = g.uplink_interface()
    upol: Any = g.uplink_policy(uplink) if uplink else None
    mem.put("_uplink_state", (uplink, upol))
    if uplink:
        ok = upol["rule"] and upol["route"]
        lack = [n for n, v in (("правило по метке", upol["rule"]),
                               (f"маршрут в {uplink}", upol["route"])) if not v]
        checks.append(check(gc.CHECK_UPLINK_POLICY, ok,
                            "" if ok else "нет: " + ", ".join(lack) + f"; {gc.SELF_HEAL_TAIL}"))
        # Маскарад в аплинк: без него локальный пакет уходит в туннель с
        # адресом локальной сети, и ВПС его отбрасывает — Telegram через ВПС
        # не проходит. На прежнем шлюзе это делало чужое правило прежней
        # схемы, чистая установка без него нема.
        info = mem.get("_guard_info")
        if info is not None:
            masq = uplink in info.get("masq_ifaces", set())
            checks.append(check(gc.CHECK_UPLINK_MASQ, masq,
                                "" if masq else f"нет маскарада на {uplink}: пакеты агента "
                                "уходят в туннель с локальным адресом — «🚑 Восстановить»"))
    else:
        checks.append(check(gc.CHECK_UPLINK_POLICY, None, "аплинк не найден"))
    # Маскарад пользователей привязан к интерфейсу маршрута по умолчанию на
    # момент применения. Переехал маршрут (OMV собрал bridge или bond) —
    # правило стоит на прежнем интерфейсе, РФ-доступ у всех молчит, а зонд
    # с адреса устройства проходит. Ловим по факту и перевыставляем обвязку
    # (скрипт берёт интерфейс заново).
    info = mem.get("_guard_info")
    route = g.default_route()       # один `ip -j` на тик: интерфейс и шлюз вместе
    wan = route["dev"]
    if info is not None and wan and wan not in (uplink, conf.link_if):
        masq_ifaces = info.get("masq_ifaces", set())
        ok = not masq_ifaces or wan in masq_ifaces
        mem.put("_masq_stale", not ok)
        checks.append(check(gc.CHECK_CLIENT_MASQ, ok,
                            "" if ok else f"маршрут по умолчанию через {wan}, а маскарад "
                            f"пользователей стоит на другом интерфейсе; {gc.SELF_HEAL_TAIL}"))
    router = router_masq_check(h, info, route)
    if router is not None:
        checks.append(router)
    return checks


def router_masq_check(h: "Host", info: Rec | None, route: Rec) -> Check | None:
    """Маскарад соседей к роутеру (VPN-транзит и подсети других шлюзов):
    адрес в правиле таблицы против роутера сейчас — шлюза маршрута по
    умолчанию внутри своих подсетей, как его берёт скрипт (ROUTER4).
    Разошлись (DHCP шлюза сменил адрес роутера, роутер ушёл из сети) —
    флаг для тика: перевыставить обвязку, скрипт возьмёт адрес заново.
    Файл статуса без ROUTER= — последний прогон обвязки был до 3.3.0, а
    копия скрипта уже новая (её обновление агента кладёт вместе с ним) —
    тот же флаг. Шлюз слота не
    подтверждён или маршрута по умолчанию нет — «не проверено». Без
    VPN-транзита или соседей проверки нет. Группа «svc» — без уведомлений:
    соседи — не авария обвязки."""
    g, mem = h.p.guard, h.p.mem
    mem.put("_router_masq_stale", False)
    if info is None or not g.lan_mode() or not g.unit_env("PEER_LAN_NETS").split():
        return None

    def check(ok: bool | None, detail: str, stale: bool = False) -> Check:
        mem.put("_router_masq_stale", stale)
        return h.p.kinds.check(gc.CHECK_ROUTER_MASQ, ok, detail, group="svc")
    closed = "сам роутер подсетям других шлюзов не открыт"
    status = g.script_status()
    if status.get("GW_STATUS") in ("foreign", "unconfirmed"):
        return check(None, "шлюз слота не подтверждён, обвязка не установлена")
    if "ROUTER" not in status:
        return check(False, "обвязка старого образца: сам роутер из подсетей других шлюзов недоступен; "
                     "обвязка перевыставится в ближайшие минуты", True)
    if not route.get("present"):
        return check(None, "маршрута по умолчанию нет: адрес роутера не узнать")
    have = sorted(info.get("router_masq", set()))
    via = route.get("via") or ""
    if not via:
        if have:
            return check(False, f"у маршрута по умолчанию нет шлюза: правило к {have[0]} лишнее; "
                         "обвязка перевыставится в ближайшие минуты", True)
        return check(None, f"адрес роутера не определён: у маршрута по умолчанию нет шлюза — {closed}")
    if not in_own_nets(h, via):
        if have:
            return check(False, f"роутер вне локальной сети шлюза: правило к {have[0]} лишнее; "
                         "обвязка перевыставится в ближайшие минуты", True)
        return check(None, f"роутер вне локальной сети шлюза: {via} — {closed}")
    if have == [via]:
        return check(True, f"роутер {via}")
    if have:
        return check(False, f"правило к {have[0]}, а роутер теперь {via}; обвязка перевыставится в ближайшие минуты", True)
    return check(False, f"правила нет: сам роутер {via} подсетям других шлюзов не открыт; "
                 "обвязка перевыставится в ближайшие минуты", True)


def router_masq_stale_now(h: "Host") -> bool:
    """Перепроверка флага перед реассертом — на свежем состоянии: флаг
    ставился по снимку начала тика, а прогон обвязки (после обновления,
    применения документа) мог закончиться посреди тика и уже всё
    поправить — реассерт по устаревшему снимку дал бы лишний второй
    прогон. Прогон идёт сейчас (activating — его отсекает и reassert_guarded)
    или nft не ответил — не реассертим: итог увидит следующий тик."""
    g, mem = h.p.guard, h.p.mem
    try:
        if g.unit_state().get("ActiveState") == "activating":
            return False
        router_masq_check(h, g.table_info(), g.default_route())
    except g.Error as e:
        log.warning("gateway: перепроверка маскарада к роутеру не удалась: %s", e)
        mem.pop("_router_masq_stale", None)
        return False
    return bool(mem.pop("_router_masq_stale", False))


def in_own_nets(h: "Host", addr: str) -> bool:
    """Адрес внутри одной из своих подсетей (LAN_SUBNETS юнита)."""
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    for raw in h.p.guard.unit_env("LAN_SUBNETS").split():
        try:
            if ip in ipaddress.IPv4Network(raw, strict=False):
                return True
        except ValueError:
            continue
    return False


def unit_enabled(h: "Host") -> bool:
    mem = h.p.mem
    c = mem.get("_unit_enabled_cache")
    if c and time.monotonic() - c[0] < _STATIC_TTL:
        return bool(c[1])
    # как код 0 у `systemctl is-enabled`: включён, в том числе статически или через другой юнит
    state = h.p.guard.unit_state()
    if not state:
        # core или systemctl не ответили: красную проверку на 45 минут в кэш не кладём —
        # отвечаем прежним, без прежнего — «включён» (тревога без факта хуже)
        return bool(c[1]) if c else True
    enabled = state.get("UnitFileState") in ("enabled", "enabled-runtime", "static",
                                             "indirect", "generated", "transient", "alias")
    mem.put("_unit_enabled_cache", (time.monotonic(), enabled))
    return enabled


def uplink_policy_heal(h: "Host") -> list[str]:
    """Перевыставить правило/маршрут аплинка, если пропали (см. gwguard).
    Каждый тик: аплинк — тот, что только что определил plumbing_checks
    (автодетект на тик один); вне тика — свой. Что стоит, core читает сам
    внутри `gw_policy_put` и ставит только недостающее."""
    g = h.p.guard
    state = h.p.mem.pop("_uplink_state", None)
    uplink = g.uplink_interface() if state is None else state[0]
    if not uplink:
        return []
    fixed = g.uplink_policy_ensure(uplink)
    if fixed:
        log.warning("gateway: политика аплинка перевыставлена: %s", ", ".join(fixed))
    return fixed
