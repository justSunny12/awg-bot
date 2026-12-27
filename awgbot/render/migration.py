"""migration.py — тексты событий переезда профилей: устройство подключилось по
новым настройкам, переезд готов к завершению, нужен переезд (поставка привезла
ядро нового поколения), новый интерфейс стал основным; почему подсеть второго
интерфейса не годится (отказ `migration.prepare{why: subnet}`).

Слова те же, что у прежних функций текста (`domain/notices/migration`,
`bot/texts/migration`): там они теперь берутся отсюда.
"""
from __future__ import annotations

from typing import Final, Mapping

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


# почему переезд сейчас не начать — коды `agent.migration.model.Blocker`
_BLOCKED: Final = {
    "running": "переезд уже идёт",
    "prepared": "второй интерфейс уже поднят — начни переезд в «🔧 Сервис» или отмени его",
    "preparing": "второй интерфейс как раз поднимается",
    "restart": "переезд завершён, служба ждёт перезапуска",
}


def blocked(why: str, generation: int = 0) -> str:
    """Почему переезд сейчас не начать, простым текстом; `generation` — поколение, на которое идёт переезд, начатый
    сменой ядра."""
    if why == "generation" and generation:
        return f"идёт переезд на поколение {generation}: он начат сменой ядра и обязан завершиться первым"
    return _BLOCKED.get(why, _BLOCKED["running"])


def why(code: str) -> str:
    """Почему второй интерфейс не поднялся — код причины словами; незнакомый — пусто."""
    return _WHY.get(code, "")


def _gw(name: object, slot: object) -> str:
    return f"«{esc_q(name)}»" if name else str(slot)


def _taken_by(by: str, name: object, slot: object) -> str:
    """Чем занята названная подсеть — `data.by` отказа (`agent.migration.model.TakenBy`); имя — интерфейса либо
    шлюза, слот — номер шлюза; незнакомое — без слов о том, чем."""
    if by == "iface":
        return f"её пересекает подсеть интерфейса <code>{esc_q(name)}</code>"
    if by == "link":
        return (f"её пересекает линк шлюза {_gw(name, slot)}" if slot else
                f"её пересекает линк сопряжения <code>{esc_q(name)}</code>")
    if by == "host":
        return f"она пересекает сеть сервера на интерфейсе <code>{esc_q(name)}</code>"
    if by == "lan":
        return f"её пересекает локальная сеть шлюза {_gw(name, slot)}"
    if by == "resolver":
        return "в ней адрес резолвера администратора"
    if by == "space":
        return "она пересекает адреса локальных сетей шлюзов в туннеле"
    return "она пересекает занятую сеть"


def subnet_refused(data: Mapping[str, object]) -> str:
    """Почему подсеть второго интерфейса не годится — данные отказа `migration.prepare{why: subnet}`: названная не
    частная или занята (и чем); причины нет — своей свободной подсети не нашлось."""
    why = data.get("subnet")
    if why == "private":
        return "Подсеть не подходит: нужна частная подсеть /24 — 10.x.x, 172.16–31.x или 192.168.x"
    if why != "taken":
        return _WHY["subnet"].capitalize()
    what = _taken_by(str(data.get("by") or ""), data.get("name") or "", data.get("slot") or "")
    return f"Подсеть занята: {what}. Выбери другую"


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
                    gateways_done: int, gateways_total: int, driven: bool = False) -> str:
    """Все живые переехали (`driven` — переезд начат сменой ядра: отменить его нельзя, и об отмене — ни слова). Сообщение НЕ завершает переезд — решение за администратором,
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
            "До завершения прежние конфигурации продолжают работать"
            + ("" if driven else ", а отмена по-прежнему безопасна"))


def migration_generation_pending(why: str = "") -> str:
    """Поставка привезла ядро нового поколения, а второй интерфейс сам не поднялся (`why` — код причины; незнакомый
    код — строка без слов причины); кнопка под сообщением повторяет подготовку."""
    reason = ""
    if why:
        said = _WHY.get(why)
        reason = "Новый интерфейс не поднялся" + (f": {said}" if said else "") + ".\n"
    return ("<b>🚚 Новое ядро AmneziaWG ждёт переезда профилей</b>\n" + reason + "\n"
            "Для переезда нужен новый интерфейс на новых параметрах ядра — подниму его по кнопке, "
            "потом предложу начать переезд")


def migration_needed(generation: int, applied: int) -> str:
    """Инфобокс при старте: поставка привезла ядро нового поколения."""
    return ("<b>🚚 Нужен переезд профилей</b>\n\nОбновление привезло ядро "
            f"AmneziaWG поколения {generation}. Конфигурации поколения {applied} пока работают, но следующая "
            "смена ядра их уже не примет. Рядом со старым интерфейсом поднят новый: начни переезд — "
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
                           num(s, "devices_total"), num(s, "gateways_done"), num(s, "gateways_total"), bool(s.get("driven")))


@template(ev.evt_migration_needed, variants=["interface_pending"])
def _pending(s: Shown) -> str:
    return migration_generation_pending(text(s, "why"))


@template(ev.evt_migration_needed, variants=["ready"])
def _needed(s: Shown) -> str:
    return migration_needed(num(s, "generation"), num(s, "applied"))
