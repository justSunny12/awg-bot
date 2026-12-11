"""server.py — часть пакета gateway (см. __init__): сервер AWG о своих слотах —
догон и следование шлюзов за выпуском набора, смена ключей линка, линк без I1,
порт линка изменён руками, итоги документа канала (аплинк, токен бота шлюза),
шлюз настроен, подключение командой не доведено; исход передачи резервной копии
сервера из чата бота шлюза (слова прежнего `bot/texts/gateway/bundle.py`).

Слова те же, что у прежних функций текста (`domain/notices/fleet`,
`bot/texts/routing/access`, `bot/texts/routing/join`) и у строк на месте выпуска
в модулях слотов агента: там они теперь берутся отсюда. Имя шлюза — меткой
ссылки на карточку слота: в событии — как на экранах (имя и подпись), в словах
набора — «имя» (подпись).
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Final

from awgbot.proto import events as ev
from awgbot.render import moment as _moment
from awgbot.render.restore import inspect_why
from awgbot.render.events import Shown, TemplateFn, ref, template
from awgbot.render.gateway.why import cfg_why, rekey_why
from awgbot.render.units import plural_ru
from awgbot.render.words import entity, esc_blank as esc, esc_q, gw_ref, lines, now, os_line, text, ver

SERVER_CHAT: Final = ref("server_bot", 0, "бота сервера AWG")   # чат бота сервера — меткой

# повторы догона: через сколько — словами (в тексте)
RETRY_WORDS: Final = ("30 минут", "2 часа", "6 часов")


# ── набор обновлений: догон и следование ─────────────────────────────────────

def caught_up(gw: str, tag: str) -> str:
    """Шлюз вышел на связь и догнал выпуск набора; `gw` — «имя» (подпись) разметкой."""
    return f"✅ {gw} вышел на связь и обновлён до {esc_q(ver(tag))}"


def followed_up(gw: str, tag: str) -> str:
    """Следование вверх: сервер AWG обновили мимо кнопки — шлюз за ним."""
    return f"✅ {gw} обновлён до {esc_q(ver(tag))} вслед за сервером AWG"


def followed_down(gw: str, tag: str) -> str:
    """Следование вниз: сервер AWG вернулся на прежнюю версию откатом по снимку — шлюз вслед за ним."""
    return f"↩️ {gw} возвращён на {esc_q(ver(tag))} вслед за сервером AWG"


def catchup_given_up(gw: str, tag: str, reason: str) -> str:
    """Догон не удался в последний раз: повторов больше нет."""
    return (f"⚠️ {gw} не обновился до {esc_q(ver(tag))}: {esc_q(reason)} — повторов больше не будет, «🔁 Повторить» — в "
            "разделе обновлений")


def catchup_failed(gw: str, tag: str, reason: str, tries: int) -> str:
    """Догон не удался — когда повтор."""
    when = RETRY_WORDS[min(max(tries, 1), len(RETRY_WORDS)) - 1]
    return f"⚠️ {gw} вышел на связь, но не обновился до {esc_q(ver(tag))}: {esc_q(reason)} — повторю через {when}"


# ── смена ключей линка ───────────────────────────────────────────────────────

def rekey_not_raised(link: str, why: str, os: str = "") -> str:
    """`why` — причина словами (разметка; пусто — слов нет), `os` — строка текста системы."""
    return lines(f"⚠️ {link}: шлюз не поднял новые ключи линка" + (f": {why}" if why else "") + " — вернул прежние",
                 os)


def rekey_declined(link: str) -> str:
    return f"🔑 {link}: смену ключей линка отклонили на шлюзе"


def rekey_refused(link: str, why: str, os: str = "") -> str:
    """`why` — причина словами (разметка; пусто — слов нет), `os` — строка текста системы."""
    return lines(f"⚠️ {link}: шлюз не принял новые ключи линка: {why or 'причина не названа'}", os)


def rekey_commit_failed(link: str) -> str:
    return f"⚠️ {link}: новые ключи линка не поднялись — вернул прежние"


def rekey_done(link: str) -> str:
    return f"🔑 {link}: ключи линка сменены"


def rekey_expired(link: str) -> str:
    return f"🔑 {link}: смена ключей линка отменена — за сутки её не подтвердили"


def rekey_timeout(link: str) -> str:
    return f"⚠️ {link}: новые ключи линка не поднялись за 3 мин — вернул прежние"


def rekey_restart(link: str) -> str:
    return f"⚠️ {link}: перезапуск бота посреди смены ключей линка — вернул прежние"


LINK_I1_MISSING: Final = "⚠️ Линк без I1: у интерфейса AWG сервера нет строки I1, а линк берёт её оттуда"


# ── линк и документ канала ───────────────────────────────────────────────────

def port_changed(link: str, port: Any, agreed: Any, iface: Any) -> str:
    return (f"🛰 {link}: порт линка изменён руками на <code>{port}</code> "
            f"(был <code>{agreed}</code>) — шлюз о нём не узнает, линк не поднимется. "
            "Конфиг линка ведёт бот, ручная правка не поддерживается: "
            f"верни <code>ListenPort = {agreed}</code> в <code>{iface}.conf</code>")


def drift_cleared(link: str) -> str:
    return f"✅ {link}: конфигурация актуализирована"


def uplink_declined(link: str) -> str:
    return f"🔐 {link}: новый конфиг аплинка отклонили на шлюзе"


def token_apply_failed(link: str, why: str, os: str = "") -> str:
    """Отказ раздела `bot` документа шлюза: `why` — причина словами (разметка); слов нет — общие слова, кода в
    них нет; `os` — строка текста системы."""
    head = f"⚠️ {link}: новый токен бота не применён" + (f": {why}" if why else " на шлюзе")
    return lines(head, os)


def uplink_unreverted(link: str, os: str = "") -> str:
    """Аплинк после «Применить» на шлюзе не поднялся, и прежний не вернулся: бот шлюза молчит не по своей воле;
    `os` — строка текста системы."""
    return lines(f"🔴 {link}: новый конфиг аплинка не поднялся, а прежний не вернулся — у шлюза может не быть выхода "
                 "в интернет, его бот может молчать. Проверь шлюз: <code>sudo awg-bot status</code>", os)


def installed(display: str, bot: str = "") -> str:
    """Шлюз вышел на связь: агент стоит, канал поднят; `bot` — строка «Бот шлюза»
    разметкой (ссылка на его чат), пусто — без неё."""
    out = f"✅ Шлюз <b>{esc_q(display)}</b> успешно настроен 🎉"
    if bot:
        out += f"\n<b>Бот шлюза:</b> {bot}"
    return out


# ── подключение командой ─────────────────────────────────────────────────────

def until(iso: Any, tz: tzinfo, ref_at: datetime | None) -> str:
    """«13:07 (UTC+3)»; срок не сегодня — с датой; не разобрать — пусто."""
    try:
        dt = _moment.parse_iso(iso, tz)
    except (ValueError, TypeError):
        return ""
    if dt.astimezone(tz).date() == (ref_at or now(tz)).astimezone(tz).date():
        return _moment.fmt_clock_ui(dt, tz)
    return _moment.fmt_dt_ui(dt, tz, ref_at)


def join_expired(name: str, when: str, replace: bool) -> str:
    """Срок вышел (уведомление без звука и правка сообщения подключения)."""
    if replace:
        return (f"⚠️ Замена устройства {name} не завершилась за час, до {when} — линк вернулся прежнему "
                "устройству")
    return f"⚠️ Подключение {name} не завершилось за час, до {when} — команда больше не действует"


def join_stuck(name: str, replace: bool) -> str:
    """Код верный, а шлюз за час так и не перешёл на постоянные ключи — откат."""
    if replace:
        return (f"⚠️ Замена устройства {name} не доведена: код был верный, но шлюз за час так и не перешёл на "
                "постоянные ключи линка — линк вернулся прежнему устройству")
    return (f"⚠️ Подключение {name} не доведено: код был верный, но шлюз за час так и не перешёл на постоянные "
            "ключи линка — подключение снято, команда больше не действует")


def join_stale(name: str) -> str:
    """Линк на постоянных ключах, а агент за сутки не доложил конец подключения."""
    return (f"⚠️ {name}: линк на постоянных ключах, но агент шлюза за сутки так и не доложил, что подключение "
            "доведено. Проверь шлюз: <code>sudo awg-bot status</code>")


def join_revert_failed(name: str, err: str) -> str:
    """Возврат линка (отмена, срок, код) не удался — честно; такт повторит."""
    return (f"⚠️ Линк {name} не вернулся: {esc_q(err)}. Команда больше не действует; повторю возврат "
            "через минуту")


# ── шлюз без своего канала: что ждёт человека на шлюзе ───────────────────────

ASK_ON_GW: Final = "<code>sudo awg-bot ask</code>"
PENDING_ON_GW: Final = "<code>sudo awg-bot events --pending</code>"

# раздел документа → что ждёт на шлюзе (после «имя шлюза: »)
AWAITED: Final = {
    "uplink": f"конфиг аплинка ждёт подтверждения на шлюзе: {ASK_ON_GW}",
    "mail": f"почта ждёт решения на шлюзе: там свой ящик — {ASK_ON_GW}",
    "admin": f"новые аккаунты администратора ждут решения на шлюзе: {ASK_ON_GW}",
    "link": f"ключи линка ждут подтверждения на шлюзе: {ASK_ON_GW}",
    "keep": f"сохранённые настройки шлюза ждут решения на шлюзе: {ASK_ON_GW}",
}


def answer_awaited(link: str, section: str, fp: str = "") -> str:
    """Раздел документа ждёт решения человека на шлюзе без бота; `fp` — отпечаток, как в карточке."""
    tail = f" · отпечаток <code>{esc_q(fp)}</code>" if fp else ""
    return f"⏳ {link}: {AWAITED[section]}{tail}"


def notices_unread(link: str, count: int) -> str:
    """На шлюзе без своего канала лежат непрочитанные уведомления."""
    n = int(count)
    return (f"📬 {link}: на шлюзе {n} {plural_ru(n, 'уведомление ждёт', 'уведомления ждут', 'уведомлений ждут')} "
            f"прочтения: {PENDING_ON_GW}")


def notices_unread_line(count: int) -> str:
    """Строка карточки слота: те же слова, что у события, — без имени шлюза (карточка о нём)."""
    n = int(count)
    return (f"📬 На шлюзе {n} {plural_ru(n, 'уведомление ждёт', 'уведомления ждут', 'уведомлений ждут')} "
            f"прочтения: {PENDING_ON_GW}")


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _link(s: Shown) -> str:
    """Имя слота, как на экранах, — меткой ссылки на карточку."""
    slot, name = entity(s.get("slot"))
    return ref("slot", slot, esc(name))


def _gw(s: Shown) -> str:
    """«Имя» (подпись) слота — меткой ссылки на карточку."""
    slot, name = entity(s.get("slot"))
    return gw_ref(name, text(s, "label"), slot=slot)


@template(ev.evt_gateway_caught_up)
def _caught_up(s: Shown) -> str:
    return caught_up(_gw(s), text(s, "version"))


@template(ev.evt_gateway_followed, variants=["up"])
def _followed_up(s: Shown) -> str:
    return followed_up(_gw(s), text(s, "version"))


@template(ev.evt_gateway_followed, variants=["down"])
def _followed_down(s: Shown) -> str:
    return followed_down(_gw(s), text(s, "version"))


@template(ev.evt_gateway_catchup_failed, variants=["retry"])
def _catchup_retry(s: Shown) -> str:
    tries = s.get("tries")
    return catchup_failed(_gw(s), text(s, "version"), text(s, "reason"), tries if isinstance(tries, int) else 0)


@template(ev.evt_gateway_catchup_failed, variants=["final"])
def _catchup_final(s: Shown) -> str:
    return catchup_given_up(_gw(s), text(s, "version"), text(s, "reason"))


@template(ev.evt_gateway_rekey_failed, variants=["not_raised"])
def _rekey_not_raised(s: Shown) -> str:
    return rekey_not_raised(_link(s), rekey_why(text(s, "reason")), os_line(s))


@template(ev.evt_gateway_rekey_failed, variants=["refused"])
def _rekey_refused(s: Shown) -> str:
    return rekey_refused(_link(s), rekey_why(text(s, "reason")), os_line(s))


@template(ev.evt_gateway_rekey_failed, variants=["commit_failed"])
def _rekey_commit_failed(s: Shown) -> str:
    return rekey_commit_failed(_link(s))


@template(ev.evt_gateway_rekey_failed, variants=["timeout"])
def _rekey_timeout(s: Shown) -> str:
    return rekey_timeout(_link(s))


@template(ev.evt_gateway_rekey_failed, variants=["restart"])
def _rekey_restart(s: Shown) -> str:
    return rekey_restart(_link(s))


@template(ev.evt_gateway_rekey_declined)
def _rekey_declined(s: Shown) -> str:
    return rekey_declined(_link(s))


@template(ev.evt_gateway_rekey_done)
def _rekey_done(s: Shown) -> str:
    return rekey_done(_link(s))


@template(ev.evt_gateway_rekey_expired)
def _rekey_expired(s: Shown) -> str:
    return rekey_expired(_link(s))


@template(ev.evt_gateway_link_i1_missing)
def _i1_missing(s: Shown) -> str:
    return LINK_I1_MISSING


@template(ev.evt_gateway_link_port_changed_outside)
def _port_changed(s: Shown) -> str:
    return port_changed(_link(s), s.get("port"), s.get("agreed"), text(s, "iface"))


@template(ev.evt_gateway_config_drift_cleared)
def _drift_cleared(s: Shown) -> str:
    return drift_cleared(_link(s))


@template(ev.evt_gateway_uplink_declined)
def _uplink_declined(s: Shown) -> str:
    return uplink_declined(_link(s))


@template(ev.evt_gateway_token_apply_failed)
def _token_apply_failed(s: Shown) -> str:
    return token_apply_failed(_link(s), cfg_why(text(s, "reason")), os_line(s))


@template(ev.evt_gateway_uplink_unreverted)
def _uplink_unreverted(s: Shown) -> str:
    return uplink_unreverted(_link(s), os_line(s))


@template(ev.evt_gateway_installed)
def _installed(s: Shown) -> str:
    slot, name = entity(s.get("slot"))
    bot = text(s, "gateway_bot")
    shown = text(s, "gateway_bot_name") or bot
    return installed(name, ref("gateway_bot", slot, esc_q(shown)) if bot else "")


def _join_name(s: Shown) -> str:
    """«Имя» слота — меткой ссылки на карточку; строки слота уже нет — без ссылки."""
    slot, name = entity(s.get("slot"))
    return gw_ref(name, slot=0 if s.get("removed") else slot)


@template(ev.evt_gateway_join_failed, variants=["expired"])
def _join_expired(s: Shown) -> str:
    return join_expired(_join_name(s), until(text(s, "until"), s.tz, now(s.tz)), bool(s.get("replace")))


@template(ev.evt_gateway_join_failed, variants=["stuck"])
def _join_stuck(s: Shown) -> str:
    return join_stuck(_join_name(s), bool(s.get("replace")))


@template(ev.evt_gateway_join_failed, variants=["stale"])
def _join_stale(s: Shown) -> str:
    return join_stale(_join_name(s))


@template(ev.evt_gateway_join_failed, variants=["revert_failed"])
def _join_revert_failed(s: Shown) -> str:
    return join_revert_failed(_join_name(s), text(s, "reason"))


def _awaited(section: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return answer_awaited(_link(s), section, text(s, "fp"))
    return shown


for _section in AWAITED:
    template(ev.evt_gateway_answer_awaited, variants=[_section])(_awaited(_section))


@template(ev.evt_gateway_notices_unread)
def _notices_unread(s: Shown) -> str:
    count = s.get("count")
    return notices_unread(_link(s), int(count) if isinstance(count, int) else 0)


# ── резервная копия сервера из чата бота шлюза ───────────────────────────────

# «бот сервера AWG» — меткой: бот разворачивает её ссылкой на чат бота сервера
RELAY_DONE: Final = f"✅ Резервная копия передана: продолжи в чате {SERVER_CHAT}"
RELAY_REFUSED: Final = "⚠️ Резервная копия не принята сервером AWG"
RELAY_CUT: Final = ("⚠️ Передать резервную копию не удалось: связь с сервером AWG оборвалась — пришли файл снова (или "
                    f"напрямую в чат {SERVER_CHAT})")
RELAY_NO_ANSWER: Final = (f"⚠️ Связь с сервером AWG оборвалась после передачи — проверь чат {SERVER_CHAT}: если "
                          "диалога о восстановлении нет — пришли файл снова")
# отказ сервера (`wire.gwchan.reasons.RstWhy`) → слова прежнего сервера; `rate` — с секундами, `unreadable` — словами
# причины осмотра (`render.restore.inspect_why`)
RST_WHY: Final = {
    "big": "резервная копия больше 20 МБ",
    "empty": "файл пуст",
    "marks": "передача без опознавательных знаков",
    "broken": "файл повредился при передаче, попробуй снова",
    "damaged": "файл резервной копии повреждён",
    "superseded": "передачу вытеснила новая резервная копия",
    "small": "файл не похож на резервную копию сервера AWG (слишком мал)",
    "closed": "сервер AWG уже восстанавливается из резервной копии — дождись окончания",
}
RST_RATE: Final = "файл резервной копии с этого шлюза уже приходил недавно — повтори через {n} с"
RST_UNREADABLE: Final = "сервер AWG не смог разобрать резервную копию"
RST_UNNAMED: Final = "отказ без причины"
_TERMINAL: Final = "sudo awg-bot restore <файл>"


def rst_words(code: str, about: str, n: object) -> str:
    """Отказ сервера словами, размеченными для подстановки; команда терминала — моноширинным."""
    if code == "rate":
        words = RST_RATE.format(n=max(n, 1) if isinstance(n, int) and not isinstance(n, bool) else 1)
    elif code == "unreadable":
        words = (inspect_why(about) or RST_UNREADABLE) if about else RST_UNREADABLE
    else:
        words = RST_WHY.get(code, RST_UNNAMED)
    return esc(words).replace(esc(_TERMINAL), f"<code>{esc(_TERMINAL)}</code>")


@template(ev.evt_gateway_copy_relay, variants=["done"])
def _relay_done(s: Shown) -> str:
    return RELAY_DONE


@template(ev.evt_gateway_copy_relay, variants=["failed"])
def _relay_failed(s: Shown) -> str:
    reason = text(s, "reason")
    if reason == "refused":
        return f"{RELAY_REFUSED}: {rst_words(text(s, 'code'), text(s, 'k'), s.get('n'))}"
    # ушло всё, ответа нет — сервер мог успеть принять копию: сначала смотреть в чат его бота
    return RELAY_NO_ANSWER if reason == "no_answer" else RELAY_CUT
