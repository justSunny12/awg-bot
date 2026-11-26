"""api.py — внутренний договор кворума стороны сервера (`quorum`): автоматы `quorum_lead`, `quorum_cand`,
`quorum_back`; `Quorum`,
сторона хоста `QuorumHost`, шов датаграмм `Dgram`, гостевая доля `GuestQuorum`.

Кворум — решение о переезде голосами шлюзов. На этом сервере их две роли: лидер своей линии (ответчик на пробы
голосующих — своих шлюзов и второго сервера; счёт «да», ограждение при «да» меньше половины, возврат большинством) и
кандидат линии второй стороны (её шлюзы на гостевом канале и свой голосующий: счёт «нет», решение «забираю», точки
ключа кворума, окно аварийного кода). Правила счёта — чистые машины `agent/quorum` (`leader`, `candidate`, `voter`,
`Timing`, `Members`, `off_reasons`); слова — `wire/quorum/words.py` (одни типы на канал пары, гостевой канал и канал
конфигурации шлюза); сеть, сокеты и зонды — здесь.

Правила, которые держит подпакет:
- состав — только шлюзы `Slot.usable` своей линии и оба сервера; новое поколение состава — только дома, без хода и
  без набора обновлений (`updates.running`); смена шлюзов — новое поколение ключа переезда (`KeysRenew`, причины
  `gateway_removed` / `gateway_replaced`) и событие `evt_reservePair_code_changed`; цифры связки и правило смены
  состава — как есть (`agent/quorum`);
- ограждение — одно поле строки `quorum_lead` (`fenced{since, told, start, hold}`), роль журнала — `Next.role`
  перехода (`fenced` / `holder` с причиной); окно «старт процесса — первый такт» закрыто строкой и шагом старта
  (`start:quorum_leader_start`) до открытия диспетчера; ограждение старта не говорится до `max(T_down, W)`;
- принятая эпоха возвращается только словом: лидер, принявший чужую эпоху (проба, `qstate{holder: self}`), следует
  и шлёт второй стороне `qstate{l, e, holder: peer}` — сразу и не реже `QSTATE_RESEND_S`; кворум «да» под принятой
  эпохой права записи не даёт. Вторая сторона (кандидат его линии), у которой нет ни решения о линии (строки
  `taking`), ни приёма (`in` в покое, гостя нет), пишет отметку эпохи линии `max(отметка, e + 1)` на диск
  (`Kernel.to_disk()`), поднимает до неё своего голосующего (`Voter.epoch_in`) и отвечает `qstate{l, e: отметка,
  holder: peer}`; с решением или приёмом — словом не отвечает. Лидер берёт названную эпоху держателем (журнал — код
  `back`) с ограждением кворума, пока правило лидера в силе. Свой голосующий кандидата всегда не ниже отметки эпохи
  линии второй стороны (и после перезапуска): эпоха решения — его эпоха, поэтому номер эпохи лидера кандидат знает
  раньше лидера, а решение после возврата поднимает узлы выше неё;
- смена состава — совместное большинство: предложение — на диск раньше `qmem`, машине лидера — оба ансамбля до
  `qmem_ok` предложенного поколения; `st.quo` несёт действующий состав;
- лидер гостя, открытого аварийным кодом, — «без вооружения»: право записи без голосов до первого большинства «да»
  под эпохой по решению (`LeadData.armed`); причины «код» у ограждения нет;
- пока сессия пары закрыта словом `need_release` (`SessionView.line_peer`), кворум обеих линий выключен причиной
  `release`: лидер не огораживается, кандидат не решает, окна кода по голосам нет;
- слепота своего сокета (проба не ушла) — не молчание лидера; устройств на связи в справке ответчика —
  `traffic.live()` (порог «на связи» модуля трафика);
- пауза кворума — только перед перезапуском службы (`updates.Restarts`, `migration.Restarts`): слово `qpause{until,
  dur}` второму серверу и своим шлюзам; снятие — `qpause{dur: 0}`;
- гостевому экземпляру на этом сервере (приём пользователей второй стороны идёт) состав её линии говорит сторона
  хозяина: линия, действующий состав, цифры её лидера и порт её ответчика — из её `st.quo` (строка `session`: после
  перезапуска при лежащей основе слово собирается с диска), признак «включён» — её `st.quo.active`, а при сессии,
  закрытой словом `need_release`, — ложь. Слово идёт при смене и заново после `hello` гостя; её `st.quo` нет, состав в
  нём пуст либо линия не её — слова нет вовсе: слова «состава нет» хозяин не говорит никогда, гость держит прежний;
- в отъезде (мои пользователи у второго сервера) этот сервер — кандидат своей линии: лидер её — мой гостевой
  экземпляр у второго сервера (клон), голосуют свой голосующий о клоне (интерфейс зонда `r`) и свои шлюзы по каналу
  конфигурации (их взгляд на клон — `qview{t: r}`). Решение «забираю своих» ведёт автомат `quorum_back` той же
  машиной `agent/quorum.Candidate`: счёт по тому составу, который этот сервер назвал в своём `st.quo` (и по
  предложенному, пока он новее), — по нему же считает клон; машины нет, пока кворум своей линии выключен. Порядок
  решения — как у кандидата линии второй стороны: запись решения и обязательств шлюзов — на диск, затем свой
  голосующий о клоне поднимается до e + 1, затем `qtake{e, n, how: vote}` шлюзам; подтверждений большинство —
  событие `quorum:back` автомату `back` той же транзакцией (только при `out` — `away` и `back` — `idle`); решение
  снято либо возврат не пошёл — `qrel{e}` шлюзам действиями автомата одной попыткой и свой голосующий назад к
  факту; возврат состоялся — `qrel` не идёт. Слова `qask` и `qtake` шлёт сторона, не действия автомата: «забираю»
  не обгоняет диск, а круг опроса повторяет машина. Эпоха решения — эпоха своего голосующего о клоне; сверка держит
  его не ниже эпохи своего журнала, а эпоху, поднятую своим «забираю», опрос не называет. Один голосующий (шлюзов
  в составе нет) — счёт для экрана есть, решения нет;
- сетевые такты — со сдвигом (`PROBE_JITTER`), досылки — `Timing.resend_s`; ключ кворума и точки — секрет: не в
  событиях, отказах, строках автоматов и очереди действий (точка шлюза основы — в памяти до запуска процесса).

Не занимается: процессом открытия и приёмом (`take`: «забираю» — событие `quorum:open` со входом в память
`take.open_input`), ключом переезда и кодом (`pair/keys`: `shares`, `code_box`, `renew`), смыслом снимка шлюза кроме
блоков `rsv`, `quo` (адрес `srv_ep` — сессии), документом шлюза целиком (`slots`), журналом (роль — писатель роли
подпакета `journal`).

Зовут: `reserve/serves.py` (`slots.Sections.of` — раздел `quorum` вместе с разделом `reserve`; `slots.Rider`
семейства `quorum` — `gw_opened`, `gw_word`, `snapshot_in`, `gw_closed`; `updates.Restarts`, `migration.Restarts` —
`pause`, `pause_cancel`), сессия (слова кворума канала пары — `word_in`; гостевой канал — `guest_word_in`), `guest/host`
(слово гостя `qcount` — `guest_qcount`; его `hello` новой сессии локального канала — `guest_hello`), `take.code_in`
(событие `button:code_in` автомату `quorum_cand`), такты
`reserve.quorum`, `reserve.quorum_probe`, долгая задача `reserve.quorum_sockets`, исполнитель `Call(QKeysAct)` движка,
чтения экранов (`reads`), сессия (`st_part` — часть `st.quo`), удаление пары (`pair`: `leftovers` — `unpaired(cur)` в
транзакции перехода, раньше `Engine.clear_pair`).

Сборка (`build.py` подпакета): `Quorum(engine, kernel, state, keys, take, session, guestlink, guest, store, journal,
host, slots, peers, traffic, updates, settings, net, clock, mono, spread, record, name)` — `engine: fsm.engine.Engine`
(автоматы `quorum_lead`, `quorum_cand`; исполнитель `Call(QKeysAct)`), `kernel` (транзакции вокруг перехода), `state:
kernel.state.State` (ключи `rsv_qkeys` и `rsv_qkeys_in` — секрет;
ключи `rsv_quorum`, `rsv_probes` — состав и зонды), `keys:
pair.keys.api.Keys` (`shares`, `code_box`, `info`), `take: take.api.Take` (`block`, `open_input`), `session:
session.api.Session` (`say`, `alive`, `peer_st`), `guestlink: session.api.GuestLink` (`say`, `alive`, `peers`),
`guest: guest.ctl.api.GuestSide` (`quorum` — состав линии основы гостевому экземпляру на этом сервере; нет связи —
`ConnectionError`; шов `cand_needs.GuestWord`),
`store: pair.store.api.PairStore` (`paired`, роль — своя линия), `journal: journal.store.api.JournalStore` (`meta` —
эпоха и роль чтением), `host: QuorumHost`, `slots` (`list`, `channel`, `say`, `channel_touch`), `peers` (`addr_put`,
`addr_drop` — второй адрес под ответчик; `ifaces`, `params`, `addrs`, `show`, `probe_put`, `drop` — пиры-зонды и
параметры зондов), `traffic` (`live`), `updates` (`running`), `settings` (`reserve.quorum.*`,
`reserve.probe_seconds`), `net: Callable[[], Dgram]` (новый шов датаграмм на каждый сокет — ответчик и по одному на
свой зонд; дескрипторы — службы хоста),
`clock: kernel.clock.Clock`, `mono` — монотонные часы (машины `agent/quorum` считают по ним), `spread` —
`agent/quorum.api.Spread` (разброс повтора опроса), `record: record.api.Record` (`own_ip`, `peer_ip` — шов
`probe_model.Addrs`: конечные точки зондов, сверка хоста `qprobe`, общие сети голосующих), `name` —
`lead_needs.ServerName` (имя своего сервера полям событий; у продукта — `configs.server_name`).

Сторону лидера сервера — всё, кроме автомата `quorum_cand`, его слов и чтений, — собирает `build.build_server(engine,
kernel, state, keys, session, store, host, slots, peers, traffic, updates, settings, net, clock, mono, spread, *,
record, name, routes=None)`, до `engine.start()`: автомат `quorum_lead` регистрирует сборка стороны лидера
(`lead_build.build_lead`), исполнителя `Call(QKeysAct)` — сборка стороны ключей (`qk_build.build_qk`); второй
регистрации у движка нет. Слова канала пары и слова своих шлюзов расходятся по таблице `routes.Routes` (тип слова →
обработчики в порядке регистрации, до первого «взял»; никто не взял — строка журнала): сторона кандидата
регистрирует в той же таблице свои обработчики (типы и швы общей части — `serve_model.py`). Такты и долгую задачу
ядру (`reserve.quorum`, `reserve.quorum_probe`, `reserve.quorum_sockets`) объявляет общая сборка резерва: подпакет
отдаёт входы `tick`, `probe_tick`, `run`.

Сборка гостя: `GuestQuorum(engine, ctl, net, clock, mono)` — лидер линии основы у гостя над базой гостя; сокет ответчика гость открывает в своей зоне сам: обычный сокет
UDP на втором адресе клона (`responder_addr(l, clone=True)`) и порту из слова хозяина, без привязки к интерфейсу,
дескриптор — шву `Dgram.adopt`. `engine` гостя несёт автоматы `quorum_lead`, `jrn_meta` и `guest` его базы: роль и
эпоха журнала — проекцией `JrnView`, «вебхук не здесь» и «хвост из открытия не перенесён» — проекцией `GuestInView`.
Именованные швы сборки гостя (необязательные): `opener` (`sock_model.RespOpen` — как открыть сокет; не назван —
настоящий), `name` и `peer_name` (`lead_needs.ServerName` — имя сервера основы и имя сервера резерва полям событий;
их знает общая сборка гостя по слову хозяина `state`; не названо — буква линии), `traffic` (`traffic.api.Api`:
справка ответчика — `live`; не назван — справки в ответах нет).
"""
from __future__ import annotations

import sqlite3
import threading
from typing import Literal, Mapping, Protocol, Sequence

from awgbot.agent.quorum.model import Off
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.model import QKeysAct, QKeysInfo, QuoSection
from awgbot.agent.reserve.res.model import QuorumMine, QuorumPeer, Seen
from awgbot.agent.slots.model import SlotId, Version
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import QWord
from awgbot.core.zone.model import Probe, QuoState, QuoUpHow
from awgbot.proto.types import Addr4, Fd, IfName, Port


class QuoRefused(Exception):
    """Служба хоста не сделала шаг зондов: код исполнителя (`conf_rejected`, `arg_shape`, `tool_missing`, `netns`,
    `link_down`, `nft_rejected`, `arg_missing`; срок — `timeout`) и текст системы без ключей."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class QuorumHost(Protocol):
    """Сторона хоста подпакета `quorum/_host`: зонды кворума (`core.zone`: `quo_state`, `quo_up`, `quo_down`,
    `quo_wipe`; сторона `server`, порт своего ответчика — в `QuoEnv` у стороны хоста) и сокеты (`core.net.socket`:
    `quo_probe` — свой адрес зонда, `quo_responder` — адрес, порт и интерфейс AWG ответчика). Отказ службы хоста —
    `kernel.host.HostRefused` («не узнать» — не «зондов нет»); отказ исполнителя — `QuoRefused`."""

    def quo_state(self) -> QuoState: ...

    def quo_up(self, name: IfName, probe: Probe, port: Port | None) -> QuoUpHow:
        """`same` — стоял с тем же конфигом (обновлена только таблица зондов): не новое поднятие."""

    def quo_down(self, name: IfName) -> None: ...

    def quo_wipe(self) -> None: ...

    def socket(self, purpose: Literal["quo_probe", "quo_responder"], addr: Addr4, port: Port | None = None,
               iface: IfName | None = None) -> Fd: ...


class Dgram(Protocol):
    """Шов датаграмм: сокет от службы хоста (`adopt`), датаграмма не длиннее потолка пробы (512 байт; длиннее и мусор
    — `None` у разбора `wire/quorum/probe`). `recv` — не дольше `timeout`; ничего — `None`. `send` — `False`: из своего
    сокета не ушла (слепота, не молчание). Один объект — один сокет: `adopt` поверх стоящего закрывает прежний; без
    сокета (до `adopt`, после `close`) `send` — `False`, `recv` ждёт `timeout` и отдаёт `None`. При отказе `adopt`
    дескриптор закрыт швом."""

    def adopt(self, fd: Fd) -> None: ...

    def send(self, data: bytes, to: tuple[Addr4, Port]) -> bool: ...

    def recv(self, timeout: float) -> tuple[bytes, tuple[Addr4, Port]] | None: ...

    def close(self) -> None: ...


class Quorum(Protocol):
    # ── порты соседей (исполняет `reserve/serves.py`) ────────────────────────
    def sections(self, slot: SlotId) -> QuoSection | None:
        """Раздел `quorum` документа шлюза `slot` (только `Slot.usable` своей линии): состав, порог, порт, эпоха,
        зонды `h` (хост — `slots.channel(slot).srv_ep`, нет — собственный адрес) и `r`, точка шлюза ключа кворума,
        цифры; отпечаток (`wire/gwchan/prints.quorum_print`). Состав — действующий, а пока его нет — предложенный.
        `None` (ключа раздела нет: шлюз держит то, что стоит) — пары нет, состава нет, шлюз не в составе, зонда `h`
        нет либо раздел не собрать («не узнать»); исключений наружу нет. Причины выключения кворума раздел не
        снимают. Точки шлюза нет — точка нулями (`QuorumPoint(0, "", 0, "")`), зонда `r` нет — ключа `r` нет. Ничего
        не пишет."""

    def gw_opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        """Сессия своего шлюза открыта: ответные слова семейства `quorum` той же сессии (пауза, если идёт)."""

    def gw_word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        """Слово своего шлюза семейства `quorum` (`qview` — взгляд голосующего, `qshare` — нет: точки своих шлюзов
        нужны второму серверу, не мне) — машине лидера; ответные слова той же сессии."""

    def snapshot_in(self, slot: SlotId, snap: Snapshot) -> None:
        """Снимок своего шлюза: блоки `rsv` (линк к зоне второго сервера) и `quo` (отпечатки ключа кворума и раздела —
        подтверждение держателя). Поле `srv_ep` — «адрес этого сервера, похоже, сменился» (вариант `gateway`)
        говорит сессия (`Session.gw_seen`; исполнение порта зовёт её тем же снимком). Ничего не говорит человеку сам."""

    def gw_closed(self, slot: SlotId) -> None:
        """Сессия своего шлюза кончилась: канал не жив для машин (взгляд — по пробам)."""

    def pause(self, seconds: int) -> None:
        """Плановая пауза перед перезапуском службы (`updates.Restarts.ahead`, `migration.Restarts.ahead`): слово
        `qpause{l, until, dur}` второму серверу и своим шлюзам, не дольше `Timing.pause_s`; пары или кворума нет —
        ничего. Перед перезапуском AWG паузы нет."""

    def pause_cancel(self) -> None:
        """Пауза снята (`Restarts.cancelled`): `qpause{dur: 0}` тем же адресатам."""

    # ── слова ────────────────────────────────────────────────────────────────
    def word_in(self, word: QWord) -> None:
        """Слово кворума второй стороны по каналу пары: `qmem` (её состав — `quorum_cand` `word:quorum_pair`, ответ
        `qmem_ok`), `qmem_ok` (`quorum_lead` `word:quorum_pair`), `qstate` — о моей линии: `holder: self` с эпохой
        больше моей — принятие, `holder: peer` с эпохой больше моей — возврат эпохи (`quorum_lead`
        `word:quorum_pair`); о её линии с `holder: peer` — её лидер следует и ждёт моего слова (`quorum_cand`
        `word:quorum_pair`: ответ `qstate{holder: peer}` либо ничего), `qkeys` (точка и ящики от основы — в
        `rsv_qkeys_in` стороны резерва, ответ `qkeys_ok`), `qkeys_ok` (подтверждение держателя), `qview` (её голосующий
        о моём боте — копия лидеру), `qpause` (пауза её лидера — свой голосующий). Слово не своей линии — строкой
        журнала, ничего."""

    def ask_no(self, word: AskNo) -> None:
        """`ask_no{code}` лидера второй стороны на просьбу «забираю» — событие `word:ask_no` автомату
        `quorum_cand`."""

    def guest_word_in(self, slot: int, word: QWord) -> None:
        """Слово шлюза основы по гостевому каналу (`slot` — его слот у основы): `qview` — машине кандидата,
        `qtake_ok` и `qtake_no` — события `gw:qtake_ok`, `gw:qtake_no` автомату `quorum_cand` и ответ машине
        кандидата, `qshare` — точка в память и событие `gw:qshare`; прочее — строкой журнала."""

    def guest_qcount(self, y: int, v: int, t: int) -> None:
        """Слово гостя `qcount`: счёт голосов о боте у гостя (ресурс `Hosted.votes`) — «да» `y` из `v` голосующих,
        порог `t` действующего состава. Только память процесса: её снимают конец приёма (ближайшим тактом), `hello`
        гостя (`guest_hello`) и удаление пары. Замка входов не берёт, в канал не пишет: зовётся потоком канала."""

    def guest_hello(self) -> None:
        """Гость сказал `hello` новой сессии локального канала (его процесс мог начаться заново, а состав у него —
        память процесса): счёт гостя забыт, состав её линии ближайший такт говорит снова, хотя бы он и не сменился.
        Замка входов не берёт и в канал не пишет: зовётся потоком канала."""

    # ── такты, задача, исполнитель ───────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.quorum` (`TICK_S`): состав, ключи кворума, причины выключения (`off_reasons`, `release` при
        `line_peer`), машины лидера и кандидата — события `tick:quorum`, `tick:quorum_leader`,
        `tick:quorum_candidate` (шаги машин посчитаны до перехода); окно кода; повтор `qmem`; при приёме
        пользователей второй стороны — слово `quorum` гостевому экземпляру (правило шапки; нет связи — повтор
        следующим тактом); без пары — второй адрес ответчика и зонды прочь."""

    def probe_tick(self) -> None:
        """Такт `reserve.quorum_probe` (`probe_s` ± 40 %): свои интерфейсы зондов (`quo_up` — не чаще
        `PROBE_APPLY_S`), голосующие и сокеты зондов по ним; проба своего голосующего лидеру второй стороны, досылки
        — `resend_s` (сроки исполняет оборот долгой задачи, такт — запасной путь); ушла ли проба —
        `tick:quorum_probe`."""

    def run(self, stop: threading.Event) -> None:
        """Долгая задача `reserve.quorum_sockets` (`kernel.sched.Task.run`): ответчик на пробы голосующих (машина
        лидера; проба с эпохой больше моей — `word:quorum_probe`), приём ответов своему голосующему и сроки обеих
        машин; сокет ответчика не открылся — повтор через `sock_model.RESP_SOCK_RETRY_S`, сокет своего зонда — через
        `PROBE_SOCK_RETRY_S`. Оборот — `sock_model`; после `stop` выходит не позже шага оборота
        (`sock_model.POLL_S`), на выходе сокеты закрыты; повторный запуск открывает их заново."""

    def execute(self, op: QKeysAct, key: str) -> Event:
        """Исполнитель `Call(op=QKeysAct)` автомата `quorum_lead` (ключ идемпотентности — `key`: повтор отдаёт
        прежний исход): многочлен — в `rsv_qkeys`; разделы сменились — `slots.channel_touch` по шлюзам, второму
        серверу — `qkeys` словом. Исход — `effect:qkeys{QKeysDone}`; отказ записи — исключение (исхода нет, повтор).
        У движка исполнителя регистрирует сборка стороны ключей (`qk_build.build_qk`) — движок зовёт его мимо этого
        входа; вход — тем же телом для прямого вызова."""

    def unpaired(self, cur: sqlite3.Cursor) -> None:
        """Пары больше нет (`pair.needs.Unpaired`; зовётся в транзакции удаления пары на потоке вызывающего, раньше
        события движка `unpair`): ключи состояния `rsv_qkeys`, `rsv_probes` — прочь в этой транзакции; память сторон
        (сказанные слова, взгляды шлюзов, пауза, отметка сессии) — прочь. Замков входов не берёт: такт в это время
        может ждать замка записи базы. Отказ — исключение: удаление пары не фиксируется; откат транзакции записи
        возвращает, забытая память безвредна (слова уйдут заново). Уборку у службы хоста и в памяти машин делают
        ближайшие такты по факту «пары нет»."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def st_part(self) -> StQuo | None:
        """Часть `st.quo`: своя линия, поколение и состав, включён ли и причины (`Off.wire()`), порт ответчика, цифры.
        Пары нет — `None`."""

    def off(self) -> tuple[Off, ...]:
        """Причины, по которым кворум своей линии не включён (пусто — включён)."""

    def pending(self) -> bool:
        """Предложенный состав ещё не подтверждён второй стороной."""

    def keys(self) -> QKeysInfo | None:
        """Ключ кворума без секретов (`QKeysState` с ящиком и точками наружу не идёт): поколения, порог, держатели и
        их подтверждения — чтениям и фактам; многочлена нет — `None`."""

    def mine(self) -> QuorumMine | None:
        """Голоса о моём боте (лидер своей линии): голосующие, порог, счёт «да», роль, ограждение и ничья (из строки),
        взгляды и возраст проб (память машины), общие сети голосующих. Пары или действующего состава нет — `None`.
        Счёт (`yes`), пробы, ограждение и ничья — только когда лидер здесь и машина лидера есть; иначе `yes` —
        `None`, взгляд шлюза — по его слову, голосующие «молчат». `role` без машины: в отъезде — `follow`, дома —
        `lead`. `leader_here` — не отъезд; в отъезде голосующие — свой сервер и шлюзы (о клоне у второго сервера).
        `back` — счёт стороны кандидата о своём клоне; без неё — ложь."""

    def peer(self) -> QuorumPeer | None:
        """Голоса о боте второй стороны (кандидат): включён ли её кворум, свой взгляд и с какого момента, её «да» по
        её `st.quo`, шлюзы основы на гостевом канале, слепота своего зонда, счёт кандидата и ничья. Пары нет —
        `None`."""

    def back_seen(self) -> Seen | None:
        """В отъезде: сколько голосующих видят мой бот на втором сервере — счёт машины кандидата своей линии
        (сторона `quorum_back`; диалог «⚠️ Вернуть без …»); машины нет — `None`."""

    def guest_count(self) -> tuple[int, int, int] | None:
        """Счёт голосов гостя (`y`, `v`, `t` — порог) по его последнему `qcount` нынешней сессии локального канала;
        не говорил, приёма нет либо пары нет — `None`."""


class GuestQuorum(Protocol):
    """Лидер линии основы у гостевого экземпляра (сборка гостя): состав и цифры — от бота резерва (`GuestSide.quorum`),
    ответчик — свой сокет в своей зоне; строка `quorum_lead` — в базе гостя. Состав и цифры — память процесса: после
    перезапуска гость ждёт состав заново. Лидер — клон у второго сервера линии: голосуют о нём сервер линии и её
    шлюзы. Проба голосующего с эпохой больше моей — событием `word:quorum_probe` сначала автомату `guest` этой базы
    (тело `guest.inside.model.EpochSeen{e, who}`: перенос хвоста из открытия, уступка либо её ожидание — его дело),
    затем автомату `quorum_lead` (тело `ProbeEpoch{e, who, guest: True}`: принятие — только при перенесённом хвосте,
    `GuestInView.open_tail` ложно)."""

    def members_in(self, l: Side | None, members: Sequence[Node], timing: TimingDigits | None, port: int,
                   active: bool) -> None:
        """Слово хозяина `quorum{l, members, timing, port, active}`: событие `word:quorum_guest`; без линии либо с
        пустым составом — состава нет, ответчик снят (при любом `active`). Состав есть, `active` ложно — кворум линии
        выключен: машины лидера и ответчика нет, ограждение кворума снимается (шаг `wanted` события `tick:quorum`),
        ожидание состава кончено; `active` снова истинно — машина новая, ограждение старта до первого большинства
        „да“ (у гостя без отметки `armed` этой эпохи — без ограждения)."""

    def tick(self) -> None:
        """Такт `reserve.guest_quorum` (`TICK_S`): машина лидера — `tick:quorum_leader` (запасной путь её сроков);
        счёт — хозяину словом `qcount{y, v, t}` (`t` — порог действующего состава), только когда счёт сменился
        либо канал поднят заново (`linked`). Кворум линии выключен словом хозяина — машины и счёта нет: `qcount` не
        шлётся; пока стоит ограждение кворума без ожидания состава — шаг `wanted` события `tick:quorum`."""

    def linked(self) -> None:
        """Канал с хозяином поднят заново (гость сказал `hello` новой сессии): счёт, сказанный прежде, хозяин мог
        не слышать — ближайший такт говорит его снова, даже если он не сменился. Замка входов не берёт и в канал
        не пишет: зовётся потоком канала."""

    def run(self, stop: threading.Event) -> None:
        """Долгая задача `reserve.guest_quorum_sockets` (`kernel.sched.Task.run`): ответчик на пробы голосующих о
        клоне и сроки машины лидера — тот же оборот, что у сервера (`sock_model`), без своих голосующих; сокет не
        открылся — повтор через `sock_model.RESP_SOCK_RETRY_S`; после `stop` выходит не позже шага оборота, на выходе
        сокет закрыт. Состав и признак „кворум включён“ оборот перечитывает не чаще `sock_model.PLAN_S`: сокет
        открывается и закрывается с задержкой до этого срока после слова хозяина; проба, пришедшая в этот
        промежуток, ответа не получает. Такт и задачу объявляет общая сборка гостя."""

    def phase(self) -> Literal["", "waiting", "voting"]:
        """Гость ждёт состав голосующих (`waiting`); состав есть (`voting` — и при выключенном кворуме линии: состава
        гость не ждёт); не гость — пусто."""


__all__ = ["Dgram", "GuestQuorum", "QuoRefused", "Quorum", "QuorumHost"]
