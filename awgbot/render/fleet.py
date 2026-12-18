"""fleet.py — тексты хода обновления сервера AWG и шлюзов: обновляемое сообщение
хода и его итоги; шлюз, не вернувшийся на прежнюю версию после отменённого хода.

Слова те же, что у прежних функций текста (`bot/texts/fleet`, причины —
`domain/notices/fleet`): там они теперь берутся отсюда. Прежнее сообщение
собиралось из всего плана — строка на каждый узел, прежний выпуск, список
изменений; событие хода несёт только выпуск цели, шаг из скольких, шлюз
текущего шага и причину кодом (`updates.model.FleetWhy`). Сообщение строится из
этого: строк по узлам, прежнего выпуска и списка изменений в нём нет.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.gateway.why import upd_why
from awgbot.render.updates import JOURNAL
from awgbot.render.words import HOST_REFUSED, OCCUPIED, entity, esc_q, gw_ref, num, os_line, text, ver

# причина неудачи шага или отката (`updates.model.FleetWhy`) словами
WHY: Final = {
    "gw_no_answer": "шлюз на связи, но не ответил за 30 минут",
    "gw_revert_no_answer": "шлюз на связи, но не ответил на откат за 30 минут",
    "gateway": "шлюз ответил неудачей",
    "server_step_late": "обновление сервера AWG не закончилось за 20 минут",
    "server_step_not_applied": "обновление сервера AWG не применилось — работает прежняя версия",
    "server_silent": "обновлённый сервер AWG не вышел на связь",
    "server_apply_failed": "обновление сервера AWG не запустилось",
    "server_not_back": "прежняя версия сервера AWG не вернулась",
    "server_no_prev": "прежней версии сервера AWG нет — откатывать некуда",
}

# кто не справился, если шлюз шага не назван по имени: (в начале строки, в середине фразы)
WHO: Final = {"server": ("Сервер AWG", "сервер AWG"), "gateway": ("Шлюз", "шлюз")}


# код отказа применения ступени сервера
_CODE: Final = {"busy": OCCUPIED, "host": HOST_REFUSED}


def why_words(reason: str, code: str = "", key: str = "", n: int = 0) -> str:
    """Причина словами; код второго уровня — словами, если они есть, иначе моноширинным в скобках; незнакомый
    код — сам код."""
    words = WHY.get(reason) or f"<code>{esc_q(reason)}</code>"
    if reason == "gateway":
        said = upd_why(code, key, n)
        if said:
            return said
    if reason == "server_apply_failed" and code in _CODE:
        return f"{words} — {_CODE[code]}"
    return words + (f" (<code>{esc_q(code)}</code>)" if code else "")


def event_why(s: Shown) -> str:
    """Причина словами из полей события: `reason`, `code`, данные кода шлюза `key` и `generation`."""
    return why_words(text(s, "reason"), text(s, "code"), text(s, "key"), num(s, "generation"))


def _tag(s: Shown) -> str:
    return esc_q(ver(text(s, "tag")))


def _gw(s: Shown) -> str:
    slot, name = entity(s.get("slot"))
    return gw_ref(name, slot=slot) if slot else ""


def _who(s: Shown, *, inner: bool = False) -> str:
    """Кто не справился — по причине: сервер AWG или шлюз (шлюз текущего шага — по имени); `inner` — в середине
    фразы, со строчной."""
    form = 1 if inner else 0
    if text(s, "reason").startswith("server_"):
        return WHO["server"][form]
    return _gw(s) or WHO["gateway"][form]


def _failure(s: Shown) -> list[str]:
    """Строка неудачи и текст системы под ней; причины нет — строк нет."""
    if not text(s, "reason"):
        return []
    line = f"⚠️ {_who(s)} — обновление не удалось: {event_why(s)}"
    return [line] + [x for x in (os_line(s),) if x]


def _step(s: Shown) -> list[str]:
    total = num(s, "total")
    return [f"Шаг {num(s, 'n')} из {total}"] if total else []


@template(ev.evt_softwareUpdate_fleet_progress, variants=["started"])
def _started(s: Shown) -> str:
    return "\n".join([f"⏳ <b>Обновление до {_tag(s)}</b>", *_step(s)])


@template(ev.evt_softwareUpdate_fleet_progress, variants=["step"])
def _on_step(s: Shown) -> str:
    gw = _gw(s)
    return "\n".join([f"⏳ <b>Обновление до {_tag(s)}</b>", *_step(s), *([f"🟡 {gw} — обновляется"] if gw else [])])


@template(ev.evt_softwareUpdate_fleet_progress, variants=["rolling_back"])
def _rolling_back(s: Shown) -> str:
    gw = _gw(s)
    return "\n".join([f"⏳ <b>Обновление до {_tag(s)} не удалось</b>", *_failure(s),
                      *([f"↩️ {gw} — возвращается"] if gw else [])])


@template(ev.evt_softwareUpdate_fleet_progress, variants=["done"])
def _done(s: Shown) -> str:
    return f"✅ <b>Обновлено до {_tag(s)}</b>"


@template(ev.evt_softwareUpdate_fleet_progress, variants=["rolled_back"])
def _rolled_back(s: Shown) -> str:
    return "\n".join([f"⚠️ <b>Обновление до {_tag(s)} отменено</b>", *_failure(s)])


@template(ev.evt_softwareUpdate_fleet_progress, variants=["rollback_failed"])
def _rollback_failed(s: Shown) -> str:
    who = _who(s, inner=True)
    bad = f": {who} остался на {_tag(s)} — {event_why(s)}" \
        if text(s, "reason") else ""
    lines = [f"⚠️ <b>Откат не удался</b>{bad}", *[x for x in (os_line(s),) if x],
             f"Пока не нажмёшь «🔁 Повторить», сервер AWG шлюзам команд не шлёт; журнал шлюза: {JOURNAL}"]
    return "\n".join(lines)


@template(ev.evt_gateway_revert_failed, variants=["run"])
def _not_back(s: Shown) -> str:
    """«Не вернулся на vA: <причина>» — оборот 4.2.0; «остался на vB» не говорим: при молчании шлюза сервер этого
    не знает."""
    prev = f"на {esc_q(ver(text(s, 'prev')))}" if text(s, "prev") else "на прежнюю версию"
    head = (f"⚠️ {_gw(s) or 'Шлюз'} не вернулся {prev} после отмены обновления до {esc_q(ver(text(s, 'version')))}: "
            f"{event_why(s)}")
    tag = esc_q(ver(text(s, 'version')))
    return "\n".join([head, *[x for x in (os_line(s),) if x],
                      f"Сам шлюз назад не вернётся. «⬆️ Обновить все хосты» — до {tag} заново; то же — в "
                      "«⚙️ Настройки» → «⬆️ Обновления»"])


@template(ev.evt_gateway_revert_failed, variants=["back"])
def _not_followed_down(s: Shown) -> str:
    """Шлюз остался новее сервера AWG, вернувшегося откатом по снимку: на чём остался, куда не вернулся, причина и
    пути — повтор возврата, парк вперёд кнопкой или установка шлюза заново (поверх более старая версия не встанет)."""
    now = esc_q(ver(text(s, "version")))
    to = f"на {esc_q(ver(text(s, 'prev')))}" if text(s, "prev") else "на версию сервера AWG"
    head = (f"⚠️ {_gw(s) or 'Шлюз'} остался на {now} и не вернулся {to} вслед за сервером AWG: "
            f"{event_why(s)}")
    return "\n".join([head, *[x for x in (os_line(s),) if x],
                      f"Сам шлюз назад не вернётся. «🔁 Повторить» — вернуть его снова; «⬆️ Обновить все хосты» — до "
                      f"{now}; либо сними установку на шлюзе и поставь набором с сервера AWG (поверх более старая "
                      "версия не встанет)"])
