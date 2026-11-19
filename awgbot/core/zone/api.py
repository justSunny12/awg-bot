"""api.py — договор модуля zone: гостевая зона резерва под службой хоста.

Сетевое пространство гостя и всё в нём от имени хоста: оболочка, хранилище, клон, подача
трафика, пересылка хвоста, юниты гостя и потолки памяти, файлы гостю и от гостя, стороны
постоянных линков в зоне, процесс открытия резерва временным юнитом, зонды кворума.
Фазы переезда и что поднимать решает агент (`agent/reserve`).

Скрипт зоны запускает служба хоста из каталога поставки; окружение (пути зоны —
закрытое, подсети и таблица — `ZoneNets` на каждый вызов, параметры клона) собирает она
по форме. Конфиг клона доходит параметрами (`Clone`), текст собирает служба хоста.
Подъём клона и пакеты зоны идут дольше класса «скрипт» — это задания (`Started`, итог —
`job.wait`). Скриптовые действия отвечают `Ran` (отказ скрипта — `refused` с кодом,
снятие по сроку — `timeout`, строки «ВНИМАНИЕ» — `warns`).

Классы: все операции — `agent`; процессу открытия резерва (`open`) — `store_mount`, `take`,
`webhook_cert`, `guest_put` (только `name="tg_take"`, иное — `denied{why: class}`);
терминалу при остановленном агенте (`cli`) — чтения `plan`, `state`, `live`, аварийное
снятие `teardown`, `wipe` и прямая форма открытия резерва `open_start`, `open_state`, `open_stop`.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import Started
from awgbot.core.link.model import Conf
from awgbot.core.model import Ran
from awgbot.core.zone.model import (ADDRS, EXTRAS, MEM_MB_MAX, STORE_MB_MAX, CertHost, Clone, GuestFile, GuestRead,
                                    GuestSizes, OpenInput, OpenLine, OpenState, PeerState, Plan, Probe, QuoEnv, QuoHow,
                                    QuoState, QuoUpHow, Relay, Size, StoreHow, Tool, WebhookCert, ZoneHow, ZoneLive,
                                    ZoneNets, ZoneState)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Fd, IfAddr4, IfName, Max, Min, Port


class Api(Protocol):
    # ── чтения зоны ──────────────────────────────────────────────────────────
    @read(time="apply")
    def plan(self, nets: ZoneNets) -> Plan:
        """Что хост даёт зоне: хранилище, CAKE, пространства, модуль AWG, порт вебхука,
        пакеты. Скрипт зоны отказал или ответил не по форме — `failed{why: output}`.
        Классы `agent`, `cli`."""

    @read
    def state(self) -> ZoneState:
        """Состояние зоны, записанное её скриптом, — без программ (его читают сверка
        файервола и такты резерва). Файла нет — зону не поднимали; файл есть, а не прочитан
        или не по форме — `failed{why: read}`: «не узнать» — не «зоны нет». Классы `agent`,
        `cli`."""

    @read(time="apply")
    def live(self, nets: ZoneNets) -> ZoneLive:
        """Зона со слов ядра и systemd: пространство, veth выхода в Telegram, хранилище, юнит
        гостя, снимок реплики. Классы `agent`, `cli`."""

    @read
    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        """Пиры интерфейса в пространстве зоны со слов ядра: рукопожатия и счётчики (как
        `iface.show`, но внутри зоны). `iface` — сторона линка слота (`awglink`,
        `awglink2`…) или клон из состояния зоны; иное имя — `invalid`. Интерфейса или
        пространства нет, программа отказала — `failed` без ключей: «не прочитан» — не
        «пиров нет»."""

    @read
    def guest_sizes(self) -> GuestSizes:
        """Размеры базы гостя и снимка реплики — без следования ссылкам (каталоги — гостя).
        Файла нет — 0; есть, а не прочитан — `failed{why: read}`."""

    @read(secret=True)
    def guest_get(self, name: GuestRead) -> Fd:
        """Файл гостя из закрытого перечня — дескриптором, открытым без следования ссылкам
        (каталог пишет гость: ссылка на пути, канал или устройство — `failed{why: read}`).
        Файла нет — `invalid{why: unknown}`; больше предела имени (`DB_SIZE_CEIL` у снимка),
        в том числе выросший за предел, пока копировался, — `limit{why: file}`; разреженный
        (длина больше занятого им места на диске) — тоже `limit{why: file}`: такой «снимок»
        гость делает без единого записанного байта. Дескриптор — на копию службы хоста, а не
        на файл гостя."""

    # ── стороны постоянных линков слотов в зоне ──────────────────────────────
    @act
    def link_put(self, iface: IfName, conf: Conf) -> bool:
        """Сторона постоянного линка слота для зоны: конфиг строками вида `link` — в каталог
        линков зоны (0600); поднимает её оболочка (`shell`) и подъём клона. Имя — только по
        форме линка слота, иначе `invalid`. `false` — тот же конфиг уже лежит."""

    @act
    def link_del(self, iface: IfName) -> bool:
        """Снять сторону линка слота: интерфейс в пространстве зоны и её конфиг в каталоге
        линков. `false` — не было ни того, ни другого; интерфейс есть, а не снялся —
        `failed{why: link_del}`."""

    # ── действия над зоной ───────────────────────────────────────────────────
    @act(time="script")
    def shell(self, nets: ZoneNets, channel_port: Port) -> Ran[ZoneHow]:
        """Зона-оболочка: пространство, таблица, стороны постоянных линков шлюзов основы;
        `channel_port` — порт гостевого канала во вход таблицы зоны. Отказы исполнителя:
        `netns`, `veth`, `nft_rejected`, `state_write`, `tool_missing`; предупреждения —
        `tg_veth`, `side_kept`, `side_create`, `side_rejected`, `low_ports`."""

    @act
    def store_mount(self, nets: ZoneNets, size_mb: Annotated[int, Min(0), Max(STORE_MB_MAX)]) -> Ran[StoreHow]:
        """Смонтировать хранилище гостя; `size_mb` — размер tmpfs, 0 — умолчание скрипта
        (смонтированное не трогается); `how` — вид хранилища. Отказы исполнителя:
        `store_mount`, `store_umount`, `guest_busy` (гостевой экземпляр работает — хранилище
        не тронуто); предупреждение `store_resize`. Классы `agent`, `open`."""

    @act(time="script")
    def take(self, nets: ZoneNets, clone: Clone, extras: Annotated[tuple[Clone, ...], Max(EXTRAS)],
             dns: Annotated[tuple[Addr4, ...], Max(ADDRS)], upstreams: Annotated[tuple[Addr4, ...], Max(ADDRS)],
             admin: Annotated[tuple[Addr4, ...], Max(ADDRS)], channel_port: Port | None, probe_addr: IfAddr4 | None,
             probe_port: Port | None, memory_mb: Annotated[int, Min(0), Max(MEM_MB_MAX)],
             store_mb: Annotated[int, Min(0), Max(STORE_MB_MAX)]) -> Started:
        """Клон интерфейса основы, veth, резолвер зоны и юниты гостя — заданием `zone` (до
        `TAKE_S`): конфиг клона служба хоста собирает из `clone` и отдаёт скрипту вводом,
        конфиги `extras` (окно переезда профилей) кладёт в хранилище гостя; `probe_addr` —
        второй адрес клона для ответчика кворума; `memory_mb`, `store_mb` — потолок памяти
        гостя (не выше памяти хоста без запаса для его служб) и размер хранилища (0 —
        умолчания скрипта). Исход — `job.wait`: `Ran[ZoneHow]`; отказы исполнителя —
        `no_shell`, `clone_no_key`, `clone_shape`, `clone_down`, `no_user`, `no_python`,
        `guest_put`, `guest_hand`, `code_dir`, `iface_create`, `awg_set`, `iface_move`,
        `nft_rejected`, `mem_write`, `state_write`; предупреждения — `netmap_*`,
        `pool_unparsed`, `extra_*`, `probe_addr`, `dns_*`, `guest_env`. Идёт другое задание
        зоны — `busy{why: job}`; гостевой экземпляр работает или systemd о нём не ответил —
        `busy{why: guest}`, ничего не тронуто. Классы `agent`, `open`."""

    @act(time="script")
    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> Ran[ZoneHow]:
        """Подача трафика в зону: DNAT вебхука на `webhook_port` (нет — без него). Отказы
        исполнителя: `no_clone`, `nft_rejected`."""

    @act(time="script")
    def relay(self, nets: ZoneNets, to: Relay) -> Ran[ZoneHow]:
        """Пересылка хвоста основе: `to` — «адрес:порт». Отказы исполнителя: `no_clone`,
        `clone_read`, `clone_rejected`, `nft_rejected`; предупреждение `no_conntrack`."""

    @act
    def relay_flush(self, nets: ZoneNets) -> Ran[ZoneHow]:
        """Записи conntrack по портам клонов — прочь, когда DNAT хвоста уже в таблице хоста;
        предупреждение `no_conntrack`."""

    @act(time="script")
    def teardown(self, nets: ZoneNets) -> Ran[ZoneHow]:
        """Снять зону переезда: клоны, veth, юниты гостя; оболочка остаётся. Идёт подъём
        зоны (`take`) — снятие ждёт его итога; не дождалось — `busy{why: job}`. Классы
        `agent`, `cli`."""

    @act(time="script")
    def wipe(self, nets: ZoneNets) -> Ran[ZoneHow]:
        """Снять всё, включая оболочку и хранилище; идёт подъём зоны — как у `teardown`.
        Классы `agent`, `cli`."""

    @act
    def guest_mem(self, nets: ZoneNets, memory_mb: Annotated[int, Min(0), Max(MEM_MB_MAX)]) -> Ran[ZoneHow]:
        """Потолок памяти юнита гостя заново, как при `take` (не выше памяти хоста без запаса
        для его служб). Отказы исполнителя: `no_unit`, `mem_write`."""

    @act
    def install_tools(self, names: Annotated[tuple[Tool, ...], Min(1), Max(2)]) -> Started:
        """Поставить пакеты зоны (apt-get без вопросов) — заданием `apt` (до `TOOLS_S`);
        исход — `Ran[ZoneHow]`, отказ исполнителя `pkg_install`. Нет apt-get —
        `unavailable{why: apt}`."""

    # ── юнит и файлы гостевого экземпляра ────────────────────────────────────
    @act(time="script")
    def guest_start(self) -> None:
        """Юнит гостя — запустить (сброс прежнего отказа и старт); не встал — `failed{why:
        start}`."""

    @act(time="script")
    def guest_stop(self) -> None:
        """Юнит гостя — остановить; не остановился — `failed{why: stop}`."""

    @read
    def guest_active(self) -> bool:
        """Жив ли юнит гостя; systemd не ответил — ложь."""

    @act
    def guest_put(self, name: GuestFile, data: Fd) -> None:
        """Положить гостю файл `name` из закрытого перечня — содержимое дескриптором
        (обычный файл, с начала): снимок реплики `rep.bin` — на диск гостя, пул адресов
        Telegram `tg_pool.json` (0644, секретов в нём нет) и отметку `tg_take` (0600) — в
        хранилище. Каталог, предел размера и права называет служба хоста; файл ложится
        закладкой (ссылка на пути — отказ; ссылка на месте самого файла заменяется файлом, её
        цель не трогается), владелец — пользователь гостевого экземпляра.
        Больше предела — `limit{why: file}`; пользователя нет — `failed{why: user}`; не
        записан — `failed{why: write}`. Классы `agent`, `open` (только `tg_take`)."""

    # ── процесс открытия резерва ─────────────────────────────────────────────
    @act
    def open_start(self, data: OpenInput, await_k: bool, pkg_bytes: Size, db_bytes: Size, rep_bytes: Size) -> None:
        """Запустить процесс открытия резерва временным юнитом с песочницей (имя юнита даёт
        процессу класс `open` у службы хоста и у агента). Агент называет данные: `data` —
        вход процесса (секреты ложатся файлом 0600 в каталог службы хоста в памяти, процесс
        читает его и удаляет; в аргументы и журнал вход не идёт), `await_k` — процесс ждёт
        вторую строку (`open_send`), размеры пакета, базы (большей из базы основы и снимка)
        и файла снимка — из них служба хоста считает потолок памяти юнита. Программу,
        аргументы, свойства юнита и окружение составляет служба хоста; ход открытия процесс
        сообщает агенту сам (`reserve.open_step` у слушателя агента), не файлом. Каталоги
        записи зоны создаются до запуска (не создан — `failed{why: dir, path}`); прежний юнит
        процесса открытия останавливается; stderr процесса — в файл состояния зоны (0600, с
        начала). Хранилище гостя перед запуском монтируется заново пустым — уже после
        остановки прежнего процесса открытия; диск гостя не трогается. Гостевой экземпляр
        работает или systemd о нём не ответил — `busy{why: guest}`, ничего не тронуто.
        Ответ — когда юнит поставлен; не поставлен, `systemd-run` или установщика нет на
        хосте — `failed{why: spawn}`. Классы `agent`, `cli` (прямая форма из терминала при
        неподнявшемся агенте)."""

    @act
    def open_send(self, line: OpenLine) -> None:
        """Вторая строка процессу открытия (конверт с ключом пакета) — файлом рядом со
        входом. Процесс запущен не с ожиданием или строку уже получил — `denied{why:
        not_waiting}`; юнит не работает — `denied{why: not_running}`; systemd не ответил —
        `failed`."""

    @read
    def open_state(self) -> OpenState:
        """Юнит процесса открытия: нет его, работает или завершился (с кодом и итогом
        systemd) и хвост stderr. systemd не ответил — `failed`: «не узнать» — не «не
        работает»."""

    @act
    def open_stop(self) -> None:
        """Остановить юнит процесса открытия (срыв, возврат на шаге подъёма); юнита нет — не
        отказ. Вход и конверт, не прочитанные процессом, — прочь. Классы `agent`, `cli`."""

    @act(time="script")
    def webhook_cert(self, host: CertHost) -> WebhookCert:
        """Самоподписанный сертификат вебхука гостя на адрес или имя резерва (в SAN); ключ
        (0600) и сертификат ложатся в хранилище гостя закладкой, владелец — пользователь
        гостевого экземпляра. `host` не адрес IP и не имя DNS — `invalid`; `openssl`
        отказал — `failed{why: spawn}` с текстом. Классы `agent`, `open`."""

    # ── зонды кворума (обе роли) ─────────────────────────────────────────────
    @read(time="apply")
    def quo_state(self, env: QuoEnv) -> QuoState:
        """Зонды: пространство, интерфейсы, лежит ли конфиг каждого, поднят ли он, возраст
        рукопожатия. Пространства нет — `ns=False`, интерфейсов нет."""

    @act(time="script")
    def quo_up(self, env: QuoEnv, name: IfName, probe: Probe, port: Port | None) -> Ran[QuoUpHow]:
        """Интерфейс зонда `name` поднят или обновлён: конфиг служба хоста собирает из
        `probe` и кладёт в каталог конфигов роли (0600); `port` — порт ответчика той линии
        (правило выхода таблицы зондов), нет — порт из `env`. `same` — стоял с тем же
        конфигом, обновлена только таблица. Отказы исполнителя (шаги самой службы хоста):
        `conf_rejected`, `arg_shape` (имя не по форме зонда), `tool_missing`, `netns`,
        `link_down` (интерфейс зонда не поднялся), `nft_rejected`."""

    @act(time="script")
    def quo_down(self, env: QuoEnv, name: IfName) -> Ran[QuoHow]:
        """Интерфейс зонда — снять вместе с его конфигом; таблица зондов переписывается.
        Отказ исполнителя `arg_missing` (имя не названо)."""

    @act(time="script")
    def quo_wipe(self, env: QuoEnv) -> Ran[QuoHow]:
        """Все зонды, их конфиги и пространство — прочь."""
