"""needs.py — что модуль slots ждёт от модулей выше; исполнения — `serves.py` верхних, привязка `Bind` в сборке."""
from __future__ import annotations

from typing import Literal, Mapping, Protocol, Sequence

from awgbot.agent.slots.model import JoinRelease, SlotId, SlotRoute
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Version


class Traffic(Protocol):
    """Маршрутизация (`routing/serves.py`). `active` — какой слот сейчас несёт трафик (слово `role`);
    `release` — слот уходит (снятие): увести с него трафик; не увела — отказ (`ApiError`), слот остаётся. Порт,
    а не `wake`: итог нужен до снятия линка. `forget` — номер слота меняет хозяина: о нём у маршрутизации в базе
    ничего не остаётся (окно, серии, удержание, ключ несущего); зовут в транзакции, где строка слота рождается
    или уходит. Не отказывает; без шагов службы хоста, без замков, памяти процесса не трогает. `mark` — метка, которой
    размечается трафик условной маршрутизации (`app.routing.fwmark`): слоты сверяют, что она не задевает биты
    меток слотов (`1 << номер`), — иначе пакет к адресу в туннеле ушёл бы не в тот линк. `on` — условная
    маршрутизация включена администратором: пока выключена, о расхождении конфигурации шлюзов слоты молчат."""

    def active(self) -> SlotId | None: ...

    def release(self, slot: SlotId) -> None: ...

    def forget(self, slot: SlotId) -> None: ...

    def mark(self) -> int: ...

    def on(self) -> bool: ...


class Policy(Protocol):
    """Маршрутизация: таблица и правило слота (путь зонда через его линк). Идемпотентно. Порт: таблица слота
    ставится вместе с таблицей адресов в туннеле при записи слота и правке подсетей."""

    def put(self, route: SlotRoute) -> None: ...


class Filter(Protocol):
    """Файервол сервера (`firewall/serves.py`; исполнение — `firewall.sync()`, `firewall.enabled()` половины
    `Inbound`). `refresh` — обновить таблицу по нынешним фактам слотов сейчас; отказ — `ApiError`. Зовёт одно
    место — выдача команды подключения, строго (отказ — команда не выдана). Остальные перемены фактов таблицы
    доносит коммит записи слотов: его ждёт такт `firewall.sync`. `enabled` — фильтр входа включён (`None` — не узнать): «что мешает SMB в туннеле»."""

    def refresh(self) -> None: ...

    def enabled(self) -> bool | None: ...


class Releases(Protocol):
    """Обновления (`updates/serves.py`): идёт ли набор (сопряжение и смена ключей отказывают); посреди ли своей команды
    какой-либо шлюз — обновление или возврат, в ходе набора или вне его (довоз I1 линку ждёт: смена ключей посреди
    установки шлюза сожгла бы попытку; пропавший без связи — не дольше 15 минут от обрыва; после неудавшегося отката
    набора — до ответа шлюза или «🔁 Повторить»); каким выпуском ставить шлюз командой подключения (`None` — метаданные
    выпусков не прочитаны)."""

    def running(self) -> bool: ...

    def in_flight(self) -> bool: ...

    def for_join(self) -> JoinRelease | None: ...


class Rider(Protocol):
    """Модуль, чьи слова возит канал слота: `updates` — `upd`, `backups` — `restore`;
    ответные слова уходят той же сессии сразу;
    прочие он шлёт сам операцией `slots.say`. `snapshot` — каждый принятый снимок. Порт, а не `wake`: ответ нужен в
    той же сессии (порядок слов, нонсы). Сессии бывают только со шлюзами линии сервера: шлюз другой линии до порта
    не доходит. Слова семейства без исполнителя пропускаются, как незнакомый вид.
    `closed` — сессия слота кончилась и новой нет (вытесненная второй сессией `closed` не даёт: за ней сразу
    `opened` новой, как в 4.2.0)."""

    # только на чтение: слотам нужно узнать вид слов, присваивать его некому; поле в протоколе требовало бы
    # от исполнения изменяемый атрибут и отвергало бы `Final`
    @property
    def family(self) -> Literal["upd", "restore"]: ...

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None: ...

    def closed(self, slot: SlotId) -> None: ...
