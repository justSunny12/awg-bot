"""joining.py — слова сообщения подключения шлюза командой: заголовок по виду заявки, как поставить шлюз, команда и её
срок, код с экрана шлюза, вопрос об отмене замены и итоги, которых событие хода не различает (замена, «не актуально»).

Строки хода (подключился, с двух адресов, другая линия выпусков, код верный, подключён) — у уведомлений
(`render/gateway/join.py`): сообщение то же, что правит событие, и слова у них одни. Имя шлюза — от человека: всё
экранируется здесь.
"""
from __future__ import annotations

from typing import Final

from awgbot.render import links
from awgbot.render.gateway import join as notes
from awgbot.render.textfmt import rich
from awgbot.render.words import esc_q, ver

PREPARING: Final = "🛰 Готовлю команду подключения…"
CODE: Final = "✏️ Ввести код"
CANCEL: Final = "⬅️ Отменить"
CANCEL_REPLACE: Final = "↩️ Отменить замену"
GONE: Final = "Подключение больше не действует"
EARLY: Final = "Шлюз ещё не подключился — код появится на его экране в конце установки"
JOINED: Final = "Код уже принят — подключение не отменить"
FORMAT: Final = "Код — 6 букв и цифр, например K7F-2QX"
# адреса шлюза сервер не узнал
CONNECTED: Final = "🟢 Шлюз подключился — введи код с экрана шлюза"
KEEP: Final = "Оставить"
FORMER_GONE: Final = "Устройства уже нет"
FORMER_TAKEN: Final = "Устройство с тех пор изменилось: переименовано, передано или снова шлюз. Удалить его можно из карточки"
FORMER_DROPPED: Final = rich.para("Прежнее устройство удалено")
SUPERSEDED: Final = rich.para("ℹ️ Не актуально: выпущена новая команда — эта больше не действует")
# отказы выдачи команды (`slots.join_issue`): команда не выпущена, ничего не тронуто
ISSUE_REFUSED: Final[dict[str, str]] = {
    "no_admin": "сначала заведи свой профиль: шлюз станет его устройством",
    "limit": "шлюзов уже столько, сколько можно подключить",
    "release": "выпуск агента для шлюза не найден — проверь обновления сервера AWG",
    "filter": "файервол сервера AWG не принял линк нового шлюза — команда не выпущена",
    "fleet": "идёт обновление шлюзов — подключи после него",
    "installing": "идёт установка обновления — подключи после неё",
}
# устройство не годится слоту (`data.device`) — и при выдаче, и при верном коде
DEVICE: Final[dict[str, str]] = {
    "foreign": "устройства этой заявки больше нет",
    "busy": "устройство уже занято другим шлюзом или другой заявкой",
    "no_seat": "новое устройство не завести: устройств у профиля столько, сколько можно",
    "pool_full": "новое устройство не завести: свободных адресов в подсети VPN не осталось",
}
ADDRESS_BUSY: Final = "адрес или ключ нового устройства уже у другой записи"
RESTART: Final = "переезд профилей ждёт перезапуска бота — пришли код после него"


def head(name: str, replace: bool) -> str:
    """Заголовок по виду заявки; `name` — имя слота как есть."""
    return f"🔁 <b>Замена устройства «{esc_q(name)}»</b>" if replace else notes.head(name)


def how(kit: bool, version: str) -> str:
    """Как поставить шлюз: одной командой из выпуска или скриптом сервера (выпуска этой версии в открытом доступе нет)."""
    agent = esc_q(ver(version))
    if kit:
        return (f"Сервер AWG стоит не из выпуска — агента {agent} на GitHub нет, шлюз (Debian или Raspberry Pi OS, часы "
                "синхронизированы) ставится скриптом сервера: <code>sudo awg-bot gw-kit --stdout</code> на сервере, как "
                "передать его шлюзу — <code>awg-bot help</code>. Скрипту нужен токен <code>AWGJ1…</code> из команды:")
    return ("Выполни на этом устройстве одну команду (Debian или Raspberry Pi OS, часы синхронизированы, нужен доступ к "
            f"GitHub) — она поставит AmneziaWG и агента {agent} и подключит шлюз к серверу AWG:")


def waiting(until: str) -> str:
    """Ждём шлюз; `until` — срок команды: дата и время в поясе показа, без его метки."""
    return (f"В конце шлюз покажет код подтверждения — введи его здесь, нажав кнопку «{CODE}». Команда действует до "
            f"{until} и только для этого слота")


def page(name: str, replace: bool, kit: bool, version: str, command: str, step: str) -> str:
    """Сообщение с командой без кнопок: заголовок, как поставить, команда, строка хода (готовый HTML)."""
    return "".join((rich.head(head(name, replace)), rich.para(how(kit, version)), rich.para(f"<code>{esc_q(command)}</code>"),
                    rich.para(step)))


def brief(name: str, replace: bool, step: str) -> str:
    """То же сообщение под слоем ввода или вопроса: заголовок и строка хода. Команды здесь нет: она уже выполнена, а с нею
    слой ушёл бы за край экрана телефона."""
    return rich.head(head(name, replace)) + rich.para(step)


def prompt() -> tuple[str, ...]:
    """Слой ввода кода на сообщении подключения."""
    return (rich.para("🔑 <b>Код с экрана шлюза</b>"),
            rich.para("Пришли 6 символов из терминала шлюза, например <code>K7F-2QX</code>; регистр, пробелы и дефис не "
                      "важны"))


def wrong(left: int) -> str:
    """Код не совпал — над живым вводом."""
    return f"Код не совпал — сверь с экраном шлюза. Осталось попыток: {int(left)}"


def ask_cancel(name: str) -> tuple[str, ...]:
    """Вопрос об отмене замены; `name` — имя слота как есть."""
    return (rich.para(f"↩️ <b>Отменить замену «{esc_q(name)}»?</b>"),
            rich.para("Линк вернётся на ключи прежнего устройства, команда перестанет действовать"))


def warned(said: str) -> str:
    """Причина над живым вводом (`said` — простой текст)."""
    return rich.para(f"⚠️ {esc_q(said)}")


def _named(name: str, slot: int) -> str:
    """Имя шлюза дверью в его карточку; слота нет (0) — текстом: вести некуда. Метка уведомлений здесь не годится: её
    раскрывает показ событий, а это сообщение рисует и нажатие."""
    return f"«{rich.go(links.param(links.GW, slot), name)}»" if slot else f"«{esc_q(name)}»"


def accepted(name: str, slot: int) -> str:
    """Код верный — команды в сообщении больше нет."""
    return rich.para(notes.accepted(_named(name, slot)))


def done(name: str, slot: int, version: str) -> str:
    return rich.para(notes.done(_named(name, slot), version))


def _device(name: str, device: int) -> str:
    """Имя устройства дверью в его карточку."""
    return f"«{rich.go(links.param(links.DEV, device), name)}»"


def ask_former(name: str, device: int) -> str:
    """Замена окончена: прежнее устройство — обычное, с действующей конфигурацией; снять ли его, решает человек."""
    return rich.para(f"Прежнее устройство {_device(name, device)} больше не шлюз, но его конфигурация действует. Удалить его?")


def former_kept(name: str, device: int) -> str:
    return rich.para(f"Прежнее устройство оставлено — оно в «📱 Мои устройства» под именем {_device(name, device)}")


def closed(name: str, slot: int) -> str:
    """Закрыто не отменой, не кодом и не сроком: подробности — отдельным уведомлением."""
    return rich.para(notes.closed(_named(name, slot)))


def cancelled(name: str, slot: int) -> str:
    """Подключение отменено; `slot` здесь и в прочих итогах — шлюз, который остался (замена), 0 — нового шлюза нет."""
    if slot:
        return rich.para(f"ℹ️ Замена отменена — линк вернулся прежнему устройству {_named(name, slot)}, команда больше не "
                         "действует")
    return rich.para(notes.cancelled(_named(name, 0)))


def refused(name: str, slot: int) -> str:
    """Попытки кода кончились."""
    if slot:
        return rich.para(f"⛔ Код не совпал трижды — замена устройства {_named(name, slot)} отменена, команда больше не "
                         "действует: линк вернулся прежнему устройству. Попробовать снова — в карточке шлюза: «⚙️ Настройки "
                         "шлюза» → «🔁 Заменить»")
    return rich.para(notes.refused(_named(name, 0)))


def expired(name: str, slot: int) -> str:
    if slot:
        return rich.para(f"⚠️ Замена устройства {_named(name, slot)} не завершилась за час — линк вернулся прежнему "
                         "устройству")
    return rich.para(notes.expired(_named(name, 0)))


def revert_failed(name: str, slot: int, why: str) -> str:
    """Отмена прошла, а линк не вернулся; `why` — причина службы хоста как есть."""
    return rich.para(f"⚠️ Линк {_named(name, slot)} не вернулся: {esc_q(why)}. Команда больше не действует; повторю возврат "
                     "через минуту")


__all__ = ["ADDRESS_BUSY", "CANCEL", "CANCEL_REPLACE", "CODE", "CONNECTED", "DEVICE", "EARLY", "FORMAT", "FORMER_DROPPED",
           "FORMER_GONE", "FORMER_TAKEN", "GONE",
           "ISSUE_REFUSED", "JOINED", "KEEP", "PREPARING", "RESTART", "SUPERSEDED", "accepted", "ask_cancel", "ask_former",
           "brief", "cancelled", "closed", "done", "expired", "former_kept", "head", "how", "page", "prompt", "refused",
           "revert_failed", "waiting", "warned", "wrong"]
