"""api.py — договор модуля channels.telegram: адаптер Telegram установки и часть интерфейса, ждущая бота.

Модуль знает: адаптер установки (включён ли, кто бот, смена токена); часть интерфейса бота, которую
везут резервная копия и восстановление.
Не знает: адресов людей (`identity`), отправки сообщений людям (бот). Бот опрашивает Telegram сам с
момента старта — агент опросом не командует.
Сам в Telegram не ходит: сеть Bot API — у бота (порт `Ui`).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, TERMINAL, internal, rule
from awgbot.agent.channels.telegram.model import Adapter, AdapterInfo, BotIdentity, Print, Token, UiLoaded, UiPart
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd


class Ui(Protocol):
    """Порт: бот как хозяин своего хранилища и своего имени (`bot/api.py`: `identity`, `getme`,
    `ui_export`, `ui_import`). Агент хранилища бота не касается. Исполняет бот своими операциями;
    агент зовёт заглушкой по соединению бота (место `Plug`, его ставит провод агента). Бот не
    подключён или не ответил — `unavailable`: модуль отвечает `no_adapter`, но исход не выдумывает."""

    @read
    def identity(self) -> AdapterInfo:
        """Кто бот установки и прошёл ли `getMe` текущего токена."""

    @read
    def getme(self, token: Token) -> BotIdentity | None:
        """Чей это токен — `getMe` сессией бота, ≤ 10 с. `None` — Telegram не ответил; токен не
        принят — `failed{why: token}`."""

    @read
    def ui_export(self) -> Fd:
        """Часть интерфейса для резервной копии (то, что ляжет в копию файлом `state/ui.json`):
        дескриптор на чтение; формат — бота, агент его не разбирает."""

    @act
    def ui_import(self, part: Fd) -> UiLoaded:
        """Принять часть интерфейса при работающем боте (после восстановления копии — тот же файл
        `state/ui.json`); повтор той же части не применяется."""


class Api(Protocol):
    # ── адаптер ──────────────────────────────────────────────────────────────
    @act
    @internal
    def adapter_up(self) -> None:
        """Интерфейс подключился (зовёт провод агента после привета бота): спросить у него, кто
        он (`Ui.identity`), и запомнить бота установки — адаптер включён. Не ответил — прежняя
        запись. Положенный токен (`adapter_lay`) ждёт итога — ответ даёт итог, если пришёл по
        соединению бота, открытому после постановки: назвал себя номером токена — токен принят
        (`unit.adapter_settle(accepted)`), запись — по ответу; Telegram токен не принял — прежний на
        место (не было — адаптер выключен), `Adapter.refused`; иначе (Telegram не ответил, бот не
        ответил, другой номер, ответ прежнего соединения) — итог ждёт, запись не трогается."""

    @read
    @rule(ADMINS)
    def adapter(self) -> Adapter:
        """Адаптер Telegram установки: включён ли и кто бот (номер — `identity` для «диалог
        открыт»; имя — слотам, шлюзу, копиям). Адаптера нет (`on` — ложь: шлюз
        «без бота», сервер «настроить позже») — законное состояние, а не отказ. На шлюзе `on` —
        «токен положен и юнит включён», а не «бот назвал себя»: итог положенного токена —
        `waiting` и `refused`. Мгновенная."""

    @read(time="apply")
    @internal
    def probe(self, token: Token) -> BotIdentity:
        """Чей это токен: номер и имя бота (`Ui.getme` — у бота установки, его сессией). Отказы:
        `failed{why: token, check: shape | refused}`; бота нет или он не ответил —
        `failed{why: no_adapter}` (вызывающий ставит токен без пробы — итог скажет `adapter_put`)."""

    @act(time="script")
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def adapter_put(self, token: Token) -> Adapter:
        """Включить адаптер или сменить его токен с ожиданием итога (без ожидания — только
        `adapter_lay`): служба хоста пишет файл части бота и
        перезапускает её (агент не перезапускается), бот называет себя у Telegram — это и есть
        сверка токена, другой нет; не назвал за срок или Telegram токен не принял — прежний токен
        на место (не было — адаптер выключен). Отказы: `failed{why: token, check: shape |
        refused | unreachable}` (`unreachable` — Telegram с хоста не ответил или бот не назвал
        себя за срок: токен не проверен); отказ службы хоста — `unavailable{via: "core", …}`.
        Зовут: шаг установщика «бот и токен» — при установке и повторно (`sudo awg-bot
        reconfigure --bot`), в том числе пока администратора нет (`unclaimed`: без бота первого
        администратора не назначить), клиентом терминала `tools/agentcli` (токен — с терминала
        клиента, не в argv и не в окружении); сопряжение (`gw.join`) — в своём процессе. Документ
        шлюза (`gw.cfg`) ставит токен без ожидания — `adapter_lay`."""

    @act(time="script")
    @internal
    def adapter_lay(self, token: Token) -> Adapter:
        """Положить токен бота установки и включить адаптер без ожидания его слова — шлюз: раздел `bot`
        документа (`gw.cfg`). Служба хоста пишет файл и перезапускает часть бота, прежний файл отложен до
        итога; итог — по слову бота, когда бы оно ни пришло (`adapter_up`): назвал себя этим номером — токен
        принят; Telegram токен не принял — прежний на место (не было — адаптер выключен), `Adapter.refused`;
        не ответил — ничего, ждать. Ответ — сразу: `on`, номер — из токена, имя — прежнее при том же номере.
        Отказы: `failed{why: token, check: shape}`; служба хоста — `unavailable{via: "core", …}`; срок
        перезапуска (`timeout`) — не отказ."""

    @act(time="script")
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def adapter_on(self) -> Adapter:
        """Включить адаптер по токену, который уже лежит у службы хоста, — без смены (установка поверх
        сохранённых настроек: «бот уже задан — оставить?»). Служба хоста включает и перезапускает часть
        бота по лежащему файлу, бот называет себя у Telegram — как в `adapter_put`, но токен не меняется; юнит, выключенный
        до включения, на отказе снова выключен, адаптер — `on=False`; файл остаётся. Отказы: годного файла нет или ждёт итога смена токена — `failed{why:
        no_file}`; Telegram токен не принял или бот не назвал себя за срок — `failed{why: token, check:
        refused | unreachable}`, файл как есть; отказ службы хоста — `unavailable{via: "core", …}`.
        Зовёт шаг установщика «бот и токен», когда файл токена на месте; правило — как у `adapter_put`
        (до назначения администратора тоже: без бота первого не назначить)."""

    @act(time="script")
    @internal
    def adapter_off(self) -> bool:
        """Выключить адаптер (шлюз «без бота»): юнит части бота остановлен, файл токена убран.
        `False` — и не был включён."""

    # ── часть интерфейса (хранилище бота пишет только бот) ───────────────────
    @read
    @rule(ADAPTERS, via=CHAT)
    def ui_pending(self) -> UiPart | None:
        """Часть интерфейса, которая ждёт бота: из восстановленной копии. Бот берёт её сразу после
        привета. `None` — ничего не ждёт. Мгновенная."""

    @read
    @rule(ADAPTERS, via=CHAT)
    def ui_take(self, print: Print) -> Fd:
        """Сама ждущая часть — дескриптором. Отпечаток не тот — `failed{why: no_part}`."""

    @act
    @rule(ADAPTERS, via=CHAT)
    def ui_taken(self, print: Print, loaded: UiLoaded) -> None:
        """Бот принял часть (или отверг: `loaded.why`): файл части убирается. Мгновенная."""

    @act
    @internal
    def ui_put(self, part: Fd) -> UiPart:
        """Положить часть интерфейса ждать бота — зовёт перевозчик (`backups`). Бот на связи —
        отдаётся ему сразу (`Ui.ui_import`), иначе ждёт. Прежняя ждущая часть заменяется.
        Мгновенная."""

    @read(time="apply")
    @internal
    def ui_export(self) -> Fd:
        """Часть интерфейса от бота — перевозчику (`Ui.ui_export`), дескриптором, без разбора.
        Бота нет (адаптер выключен, бот не подключён) или он не ответил — `failed{why:
        no_adapter}`: это не сбой перевозчика — копия снимается без файла `state/ui.json`."""


_ALL: Final = frozenset({"adapter_up", "adapter", "probe", "adapter_put", "adapter_lay", "adapter_on", "adapter_off",
                         "ui_pending", "ui_take", "ui_taken", "ui_put", "ui_export"})
# Бота шлюза назначает и меняет сервер AWG (документ шлюза, `gw.cfg`, кладёт токен в своём процессе): с провода
# шлюза смена и включение токена не открыты никому, терминалу шлюза тоже
SERVED: Final = {"server": _ALL, "gateway": _ALL - {"adapter_put", "adapter_on"}}
