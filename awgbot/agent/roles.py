"""roles.py — сборка ролей агента: сервер AWG, шлюз, гостевой экземпляр, сборка без служб.

Одна функция на роль. Порядок строк в теле — порядок слоёв: модуль получает договоры только
тех, кто создан выше по тексту. Порт нижнего исполняет класс `serves.py` верхнего; привязка —
в конце функции, одной группой строк `put`. Правил здесь нет: ни переходников, ни лямбд с
логикой, ни литералов поставщиков, ни перевода отказов, ни чтения настроек.

Аргументы `build` модуля — только: `base`; `host` (исполнение протокола `Host` своего `_host`
над `HostClient` — одно на все роли); договоры нижних (`<сосед>.api.Api`); `Bind[<свой порт>]`
и `Plug[<свой порт>]`; своя «сеть наружу» (`net`), если модуль ходит в сеть сам (почта, GitHub,
RIPEstat), `SecretFile` владельцу секрета и `kernel.conf.Table` модулю `settings`. Ни прежнего
объекта, ни `Any`, ни вписываемых имён.
Исполнение «соседа в роли нет» (`NoPair`, `NoRestarts`, `NoHold`) лежит у владельца порта, а не
в сборке.

Здесь договорная часть файла: порядок модулей ролей (его читают сторожа и ядро), форма собранной
роли, подписи функций и блок переходного пакета 5.0.0 (`upgrade42()` ниже). Тела функций в договорную часть
не входят.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Final, Mapping

from awgbot.agent.access.model import Rule
from awgbot.agent.kernel.conf import Table
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wiring import Base, Bind, Built, ModuleDef, Role, Writes

# Порядок слоёв ролей: имена модулей на проводе. `quorum`, `wire`, `kernel` — не модули диспетчера
# (операций провода у них нет) и в перечень не входят. Модули шлюза: общие договоры сервера на шлюзе
# исполняют модули шлюза и отдают сборке по `Built` на договор — `peers` (служба AWG) стоит сразу
# за `gw.host`, `sshaccess` и `firewall` (половина «вход») — за `gw.sshaccess`; `health` в сборке
# шлюза ведёт и ресурсы хоста. Порядок гостевого экземпляра — у договора резерва.
SERVER_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "users", "devices", "peers", "resolver", "configs", "blocks", "traffic", "subscription",
    "people", "slots", "routing", "firewall", "sshaccess", "migration", "updates", "backups", "reserve",
)
GATEWAY_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "updates",
    "gw.host", "peers", "gw.ask", "gw.channel", "gw.sshaccess", "sshaccess", "firewall", "gw.lan", "gw.own",
    "gw.svc", "gw.reserve", "gw.rekey", "gw.join", "gw.cfg", "gw.keep", "gw.upd", "gw.mon",
)
# Гостевой экземпляр: модули области «сервис» в нём — settings, notify.eventq, notify.mail,
# channels.telegram, updates (только чтения), backups (только чтение `state`), migration (чтения);
# полный перечень и порядок даёт договор резерва.
ORDER: Final[Mapping[Role, tuple[str, ...]]] = {"server": SERVER_ORDER, "gateway": GATEWAY_ORDER}

# ── переходный пакет 5.0.0 ───────────────────────────────────────────────────
# Имя части переходного пакета (`awgbot/upgrade42/`): под ним пакет собран в
# роли (`Built.name`, `ModuleDef.name`), им же — владелец его записей реестра (`proto/owners.toml`) и каталога
# событий (`proto/events.toml`). В `ORDER` не входит: постоянный порядок ролей пакета не знает. Следующий выпуск
# снимает пакет, эту константу, `upgrade42()` и блок в `server`/`gateway` целиком (сторож
# `tests/unit/test_arch_upgrade42.py`: имя — только в закрытом перечне мест).
UPGRADE42: Final = "upgrade42"


@dataclass(frozen=True)
class Assembled:
    """Собранная роль. `modules` — в порядке слоёв; `rules` — «модуль.операция» → правило
    (`access.model.table` по пометкам `Api` модулей роли); `served` — модуль → операции, которые
    роль исполняет (`api.SERVED[role]`; операция гостевого экземпляра вне перечня — `failed{why:
    guest}` диспетчером до тела; у шлюза — не регистрируется); `writes` — порт ядра к положению
    сервера (пара либо `wiring.Solo`)."""
    role: Role
    base: Base
    modules: tuple[Built[object], ...]
    rules: Mapping[str, Rule]
    served: Mapping[str, frozenset[str]]
    writes: Bind[Writes]

    def of(self, name: str) -> Built[object]:
        """Собранный модуль по имени на проводе; нет — `AssemblyError`."""
        ...


def defs(role: Role) -> tuple[ModuleDef, ...]:
    """Статические объявления модулей роли в порядке `ORDER[role]` (гостевой экземпляр — по
    договору резерва): из них до создания модулей читаются `SETTINGS`, пометки правил, `SERVED`,
    `TABLES`, `EMITS`. На шлюзе `peers`, `sshaccess`, `firewall` — объявления общих договоров
    сервера (их `Built` отдают `gw.host` и `gw.sshaccess`). Переходный пакет есть в поставке
    (`upgrade42()`) — его объявление (`ModuleDef` с именем `UPGRADE42`, у сервера и у шлюза) идёт
    последним: пакет выше всех модулей роли."""
    ...


def upgrade42() -> ModuleType | None:
    """Переходный пакет `awgbot.upgrade42`, если он есть в поставке: обычный импорт без механики
    загрузки кода; пакета нет — `None` (выпуск после 5.0.0); ошибка внутри пакета — не «пакета нет»,
    а отказ сборки (`AssemblyError`). Части пакета — одним блоком в конце `server` и `gateway`, до
    строки `owners.put`: на сервере — ход (`Built` части `UPGRADE42`:
    такты, шаги старта, события с владельцем `upgrade42`), исполнение `slots.Rider` семейства `u42`,
    поставщики портов `slots.ForeignHello` и `slots.ForeignUpdate`; на шлюзе — часть канала
    `gw.channel.Part` семейства `u42` и поставщик `gw.channel.ForeignServer`. Формы частей и аргументы их
    сборки (`upgrade42/build.py`) — договор пакета; порты, в которые они ставятся, — договоры
    `slots` и `gw`. Гостевой экземпляр и `offline` пакета не собирают. Вид блока:

        сервер: up = u42.build.server(base, slots=slots.api, updates=updates.api, telegram=telegram.api)
                foreign_hello.put(up.hello); foreign_update.put(up.update)
                riders — `(…) + (up.rider,)`; built — `(…) + (up.built,)`
        шлюз:   gp = u42.build.gateway(base, channel=channel.api)
                parts — `(…) + (gp.part,)` (последней); foreign_server.put(gp.foreign); built — `(…) + (gp.built,)`
    """
    ...


def server(base: Base, host: HostClient, conf_table: Table) -> Assembled:
    """Сервер AWG. Первая строка — `access.model.table(apis_of(defs("server")))`; последняя —
    `settings` получает порт `Owners` над проверками и реакциями настроек всех `Built`; `conf_table` —
    принятые значения настроек, только модулю `settings` (то же ядро настроек, что `base.conf`). Адаптера
    Telegram может не быть (установка «настроить позже»): сборка от этого не зависит — разница
    только в факте `channels.telegram.adapter().on`."""
    ...


def gateway(base: Base, host: HostClient, conf_table: Table) -> Assembled:
    """Шлюз: те же конструкторы модулей области «сервис», пары нет — `writes.put(Solo())`,
    порты пары — исполнения «пары нет» их владельцев; порт `notify.mail.Egress` — исполнение
    `gw/mon/serves.py::Egress` (живая проба выхода наружу). Адаптер Telegram выключен — шлюз «без
    бота»: разница только в факте `channels.telegram.adapter().on`, отдельной сборки нет.
    Перезапуска агента после сопряжения и нового токена нет."""
    ...


def guest(base: Base, host: HostClient, conf_table: Table) -> Assembled:
    """Гостевой экземпляр: `host` — `HostClient.local(core.guest.build(runner, …))`; стороны
    хоста модулей — те же, что у сервера; `config.GUEST` модули не читают."""
    ...


def offline(base: Base, conf_table: Table) -> Assembled:
    """Для `tools/`: база остановленной службы, без клиента службы хоста, без тактов и
    слушателей; модули — `access`, `identity`, `settings`, `backups` (слияние копий) и те, кого
    зовёт слияние (`blocks`, `traffic`, `subscription`). Второго агента инструмент не собирает:
    всё, что меняет хост, `tools/agentcli` зовёт у агента по сокету."""
    ...


__all__ = ["Assembled", "GATEWAY_ORDER", "ORDER", "SERVER_ORDER", "UPGRADE42", "defs", "gateway", "guest", "offline",
           "server", "upgrade42"]
