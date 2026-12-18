"""migration.py — тексты событий переезда профилей: устройство подключилось по
новым настройкам, переезд готов к завершению, нужен переезд (поставка привезла
ядро нового поколения), новый интерфейс стал основным.

Слова те же, что у прежних функций текста (`domain/notices/migration`,
`bot/texts/migration`): там они теперь берутся отсюда.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc_q, name_of, num, text

# почему второй интерфейс не поднялся — коды `agent.migration.model`
_WHY: Final = {
    "no_name": "не нашлось свободного имени интерфейса",
    "subnet": "не нашлось свободной подсети",
    "script": "служба хоста не смогла завести интерфейс",
    "timeout": "служба хоста не уложилась в срок",
    "unavailable": "служба хоста не отвечает",
}


def migration_hello(device_name: str) -> str:
    """Поздравление ПОЛЬЗОВАТЕЛЮ, когда его устройство впервые подключилось по
    новым настройкам. Шлётся один раз на устройство.

    Вторая строка — единственное действие, которое от человека требуется: старый
    профиль в приложении никуда не девается сам, а когда переезд завершат, он
    просто перестанет работать. Сказать об этом надо в момент успеха, пока
    человек ещё в приложении.
    """
    return (f"Всё получилось! Устройство «{esc_q(device_name)}» успешно подключено "
            f"с новыми настройками и стало ещё защищённее от блокировок 💪🏻\n"
            f"Прошлую ссылку для подключения можно удалить из приложения "
            f"AmneziaVPN — она скоро перестанет работать")


def gateways_tail(done: int, total: int) -> str:
    """«🛰 0 из 1» — шлюзы состава переезда: хвост счёта в панели администратора и в готовности."""
    return f"🛰 {done} из {total}"


def migration_ready(clients_done: int, clients_total: int, devices_done: int, devices_total: int,
                    gateways_done: int, gateways_total: int) -> str:
    """Все живые переехали. Сообщение НЕ завершает переезд — решение за администратором,
    и в тексте сразу сказано, что дальше, иначе «готово» повиснет фактом без
    следствия. Числа — люди и их устройства; шлюзы — хвостом «🛰», только если они
    были в составе: их устройства — не устройства людей, но готовность ждала и их.
    Людей в составе нет — нет и их чисел (нули не выводим)."""
    counts = []
    if clients_total:
        counts.append(f"Профилей: {clients_done} из {clients_total}, устройств: {devices_done} из {devices_total}")
    if gateways_total:
        counts.append(gateways_tail(gateways_done, gateways_total))
    line = " · ".join(counts)
    return ("🚚 Все недавно активные устройства переехали\n"
            + (f"{line}\n" if line else "") + "\n"
            "Можно завершать: «⚙️ Настройки» → «🔧 Сервис» → «✅ Завершить». "
            "До завершения прежние конфигурации продолжают работать, а отмена по-прежнему "
            "безопасна")


def migration_generation_pending(why: str = "") -> str:
    """Поставка привезла ядро нового поколения, а второй интерфейс сам не поднялся (`why` — код причины; незнакомый
    код — строка без слов причины); кнопка под сообщением повторяет подготовку."""
    reason = ""
    if why:
        said = _WHY.get(why)
        reason = "Новый интерфейс не поднялся" + (f": {said}" if said else "") + ".\n"
    return ("🚚 Новое ядро AmneziaWG ждёт переезда профилей\n" + reason + "\n"
            "Для переезда нужен новый интерфейс на новых параметрах ядра — подниму его по кнопке, "
            "потом предложу начать переезд")


def migration_needed(generation: int, applied: int) -> str:
    """Инфобокс при старте: поставка привезла ядро нового поколения."""
    return ("🚚 Нужен переезд профилей\n\nОбновление привезло ядро "
            f"AmneziaWG поколения {generation} — конфигурации поколения {applied} оно не "
            "обслуживает. Рядом со старым интерфейсом уже поднят новый: начни переезд — "
            "каждое устройство получит вторую конфигурацию на новых параметрах. Пользователи "
            "применят изменения, когда им будет удобно — прежние конфигурации продолжат "
            "работать до завершения переезда\n\nПока переезд не завершён, обновления со "
            "следующей сменой ядра не встанут: переезд держит только два интерфейса сразу")


def migration_promoted(iface: str, dns: str = "", former: str = "") -> str:
    """Новый интерфейс стал основным. Событие выпускается уже после перезапуска службы — обещания
    перезапуститься в словах нет; прежний гасится после слова — о нём будущим временем."""
    old = (f"Прежний интерфейс <code>{esc_q(former)}</code> будет остановлен и исключён из автозагрузки "
           f"(конфиг будет сохранён как <code>{esc_q(former)}.conf.old</code>)" if former else
           "Прежний интерфейс будет остановлен и исключён из автозагрузки "
           "(конфиг будет сохранён с расширением <code>.conf.old</code>)")
    return (f"🚚 <b>Основным интерфейсом назначен <code>{esc_q(iface)}</code></b>\n"
            f"Новые устройства будут создаваться на нём. {old}"
            + (f"\n🔒 DNS пользователей — локальный резолвер <code>{esc_q(dns)}</code>" if dns else ""))


@template(ev.evt_migration_promoted)
def _promoted(s: Shown) -> str:
    return migration_promoted(text(s, "interface"), text(s, "dns"), text(s, "former"))


@template(ev.evt_migration_device_moved)
def _moved(s: Shown) -> str:
    return migration_hello(name_of(s.fields["device"]))


@template(ev.evt_migration_ready)
def _ready(s: Shown) -> str:
    return migration_ready(num(s, "profiles_done"), num(s, "profiles_total"), num(s, "devices_done"),
                           num(s, "devices_total"), num(s, "gateways_done"), num(s, "gateways_total"))


@template(ev.evt_migration_needed, variants=["interface_pending"])
def _pending(s: Shown) -> str:
    return migration_generation_pending(text(s, "why"))


@template(ev.evt_migration_needed, variants=["ready"])
def _needed(s: Shown) -> str:
    return migration_needed(num(s, "generation"), num(s, "applied"))
