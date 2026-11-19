"""api.py — договор модуля channels.telegram: механизмы канала Telegram установки.

Модуль знает: что говорит Telegram о получателе сообщений (`check`); как подготовить, передать и
забрать канал руками интерфейса (`prepare`, `hand`, `take` — их зовёт автомат права отвечать
`reserve`); желаемое Telegram для интерфейса (`want`); сети Telegram (ядро адресов и
выученное); адаптер установки (включён ли, кто бот, смена токена); часть интерфейса, ждущую бота.
Не знает: кому канал положен сейчас (автомат `right` резерва), обхода Telegram через линк к
резерву на шлюзе (`gw.reserve`), адресов людей (`identity`), отправки сообщений людям (бот).
Сам в Telegram не ходит: сеть Bot API — у интерфейса (порты `TgExec`, `Ui`).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, TERMINAL, internal, rule
from awgbot.agent.channels.telegram.model import (Adapter, AdapterInfo, BotIdentity, Epoch, Handed, HookInfo, Networks,
                                                  PeerRef, PollWhy, PollWord, Pool, Print, Ready, TakeStep, Taken,
                                                  Token, UiLoaded, UiPart, UiScope, Verdict, Want)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, Max, Min, Port


class TgExec(Protocol):
    """Порт: исполнитель канала — тот, у кого токен бота. Исполняет бот своими операциями
    (`bot/api.py` — те же имена и подписи); агент зовёт заглушкой по соединению
    бота (место `Plug`, его ставит провод агента). Бот не подключён или не ответил —
    `unavailable`: модуль отвечает `unknown`, `retry`, `no_adapter`, но исход не выдумывает."""

    @read
    def webhook_info(self) -> HookInfo | None:
        """Получатель сообщений бота по словам Telegram; не ответил — `None`."""

    @act
    def delete_webhook(self) -> bool:
        """Снять адрес приёма, не сбрасывая очередь сообщений."""

    @act
    def set_webhook(self, port: Port, cert: Annotated[str, Max(16 * 1024)]) -> bool:
        """Поставить адрес приёма на свой порт со своим сертификатом (гостевой экземпляр)."""

    @act
    def poll_start(self) -> bool:
        """Начать опрос: эта установка отвечает сама."""

    @act
    def poll_stop(self) -> bool:
        """Остановить опрос; последняя принятая пачка подтверждается."""

    @act
    def release(self) -> bool:
        """Перестать отвечать совсем: опрос остановлен и не начнётся сам."""


class Ui(Protocol):
    """Порт: бот как хозяин своего хранилища и своего имени (`bot/api.py`: `identity`, `getme`,
    `ui_export`, `ui_import`). Агент хранилища бота не касается. Исполнение и «бота нет» —
    как у `TgExec`."""

    @read
    def identity(self) -> AdapterInfo:
        """Кто бот установки и прошёл ли `getMe` текущего токена."""

    @read
    def getme(self, token: Token) -> BotIdentity | None:
        """Чей это токен — `getMe` сессией бота, ≤ 10 с. `None` — Telegram не ответил; токен не
        принят — `failed{why: token}`."""

    @read
    def ui_export(self, scope: UiScope) -> Fd:
        """Часть интерфейса для пакета резерва (`menus`) или резервной копии (`all` — то, что
        ляжет в копию файлом `state/ui.json`): дескриптор на чтение; формат — бота, агент его не
        разбирает."""

    @act
    def ui_import(self, part: Fd, scope: UiScope) -> UiLoaded:
        """Принять часть интерфейса при работающем боте (после восстановления копии — тот же файл
        `state/ui.json`); повтор той же части не применяется."""


class Pair(Protocol):
    """Порт: пара серверов глазами канала. Исполняет `reserve` (`reserve/serves.py`); роли без
    пары — `telegram/serves.py::NoPair` (`paired` — ложь, прочее — ничего). Почему порт, а не
    `wake`: слово автомату нужно в том же шаге, что снятие адреса приёма (порядок «снят → слово →
    опрос»)."""

    def paired(self) -> bool:
        """Пара есть: анонсы сетей Telegram обновляются только при ней."""

    def serving(self) -> bool:
        """Гостевая зона этого сервера обслуживает пользователей второй стороны (приём сообщений
        бота второй стороны идёт на мой адрес): только тогда выучиваются адреса, стучавшиеся в
        порт приёма."""

    def guest_allow(self) -> None:
        """Сказать гостевому экземпляру второй стороны, что принимать сообщения можно. Не
        вышло — `OSError` (как у шага `prepare`)."""

    def poll_said(self, word: PollWord, why: PollWhy, url: Annotated[str, Max(120)]) -> None:
        """Слово интерфейса об опросе — автомату права отвечать."""

    def took(self) -> None:
        """Канал забран этим сервером (адрес приёма снят, перед пуском опроса) — автомату права
        отвечать: он пишет своё слово «отвечаю я»."""


class Api(Protocol):
    # ── чей канал по словам Telegram ─────────────────────────────────────────
    @read(time="apply")
    @internal
    def check(self) -> Verdict:
        """Спросить Telegram, чей канал (`TgExec.webhook_info`): адрес приёма стоит — канал у
        второй стороны (свой адрес сервер не ставит никогда). Интерфейс или Telegram не ответили
        — `unknown`."""

    # ── передача канала (зовёт автомат права отвечать) ───────────────────────
    @act(time="script")
    @internal
    def prepare(self, peer: PeerRef) -> Ready:
        """Подготовить второй стороне приём сообщений: гостевому экземпляру сказано, что
        принимать можно (`Pair.guest_allow`). Повтор ничего не ломает."""

    @act(time="script")
    @internal
    def hand(self, epoch: Epoch) -> Handed:
        """Передать канал: эта установка перестаёт отвечать, последняя принятая пачка
        подтверждена. Интерфейса нет или пачка не подтвердилась — `failed`. Эпоха уже не
        действует — `failed{why: stale_epoch}`."""

    @act(time="script")
    @internal
    def take(self, epoch: Epoch, forced: bool, step: TakeStep = "", tell_at: Annotated[int, Min(0)] = 0) -> Taken:
        """Забрать канал, не теряя очередь сообщений: адрес приёма снят → слово паре
        (`Pair.took`) → опрос пущен. Не вышло — `retry` со счётом попыток подряд по ключу (эпоха,
        шаг): другая эпоха того же шага начинает счёт заново, эпоха 0 (не прочиталась) счёта не
        стирает, удачная попытка его снимает; `stuck` — на попытке `tell_at` (0 — не говорить).
        Счёт — память процесса."""

    # ── желаемое Telegram ────────────────────────────────────────────────────
    @read
    @rule(ADAPTERS, via=CHAT)
    def want(self) -> Want:
        """Желаемое Telegram сейчас. До первого `want_put` — `off`: бот без названного желаемого
        не опрашивает (два опроса одним токеном — чередующиеся 409). Мгновенная."""

    @act
    @internal
    def want_put(self, want: Want) -> None:
        """Назвать желаемое Telegram (зовёт автомат права отвечать; у шлюза и сервера без пары —
        шаг старта модуля `telegram.want_default`: `poll`). Изменилось — сигнал
        `sig_telegram_want_changed`. Мгновенная."""

    @act
    @rule(ADAPTERS, via=CHAT, fenced=True)
    def poll_said(self, word: PollWord, why: PollWhy = "", url: Annotated[str, Max(120)] = "") -> None:
        """Интерфейс сообщает решение управления опросом: «отвечаю я» либо «не я» (отказ опроса
        из-за чужого адреса приёма; ответ на вопрос перед опросом). Модуль слово не толкует и не
        хранит — передаёт паре (`Pair.poll_said`). Мгновенная."""

    # ── адаптер ──────────────────────────────────────────────────────────────
    @act
    @internal
    def adapter_up(self) -> None:
        """Интерфейс подключился (зовёт провод агента после привета бота): спросить у него, кто
        он (`Ui.identity`), и запомнить бота установки — адаптер включён. Не ответил — прежняя
        запись."""

    @read
    @rule(ADMINS)
    def adapter(self) -> Adapter:
        """Адаптер Telegram установки: включён ли и кто бот (номер — `identity` для «диалог
        открыт»; имя — слотам, шлюзу, копиям). Адаптера нет (`on` — ложь: шлюз
        «без бота», сервер «настроить позже») — законное состояние, а не отказ. `connects` —
        сколько раз интерфейс подключался к этому процессу агента (растёт в `adapter_up`):
        сменился — интерфейс перезапущен (обход Telegram шлюза ставит метку Bot API заново).
        Мгновенная."""

    @read(time="apply")
    @internal
    def probe(self, token: Token) -> BotIdentity:
        """Чей это токен: номер и имя бота (`Ui.getme` — у бота установки, его сессией). Отказы:
        `failed{why: token, check: shape | refused}`; бота нет или он не ответил —
        `failed{why: no_adapter}` (вызывающий ставит токен без пробы — итог скажет `adapter_put`)."""

    @act(time="script")
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def adapter_put(self, token: Token) -> Adapter:
        """Включить адаптер или сменить его токен — единственный путь и единственный писатель
        токена бота установки: служба хоста пишет файл части бота и
        перезапускает её (агент не перезапускается), бот называет себя у Telegram — это и есть
        сверка токена, другой нет; не назвал за срок или Telegram токен не принял — прежний токен
        на место (не было — адаптер выключен). Отказы: `failed{why: token, check: shape |
        refused | unreachable}` (`unreachable` — Telegram с хоста не ответил или бот не назвал
        себя за срок: токен не проверен); отказ службы хоста — `unavailable{via: "core", …}`.
        Зовут: шаг установщика «бот и токен» — при установке и повторно (`sudo awg-bot
        reconfigure --bot`), в том числе пока администратора нет (`unclaimed`: без бота первого
        администратора не назначить), клиентом терминала `tools/agentcli` (токен — через stdin
        клиента, не в argv и не в окружении); документ шлюза (`gw.cfg`) и сопряжение (`gw.join`) —
        в своём процессе."""

    @act(time="script")
    @internal
    def adapter_off(self) -> bool:
        """Выключить адаптер (шлюз «без бота»): юнит части бота остановлен, файл токена убран.
        `False` — и не был включён."""

    # ── часть интерфейса (хранилище бота пишет только бот) ───────────────────
    @read
    @rule(ADAPTERS, via=CHAT)
    def ui_pending(self) -> UiPart | None:
        """Часть интерфейса, которая ждёт бота: из пакета резерва, из снимка гостевого
        экземпляра при возврате, из восстановленной копии. Бот берёт её сразу после привета и до
        желаемого Telegram. `None` — ничего не ждёт. Мгновенная."""

    @read
    @rule(ADAPTERS, via=CHAT)
    def ui_take(self, print: Print) -> Fd:
        """Сама ждущая часть — дескриптором. Отпечаток не тот — `failed{why: no_part}`."""

    @act
    @rule(ADAPTERS, via=CHAT, fenced=True)
    def ui_taken(self, print: Print, loaded: UiLoaded) -> None:
        """Бот принял часть (или отверг: `loaded.why`): файл части убирается. Мгновенная."""

    @act
    @internal
    def ui_put(self, scope: UiScope, part: Fd) -> UiPart:
        """Положить часть интерфейса ждать бота — зовут перевозчики (`reserve`, `backups`).
        Бот на связи — отдаётся ему сразу (`Ui.ui_import`), иначе ждёт. Прежняя ждущая часть того
        же вида заменяется. Мгновенная."""

    @read(time="apply")
    @internal
    def ui_export(self, scope: UiScope) -> Fd:
        """Часть интерфейса от бота — перевозчикам (`Ui.ui_export`), дескриптором, без разбора.
        Бота нет (адаптер выключен, бот не подключён) или он не ответил — `failed{why:
        no_adapter}`: это не сбой перевозчика — пакет резерва берёт прежнюю часть, копия
        снимается без файла `state/ui.json`."""

    # ── сети Telegram ────────────────────────────────────────────────────────
    @read
    @internal
    def networks(self) -> Networks:
        """Адреса Telegram — разделам зоны резерва в фильтре входа и стороне шлюза резерва
        (в договоре резерва это `pool_nets` и `out_nets` — поля `learned`/`core` и `out` ответа).
        Мгновенная."""

    @read
    @rule(ADMINS)
    def pool(self) -> Pool:
        """Состояние выученных адресов — карточке резерва и команде терминала
        `awg-bot reserve tgpool show`. Мгновенная."""

    @act
    @rule(ADMINS, via=TERMINAL)
    def pool_refresh(self) -> None:
        """Обновить анонсы ближайшим тактом (команда `awg-bot reserve tgpool refresh`; пара только
        что собрана — зовёт резерв в своём процессе). Мгновенная."""


_ALL: Final = frozenset({"check", "prepare", "hand", "take", "want", "want_put", "poll_said", "adapter_up",
                         "adapter", "probe", "adapter_put", "adapter_off", "ui_pending", "ui_take", "ui_taken",
                         "ui_put", "ui_export", "networks", "pool", "pool_refresh"})
SERVED: Final = {"server": _ALL,
                 "gateway": _ALL - {"prepare", "hand", "take", "pool", "pool_refresh"},
                 "guest": _ALL - {"prepare", "hand", "adapter_put", "adapter_off", "probe", "pool", "pool_refresh"}}
