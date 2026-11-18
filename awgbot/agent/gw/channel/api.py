"""api.py — договор gw.channel и порт `Part` для частей шлюза со словами канала.

Канал — транспорт: сессия внутри линка (TCP на адрес сервера в /30 линка; сокет открывает сам агент), конверт GL1
(`wire/envelope.py`, ключ — из закрытого ключа линка), `hello`, приём и отправка слов по словарю
`wire/gwchan/kinds.py`, очередь слов, которые обязаны дойти, дельта снимка, передача резервной копии сервера, учёт
собственных байт, что сервер сказал о себе (`role`). Смысла слов не знает: какое слово кому — объявляют части
(`Part.words`); одно слово — одна часть (повтор — отказ сборки).

Линия выпусков: шлюз шлёт `hello` со своими выпуском и линией (`awgbot/proto/release.py`: `VERSION`, `LINE` — одно
место для всех каналов); первое подписанное слово сервера читает `wire.gwchan.kinds.first` ДО разбора тела:
- форма 5.x, линия та же — `role` (или `join_eph`) с версией сервера: сессия идёт;
- форма 5.x, другая линия — `need_release` либо первое слово сервера с чужой линией: сессия закрывается, факт —
  `State.need`/`need_here`; модули шлюза слов не получают;
- не форма 5.x (`first` вернул `None`: нет постоянной части — вида первого слова, выпуска и линии; выпуски до 5.0.0
  линию не называют) — слово как есть (тело после `envelope.unpack`, не разобранное) уходит поставщику
  `ForeignServer.seen`, если он привязан; затем сессия закрывается как при порче слова, `need` пуст. Прежних форм договор не знает и такое слово не разбирает;
  поставщика нет — шлюз о сервере чужой формы не знает ничего.

Модуль объявляет ядру (`gw/channel/build.py` → `Built`): долгую задачу `gw.channel.session` (цикл подключения с
паузами `SESSION_PAUSES_S` и сдвигом 30 %); такт `gw.channel.watch` (`OnDemand`, `wake=("gw.host",)`: линк ожил, а
сессии нет — переподключиться сразу; конфиг линка пропал дольше `LINK_GONE_S` — клиент гасится до конца
процесса). Первое подписанное слово сервера в новой сессии (любой формы: подпись проверена) —
`updates.alive(reason="channel")` (жизнь нового процесса после обновления). Событий не выпускает.

Части канала (`Part`) и поставщик `ForeignServer` — привязки сборки (`agent/roles.py::gateway`): части модулей
области в порядке слоёв, за ними — часть `u42` переходного пакета, если пакет есть в поставке (только слова
семейства `u42` словаря: `u42_state` она шлёт первым словом из `opened`, полей в `hello` у неё нет; формы слов — у
пакета); поставщик `ForeignServer` — один (тот же пакет) или ни одного.
"""
from __future__ import annotations

from typing import Annotated, Callable, Final, Mapping, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.channel.model import Broken, Delivery, Server, State, Traffic
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, Max, Min, Moment, Port

Handler = Callable[[Body], None]


class Part(Protocol):
    """Часть шлюза со словами канала. Исполняют `serves.py` модулей выше канала: `gw.lan`, `gw.own`, `gw.svc`,
    `gw.reserve`, `gw.rekey`, `gw.join`, `gw.cfg`, `gw.keep`, `gw.upd` и — если пакет есть — часть `u42`
    переходного пакета; сборка отдаёт каналу перечень в порядке слоёв (часть пакета — последней). Порт, а не
    событие: слова — провод, а не уведомления, и ответ части (`hello`, порт сессии сопряжения) нужен каналу сразу."""

    def name(self) -> str:
        """Имя части — модуль-владелец («gw.cfg»)."""

    def hello(self) -> Mapping[HelloPart, Json]:
        """Поля `hello` этой части (отпечатки применённого, копия настроек, сопряжение)."""

    def words(self) -> Mapping[Kind, Handler]:
        """Какие входящие слова разбирает часть."""

    def urgent(self) -> frozenset[Kind]:
        """Слова мимо очереди обработки (слова кворума): разбираются сразу, не дожидаясь документа в работе."""

    def opened(self, server: Server) -> None:
        """Первое подписанное слово сервера в новой сессии (`role`). Часть может тут же отправить своё первое слово
        (`send`) — так часть `u42` шлёт `u42_state`."""

    def closed(self) -> None:
        """Сессия кончилась."""

    def port(self) -> Port | None:
        """Порт канала на время своей сессии (сопряжение: порт из токена); обычно `None`."""


class ForeignServer(Protocol):
    """Сигнал «сервер чужой формы»: первое подписанное слово сервера в сессии не формы 5.x. Исполняет переходный
    пакет (узнаёт в слове сервер 4.2.x); поставщик один или ни одного (привязка сборки). Канал слово не разбирает и
    исход не ждёт: после вызова сессия закрывается как при порче слова, `State.need` пуст, переподключение — по
    обычным паузам."""

    def seen(self, word: Json, at: Moment) -> None:
        """Слово как есть (тело после проверки подписи) и момент приёма. Мгновенная; исключение поставщика сессию не
        меняет (строка журнала)."""


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> State:
        """Открыта ли сессия с сервером; другая ли у сервера линия выпусков. Мгновенная."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def server(self) -> Server:
        """Что сервер сказал о себе последним `role` (хранится между сессиями). Мгновенная."""

    @read
    @internal
    def traffic(self) -> Traffic:
        """Собственные байты канала с начала процесса. Мгновенная."""

    @act
    @internal
    def send(self, kind: Kind, body: Body) -> bool:
        """Отправить слово сейчас. Сессии нет — `False`, ничего не откладывается (повторит владелец или сервер). Вид
        не этой стороны — `invalid{why: side}`. Мгновенная (в очередь отправки; срок отправки 30 с)."""

    @act
    @internal
    def queue(self, kind: Kind, body: Body) -> None:
        """Слово, которое обязано дойти (`cfg_ack`, `upd_ack`): в очередь в базе, в конец; уходит сейчас, если сессия
        открыта, иначе — первыми словами новой сессии по порядку. Не больше `QUEUE_PER_KIND` на вид (старшее
        вытесняется). Мгновенная."""

    @act
    @internal
    def queue_drop(self) -> int:
        """Вся очередь — прочь: новое подключение командой, ответы были прошлому серверу. Ответ — сколько. Мгновенная."""

    @act
    @internal
    def snapshot_put(self, snapshot: Snapshot) -> bool:
        """Нынешний снимок шлюза (собирает `gw.mon`): канал помнит отправленный, шлёт дельту (пуста — не уходит
        ничего), в новой сессии — целиком после `hello`. Ответ — ушло ли что-то. Мгновенная."""

    @act
    @internal
    def retry_note(self, delivery: Delivery, broken: Broken) -> None:
        """Доставка не применилась из-за поломки на шлюзе (`broken`) либо применилась (пусто — отметка снята)."""

    @read
    @internal
    def retry_due(self, delivery: Delivery) -> bool:
        """Пора ли просить сервер повторить доставку: отказ стоит дольше `RETRY_AFTER_S` и с прошлой просьбы прошло
        столько же (сервер за сессию второй раз то же не шлёт). Мгновенная."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def backup_relay(self, file: Fd, name: Annotated[str, Min(1), Max(128)]) -> None:
        """Файл из чата бота шлюза: вид файла узнаёт агент (по имени и началу). Резервная копия сервера AWG —
        серверу частями `rst_part` (`wire/gwchan/relay.py`) с ожиданием его ответа `rst_done` (до `RELAY_WAIT_S`);
        ответ без отказа — сервер принял, вопрос о восстановлении задаёт бот сервера. Файл — дескриптором, не
        длиннее `RELAY_MAX`; на шлюзе не хранится. Отказы: `failed{why: RelayWhy}` (`refused` — с кодом сервера),
        `busy{why: relay}`. Долгая."""


_ALL: Final = frozenset({"state", "server", "traffic", "send", "queue", "queue_drop", "snapshot_put", "retry_note",
                         "retry_due", "backup_relay"})
SERVED: Final = {"gateway": _ALL}
