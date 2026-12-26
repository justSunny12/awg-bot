"""own.py — часть пакета gateway (см. __init__): тревоги монитора шлюза
(линк, выход наружу, обвязка, VPN за шлюзом) и их отбой, перевыставленная политика,
списки локальной сети, смена ключей линка
на стороне шлюза.

Экранирование строк монитора — без кавычек.
"""
from __future__ import annotations

from typing import Final, Iterable, Mapping

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc, items, text

# ── монитор: тревоги и отбой ─────────────────────────────────────────────────

UPLINK_DOWN: Final = "⚠️ Шлюз не выходит наружу: канал не отвечает"
UPLINK_DOWN_RF: Final = ". РФ-доступ через шлюз не работает"
PLUMBING_BACK: Final = "✅ Обвязка шлюза снова в порядке"


def uplink_down(rf_down: bool) -> str:
    return UPLINK_DOWN + (UPLINK_DOWN_RF if rf_down else "")


def uplink_up(host: str) -> str:
    return f"✅ Шлюз {esc(host)} снова выходит наружу"


def _checks(checks: Iterable[str]) -> str:
    """Неисправности — «имя — подробность» через точку с запятой; одна беда, названная двумя проверками (порт 53
    занят — и обвязкой при применении, и резолвером по факту), — один раз."""
    return "; ".join(esc(c) for c in dict.fromkeys(checks))


def plumbing_broken(checks: Iterable[str]) -> str:
    return "⚠️ Обвязка шлюза неисправна: " + _checks(checks)


def transit_broken(checks: Iterable[str]) -> str:
    return "⚠️ VPN за шлюзом: " + _checks(checks)


def transit_check(c: object) -> str:
    """Проверка «VPN за шлюзом» из поля события (вид `gw_check`). Порт 53 занят чужим процессом — его имя и адрес
    словами (что из них узнано): без них администратору нечего освобождать; иное — как прежде."""
    if isinstance(c, Mapping) and c.get("note") == "failed":
        names = [n.strip() for n in str(c.get("names") or "").split(",")]
        if names[0] == "lan_port53":
            # экранирует `transit_broken`, здесь — сырой текст
            where = f" на {names[2]}" if len(names) > 2 and names[2] else ""
            who = f" «{names[1]}»" if len(names) > 1 and names[1] else ""
            return f"порт 53{where} занят чужим процессом{who} — освободи порт, затем «🚑 Восстановить»"
    return str(c)


def transit_restored(host: str, subnet: str = "") -> str:
    shown = esc(subnet or "")
    return f"✅ VPN за шлюзом ({esc(host)}" + (f", <code>{shown}</code>" if shown else "") + ") снова в порядке"


def tg_route_healed(rules: Iterable[str]) -> str:
    """Политика «Telegram → аплинк» пропала и перевыставлена; правила — как их
    назвала обвязка (без экранирования, как прежде)."""
    return ("🔧 Политика «Telegram → аплинк» пропала и перевыставлена: "
            + ", ".join(rules) + ". Обычно так делает перезапуск "
            "<code>systemd-networkd</code> — установщик шлюза запрещает ему трогать "
            "чужие правила; повторится — «🚑 Восстановить»")


def transit_lists_failed(reason: str) -> str:
    return ("⚠️ Списки локальной сети не обновились дважды подряд: "
            + (esc(reason) or "без подробностей")
            + "\nФиды — через аплинк; проверь "
            "🩺 Здоровье")


# ── смена ключей линка на шлюзе ──────────────────────────────────


# итог смены ключей линка без `auto` — отдельным сообщением (о приёме, отзыве и сроке приглашения говорит сервер)
KEYS_FAILED: Final = "⚠️ Новые ключи линка не поднялись — вернул прежние"
KEYS_SWITCHED: Final = "✅ Линк на новых ключах"


# ── шаблоны: монитор ─────────────────────────────────────────────────────────

@template(ev.evt_gateway_uplink_down)
def _uplink_down(s: Shown) -> str:
    return uplink_down(bool(s.get("rf_down")))


@template(ev.evt_gateway_uplink_up)
def _uplink_up(s: Shown) -> str:
    return uplink_up(text(s, "host"))


@template(ev.evt_gateway_plumbing_broken)
def _plumbing_broken(s: Shown) -> str:
    return plumbing_broken(str(c) for c in items(s, "checks"))


@template(ev.evt_gateway_plumbing_restored)
def _plumbing_restored(s: Shown) -> str:
    return PLUMBING_BACK


@template(ev.evt_gateway_transit_broken)
def _transit_broken(s: Shown) -> str:
    return transit_broken(transit_check(c) for c in items(s, "checks"))


@template(ev.evt_gateway_transit_restored)
def _transit_restored(s: Shown) -> str:
    return transit_restored(text(s, "host"), text(s, "subnet"))


@template(ev.evt_gateway_tg_route_healed)
def _tg_route_healed(s: Shown) -> str:
    return tg_route_healed(str(r) for r in items(s, "rules"))


@template(ev.evt_gateway_transit_lists_failed)
def _lists_failed(s: Shown) -> str:
    return transit_lists_failed(text(s, "reason"))


# ── шаблоны: ключи линка ───────────────────────────────────────────────

@template(ev.evt_gateway_link_keys_failed)
def _keys_failed(s: Shown) -> str:
    return KEYS_FAILED


@template(ev.evt_gateway_link_keys_switched)
def _keys_switched(s: Shown) -> str:
    return KEYS_SWITCHED
