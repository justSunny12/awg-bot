"""serve.py — провод агента: слушатель сокета, классы клиентов, диспетчер над собранной ролью.

Договорная часть: классы клиентов и их акторы, доли потоков, форма хука отказов и подписи двух
функций. Остаётся без правки (тело): путь и права сокета, классификация клиента по тому, кого
назвало ядро (`SO_PEERCRED` + юнит, `common/callers.unit_class`), хуки ядра `idem`, `on_act`,
`read_scope`.

Чего здесь нет в итоге: перечней `ACTS`, `GW_ACTS`, `TERMINAL_ACTS`, `BOT_ACTS` (кому открыто
действие — `via` правила операции у владельца, `access.model.Rule`), двух рукописных наборов
модулей с `isinstance(agent, GwAgent)` (набор — `Assembled.modules`), подмены модулей прежним
слоем для терминала, строковых имён операций и поставщиков (сторож), процесса бота внутри агента
(`inproc` уходит в `tests/agentkit.py`).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.kernel.events import Events
from awgbot.agent.roles import Assembled
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError

SOCK: Final = "/run/awg-agent/agent.sock"
PART: Final = "agent"

# Классы клиентов слушателя агента:
#   cli   терминал хоста (root): `tools/agentcli`, команды `awg-bot`; актор `cli:root`. Пока администратора нет,
#         тот же класс и тот же актор проходят только операции с `unclaimed=True` (решает `access` по таблице правил,
#         не провод): «назначен ли», первый код и первое устройство администратора, токен бота установки
#         (`identity.admin`, `identity.admin_code`, `people.admin_bootstrap`, `channels.telegram.adapter_put`)
#   bot   процесс юнита `awg-bot.service` (часть бота): актор человека `telegram:<id>` либо актор
#         цикла интерфейса `adapter:<имя>` (подписка очереди, желаемое Telegram, части интерфейса,
#         отметка жизни)
#   open  процесс открытия резерва — юнит `awg-bot-rsvopen*` (тем же правилом юнита, что у службы
#         хоста); актор `open:<сторона>`; открыта одна операция — `reserve.open_step`
#         (`[op."reserve.open_step"] clients = ["open"]` реестра)
CLASSES: Final = frozenset({"cli", "bot", "open"})
ACTORS: Final[Mapping[str, tuple[str, ...]]] = {
    "cli": ("cli:root",),
    "bot": ("telegram:", "adapter:"),
    "open": ("open:",),
}
# Вход правила операции (`Rule.via`) → классы клиентов: `telegram` — `bot`; `cli` — `cli` (актор
# `cli:root`). Пустой `via` — только у чтений: «через любого». Другой способ входа (место под него —
# форма актора `<поставщик>:<субъект>`) появится вместе со своим входом и классом; в 5.0.0 его нет.
VIA_CLASSES: Final[Mapping[str, frozenset[str]]] = {
    "telegram": frozenset({"bot"}),
    "cli": frozenset({"cli"}),
}
# потоков исполнителя: терминал — человек; бот — чаты всех пользователей разом и одно длинное
# ожидание очереди; процесс открытия — один вызов за раз
SHARES: Final[Mapping[str, int]] = {"cli": 2, "bot": 8, "open": 1}
DIR_MODE: Final = 0o700
SOCK_MODE: Final = 0o660                         # группа агента: бот и процесс открытия — её члены

# Хук диспетчера `refuse` (новый, `proto/dispatch.Dispatcher(refuse=…)`): исключение исполнителя,
# которое хук узнал, уходит клиенту этим отказом, а не `internal`. Здесь он узнаёт два:
# `kernel.errors.WriteHeld` → `Assembled.writes.get().held()` (`failed{why: away, peer}` /
# `denied{why: fenced, fence}`); `kernel.host.HostRefused` → `kernel.host.api_error(refusal)`
# (`unavailable{via: "core", op, code, why, detail}`). Прочее — `None` (провод отдаёт `internal`).
Refuse = Callable[[BaseException], ApiError | None]


def dispatcher(built: Assembled, queue: Events) -> Dispatcher:
    """Диспетчер роли: для каждого `m` из `built.modules` — `add(m.name, m.contract, m.api,
    clients=…)`, где классы клиентов операции выведены из `via` её правила (`VIA_CLASSES`);
    операции вне `built.served[m.name]` у гостевого экземпляра отвечают `failed{why: guest}` до
    тела, у шлюза не регистрируются; без правила операция не открыта никому. Возможности в
    привете — имена модулей роли и слово роли. Авторизация — `access.authorize` с таблицей
    `built.rules`; хук `refuse` — по `Refuse` выше."""
    ...


def listener(built: Assembled, queue: Events, path: str = SOCK) -> object:
    """Слушатель сокета агента над `dispatcher`. Привет принят — готовность (слушатель
    поднимается после шагов схемы и шагов старта без `after_listen`): на это опирается
    `tools/agentcli.ensure()`. Подключился бот — провод ставит заглушки портов, которые он
    исполняет (`Plug` модулей: `channels.telegram.TgExec`, `channels.telegram.Ui`), и зовёт
    `channels.telegram.adapter_up`; соединение пропало — снимает."""
    ...


__all__ = ["ACTORS", "CLASSES", "DIR_MODE", "PART", "Refuse", "SHARES", "SOCK", "SOCK_MODE", "VIA_CLASSES",
           "dispatcher", "listener"]
