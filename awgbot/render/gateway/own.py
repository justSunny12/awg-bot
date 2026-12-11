"""own.py — часть пакета gateway (см. __init__): шлюз о себе — тревоги монитора
(линк, выход наружу, обвязка, VPN-транзит) и их отбой, перевыставленная политика
Telegram, списки локальной сети, вопрос ждёт ответа и снят, бот шлюза на новом
токене, смена ключей линка на стороне шлюза, обновление шлюза по команде сервера
(слова причин неудачи и строка неудачи — одни у уведомления и у строки панели шлюза).

Слова те же, что у строк на месте выпуска (`agent/gw/mon/_alerts`,
`agent/gw/lan/_feeds`, `agent/gw/channel/rekey`, `agent/gw/cfg/_rekey`,
`agent/gw/cfg/_rksearch`) и у прежних функций текста (`domain/notices/fleet`,
`bot/texts/gateway/ask`): там они теперь берутся отсюда. Экранирование — каким
пользовалось прежнее место: строки монитора — без кавычек, слова обновления
шлюза — с кавычками. Чат бота сервера — меткой ссылки `server_bot` (адрес — по
имени бота тем же правилом, что у чата бота шлюза).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Iterable, Mapping

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.gateway.server import RETRY_WORDS, SERVER_CHAT
from awgbot.render.words import HOST_REFUSED, OCCUPIED, esc, esc_q, items, num, text, ver

# ── монитор: тревоги и отбой ─────────────────────────────────────────────────

LINK_DOWN: Final = "🚨 Линк до сервера AWG мёртв: хендшейка нет дольше допустимого"
LINK_DOWN_RF: Final = ". РФ-доступ у пользователей не работает"
LINK_UP: Final = "✅ Линк до сервера AWG ожил, хендшейк свежий"
UPLINK_DOWN: Final = "⚠️ Шлюз не выходит наружу: канал не отвечает"
UPLINK_DOWN_RF: Final = ". РФ-доступ через шлюз не работает"
PLUMBING_BACK: Final = "✅ Обвязка шлюза снова в порядке"


def link_down(rf_down: bool) -> str:
    """Линк мёртв; `rf_down` — шлюз нёс РФ-доступ, и резервного шлюза, куда сервер
    мог бы переключиться, нет (хвост решает место выпуска)."""
    return LINK_DOWN + (LINK_DOWN_RF if rf_down else "")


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

# итог перехода — правкой сообщения приглашения (если оно правится), иначе отдельным сообщением
KEYS_SUPERSEDED: Final = "🔑 Новые ключи линка: пришёл более новый запрос — он ниже"
KEYS_WITHDRAWN: Final = "🔑 Новые ключи линка: запрос отозван сервером AWG"
KEYS_EXPIRED: Final = "Запрос отозван сервером AWG"
KEYS_FAILED: Final = "⚠️ Новые ключи линка не поднялись — вернул прежние"
KEYS_SWITCHED: Final = "✅ Линк на новых ключах"


# ── обновление шлюза по команде сервера ──────────────────────────────────────



def updated(tag: str) -> str:
    """После обновления — одна строка вместо списка изменений."""
    return f"✅ Шлюз обновлён до {esc_q(ver(tag))} по команде сервера AWG"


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
    `retry` — догон, сервер повторит; `final` — догон последний) и прошлых неудач, короткое имя бота сервера
    (пусто — нет; уведомлению не нужно: чат бота сервера там — меткой)."""
    target: str
    prev: str
    state: str
    why: str
    need: str = ""
    detail: str = ""
    cause: str = "fleet"
    tries: int = 0
    bot: str = ""
    generation: int = 0
    release_generation: int = 0


def upd_reason(f: UpdFailed) -> str:
    """Причина неудачи словами — теми же, что прежний шлюз писал о каждом исходе проверки и ступени (код —
    его прежняя причина; чисел, которых код не несёт, нет); кода без слов нет — пусто. Одни слова у строки
    панели и у уведомления."""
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


def reverted(prev: str, tag: str) -> str:
    """Откат набора по команде сервера."""
    return f"↩️ Шлюз вернулся на {esc_q(ver(prev))}: обновление до {esc_q(ver(tag))} отменено сервером AWG"


# ── шаблоны: монитор ─────────────────────────────────────────────────────────

@template(ev.evt_gateway_link_down)
def _link_down(s: Shown) -> str:
    return link_down(bool(s.get("rf_down")))


@template(ev.evt_gateway_link_up)
def _link_up(s: Shown) -> str:
    return LINK_UP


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


# ── вопрос человеку ждёт ответа ──────────────────────────────────────────────

ASK: Final = "<code>sudo awg-bot ask</code>"

# раздел → что ждёт ответа (простая форма — терминалу шлюза без своего канала; в чате бота шлюза
# вопрос открывается живым меню, а не этими словами)
QUESTIONS: Final = {
    "uplink": "Новый конфиг аплинка с сервера AWG ждёт подтверждения",
    "admin": "Новые аккаунты администратора с сервера AWG ждут решения",
    "mail": "Почта сервера AWG отличается от почты шлюза — ждёт решения",
    "link": "Новые ключи линка с сервера AWG ждут подтверждения",
    "keep": "Настройки шлюза, сохранённые на сервере AWG, ждут решения",
}
QUESTION_OTHER: Final = "Вопрос сервера AWG ждёт ответа"


def question_pending(section: str) -> str:
    """Вопрос ждёт ответа человека на этом шлюзе; разделы копии настроек (`keep_dev`,
    `keep_same`) — одними словами: чем они различаются, покажет сам вопрос."""
    what = QUESTIONS.get("keep" if section.startswith("keep") else section, QUESTION_OTHER)
    return f"⏳ {what}: {ASK}"


@template(ev.evt_gateway_question_pending)
def _question_pending(s: Shown) -> str:
    return question_pending(text(s, "section"))


# ── вопрос снят ──────────────────────────────────────────────────────────────
# Строка над свёрнутым вопросом: сам вопрос сворачивает интерфейс (его текста событие не несёт).
# Слова — прежних мест (`bot/texts/gateway/ask`, `runtime/linkclient/keep`, `.../rekey`); где
# прежнего слова не было — новые.

CLOSED_ANSWERED: Final = "Вопрос уже решён"
CLOSED_HAND: Final = {"mail": "ℹ️ Вопрос снят: ящик на шлюзе задан вручную",
                      "uplink": "ℹ️ Вопрос снят: аплинк на шлюзе поменяли вручную"}
CLOSED_HAND_OTHER: Final = "ℹ️ Вопрос снят: значение на шлюзе поменяли вручную"
CLOSED_SERVER: Final = {
    "link": KEYS_WITHDRAWN,
}
CLOSED_SERVER_OTHER: Final = "ℹ️ Вопрос снят: сервер AWG его отозвал"
CLOSED_SUPERSEDED: Final = "ℹ️ Не актуально: пришёл новый вопрос"
CLOSED_EXPIRED: Final = "ℹ️ Не актуально: срок ответа вышел"


def question_closed(section: str, how: str) -> str:
    """Почему вопрос раздела `section` перестал висеть (`gw.ask.model.CloseHow`)."""
    if how == "hand":
        return CLOSED_HAND.get(section, CLOSED_HAND_OTHER)
    if how == "server":
        return CLOSED_SERVER.get(section, CLOSED_SERVER_OTHER)
    if how == "superseded":
        return CLOSED_SUPERSEDED
    if how == "expired":
        return CLOSED_EXPIRED
    return CLOSED_ANSWERED


@template(ev.evt_gateway_question_closed)
def _question_closed(s: Shown) -> str:
    return question_closed(text(s, "section"), text(s, "how"))


# ── шаблоны: бот и ключи линка ───────────────────────────────────────────────

@template(ev.evt_gateway_bot_token_switched)
def _token_switched(s: Shown) -> str:
    return TOKEN_SWITCHED


@template(ev.evt_gateway_link_keys_superseded)
def _keys_superseded(s: Shown) -> str:
    return KEYS_SUPERSEDED


@template(ev.evt_gateway_link_keys_withdrawn, variants=["cancelled"])
def _keys_withdrawn(s: Shown) -> str:
    return KEYS_WITHDRAWN


@template(ev.evt_gateway_link_keys_withdrawn, variants=["expired"])
def _keys_expired(s: Shown) -> str:
    return KEYS_EXPIRED


@template(ev.evt_gateway_link_keys_failed)
def _keys_failed(s: Shown) -> str:
    return KEYS_FAILED


@template(ev.evt_gateway_link_keys_switched)
def _keys_switched(s: Shown) -> str:
    return KEYS_SWITCHED


# ── шаблоны: обновление шлюза ────────────────────────────────────────────────

def failed_of(s: Shown, cause: str) -> UpdFailed:
    """Неудача из полей уведомления: причина кодом, версия при коде, текст системы; `cause` — вариант события."""
    return UpdFailed(target=text(s, "version"), prev=text(s, "prev"), state=text(s, "state"), why=text(s, "reason"),
                     need=text(s, "need"), detail=text(s, "os"), cause=cause, tries=num(s, "tries"),
                     generation=num(s, "generation"), release_generation=num(s, "release_generation"))


@template(ev.evt_gateway_update_failed, variants=["fleet"])
def _update_failed_fleet(s: Shown) -> str:
    return update_failed(failed_of(s, "fleet"), SERVER_CHAT)


@template(ev.evt_gateway_update_failed, variants=["retry"])
def _update_failed_retry(s: Shown) -> str:
    return update_failed(failed_of(s, "retry"), SERVER_CHAT)


@template(ev.evt_gateway_update_failed, variants=["final"])
def _update_failed_final(s: Shown) -> str:
    return update_failed(failed_of(s, "final"), SERVER_CHAT)


@template(ev.evt_gateway_updated)
def _updated(s: Shown) -> str:
    return updated(text(s, "version"))


@template(ev.evt_gateway_reverted)
def _reverted(s: Shown) -> str:
    return reverted(text(s, "prev"), text(s, "version"))

