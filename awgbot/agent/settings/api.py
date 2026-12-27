"""api.py — договор модуля settings: настройки установки (файлы каталога части).

Ключ — «<основа>.<путь в файле>», как в файлах прежних выпусков. Чтение — пачкой ключей одного
экрана, запись — по ключу с проверкой по объявлению владельца. Правка файла руками видна чтению,
как только её подхватил наблюдатель каталога (долгая задача `settings.watch`); принятая — за ней та
же реакция владельца, что за записью операцией, и тот же сигнал интерфейсам; не принятая (вне
правил ключа, незнакомый ключ, файл не разобран) — ключ работает на прежнем принятом значении
процесса, при старте — на умолчании, администратору — событие `evt_service_settings_refused`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, internal, rule
from awgbot.agent.settings.model import FedPut, Held, Key, RuleInfo, Text, Value, Zone
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max


class Api(Protocol):
    @read
    @rule(ADMINS)
    def get(self, keys: Annotated[list[Key], Max(64)]) -> list[Value]:
        """Значения ключей в порядке запроса — как лежат в файлах, без умолчаний: ключа нет —
        вид `absent`; записанное не принято — `refused`.
        Ключ не «<основа>.<путь>» — `invalid{why: key}`. Мгновенная."""

    @read
    @rule(HANDS)
    def rules(self, keys: Annotated[list[Key], Max(64)]) -> list[RuleInfo]:
        """Что допустимо под каждым ключом и его умолчание — по объявлениям владельцев. Мгновенная."""

    @read
    @rule(anyone=True)
    def zone(self) -> Zone:
        """Пояс показа установки: по нему интерфейс рисует моменты (`render` — явным `Clock`),
        агент — письма, планировщик — расписания. Мгновенная."""

    @act
    @rule(ADMINS, via=CHAT)
    def set(self, key: Key, value: Text) -> Value:
        """Записать значение ключа; ответ — записанное. Проверка — по объявлению: число —
        пределы или ряд, слово — ряд, форма, длина, тумблер — «true»/«false»; у ключа со своей
        проверкой — проверка владельца (`Owners.checked`); пояс `app.timezone` — имя базы поясов, сдвиг
        «UTC±Ч[:ММ]» от −12 до +14 или пусто («как у хоста»), иначе `invalid{why: format}`. Ключ
        объявлен без `settable` — пишется только тумблер, только у ключа вида bool и только поверх
        тумблера или пустого места: слово не
        «true»/«false» — `invalid{why: format}` (вид слова проверяется первым), слово тумблера под ключом
        другого вида или поверх не тумблера — `invalid{why: not_toggle}`; не объявлен — `invalid{why:
        key}`; ключ, который на этом хосте задаёт сервер AWG (у шлюза — настройки наблюдения), —
        `invalid{why: fed}`. Записанное — сразу принятое (снимает `refused`). Отказы:
        `invalid{why: key | format | range | choice | not_toggle | empty | ip_typo | host | long |
        address | fed}` (данные — `key`, `lo`, `hi`, `choices`, `max`); отказ проверки владельца — как он
        его назвал (`notify.mail`: `failed{why: no_mailbox}` у `notifications.email_fallback`);
        файл не разбирается на запись — `failed{why: unwritable, file, line}`: файл цел, действуют
        последние принятые значения. После записи — реакция владельца (`Owners.changed`), «разбудить такт» модулей,
        назвавших владельца в `wake`, и сигнал интерфейсам `sig_settings_changed{keys}`.
        Мгновенная."""

    # ── модулям своего процесса: настройки шлюза от сервера AWG ──────────────
    @read
    @internal
    def values(self, keys: Annotated[list[Key], Max(64)]) -> list[Held]:
        """Действующие значения ключей JSON-словом (ключа в файле нет — умолчание объявления; записанное не
        принято — действующее прежнее); не объявленный ключ в ответ не идёт. Зовут `slots`
        (раздел наблюдения документа шлюзу — значения сервера) и `gw.cfg` (стоящее на шлюзе). Мгновенная."""

    @act
    @internal
    def fed_put(self, items: Annotated[list[Held], Max(64)]) -> FedPut:
        """Записать значения, присланные сервером AWG (раздел наблюдения документа): только ключи, которые
        на этом хосте задаёт сервер (`build(fed=…)`), каждое значение — по своему объявлению и проверке
        владельца (не прошло или ключ не из них — отказ на этом ключе). Отказ посреди — уже записанное
        возвращается к прежним значениям (`FedPut.failed`). Реакции владельцев и сигнал — как у `set`.
        Мгновенная."""

_ALL: Final = frozenset({"get", "rules", "zone", "set", "values", "fed_put"})
SERVED: Final = {"server": _ALL, "gateway": _ALL}
