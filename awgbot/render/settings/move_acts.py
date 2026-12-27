"""move_acts.py — слова начала, завершения и отмены переезда: вопросы слоем над «🔧 Сервис» и итоги сообщением под меню.

Имя в перечне — «профиль — устройство», простым текстом из чужих рук: экранируется здесь. Имён больше, чем помещается, —
хвост «и ещё N» ссылкой на весь список. Причины отказов — простым текстом с маленькой буквы: предложением их делает рамка.
Исход действия неизвестен — этих слов нет: ни «отклонено», ни «переезд продолжается».
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from awgbot.render import device_label
from awgbot.render import migration as reasons
from awgbot.render.profiles.roster import NO_OWNER
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.tail import more_link
from awgbot.render.units import plural_ru

START_ASK: Final = "🚚 <b>Начать переезд?</b>"
START_COST: Final = ("Для всех устройств будут созданы новые конфигурации — и с этой секунды выдаваться будут только они. "
                     "Прежние конфигурации продолжат работать до завершения переезда")
START_GO: Final = "🚚 Начать"
FINISH_ASK: Final = "🚚 <b>Завершить переезд?</b>"
FINISH_GO: Final = "✅ Завершить"
CANCEL_ASK: Final = "↩️ <b>Отменить переезд?</b>"
CANCEL_GO: Final = "↩️ Отменить переезд"
RUNNING_STALE: Final = "Переезд уже идёт — экран устарел"
NO_PLAN: Final = "Не удалось узнать, кто потеряет связь после завершения, — повтори позже"

STARTING: Final = "Создаю новые конфигурации…"
FINISHING: Final = "Завершаю…"
CANCELLING: Final = "Отменяю…"

# заголовки снимков «весь список» для хвоста «и ещё N»
FAILED_TITLE: Final = "⚠️ Не создано новых конфигураций"
DROPPED_TITLE: Final = "⚠️ Потеряли связь при завершении переезда"
KEPT_TITLE: Final = "⚠️ Не снято прежних конфигураций"
STAY_TITLE: Final = "⚠️ Останутся на прежнем интерфейсе"
TWINLESS_TITLE: Final = "⚠️ Нет новой конфигурации"

NAMELESS: Final = "устройство без имени"      # запись пропала между планом и чтением имён
_MERGED: Final = "Прежние конфигурации будут отключены, статистика трафика объединится."
_ALL_MOVED: Final = "Все недавно активные устройства уже переведены на новый интерфейс."
_BUSY: Final = {"starting": "Идёт включение переезда", "finishing": "Идёт завершение переезда",
                "cancelling": "Идёт отмена переезда", "preparing": "Идёт подъём второго интерфейса"}
_CHECK: Final = ("Меняли подсеть — проверь правила, которые писал сам: <code>Match Address</code> в "
                 "<code>sshd_config</code>, свой DNAT. Старая подсеть могла остаться в них — бот чужих правил не трогает")


def name(owner: str | None, device: str, *, gateway: bool) -> str:
    """«Профиль — устройство»; `owner` `None` — профиля среди людей нет; устройство шлюза — со значком шлюза."""
    shown = f"{device_label.GATEWAY} {device}" if gateway else device
    return f"{NO_OWNER if owner is None else _e(owner)} — {_e(shown)}"


def fit(names: Sequence[str], most: int, room: int) -> int:
    """Сколько имён показать в слое: не больше `most` и не длиннее `room` знаков вместе — слой не выше экрана."""
    used = 0
    for n, said in enumerate(names[:most]):
        used += len(said) + 2
        if used > room:
            return max(n, 1)
    return min(len(names), most)


def more(n: int, bot: str, param: str) -> str:
    """Хвост «и ещё N» в сообщении итога — ссылкой на снимок; снимка нет — текстом."""
    return more_link(n, bot, param) if param else f" и ещё {n}"


def more_go(n: int, param: str) -> str:
    """Хвост «и ещё N» в слое — дверью на экран по параметру; параметра нет — текстом."""
    return f" {rich.go(param, f'и ещё {n}')}" if param else f" и ещё {n}"


def _cap(why: str) -> str:
    return why[:1].upper() + why[1:]


def _many(n: int, one: str, few: str, lots: str) -> str:
    return f"{n} {plural_ru(n, one, few, lots)}"


def _devices(n: int) -> str:
    return _many(n, "устройство", "устройства", "устройств")


def _removed(n: int) -> str:
    """Сколько снято прежних конфигураций — числом и словом, глагол — по числу."""
    what = _many(n, "прежняя конфигурация", "прежние конфигурации", "прежних конфигураций")
    return f"{plural_ru(n, 'снята', 'сняты', 'снято')} {what}"


# ── вопросы ──────────────────────────────────────────────────────────────────
def start_layer() -> tuple[str, ...]:
    return rich.para(START_ASK), rich.para(START_COST)


def finish_layer(dropped: Sequence[str], dropped_more: str, twinless: Sequence[str], twinless_more: str,
                 stay: Sequence[str], stay_more: str, *, dropped_n: int, twinless_n: int, stay_n: int,
                 gateways: Sequence[str]) -> tuple[str, ...]:
    """Вопрос завершения: кто потеряет связь (`dropped` — показанные, всего `dropped_n`), у кого нет новой конфигурации,
    кому она не положена (`stay`: без ключа у сервера, без владельца — уйдут с прежним интерфейсом), какие шлюзы на прежнем аплинке (имена — простым текстом)."""
    if dropped_n:
        drop = rich.para(f"<b>Потеряют связь после завершения ({dropped_n}):</b> {', '.join(dropped)}{dropped_more}. "
                         "Чтобы восстановить доступ, потребуется обновить настройки на устройстве.", _MERGED)
    else:
        drop = rich.para(_MERGED if twinless_n else f"{_ALL_MOVED} {_MERGED}")
    out = [rich.para(FINISH_ASK), drop]
    if twinless_n:
        out.append(rich.para(f"⚠️ <b>Без новой конфигурации ({twinless_n}):</b> {', '.join(twinless)}{twinless_more}.",
                             "Новые конфигурации будут созданы для них автоматически. В случае сбоя процесс остановится, "
                             "а прежние настройки останутся активными"))
    if stay_n:
        out.append(rich.para(f"⚠️ <b>Новой конфигурации не будет ({stay_n}):</b> {', '.join(stay)}{stay_more}. У этих записей нет "
                             "ключа на сервере или владельца — они отключатся вместе с прежним интерфейсом"))
    if gateways:
        who = ", ".join(_e(g) for g in gateways)
        out.append(rich.para(
            f"⚠️ {who} ещё на прежнем аплинке: после завершения он потеряет связь с сервером AWG. Шлюз перейдёт на новый "
            "аплинк сам, как только будет на связи, — дождись, затем заверши переезд" if len(gateways) == 1 else
            f"⚠️ {who} ещё на прежнем аплинке: после завершения они потеряют связь с сервером AWG. Шлюзы перейдут на новый "
            "аплинк сами, как только будут на связи, — дождись, затем заверши переезд"))
    return tuple(out)


def cancel_layer(moved: int) -> tuple[str, ...]:
    """Вопрос отмены: сколько устройств людей уже переехало."""
    if not moved:
        said = "Перейти никто не успел — всё вернётся ровно как было"
    elif moved == 1:
        said = ("Уже переехали: 1 устройство — соединение не оборвётся, но при следующей настройке ему выдадут прежнюю "
                "конфигурацию. Список переехавших будет в разделе «🔧 Сервис»")
    else:
        said = (f"Уже переехали: {_devices(moved)} — соединения не оборвутся, но при следующей настройке им выдадут "
                "прежние конфигурации. Список переехавших будет в разделе «🔧 Сервис»")
    return rich.para(CANCEL_ASK), rich.para(said)


# ── итоги ────────────────────────────────────────────────────────────────────
def started(born: int, already: int, profiles: int, devices: int, failed: Sequence[str], failed_more: str, *,
            driven: bool = False) -> str:
    """Переезд начат: сколько новых конфигураций создано и уже было, по какому списку судится готовность, кому не создана;
    начатый сменой ядра (`driven`) не отменяется — и отмены не обещает."""
    out = "🚚 Переезд начат"
    if born or not already:
        out += f"\nНовых конфигураций создано: {born}"
    if already:
        out += f"\nУже существовало: {already}"
    if profiles or devices:
        out += (f"\nГотовность к завершению переезда считаем по списку: "
                f"{_many(profiles, 'профиль', 'профиля', 'профилей')}, {_devices(devices)}")
    if failed:
        out += (f"\n\n⚠️ Не удалось создать конфигурацию: {', '.join(failed)}{failed_more}. Повтори включение — недостающие "
                "докинутся, существующие не задвоятся.")
    out += "\n\nТеперь выдаются только новые конфигурации. Проверь на своём устройстве, прежде чем звать остальных"
    return out + (": прежние конфигурации работают до завершения переезда" if driven else
                  ": если не заработает — «🔧 Сервис» → «↩️ Отменить переезд», и никто, кроме тебя, ничего не заметит")


def not_started(failed: Sequence[str], failed_more: str) -> str:
    """Не создано ни одной новой конфигурации: переезд не включён."""
    who = f" ({', '.join(failed)}{failed_more})" if failed else ""
    return (f"⚠️ <b>Переезд не начат:</b> не удалось создать ни одной новой конфигурации{who}.\n\n"
            "Похоже, новый интерфейс ещё не поднят на сервере. Функция осталась выключенной, выдача идёт по-старому — "
            "подними интерфейс и включи снова.")


def start_why(code: str, data: Mapping[str, object]) -> str:
    """Почему включение отказало — код `failed{why}`; незнакомый — пусто."""
    if code == "not_prepared":
        return "второй интерфейс не поднят"
    if code == "resolver":
        return "резолвер на новом интерфейсе не запустился"
    if code == "unavailable":
        return "не прочитать поколение AmneziaWG на сервере"
    if code == "supply":
        supply = data.get("supply") or 0
        has = f"поставка несёт поколение {supply}" if supply else "поколение поставки не прочитать"
        return f"новый интерфейс заведён под поколение {data.get('generation')} ядра AmneziaWG, а {has}"
    return ""


def start_refused(why: str) -> str:
    return (f"⚠️ <b>Переезд не начат</b>\n\n{_cap(why)}.\n\nФункция осталась выключенной, конфигурации выдаются через "
            "прежний интерфейс — устрани причину и включи снова")


def cancelled(moved: int) -> str:
    if not moved:
        return "↩️ Переезд отменён — изменения откачены: выдаются прежние конфигурации, влияния на пользователей нет"
    return (f"↩️ Переезд отменён: выдаются прежние конфигурации. Уже переехали: {_devices(moved)}; список переехавших — "
            "в разделе «🔧 Сервис»")


def cancel_refused(generation: int) -> str:
    """Отмена отказала: переезд затеян сменой ядра на поколение `generation` — он не отменяется."""
    return (f"⚠️ <b>Не удалось отменить переезд</b>\n\n{_cap(reasons.blocked('generation', generation))}.\n\n"
            "Режим переезда остаётся активным — заверши его, когда все переедут")


def _lost(n: int, names: Sequence[str], rest: str) -> str:
    return (f"\n⚠️ Потеряли связь ({n}): {', '.join(names)}{rest} — вернуть можно повторной настройкой устройства"
            if n else "")


def finished(pairs: int, dropped: tuple[int, Sequence[str], str], *, restart: bool, generation_next: bool) -> str:
    """Завершён: интерфейс стал основным. `dropped` — (сколько, показанные имена, хвост); `restart` — служба
    перезапустится сама; `generation_next` — поставка несёт ядро новее, ждёт следующий переезд."""
    out = "✅ Переезд завершён" + (f" · {_removed(pairs)}" if pairs else "") + _lost(*dropped)
    if restart:
        out += "\nСлужба перезапустится сама через минуту — до этого новые устройства не выдаются"
    if generation_next:
        out += "\n🚚 Поставка несёт ядро AmneziaWG ещё новее — после перезапуска понадобится следующий переезд"
    return out + f"\n<blockquote expandable>{_CHECK}</blockquote>"


def partial(pairs: int, failed: tuple[int, Sequence[str], str], dropped: tuple[int, Sequence[str], str]) -> str:
    """Завершено не до конца: часть пар не закрыта — повтор завершения доберёт только их."""
    n, names, rest = failed
    head = f"{_removed(pairs)}, " if pairs else ""
    return (f"⚠️ Завершено не до конца: {head}не закрыто {n} — сервер не дал снять конфигурацию: {', '.join(names)}{rest}. "
            "Функция оставлена включённой, повтори завершение — доберутся только они" + _lost(*dropped))


def unpromoted(pairs: int, dropped: tuple[int, Sequence[str], str]) -> str:
    """Пары закрыты, а новый интерфейс основным не стал: он остаётся поднятым, следующие включение и завершение повысят
    его."""
    head = f"{_cap(_removed(pairs))}, но" if pairs else "Пары закрыты, но"
    return (f"⚠️ <b>Завершено не до конца:</b> {head} новый интерфейс основным не стал. Выдача идёт через прежний; новый "
            "остаётся поднятым — начни и заверши переезд снова, тогда он станет основным" + _lost(*dropped))


def busy(why: str) -> str:
    """Другое действие переезда занято (`busy{why}`): пройдёт само — подождать и повторить."""
    if why == "restart":
        return "⏳ Переезд завершён, служба ждёт перезапуска — подожди минуту и повтори"
    return f"⏳ {_BUSY.get(why, 'Идёт другое действие переезда')} — подожди и повтори"


def not_running() -> str:
    """Переезд кончился между нажатием и действием."""
    return f"⚠️ {terms.MIG_IDLE}"


__all__ = ["CANCELLING", "CANCEL_ASK", "CANCEL_GO", "DROPPED_TITLE", "FAILED_TITLE", "FINISHING", "FINISH_ASK", "FINISH_GO",
           "KEPT_TITLE", "NAMELESS", "NO_PLAN", "RUNNING_STALE", "STARTING", "START_ASK", "START_COST", "START_GO", "STAY_TITLE", "TWINLESS_TITLE",
           "busy", "cancel_layer", "cancel_refused", "cancelled", "finish_layer", "finished", "fit",
           "more", "more_go", "name", "not_running", "not_started", "partial", "start_layer", "start_refused", "start_why",
           "started", "unpromoted"]
