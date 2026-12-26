"""server.py — часть пакета gateway (см. __init__): сервер AWG о своих слотах —
догон и следование шлюзов за выпуском набора, смена ключей линка, линк без I1,
порт линка изменён руками, итоги документа канала (аплинк),
шлюз настроен, подключение командой не доведено.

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
from awgbot.render import fleet, moment as _moment, notice
from awgbot.render.events import Shown, template
from awgbot.render.gateway.why import rekey_why
from awgbot.render.words import entity, esc_q, gw_link, gw_ref, lines, now, os_line, text, ver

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


def catchup_given_up(gw: str, tag: str, reason: str, os: str = "") -> str:
    """Догон не удался в последний раз: повторов больше нет; `reason` и `os` — разметкой. Повтор — кнопкой самого
    уведомления, а после «Скрыть» — с экрана обновлений."""
    return lines(f"⚠️ {gw} не обновился до {esc_q(ver(tag))}: {reason} — повторов больше не будет; «{notice.RETRY}» — "
                 f"здесь или в {fleet.PLACE}", os)


def catchup_failed(gw: str, tag: str, reason: str, tries: int, os: str = "") -> str:
    """Догон не удался — когда повтор; `reason` и `os` — разметкой."""
    when = RETRY_WORDS[min(max(tries, 1), len(RETRY_WORDS)) - 1]
    return lines(f"⚠️ {gw} вышел на связь, но не обновился до {esc_q(ver(tag))}: {reason} — повторю через {when}", os)


# ── смена ключей линка ───────────────────────────────────────────────────────

def rekey_not_raised(link: str, why: str, os: str = "") -> str:
    """`why` — причина словами (разметка; пусто — слов нет), `os` — строка текста системы."""
    return lines(f"⚠️ {link}: шлюз не поднял новые ключи линка" + (f": {why}" if why else "") + " — вернул прежние",
                 os)


def rekey_refused(link: str, why: str, os: str = "") -> str:
    """`why` — причина словами (разметка; пусто — слов нет), `os` — строка текста системы."""
    return lines(f"⚠️ {link}: шлюз не принял новые ключи линка: {why or 'причина не названа'}", os)


def rekey_commit_failed(link: str) -> str:
    return f"⚠️ {link}: новые ключи линка не поднялись — вернул прежние"


def rekey_done(link: str) -> str:
    return f"🔑 {link}: ключи линка сменены"


def rekey_expired(link: str) -> str:
    return f"🔑 {link}: смена ключей линка отменена — шлюз за сутки не ответил"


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


def uplink_unreverted(link: str, os: str = "") -> str:
    """Аплинк из документа на шлюзе не поднялся, и прежний не вернулся;
    `os` — строка текста системы."""
    return lines(f"🔴 {link}: новый конфиг аплинка не поднялся, а прежний не вернулся — у шлюза может не быть выхода "
                 "в интернет. Проверь шлюз: <code>sudo awg-bot status</code>", os)


def installed(display: str) -> str:
    """Шлюз вышел на связь: агент стоит, канал поднят. Имени нет — без пустого выделения."""
    name = f" <b>{esc_q(display)}</b>" if display else ""
    return f"✅ Шлюз{name} успешно настроен 🎉"


# ── подключение командой ─────────────────────────────────────────────────────

def until(iso: Any, tz: tzinfo, ref_at: datetime | None) -> str:
    """«15.01 13:07» — дата и время без метки пояса, как у прочих уведомлений; год — только не текущий; не
    разобрать — пусто."""
    try:
        dt = _moment.parse_iso(iso, tz)
    except (ValueError, TypeError):
        return ""
    return _moment.fmt_dt_ui(dt, tz, ref_at, label=False)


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


# чем кончился шаг возврата линка, когда служба хоста не прислала своего текста: код человеку ничего не говорит
_REVERT: Final = {"busy": "служба хоста занята", "unavailable": "служба хоста не ответила",
                  "timeout": "служба хоста не уложилась в срок"}
_REVERT_REFUSED: Final = "служба хоста отказала"


def revert_why(text: str, code: str) -> str:
    """Почему линк не вернулся: текст системы, а нет его — словами по коду."""
    return text.strip() or _REVERT.get(code, _REVERT_REFUSED)


def join_revert_failed(name: str, err: str) -> str:
    """Возврат линка (отмена, срок, код) не удался — честно; такт повторит."""
    return (f"⚠️ Линк {name} не вернулся: {esc_q(err)}. Команда больше не действует; повторю возврат "
            "через минуту")


# ── шлюз молчит ──────────────────────────────────────────────────────────────

def silent_link(gw: str) -> str:
    """Рукопожатия линка слота нет дольше 5 минут; `gw` — имя слота разметкой."""
    return f"🚨 {gw} не на связи: линк до сервера AWG молчит дольше 5 минут"


def silent_agent(gw: str) -> str:
    """Линк жив, а сессии канала нет дольше 10 минут."""
    return f"🚨 {gw} на линии, но не отвечает: агент шлюза молчит дольше 10 минут"


def heard(gw: str) -> str:
    """Отбой «шлюз молчит»."""
    return f"✅ {gw} снова на связи"


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _link(s: Shown) -> str:
    """Имя слота, как на экранах, — меткой ссылки на карточку; имени нет — «Шлюз N» без ссылки."""
    slot, name = entity(s.get("slot"))
    return gw_link(name, slot)


def _quoted(s: Shown) -> str:
    """Имя слота в кавычках меткой ссылки на карточку; имени нет — «Шлюз N» без ссылки и без пустых кавычек."""
    slot, name = entity(s.get("slot"))
    return gw_ref(name, slot=slot) if name else gw_link(name, slot)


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
    return catchup_failed(_gw(s), text(s, "version"), fleet.event_why(s), tries if isinstance(tries, int) else 0,
                          os_line(s))


@template(ev.evt_gateway_catchup_failed, variants=["final"])
def _catchup_final(s: Shown) -> str:
    return catchup_given_up(_gw(s), text(s, "version"), fleet.event_why(s), os_line(s))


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


@template(ev.evt_gateway_uplink_unreverted)
def _uplink_unreverted(s: Shown) -> str:
    return uplink_unreverted(_link(s), os_line(s))


@template(ev.evt_gateway_installed)
def _installed(s: Shown) -> str:
    _, name = entity(s.get("slot"))
    return installed(name)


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
    return join_revert_failed(_join_name(s), revert_why(text(s, "os"), text(s, "reason")))


@template(ev.evt_gateway_silent, variants=["link", "link_calm"])
def _silent_link(s: Shown) -> str:
    return silent_link(_quoted(s))


@template(ev.evt_gateway_silent, variants=["agent", "agent_calm"])
def _silent_agent(s: Shown) -> str:
    return silent_agent(_quoted(s))


@template(ev.evt_gateway_heard)
def _heard(s: Shown) -> str:
    return heard(_quoted(s))
