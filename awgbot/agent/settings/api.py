"""api.py — договор модуля settings: настройки установки (файлы каталога части).

Ключ — «<основа>.<путь в файле>», как в файлах прежних выпусков. Чтение — пачкой ключей одного
экрана, запись — по ключу с проверкой по объявлению владельца. Правка файла руками видна чтению,
как только её подхватил наблюдатель каталога (шаг старта `settings.watch`); принятая — за ней та
же реакция владельца, что за записью операцией, и тот же сигнал интерфейсам; не принятая (вне
правил ключа, незнакомый ключ, файл не разобран) — ключ работает на прежнем принятом значении
процесса, при старте — на умолчании, администратору — событие `evt_service_settings_refused`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, internal, rule
from awgbot.agent.settings.model import Kept, KeptPut, Key, RuleInfo, Text, Value, Zone
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max


class Owners(Protocol):
    """Порт: владельцы ключей — их проверки и реакции. Исполнение — `settings/serves.py::Owners`
    над тем, что модули роли назвали сборке (`Built.setting_checks`, `Built.setting_reacts`);
    привязку ставит сборка после создания всех модулей. Почему порт, а не `wake`: проверка нужна
    до записи, в том же вызове."""

    def checked(self, key: Key, text: Text) -> object | None:
        """Значение для файла по проверке владельца; проверки у ключа нет — `None` (тогда — по
        объявлению). Не прошло — `ApiError` владельца (`invalid{why}` либо `failed{why}`)."""

    def changed(self, key: Key) -> None:
        """Ключ изменился (записью `set`/`kept_put` или правкой файла руками): реакция владельца,
        если она есть. Отказ реакции — строка журнала, запись не отменяется."""


class Api(Protocol):
    @read
    @rule(ADMINS)
    def get(self, keys: Annotated[list[Key], Max(64)]) -> list[Value]:
        """Значения ключей в порядке запроса — как лежат в файлах, без умолчаний: ключа нет —
        вид `absent`; секретный — вид `secret` без значения; записанное не принято — `refused`.
        Ключ не «<основа>.<путь>» — `invalid{why: key}`. Мгновенная."""

    @read
    @rule(HANDS)
    def rules(self, keys: Annotated[list[Key], Max(64)]) -> list[RuleInfo]:
        """Что допустимо под каждым ключом и его умолчание — по объявлениям владельцев (вместо
        `BOUNDS`, `DEFAULTS`, `SCALE` в девяти файлах `bot/sections/*`). Мгновенная."""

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
        проверкой — проверка владельца (`Owners.checked`). Ключ объявлен без `screen` — пишется
        только тумблер и только поверх тумблера или пустого места; не объявлен — `invalid{why:
        key}`. Записанное — сразу принятое (снимает `refused`). Отказы:
        `invalid{why: key | format | range | choice | not_toggle | empty | ip_typo | host | long |
        address}` (данные — `key`, `lo`, `hi`, `choices`, `max`); отказ проверки владельца — как он
        его назвал (`notify.mail`: `failed{why: no_mailbox}` у `notifications.email_fallback`);
        файл не разбирается на запись — `failed{why: unwritable, file, line}`, прежние значения
        целы. После записи — реакция владельца (`Owners.changed`), «разбудить такт» модулей,
        назвавших владельца в `wake`, и сигнал интерфейсам `sig_settings_changed{keys}`.
        Мгновенная."""

    # ── модулям своего процесса: копия настроек шлюза ────────────────────────
    @read
    @internal
    def kept(self) -> list[Kept]:
        """Настройки, объявленные с признаком `keep`, — как лежат в файлах (ключа в файле нет —
        его нет и в ответе). Зовут `gw.keep` (блок `keep1` серверу). Мгновенная."""

    @act
    @internal
    def kept_put(self, items: Annotated[list[Kept], Max(256)]) -> KeptPut:
        """Записать настройки из копии: только ключи с признаком `keep`, каждое значение — по
        своему объявлению (не прошло или ключ без признака — отказ на этом ключе). Отказ посреди
        — уже записанное возвращается к прежним значениям (`KeptPut.failed`); отдельного «отката
        частично применённого» нет. Реакции владельцев и сигнал — как у `set`. Мгновенная."""


_ALL: Final = frozenset({"get", "rules", "zone", "set", "kept", "kept_put"})
SERVED: Final = {"server": _ALL, "gateway": _ALL, "guest": _ALL}
