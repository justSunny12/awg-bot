"""api.py — договор модуля iface: команды core об интерфейсах AWG."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.iface.model import (ALLOWED_LIVE, CONFS, LINE_VALUE, LINKS, OPEN_TEXT, PSK_TEXT, ConfHead, ConfPeer, ConfStage,
                                     Endpoint, Handshake, LinkAddrs, Params, Peer, PeerState, PostUpMarker, SubnetPrefix)
from awgbot.core.job.model import Started
from awgbot.proto.ops import act, read
from awgbot.proto.types import IfAddr4, IfName, Max, Net4, Port, WgKey


class Api(Protocol):
    @read
    def names(self) -> tuple[IfName, ...]:
        """Имена интерфейсов AWG, поднятых в ядре (не конфиги на диске):
        интерфейс есть в ядре — он назван; программы нет — `unavailable`."""

    @read
    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        """Пиры интерфейса со слов ядра: рукопожатия и счётчики. Счётчики живут
        в ядре по интерфейсам — опрос одного не видит пиров другого. Конфиг на
        диске не нужен; интерфейса в ядре нет (опущен или не поднимался) —
        `failed` без ключей. Слова `all` и `interfaces` — не имена: `invalid`."""

    @read(time="apply")              # две программы по сроку чтения
    def handshake(self, iface: IfName) -> Handshake:
        """Есть ли интерфейс в ядре и когда было последнее рукопожатие любого
        его пира — одним вопросом ядру, без конфига на диске (линк к резерву
        держит конфиг в своём каталоге). Интерфейс есть, а ядро о рукопожатиях
        не ответило — `failed`: разовый сбой, а не «мёртв». Слова `all` и
        `interfaces` — не имена: `invalid`."""

    @read
    def params(self, iface: IfName) -> Params:
        """Открытый ключ, порт и параметры протокола интерфейса — из его конфига.
        Интерфейса с таким конфигом нет — `invalid`."""

    @read
    def conf_peers(self, iface: IfName) -> tuple[ConfPeer, ...]:
        """Пиры, записанные в конфиге интерфейса (а не в ядре): ключ и адреса."""

    @read
    def allowed(self, iface: IfName) -> tuple[Annotated[str, Max(LINE_VALUE)], ...]:
        """Строки `AllowedIPs` всех пиров конфига как записаны — и пиров с ключом не
        по форме (их `conf_peers` не отдаёт): по ним считаются занятые адреса."""

    @read
    def addrs(self, iface: IfName) -> tuple[Annotated[str, Max(LINE_VALUE)], ...]:
        """Строки `Address` конфига интерфейса как записаны: значение каждой."""

    @read
    def heads(self) -> Annotated[tuple[ConfHead, ...], Max(CONFS)]:
        """Открытое всех конфигов каталога AWG (`<имя>.conf`, по имени): порт,
        `Table = off`, штамп сопряжения, строки `Address` — без ключей и пиров. По
        ним собирается таблица файервола хоста (порты интерфейсов и линков,
        адреса шлюзов, карантин сопряжения), и непрочитанный конфиг пропуском не
        становится: не прочитался хоть один — отказ `failed{why: read, iface,
        os}`. Каталога нет — пусто (конфигов нет). Имя не по форме интерфейса —
        не интерфейс, его нет в ответе; конфигов больше предела — `limit`."""

    @read
    def open_text(self, iface: IfName, stage: ConfStage) -> Annotated[str, Max(OPEN_TEXT)]:
        """Конфиг интерфейса (`live`) или его новые ключи до смены (`next`,
        `<имя>.conf.next` рядом) как записан, но без значений закрытого и общих
        ключей: от их строк остаются имя и `=`, прочие строки и их порядок — как в
        файле. Файла нет — `invalid{why: unknown}`; не прочитан — `failed{why:
        read, os}`; длиннее предела — `limit`."""

    @read
    def psk(self) -> Annotated[str, Max(PSK_TEXT)]:
        """Общий ключ сервера (`wireguard_psk.key` в каталоге AWG) — как записан, без
        пробелов по краям. Секрет: его кладут в конфиг каждого устройства и пиром
        на сервер, поэтому он открыт агенту. Файла нет — `invalid{why: unknown}`;
        не прочитан — `failed{why: read, os}`; длиннее предела — `limit`."""

    @read
    def live_addrs(self, iface: IfName) -> tuple[IfAddr4, ...]:
        """Адреса IPv4 интерфейса со слов ядра (с длиной префикса); интерфейса
        нет — пусто. Ядро — источник вернее конфига, который могли не применить."""

    @read
    def addrs_all(self) -> Annotated[tuple[LinkAddrs, ...], Max(LINKS)]:
        """Все интерфейсы хоста с их адресами IPv4 со слов ядра (без адресов —
        тоже): по ним ищут интерфейс локальной сети по её подсети. Интерфейсов
        больше предела — первые по порядку ядра."""

    @act
    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        """Второй адрес интерфейса: строкой в конфиг (после первой `Address`) и на
        живой интерфейс. `true` — конфиг изменился; строка уже есть — адрес на
        интерфейс всё равно ставится."""

    @act
    def addr_del(self, iface: IfName, cidr: IfAddr4) -> bool:
        """Второй адрес — из конфига и с живого интерфейса. `true` — конфиг изменился."""

    @act
    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        """Пир — в конфиг интерфейса и в ядро, без перезапуска интерфейса. Пир с
        таким ключом уже записан — конфиг не трогается (`false`). Ядро не
        приняло новый конфиг — прежний возвращён, отказ `failed`. Адрес пира —
        ровно один (`/32`) и из сетей адресов самого интерфейса, иначе `invalid`."""

    @act
    def peer_allowed_live(self, iface: IfName, pub: WgKey, allowed: Annotated[tuple[Net4, ...], Max(ALLOWED_LIVE)]) -> None:
        """`AllowedIPs` пира — в ядре, не в конфиге (`awg set`): линк пары серверов
        на время транзита расширяется до всего интернета, а в конфиге без
        `Table = off` такой пир увёл бы маршрут по умолчанию в линк. Интерфейса
        без своего конфига — `invalid`; программа отказала (интерфейс опущен) —
        `failed` без ключей; ключ, которого у интерфейса не было, программа заводит
        пиром — вызывающий передаёт ключ стоящего пира."""

    @act
    def peer_endpoint_live(self, iface: IfName, pub: WgKey, endpoint: Endpoint) -> None:
        """Адрес второй стороны пира — в ядре, не в конфиге (`awg set … endpoint`):
        имя в `Endpoint` конфига ядро разрешает один раз при подъёме, а адрес за
        именем переезжает (резерв серверов). Форма — `адрес:порт` или
        `[адрес6]:порт`, иначе `invalid`; интерфейса без своего конфига —
        `invalid`; программа отказала — `failed` без ключей."""

    @act
    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        """Пир — из конфига интерфейса и из ядра. Не было — `false`."""

    @act(time="script")
    def restart(self, iface: IfName) -> None:
        """Интерфейс — вниз и вверх по его конфигу. Рвёт живые соединения."""

    @act
    def postup_drop(self, iface: IfName, marker: PostUpMarker) -> bool:
        """Снять из конфига интерфейса строки `PostUp` прежней обвязки — те, в
        которых стоит `marker` (закрытый перечень core; иное слово — `invalid`).
        Прежний текст — рядом, `.bak`. Только файл: ядро и живой интерфейс не
        трогаются (строка исполняется при подъёме, а что она поставила, снимает
        владелец тех правил). `false` — таких строк нет; интерфейса с таким
        конфигом нет — `invalid`."""

    @act
    def define(self, iface: IfName, subnet_prefix: SubnetPrefix, listen_port: Port | None) -> Started:
        """Завести интерфейс сервера с нуля (второй — под переезд): скрипт
        поставки `awg-server-init.sh` создаёт конфиг с ключами и обфускацией,
        включает и поднимает `awg-quick@<интерфейс>` — заданием `ifdefine` (до
        180 с; итог — `job.wait`, в выводе строки `ключ=значение` скрипта, среди
        них `LISTEN_PORT`). `subnet_prefix` — первые три октета подсети (`10.8.2`:
        сервер — `.1/24`); `listen_port` — порт приёма, нет — случайный, его
        выберет скрипт. Каталог конфигов — константа core. Конфиг уже есть —
        скрипт его не трогает, итог `exists`. Имя линка или слово программы,
        префикс не по форме — `invalid`; идёт такое же задание — `busy`."""

    @act
    def retire(self, iface: IfName) -> bool:
        """Погасить интерфейс сервера: вниз — остановкой его юнита (`systemctl
        stop awg-quick@<интерфейс>`; интерфейс, который юнит не держит, —
        `awg-quick down`) и с автозагрузки (`systemctl disable
        awg-quick@<интерфейс>`), под замком интерфейса.
        Конфиг остаётся на диске. `true` — интерфейс был в ядре и опущен,
        `false` — в ядре его не было (с автозагрузки снят всё равно). Шаги
        независимы: отказал один — второй всё равно исполняется, отказ операции
        `failed` называет первый из отказавших. Интерфейса без конфига в
        каталоге AWG — `invalid`; имя линка (слота, пары, к резерву) —
        `invalid`: их снимают свои операции. Основной ли это интерфейс сервера,
        core не знает — это решает агент."""
