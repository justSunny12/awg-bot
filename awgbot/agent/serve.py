"""serve.py — провод агента: слушатель сокета, классы клиентов, диспетчер над собранной ролью.

Договорная часть: классы клиентов и их акторы, доли потоков, форма хука отказов и подписи двух
функций. Остаётся без правки (тело): путь и права сокета, классификация клиента по тому, кого
назвало ядро (`SO_PEERCRED`, только uid: root — терминал, пользователь бота — бот, прочим класса нет),
хуки ядра `idem`, `on_act`, `read_scope`.

Чего здесь нет в итоге: перечней открытых действий по классам (кому открыто
действие — `via` правила операции у владельца, `access.model.Rule`), двух рукописных наборов
модулей по виду агента (набор — `Assembled.modules`), подмены модулей прежним
слоем для терминала, строковых имён операций и поставщиков (сторож), процесса бота внутри агента
(`inproc` уходит в `tests/agentkit.py`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import stat
from typing import Any, Callable, Final, Mapping, Sequence, cast

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.calls import model as calls_model
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.kernel.host import Flight, HostRefused, api_error
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.wiring import AssemblyError, Halt, Plug
from awgbot.agent.roles import Assembled
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Request, Response
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import local_of
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.transport.fds import Cred, close_all
from awgbot.proto.transport.local import AGENT_SOCK, UnixServer
from awgbot.proto.transport.peer import Peer

log = logging.getLogger("awgbot.agent.serve")

SOCK: Final = AGENT_SOCK                # путь — общий с терминалом и ботом (`proto/transport/local.py`)
PART: Final = "agent"
BOT: Final = "bot"                     # имя модуля бота на проводе: порт интерфейса агент зовёт `bot.<операция>`

# Классы клиентов слушателя агента:
#   cli   терминал хоста (root): `tools/agentcli`, команды `awg-bot`; актор `cli:root`. Пока администратора нет,
#         тот же класс и тот же актор проходят только операции с `unclaimed=True` (решает `access` по таблице правил,
#         не провод): «назначен ли», первый код и первое устройство администратора, токен бота установки
#         (`identity.admin`, `identity.admin_code`, `people.admin_bootstrap`, `channels.telegram.adapter_put`,
#         `adapter_on`, `backups.inspect`, `restore`, `restore_drop`, `restore_ready`)
#   bot   процесс юнита `awg-bot.service` (часть бота): актор человека `telegram:<id>` либо актор
#         цикла интерфейса `adapter:<имя>` (подписка очереди, части интерфейса,
#         отметка жизни)
#   server  сервер по каналу конфигурации шлюза (только у шлюза, не через сокет: `classify` его не даёт никому):
#         нажатие во вкладке шлюза в боте сервера, строкой провода в слове `call` (`agent/gw/calls`); актор —
#         только человек из чата. Вход правила тот же, что у бота: класс открыт там же, где `bot`
CHANNEL: Final = calls_model.CLASS
CLASSES: Final = frozenset({"cli", "bot", CHANNEL})
ACTORS: Final[Mapping[str, tuple[str, ...]]] = {
    "cli": ("cli:root",),
    "bot": ("telegram:", "adapter:"),
    CHANNEL: (calls_model.PERSON + ":",),
}
# Вход правила операции (`Rule.via`) → классы клиентов: `telegram` — `bot` и сервер по каналу; `cli` — `cli`
# (актор `cli:root`). Пустой `via` — только у чтений: «через любого». Другой способ входа (место под него —
# форма актора `<поставщик>:<субъект>`) появится вместе со своим входом и классом; в 5.0.0 его нет.
VIA_CLASSES: Final[Mapping[str, frozenset[str]]] = {
    "telegram": frozenset({"bot", CHANNEL}),
    "cli": frozenset({"cli"}),
}
# потоков исполнителя: терминал — человек; бот — чаты всех пользователей разом и одно длинное
# ожидание очереди; сервер по каналу — своя доля у части канала (на сокете этого класса не бывает)
SHARES: Final[Mapping[str, int]] = {"cli": 2, "bot": 8, CHANNEL: calls_model.SHARE}
DIR_MODE: Final = 0o700
SOCK_MODE: Final = 0o660                         # группа файла — основная группа бота: в группу агента его не включают

# какой частью вправе назваться клиент каждого класса в привете
_PARTS: Final[Mapping[str, frozenset[str]]] = {"cli": frozenset({"cli"}), "bot": frozenset({"bot"})}

# Хук диспетчера `refuse` (новый, `proto/dispatch.Dispatcher(refuse=…)`): исключение исполнителя,
# которое хук узнал, уходит клиенту этим отказом, а не `internal`. Здесь он узнаёт два:
# `kernel.errors.WriteHeld` → `Assembled.writes.get().held()` (`failed{why: away, peer}`);
# `kernel.host.HostRefused` → `kernel.host.api_error(refusal)`
# (`unavailable{via: "core", op, code, why, detail}`). Прочее — `None` (провод отдаёт `internal`).
Refuse = Callable[[BaseException], ApiError | None]
CLOSING: Final = "closing"                       # `unavailable{why}`: процесс останавливается, новых вызовов не берёт


class _Halting:
    """Диспетчер на время остановки (обёртка над `Dispatcher`): после `Halt` новый вызов любого класса —
    `unavailable{why: closing}`, а не исполнение, которое оборвали бы на полпути; начатые доводятся. Каждый
    вызов — работа клиента службы хоста (`Flight.work`): побывавший у службы хоста остановка ждёт до конца, с
    ответом клиенту. Признак остановки сверяется уже внутри работы: вызов, прошедший сверку, остановка видит
    начатым и ждёт; сверка до входа оставляла окно, где вызов не ждался никем. Прочее — как у обёрнутого."""

    def __init__(self, inner: Dispatcher, halt: Halt, flight: Flight) -> None:
        self._inner: Final = inner
        self._halt: Final = halt
        self._flight: Final = flight

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def handle(self, session: Session, req: Request, fds: Sequence[int] = ()) -> tuple[Response | None, list[int]]:
        with self._flight.work():
            if req.method != "hello" and self._halt.is_set():
                close_all(fds)
                return (None if req.id is None else Response(req.id, error=_closing())), []
            return self._inner.handle(session, req, fds)

    def handle_batch(self, session: Session, reqs: Sequence[Request]) -> list[Response]:
        with self._flight.work():
            if self._halt.is_set():
                return [Response(r.id, error=_closing()) for r in reqs if r.id is not None]
            return self._inner.handle_batch(session, reqs)


def _closing() -> ApiError:
    return ApiError("unavailable", {"why": CLOSING})


def dispatcher(built: Assembled, *, idem: DbIdem, log: ActionLog, flight: Flight | None = None) -> Dispatcher:
    """Диспетчер роли: для каждого `m` из `built.modules` — `add(m.name, m.contract, m.api,
    clients=…, only=…)`, где классы клиентов операции выведены из `via` её правила
    (`VIA_CLASSES`; пустой `via` — оба класса). Не регистрируются операции вне `built.served[m.name]`
    и операции `@internal` (правило без ролей и без `anyone`): их зовут модули агента в своём процессе,
    с провода они не открыты никому, и их типы не обязаны проходить провод. Возможности в
    привете — имена модулей роли и слово роли. Авторизация — проверки `built.guard` над таблицей
    `built.rules`; хук `refuse` — по `Refuse` выше. Собранный диспетчер ставится и в место вызовов сервера по
    каналу (`built.calls`, у шлюза): те же операции, права, ключи повтора и остановка. `idem` и `log` — хранилище ключей идемпотентности и
    журнал действий процесса: по одному на процесс, их создаёт вход процесса и отдаёт и сюда, и тактам —
    у двух хранилищ над одной базой были бы две метки процесса, и исполняющиеся записи одного второе
    читало бы прерванными. `flight` — признак «у службы хоста» её клиента (остановка процесса ждёт такие
    вызовы); после остановки (`built.base.halt`) новые вызовы — `unavailable{why: closing}`."""
    guard, kernel = built.guard, built.base.kernel
    out = Dispatcher(classes=CLASSES, primary=frozenset(),
                     greeter=Greeter(PART, parts=_PARTS, caps=(*(m.name for m in built.modules), built.role)),
                     actor_rules=ACTORS, authorize=guard.authorize, authorize_args=guard.authorize_args,
                     idem=idem, on_act=log.on_act,
                     read_scope=kernel.snapshot, refuse=_refuse(built))
    for module in built.modules:
        served = built.served.get(module.name)
        if served is None:
            raise AssemblyError(f"у модуля {module.name} нет перечня исполняемых операций")
        opened = {op: _classes(built, f"{module.name}.{op}", getattr(module.contract, op)) for op in served}
        wired = frozenset(op for op, classes in opened.items() if classes)
        out.add(module.name, module.contract, module.api, only=wired,
                clients={f"{module.name}.{op}": opened[op] for op in wired})
    # провод зовёт у диспетчера только его методы: обёртка их отдаёт, остановку решает сама
    wrapped = cast(Dispatcher, _Halting(out, built.base.halt, flight if flight is not None else Flight()))
    if built.calls is not None:
        built.calls.plug(wrapped)                    # вызовы сервера по каналу — тем же диспетчером, с остановкой
    return wrapped


def _classes(built: Assembled, op: str, fn: object) -> frozenset[str]:
    """Классы клиентов операции по её правилу; пусто — `@internal` (пометка `local` операции `fn`)."""
    found = built.rules.get(op)
    if found is None:
        raise AssemblyError(f"у операции {op} нет правила")
    if callable(fn) and local_of(fn):
        return frozenset()
    if not found.via:
        return CLASSES
    unknown = sorted(set(found.via) - set(VIA_CLASSES))
    if unknown:
        raise AssemblyError(f"у операции {op} вход {unknown} не открыт ни одному классу подключений")
    return frozenset().union(*(VIA_CLASSES[v] for v in found.via))


def _refuse(built: Assembled) -> Refuse:
    def refuse(e: BaseException) -> ApiError | None:
        if isinstance(e, WriteHeld):
            return built.writes.get().held()
        if isinstance(e, HostRefused):
            return api_error(e.refusal)
        return None
    return refuse


def classify(bot_uid: int | None) -> Callable[[Cred], str | None]:
    """Класс клиента по uid со слов ядра: root — `cli`, пользователь бота — `bot`, прочим класса нет
    (соединение закрывается без привета). Пользователь бота — не root: иначе бот получил бы права терминала.
    `None` — пользователя бота на хосте нет: класса `bot` нет (числом «нет бота» не назвать — любое число
    uid может прийти от ядра)."""
    if bot_uid == 0:
        raise ValueError("пользователь бота не может быть root")

    def of(cred: Cred) -> str | None:
        if cred.uid == 0:
            return "cli"
        if bot_uid is not None and cred.uid == bot_uid:
            return "bot"
        return None
    return of


def listener(built: Assembled, *, bot_uid: int | None, idem: DbIdem, log: ActionLog, seat: Seat, path: str = SOCK,
             group: int | None = None, flight: Flight | None = None) -> UnixServer:
    """Слушатель сокета агента над `dispatcher` (не запущен: `await start()` зовёт вход процесса). Каталог
    сокета создаётся `DIR_MODE`; готовый — только свой и не открытый на запись группе и остальным, иначе
    `OSError` до сокета. `bot_uid` — пользователь бота (`classify`), `group` — группа файла сокета (`None` —
    группа процесса). Привет принят — готовность (слушатель поднимается после шагов схемы и шагов старта
    без `after_listen`): на это опирается проба терминала (`tools/firewall.py`, `Link.ready`). Представился
    бот — `seat` (`Seat` этой же роли) ставит в `built.ui` заглушку порта интерфейса модуля канала по этому
    соединению (последнее представившееся соединение бота) и зовёт у модуля канала `adapter_up`; это
    соединение закрылось — исполнение снимается. `idem`, `log`, `flight` — как у `dispatcher`."""
    _folder(path)
    return UnixServer(path, dispatcher(built, idem=idem, log=log, flight=flight), part=PART, classify=classify(bot_uid), shares=SHARES,
                      mode=SOCK_MODE, group=group, on_peer=seat.up, on_gone=seat.gone)


def _folder(path: str) -> None:
    here = os.path.dirname(os.path.abspath(path))
    try:
        os.mkdir(here, DIR_MODE)
    except FileExistsError:
        pass
    st = os.lstat(here)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise OSError(f"каталог сокета агента {here} — не каталог этого процесса")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise OSError(f"каталог сокета агента {here} открыт на запись группе или остальным")


def _channel(built: Assembled) -> telegram_api.Api:
    for module in built.modules:
        if module.contract is telegram_api.Api:
            return cast(telegram_api.Api, module.api)
    raise AssemblyError(f"в роли {built.role} нет модуля канала")


class Seat:
    """Чьё соединение исполняет порт интерфейса: последнего представившегося бота. Закрылось не оно —
    ничего не меняется; закрылось оно — порт снова «бота нет», пока бот не представится заново: на другое
    живое соединение исполнение не перескакивает (бот переподключается сам).

    Один на слушатель; создаёт вход процесса и после остановки слушателя, до закрытия базы, ждёт
    `drain`: `adapter_up` идёт в потоке и пишет запись адаптера, отмена ожидающей задачи поток не
    останавливает."""

    def __init__(self, built: Assembled) -> None:
        self._ui: Final[Plug[telegram_api.Ui]] = built.ui
        self._channel: Final = _channel(built)
        self._holder: Peer | None = None
        self._running: Final[set[asyncio.Future[None]]] = set()

    async def up(self, peer: Peer) -> None:
        if peer.session.client != "bot" or peer.closed:
            return
        contract: Any = telegram_api.Ui                          # порт — протокол, `remote` ждёт класс
        stub: telegram_api.Ui = remote(contract, BOT, Bridge(peer, asyncio.get_running_loop(), via=BOT))
        self._ui.plug(stub)
        self._holder = peer
        # в потоке: модуль спрашивает бота по этому же соединению, и цикл событий должен быть свободен
        run = asyncio.ensure_future(asyncio.to_thread(self._channel.adapter_up))
        self._running.add(run)
        run.add_done_callback(self._ended)
        await asyncio.wait((run,))                               # отмена ждущего — не отмена потока

    def _ended(self, run: asyncio.Future[None]) -> None:
        self._running.discard(run)
        if not run.cancelled() and run.exception() is not None:  # соединение живёт и без этого
            log.error("представился бот: адаптер канала не обновлён", exc_info=run.exception())

    def gone(self, peer: Peer) -> None:
        if peer is self._holder:
            self._holder = None
            self._ui.plug(None)

    async def drain(self, limit: float) -> bool:
        """Дождаться начатых `adapter_up`, не дольше `limit` секунд; `False` — не дождался."""
        if self._running:
            await asyncio.wait(set(self._running), timeout=limit)
        if self._running:
            log.warning("остановка: обновление адаптера канала не кончилось за %.0f с", limit)
            return False
        return True


__all__ = ["ACTORS", "BOT", "CLASSES", "CLOSING", "DIR_MODE", "PART", "Refuse", "SHARES", "SOCK", "SOCK_MODE", "Seat",
           "VIA_CLASSES", "classify", "dispatcher", "listener"]
