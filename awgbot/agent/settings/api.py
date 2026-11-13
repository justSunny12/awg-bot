"""api.py — договор модуля settings: настройки установки (файлы conf).

Ключ — «<файл>.<путь в нём>», как в коде прежних выпусков: `app.routing.enabled`.
Чтение — пачкой ключей одного экрана, запись — по ключу с проверкой значения по
таблице допустимого. Правка файла руками видна чтению сразу после того, как её
подхватит наблюдатель каталога: читается тот же кэш, что у всех мест установки.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.settings.model import Key, Text, Value
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    def get(self, keys: list[Key]) -> list[Value]:
        """Значения ключей в порядке запроса — как лежат в файлах, без умолчаний:
        ключа нет — вид `absent`. Ключ не «<файл>.<путь>» — `invalid{why: key}`."""

    @act
    def set(self, key: Key, value: Text) -> Value:
        """Записать значение ключа; ответ — записанное. Значение проверяется по
        таблице допустимого: число — пределы или ряд, слово — ряд или форма
        (адрес, имя, адрес почты), тумблер — «true»/«false». Ключа нет в таблице —
        пишется только тумблер и только поверх тумблера или пустого места.
        Отказы: `invalid{why: key | format | range | choice | not_toggle | empty |
        ip_typo | host | long | address}`; файл настроек не разбирается на запись
        (правили руками) — `failed{why: unwritable, detail}`, прежние значения целы;
        аварии на e-mail включают, а ящик не подключён, — `failed{why: no_mailbox}`."""
