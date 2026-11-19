"""api.py — договор gw.reserve.

Модуль объявляет ядру (`gw/reserve/build.py` → `Built`):
- такт `gw.reserve.tick` (`Every(5)`): живость резерва (`wire/live`), повтор подъёма линка раз в `LINK_RETRY_S`,
  решение о пересылке (по слову резерва `serving`/`away` вместе с фактом записи DNS; «не знаю» факта её не меняет),
  обход Telegram (включить — аплинк молчит дольше `TG_STALE_S`, а линк к резерву свежий; выключить — две удачные
  пробы аплинка подряд), повод перерезолва аплинка (`gw.host.uplink_follow(name, expect)`), подсказка адреса
  сервера; ходит в сеть (запись DNS у авторитетного сервера — `common/dnsauth`, проба DNS через аплинк) — со сдвигом;
- такт `gw.reserve.quorum` (`Every(5)`, сдвиг 1 с) — отдельно: медленные шаги такта резерва задержали бы пробу
  голосующего дольше срока «нет»; интервал проб с разбросом ставит правило `agent/quorum`;
- долгую задачу `gw.reserve.guest` (клиент гостевого канала к стороне зоны резерва: в простое ни байта;
  незнакомый вид — строка журнала раз за сессию) и `gw.reserve.probes` (сокеты зондов кворума, повтор
  `EADDRNOTAVAIL`).

Слова к своему серверу (`qview` — только при смене взгляда; поля `le` у него нет, при смене эпохи
ответа `qview` не шлётся) модуль шлёт через `gw.channel.send`; входящие слова кворума — его часть канала
(`gw/reserve/serves.py::Part`, слова `q*` — `urgent`). Поля цели в словах кандидата нет, цель — по каналу и виду:
от своего сервера (канал конфигурации) `qask`, `qtake`, `qrel`, `qneed` — о его клоне у резерва (их шлёт сервер в
отъезде, кандидат своего возврата), `qpause` — о самом сервере (плановая пауза), `qstate` — эпоха линии (цель
неважна); от резерва (гостевой канал) — всё о своём сервере. Слово о клоне без голосующего клона (пользователи не у
резерва) голоса не даёт: `qtake{e}` записывает поднятую эпоху e + 1, `qrel{e}` снимает обязательство под e.

События:
- `evt_gateway_users_moved_to_reserve` — при открытии пересылки (по слову и по такту), раз на номер переезда; вариант
  — по своему взгляду зонда на сервер в момент открытия: `see`/`held` — `seen`, иначе (`uns`, `sus`, `new`, раздела
  `quorum` нет) — `dead` (письмо «сразу»: у шлюза без бота оно уходит письмом); `reserve` — имя второго сервера;
- `evt_gateway_reserve_move_failed` — слово резерва `state{idle, why}` после точки ключа кворума, отданной этим
  шлюзом кандидату: одно на отданную точку (отметка снимается этим словом; повтор слова — без события); точки не
  отдавал — события нет; `reserve` — имя второго сервера, `reason` — код `why`;
- `evt_gateway_tg_via_reserve` (раз на эпизод обхода) и сигнал `sig_gateway_tg_path{via}` («путь бота к Telegram
  сменился — пересоздай сессию Bot API»: сокеты Bot API держит бот).

Повод перерезолва аплинка (`gw.host.uplink_follow(name, expect)`): `name` — имя записи из раздела, `expect` — адрес,
которого ждём от записи: при переезде (`state{serving}` с номером больше виденного) — адрес второго сервера
(`peer_host` раздела), при слове возврата — адрес своего сервера (`self` раздела); имя вместо адреса разрешается.

Обязательство «нет» голосующего: момент на диске — для перезапуска; в живом процессе срок считается по монотонным
часам сборки — скачок часов хоста его не укорачивает и не удлиняет.

Подсказка адреса (`addr{ip}`, правила `common/srvaddr.py`): пока свой
сервер виден (рукопожатие линка не старше `FRESH_S` = 180 с или зонд к нему «вижу») — ничего; иначе проба
`PROBE_S` = 90 с: адрес — пиру линка в ядре (`gw.host.link_peer_put`, порт — тот, что в ядре), и в конфиг зонда к
серверу; успех — рукопожатие линка не раньше начала пробы; нет — линк на прежний адрес. Тот же адрес — не раньше
`RETRY_S` = 600 с, разных адресов за час — не больше `HOUR_MAX` = 3, вторая проба не начинается, пока идёт первая.
Выученный адрес — в памяти 900 с (раз в 60 с ставится снова, если линк поднят из конфига на прежний и молчит); на
диск не пишется — пишется момент, когда он выучен: коммит модуля будит снимок серверу сразу.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.reserve.model import Put, RsvLink, TgVia, Vote
from awgbot.agent.wire.gwchan.doc import Print, QuorumSection, ReserveSection
from awgbot.agent.wire.gwchan.snapshot import QuoSnap, RsvSnap
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def link(self) -> RsvLink | None:
        """Линк к резерву; пары нет (раздела `reserve` нет) — `None`. Мгновенная."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def vote(self) -> Vote | None:
        """Голос шлюза о своём сервере; раздела `quorum` нет или шлюз не в составе — `None`. Мгновенная."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def tgvia(self) -> TgVia | None:
        """Обход Telegram через резерв; пары нет — `None`. Мгновенная."""

    @read
    @internal
    def prints(self) -> tuple[Print, Print]:
        """Отпечатки стоящих разделов `reserve` и `quorum` (`wire.gwchan.prints`; пусто — раздела нет); отпечаток
        раздела несёт имя второго сервера. Зовёт `gw.cfg`. Мгновенная."""

    @read
    @internal
    def snapshot(self) -> tuple[RsvSnap | None, QuoSnap | None]:
        """Поля `rsv` и `quo` снимка серверу — только из локального. Зовёт `gw.mon`. Мгновенная."""

    @act(time="script")
    @internal
    def section_put(self, section: ReserveSection | None) -> Put:
        """Раздел `reserve` документа (проверенный) или `None` — пары нет: линк снимается. Линк поднимается скриптом
        вне транзакции (`link.gw_rsv_up`), затем свежее чтение и запись; свои отметки хода новый документ не
        стирает; слово возврата (основа вернула пользователей) ставит повод перерезолва аплинка. Пересылку решает
        такт. Зовёт `gw.cfg`. Хост (до 120 с)."""

    @act(time="script")
    @internal
    def quorum_put(self, section: QuorumSection | None) -> Put:
        """Раздел `quorum` документа или `None` — зонды снимаются (`zone.quo_*`). Цифр в разделе нет — константы
        `quorum.model.Timing()`. Точка прежнего поколения живёт до следующей смены. Зовёт `gw.cfg`. Хост."""

    @act
    @internal
    def observe(self) -> tuple[Check, ...]:
        """Шаг такта монитора: проверка группы `rsv` (резервный линк на связи). Мгновенная."""


_ALL: Final = frozenset({"link", "vote", "tgvia", "prints", "snapshot", "section_put", "quorum_put", "observe"})
SERVED: Final = {"gateway": _ALL}
