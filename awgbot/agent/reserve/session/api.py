"""api.py — внутренний договор сеанса канала пары и гостевого канала шлюзов основы (`session`): `Session`,
`GuestLink`, источники частей `st` (`StParts`), разбор входящих (`Route`), сторона хоста `SessionHost`, швы сети
`Net`, `Conn`, `Listener`.

Сеанс канала пары: слушатель (пригласивший) или клиент (принявший, переподключение — шаг до `RECONNECT_S` со
сдвигом ± 40 %) — долгая задача `reserve.pair_link`. Правила сеанса:
- нонс сессии — поле конверта первого слова каждой стороны: сеанс кладёт его в первое своё слово, каким бы оно ни
  было (`hello`, `pair_hello` у начавшего; `st`, `pair_eph`, `pair_refused`, `need_release` у ответившего), и снимает
  из первого слова второй стороны; без нонса подписано только первое слово начавшего — первое слово ответившего и
  каждое следующее слово подписаны нонсом получателя (ответивший знает его из первого слова начавшего); слово без
  привязки к сессии (без нонса, чужим нонсом, не той подписью, повтор `seq`) — отказ, сессия рвётся;
- из первого слова второй стороны сначала берутся только выпуск и линия (`words.peek_line`): линия другая — ответ
  `need_release{need, line}` (`need` — старшая из двух линий, `line` — своя) и закрытие сессии, событие
  `word:need_release` автомату `session` (а у сопряжения — и `pair`), остальное не разбирается; линия своя —
  `decode` целиком; полученный `need_release` — то же событие и закрытие; пара не рвётся;
- незнакомый вид, слово не с той стороны, лишнее поле, не тот тип — `WireError`: сессия рвётся (стороны одной линии
  знают одни слова);
- эпизодные слова (`EPISODE`) — действием `PairSay` движка с `ack`: исполнитель на каждый вызов движка делает одну
  отправку и исхода не даёт (повтор — расписанием движка: 5·2ⁿ с до 60 с; сессии нет — отправки нет), `ack` второй
  стороны закрывает действие сразу — `Engine.done(ключ, effect:pair_said)`; получатель шлёт `ack` после фиксации
  своего перехода (после возврата приёмника; приёмник отказал — без `ack`); слово чужого эпизода получатель
  игнорирует; прочие слова `PairSay` — одна отправка и исход сразу;
- части пакета (`pkg`) склеивает и отвечает `pkg_ok` / `pkg_bad` подпакет `package` (сюда — маршрут);
- `st` — по смене любой части и первым словом сессии; отпечаток сказанного — память сеанса (после перезапуска и
  после «нет связи» — заново); пока линии разные — `st` не ходит.

Живость второго сервера — по приёму на линке пары (`peers.link_live`) машиной `wire/live` раз в `LIVENESS_TICK_S`
(`reserve.liveness`): «нет связи» — событие `evt_reservePair_peer_down` и сессия закрывается; признак жизни — `up`,
`evt_reservePair_peer_up`; пока сессия закрыта словом `need_release`, живость — по приёму, как без сессии (события
«нет связи» нет).

Адрес второй стороны (`reserve.endpoint`, локальное чтение ядра): рукопожатие свежее `SEEN_FRESH_S` и адрес из ядра
отличается от `Endpoint` конфига — тот же адрес два такта подряд с ростом приёма → в конфиг линка (`PairHost
.endpoint_put`, без переподъёма); при идущем приглашении и до подтверждения пары (`PairView.confirmed`) адрес не
запоминается; имя, вписанное администратором, не трогается; смена адреса (не порта) — событие
`evt_reservePair_peer_address_changed` раз на адрес; адрес без порта — поле `st.you`; `st.you` второй стороны против
своего записанного адреса: расхождение появилось («совпадало → нет») — `evt_reservePair_own_address_differs.pair`
один раз на адрес; «не совпадало с начала» — ни одного события; то же по слову шлюза — вариант `gateway`, отметка
«сказано» общая.

Гостевой канал шлюзов основы (`reserve.guest_link`, долгая задача; сокет стороны зоны — `net.socket(purpose =
"guest_channel")` у службы хоста): шлюз основы подключается к стороне зоны своего слота; первое слово `hello{slot,
version, line}` — линия другая: `need_release` и закрытие (шлюз не входит); своя — первым словом резерва `state`
(что с приёмом пользователей его сервера) и `addr` (подсказка адреса его сервера, если свежий), затем слова кворума
линии основы (`q*` — подпакету кворума) и повтор `state` по смене. Подсказка адреса (`session/gwaddr.py`, правила
`common/srvaddr.py`): адрес второй стороны по линку пары при свежем рукопожатии — `addr{ip}` её шлюзам по смене,
первым словом сессии шлюза, повтором раз в `ADDR_REPEAT_S` ± 40 %. Незнакомый вид гостевого канала — строкой журнала
раз на вид за сессию, сессия цела (слово выпуска новее той же линии); порча известного вида — разрыв.

Не занимается: смыслом слов (подпакеты по маршрутам `Route`), решением о переезде, ключами переезда, сопряжением
(автомат `pair`: сессия сопряжения — тем же сеансом, слова — `Pairing.word_in`), слотами своих шлюзов (`slots`).

Зовут: все подпакеты, говорящие со второй стороной (`say`; эпизодные — действием `PairSay` движка), `package`
(`say`, `alive`, `peer_st`), `rfpeer` (`peer_st`, `st_changed`), `record` (`peer_st`), `zone` (`peer_st`: порты AWG
второй стороны), кворум (`say`, `peer_st`, `guestlink`), журнал (`say`, `alive`), `move`, `take` (`alive`,
`peer_st`), `right` (`alive`), `ops` (`peer_addr` → `endpoint`, `peer_addr_put` → `endpoint_put`), исполнитель
`GwSay(mine=False)` движка (`guestlink.say`), такты `reserve.liveness`, `reserve.endpoint`.

Сборка (`build.py` подпакета) — одна на сеанс и гостевой канал, общий контекст: `build(engine, kernel, store,
compat, keys, pairing, pair_host, host, parts, routes, peers, slots, zone, quorum, settings, events, net, clock, mono,
rnd) -> tuple[Session, GuestLink]` — `engine: fsm.engine.Engine` (автомат `session` регистрирует сборка; исполнители
`PairSay`, `GwSay(mine=False)`; `done` — закрытие эпизодного слова по `ack`), `kernel` (транзакции), `store:
pair.store.api.PairStore` (адреса /30, линк), `compat: pair.compat.api.Compat` (линия), `keys: pair.keys.api.Keys`
(`channel_key`), `pairing: pair.api.Pairing` (`role()` — роль в линке, в том числе по идущему приглашению; слова
сопряжения идут ему маршрутами `routes`; у сессии сопряжения событие `word:need_release` — и автомату `pair`),
`pair_host: pair.api.PairHost` (`endpoint_put` — адрес в конфиг линка и в ядро без переподъёма; `state`), `host:
SessionHost`, `parts: StParts`, `routes: Mapping[str, Route]` (вид слова → приёмник подпакета: каждому виду
`words.KINDS`, кроме `hello`, `need_release`, `ack`, `ping`, `pong`, — ровно один; без приёмника — ошибка сборки),
`peers` (`link_live` линка пары), `slots: slots.api.Api` (`list`, `snapshot` — снимки своих шлюзов для такта
`tick:gw_links`; `get` — имя шлюза в событии о собственном адресе), `zone: zone.api.Zone` (`sides`, `side_psk` — ключ
подписи гостевого канала `guest_key`), `quorum` (слова `q*` гостевого канала — `guest_word_in`), `settings`
(`reserve.pair_channel_port`, `reserve.suspect_seconds`, `reserve.probe_seconds`), `events` — очередь событий ядра:
ею сеанс выпускает `evt_reservePair_peer_address_changed` и `evt_reservePair_own_address_differs` в своей транзакции
(остальные события сеанса — переходами автомата `session`), `net: Net`, `clock: kernel.clock.Clock`, `mono` —
монотонные часы (сроки ожидания и повторов — по ним; скачок часов хоста их не двигает), `rnd` — шов сдвига сроков.
Подсказку `addr` шлюзам основы шлёт такт `reserve.endpoint` (`Session.endpoint_tick`) гостевым каналом той же сборки;
момент `GwPeer.since` — по `clock`.
"""
from __future__ import annotations

import threading
from typing import Protocol

from awgbot.agent.reserve.acts.model import PeerAddr
from awgbot.agent.reserve.session.model import GwPeer, StAbout, StMoves
from awgbot.agent.reserve.zone.model import Shortage
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.pair.st import St, StExposed, StJrn, StPkg, StQuo, StRfp
from awgbot.agent.wire.pair.words import Word
from awgbot.proto.types import Addr4, Fd, Port


class SessionHost(Protocol):
    """Сторона хоста подпакета `session/_host`: сокет стороны зоны для гостевого канала (`net.socket(purpose =
    "guest_channel", addr, port)` — служба хоста открывает его в пространстве зоны). Отказ — `kernel.host
    .HostRefused`: долгая задача повторяет с паузой."""

    def guest_socket(self, addr: Addr4, port: Port) -> Fd: ...


class Conn(Protocol):
    """Соединение канала: строки GL1 целиком (перевод строки — граница); `recv` — не дольше `timeout`: срок вышел
    — `TimeoutError`, `None` — соединение закрыто второй стороной; потолок строки — `envelope.MAX_LINE` (длиннее —
    `ValueError`, сессия рвётся)."""

    def send(self, line: bytes) -> None: ...

    def recv(self, timeout: float) -> bytes | None: ...

    def close(self) -> None: ...


class Listener(Protocol):
    def accept(self, timeout: float) -> Conn | None: ...

    def close(self) -> None: ...


class Net(Protocol):
    """Шов сети канала пары и гостевого канала: соединение — не дольше `envelope.CONNECT_S`, keepalive TCP —
    `envelope.KEEPALIVE_*`; сокет от службы хоста — `adopt`."""

    def listen(self, addr: Addr4, port: Port) -> Listener: ...

    def connect(self, addr: Addr4, port: Port, timeout: float) -> Conn: ...

    def adopt(self, fd: Fd) -> Listener: ...


class Route(Protocol):
    """Приёмник слова подпакета (`package.word_in`, журнал, кворум, автоматы хода — событием `word:<вид>`). Отказ
    приёмника — исключение: сеанс пишет строку журнала, сессия цела (слово по форме)."""

    def __call__(self, word: Word) -> None: ...


class StParts(Protocol):
    """Источники частей `st` — функции подпакетов, которые сборка связывает в `build.py`; сеанс собирает `St` одной
    функцией (`session/st.py`) на каждый такт и сверяет отпечаток со сказанным."""

    def about(self) -> StAbout: ...

    def moves(self) -> StMoves: ...

    def pkg(self) -> StPkg:
        """`package.st_part`."""

    def jrn(self) -> StJrn | None:
        """Подпакет журнала: эпоха, держатель, применённое, хранимое, граница и отброшенное (`StJrnMine.dropped`
        из `JrnView.dropped_e`, `dropped_n`; `StJrnKeep.guest_cut` из `GuestJrn.cut`). Пары с журналом нет —
        `None`."""

    def quo(self) -> StQuo | None: ...

    def rfp(self) -> StRfp | None:
        """`rfpeer.st_part`."""

    def exposed(self) -> StExposed | None:
        """`pair/keys.exposed`."""

    def zone(self) -> Shortage | None:
        """`pair/compat.zone_lack` по размеру базы второй стороны из её пакета (`package.received().db_size`); здесь
        уже её гость — `None` (память занята им)."""


class Session(Protocol):
    # ── слова ────────────────────────────────────────────────────────────────
    def say(self, word: Word) -> bool:
        """Слово второй стороне по живой сессии (не эпизодное; эпизодные — `PairSay` движка с `ack`). Сессии нет,
        она закрыта словом `need_release` или идёт сопряжение — `False` (ничего не копится)."""

    def alive(self) -> bool:
        """Сессия открыта и второй сервер «на связи» (живость не в `down`)."""

    def peer_st(self) -> St | None:
        """Последнее `st` второй стороны (строка автомата `session`; переживает перезапуск, после старта —
        устаревшее до первого нового); не говорила — `None`."""

    def st_changed(self) -> None:
        """Сказать `st` заново ближайшим тактом (отпечаток сказанного — прочь): смена согласия РФ-доступа, отметок
        ключей, хода."""

    # ── адрес второй стороны ─────────────────────────────────────────────────
    def you(self) -> Addr4 | None:
        """Адрес, с которого ядро видит вторую сторону при свежем рукопожатии (поле `st.you`, подсказка шлюзам
        основы); не вижу — `None`."""

    def gw_seen(self, slot: int, srv_ep: Addr4 | None) -> None:
        """Снимок своего шлюза принёс адрес, по которому шлюз достучался до сервера (`srv_ep`, только при свежем
        рукопожатии; `None` — поля нет): зовёт исполнение порта `slots.Rider.snapshot`. Запоминается парой с
        собственным адресом сервера на этот момент (`SelfSeen.gw_ip`, `gw_own`) — сверка «собственный адрес отличается»
        со слов шлюза идёт тактом `reserve.endpoint`, отметка «сказано» общая со словом второй стороны. Пары нет —
        ничего."""

    def endpoint(self) -> PeerAddr:
        """`awg-bot reserve peer-addr`: адрес второго сервера в конфиге линка, в ядре, возраст рукопожатия, поднят
        ли линк. Пары нет — пустые поля; служба хоста не ответила — `kernel.host.HostRefused`."""

    def endpoint_put(self, endpoint: str) -> PeerAddr:
        """`awg-bot reserve peer-addr <адрес[:порт]>`: адрес второй стороны руками (порт не назван — прежний) —
        в конфиг линка без переподъёма и в ядро; отказы `EndpointRefused`: `invalid`, `no_pair`, `rekey`, `host`.
        Событие `evt_reservePair_peer_address_changed` (адрес, не порт)."""

    # ── такты и долгая задача ────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        """Долгая задача `reserve.pair_link` (`kernel.sched.Task`): слушатель или клиент по роли (`Pairing.role`),
        сессия сопряжения и обычная; паузы переподключения — `stop.wait(…)` (остановка их прерывает); возвращается,
        когда `stop` поставлен."""

    def liveness(self) -> None:
        """Такт `reserve.liveness`: шаг машины живости, `tick:liveness`; живость своих шлюзов к зоне второго сервера
        по их снимкам — `tick:gw_links`; `st` по смене частей. Эпизодные слова такт сам не повторяет (повтор —
        расписанием движка)."""

    def endpoint_tick(self) -> None:
        """Такт `reserve.endpoint`: «запомнить адрес», `you`, подсказка адреса шлюзам основы."""


class GuestLink(Protocol):
    """Гостевой канал шлюзов основы на этом сервере (стороны зоны её слотов)."""

    def say(self, slot: int, word: GwWord) -> bool:
        """Слово шлюзу основы `slot` по живой сессии гостевого канала (исполнитель `GwSay(mine=False)`); сессии
        нет — `False`."""

    def alive(self, slot: int) -> bool:
        """Сессия гостевого канала шлюза `slot` открыта и он на связи."""

    def peers(self) -> tuple[GwPeer, ...]:
        """Шлюзы основы на гостевом канале сейчас (память задачи; после перезапуска — пусто до их `hello`)."""

    def state_changed(self) -> None:
        """Приём пользователей основы сменился (`InView`): слово `state{state, move, reason, e, why}` всем на
        связи ближайшим тактом."""

    def run(self, stop: threading.Event) -> None:
        """Долгая задача `reserve.guest_link` (`kernel.sched.Task`): слушатели сторон зоны, сессии шлюзов основы;
        без сторон — ждёт их появления (`stop.wait(…)`); возвращается, когда `stop` поставлен."""


__all__ = ["Conn", "GuestLink", "Listener", "Net", "Route", "Session", "SessionHost", "StParts"]
