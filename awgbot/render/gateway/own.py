"""own.py — часть пакета gateway (см. __init__): тревоги монитора шлюза
(линк, выход наружу, обвязка, VPN за шлюзом) и их отбой, перевыставленная политика,
списки локальной сети, смена ключей линка
на стороне шлюза.

Экранирование строк монитора — без кавычек.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Iterable, Mapping

from awgbot.proto import events as ev
from awgbot.proto.types import Moment
from awgbot.render.events import Shown, template
from awgbot.render.gateways import checknotes, checks
from awgbot.render.words import esc, items, os_line, text

# ── монитор: тревоги и отбой ─────────────────────────────────────────────────

UPLINK_DOWN: Final = "⚠️ Шлюз не выходит наружу: канал не отвечает"
UPLINK_DOWN_RF: Final = ". РФ-доступ через шлюз не работает"
PLUMBING_BACK: Final = "✅ Обвязка шлюза снова в порядке"


def uplink_down(rf_down: bool) -> str:
    return UPLINK_DOWN + (UPLINK_DOWN_RF if rf_down else "")


def uplink_up(host: str) -> str:
    return f"✅ Шлюз {esc(host)} снова выходит наружу"


@dataclass(frozen=True)
class _Note:
    """Пояснение проверки из поля события (вид `gw_check`): имена там — одной строкой через запятую, момента нет."""
    code: str
    names: tuple[str, ...]
    number: int | None
    since: Moment | None = None


def check_words(c: object) -> str:
    """Проверка из поля события словами (HTML): «имя — пояснение»; порт 53 занят чужим процессом — одними словами: беда
    одна, а называют её и обвязка, и резолвер. Незнакомый код (шлюз новее) — общим словом, без пояснения — одно имя."""
    if not isinstance(c, Mapping):
        return esc(checks.OTHER)
    names = tuple(n.strip() for n in str(c.get("names") or "").split(",") if n.strip())
    number = c.get("number")
    note = _Note(str(c.get("note") or ""), names, number if isinstance(number, int) else None)
    if note.code == "failed" and names[:1] == ("lan_port53",):
        # пустого имени процесса в перечне не видно: адрес — всегда последним
        full = tuple(n.strip() for n in str(c.get("names")).split(","))
        return esc(checknotes.port53(full))
    said = checknotes.note(note)
    name = esc(checks.name(str(c.get("code") or "")))
    return f"{name} — {said}" if said else name


def _checks(found: Iterable[object]) -> str:
    """Неисправности через точку с запятой; одна беда, названная двумя проверками, — один раз."""
    return "; ".join(dict.fromkeys(check_words(c) for c in found))


def plumbing_broken(found: Iterable[object]) -> str:
    return "⚠️ Обвязка шлюза неисправна: " + _checks(found)


def transit_broken(found: Iterable[object]) -> str:
    return "⚠️ VPN за шлюзом: " + _checks(found)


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


LISTS_WHY: Final[Mapping[str, str]] = {
    "no_helper": "помощник списков на шлюзе не найден", "failed": "обновление не прошло",
    "busy": "идёт другое обновление", "channel": "списки возит сервер AWG",
}


def transit_lists_failed(reason: str, os: str = "") -> str:
    """`os` — строка текста системы (разметка)."""
    return ("⚠️ Списки локальной сети не обновились дважды подряд: "
            + LISTS_WHY.get(reason, LISTS_WHY["failed"]) + (f"\n{os}" if os else "")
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
    return plumbing_broken(items(s, "checks"))


@template(ev.evt_gateway_plumbing_restored)
def _plumbing_restored(s: Shown) -> str:
    return PLUMBING_BACK


@template(ev.evt_gateway_transit_broken)
def _transit_broken(s: Shown) -> str:
    return transit_broken(items(s, "checks"))


@template(ev.evt_gateway_transit_restored)
def _transit_restored(s: Shown) -> str:
    return transit_restored(text(s, "host"), text(s, "subnet"))


@template(ev.evt_gateway_tg_route_healed)
def _tg_route_healed(s: Shown) -> str:
    return tg_route_healed(str(r) for r in items(s, "rules"))


@template(ev.evt_gateway_transit_lists_failed)
def _lists_failed(s: Shown) -> str:
    return transit_lists_failed(text(s, "reason"), os_line(s))


# ── шаблоны: ключи линка ───────────────────────────────────────────────

@template(ev.evt_gateway_link_keys_failed)
def _keys_failed(s: Shown) -> str:
    return KEYS_FAILED


@template(ev.evt_gateway_link_keys_switched)
def _keys_switched(s: Shown) -> str:
    return KEYS_SWITCHED
