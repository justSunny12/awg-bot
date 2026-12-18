"""own.py — часть пакета gateway (см. __init__): тревоги монитора шлюза
(линк, выход наружу, обвязка, VPN-транзит) и их отбой, перевыставленная политика
Telegram, списки локальной сети, бот шлюза на новом токене, смена ключей линка
на стороне шлюза и слова неудачи обновления для панели шлюза.

Экранирование строк монитора — без кавычек, слов обновления шлюза — с кавычками.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Iterable, Mapping

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.gateway.server import RETRY_WORDS
from awgbot.render.words import HOST_REFUSED, OCCUPIED, esc, esc_q, items, text, ver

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
    return "⚠️ VPN-транзит: " + _checks(checks)


def transit_check(c: object) -> str:
    """Проверка VPN-транзита из поля события (вид `gw_check`). Порт 53 занят чужим процессом — его имя и адрес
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
    return f"✅ VPN-транзит ({esc(host)}" + (f", <code>{shown}</code>" if shown else "") + ") снова в порядке"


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


# ── бот шлюза и смена ключей линка на шлюзе ──────────────────────────────────

TOKEN_SWITCHED: Final = "🤖 Бот шлюза на новом токене с сервера AWG"

# итог смены ключей линка без `auto` — отдельным сообщением (о приёме, отзыве и сроке приглашения говорит сервер)
KEYS_FAILED: Final = "⚠️ Новые ключи линка не поднялись — вернул прежние"
KEYS_SWITCHED: Final = "✅ Линк на новых ключах"


# ── обновление шлюза: слова панели ──────────────────────────────────────


def where_fleet(server: str) -> str:
    """Команда хода набора: подробности — в чате бота сервера (`server` — разметкой)."""
    return f"Подробности — в чате {server}"


def where_retry(server: str, tries: int) -> str:
    """Догон или следование: сервер повторит сам (tries — прошлых неудач)."""
    return f"Сервер AWG повторит попытку через {RETRY_WORDS[tries]}. {where_fleet(server)}"


def where_final(server: str) -> str:
    return f"Повторов больше не будет — «🔁 Повторить» в разделе обновлений {server}"


@dataclass(frozen=True)
class UpdFailed:
    """Неудачная команда обновления: цель и прежняя версия (без буквы «v»), состояние команды (`rolled_back` —
    обновлённый шлюз откатился; иначе до перезапуска не дошло), причина кодом (`wire.gwchan.reasons.UpdWhy`) и её
    данные (`need` — версия при коде, `detail` — текст системы; при коде `generation` — поколения AmneziaWG выпуска
    `release_generation` и шлюза `generation`, 0 — не известно), почему пришла команда (`fleet` — ход набора,
    `retry` — догон, сервер повторит; `final` — догон последний) и число прошлых неудач."""
    target: str
    prev: str
    state: str
    why: str
    need: str = ""
    detail: str = ""
    cause: str = "fleet"
    tries: int = 0
    generation: int = 0
    release_generation: int = 0


def upd_reason(f: UpdFailed) -> str:
    """Причина неудачи словами — теми же, что прежний шлюз писал о каждом исходе проверки и ступени (код —
    его прежняя причина; чисел, которых код не несёт, нет); кода без слов нет — пусто."""
    t, need = esc_q(ver(f.target)), esc_q(ver(f.need))
    detail = esc_q(f.detail)
    words = {
        "busy": OCCUPIED,
        "rekey": "занят: идёт смена ключей линка",
        "signature": "подпись выпуска не сошлась",
        "fetch": "GitHub не ответил" + (f": {detail}" if detail else ""),
        "install": detail or "установка не удалась",
        "host": HOST_REFUSED + (f": {detail}" if detail else ""),
        "version": "версия не читается",
        "older": f"{t} старше установленной {need} — обновление только вперёд",
        "line": f"{t} другой линии выпусков, чем сервер AWG",
        "not_release": f"шлюз — сборка не из выпуска ({esc_q(ver(f.prev))})",
        "no_release": f"выпуска {t} нет на GitHub",
        "meta": f"метаданные {t} не прочитаны",
        "barrier": f"{t} за пропущенным выпуском {need}",
        "digest": f"digest {t} у GitHub не совпал с названным сервером AWG",
        "generation": f"{t} несёт AmneziaWG поколения {f.release_generation}, у шлюза — {f.generation}"
        if f.release_generation > 0 and f.generation > 0 else f"{t} несёт другое поколение AmneziaWG, чем у шлюза",
        "no_step": f"ступени до {t} для шлюза нет",
        "not_applied": "обновление не применилось" + (" — шлюз на прежней версии" if f.state == "failed" else ""),
        "revert": "прежняя версия не вернулась",
        "silent": "обновлённый шлюз не вышел на связь за 10 минут",
    }
    return words.get(f.why, "")


def update_failed(f: UpdFailed, server: str) -> str:
    """«⚠️ Обновление до v1.3.0 не удалось — шлюз вернулся на v1.2.3: <причина>. Подробности — в чате <server>»:
    обновлённый шлюз не вышел на связь (rolled_back) — «вернулся на»; до перезапуска не дошло — «не выполнено —
    шлюз остался на». Хвост — по тому, почему пришла команда; `server` — чат бота сервера разметкой."""
    where = where_retry(server, f.tries) if f.cause == "retry" else where_final(server) if f.cause == "final" \
        else where_fleet(server)
    how = "не удалось — шлюз вернулся на" if f.state == "rolled_back" else "не выполнено — шлюз остался на"
    reason = upd_reason(f)
    return (f"⚠️ Обновление до {esc_q(ver(f.target))} {how} {esc_q(ver(f.prev))}" + (f": {reason}" if reason else "")
            + f". {where}")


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


# ── шаблоны: бот и ключи линка ───────────────────────────────────────────────

@template(ev.evt_gateway_bot_token_switched)
def _token_switched(s: Shown) -> str:
    return TOKEN_SWITCHED


@template(ev.evt_gateway_link_keys_failed)
def _keys_failed(s: Shown) -> str:
    return KEYS_FAILED


@template(ev.evt_gateway_link_keys_switched)
def _keys_switched(s: Shown) -> str:
    return KEYS_SWITCHED
