"""errors.py — отказ службы хоста модулю агента: одна форма у всех модулей.

Служба хоста отвечает двумя каналами и ничем третьим (`core/model.py`): отказ операции
(`ApiError` провода: операция не начата или её исход неизвестен) и исход исполнения `Ran[H]`
(исполнитель запускался — ответом операции или итогом задания). Форма отказа (`HostCode`,
`HostRefusal`) живёт в `proto/errors.py` — её берёт любая часть; здесь — перевод в неё и исключение.
Клиент ядра переводит отказ один в один в `HostRefusal`; слов для человека здесь нет (они —
`render/words/host.py` и `bot/texts/refusals/host.py` по `code` и `why`); в ядре из слов — только
слово errno (`os_word`), частью `detail`.

«Не узнать ≠ нет»: отказ чтения службы хоста отрицательным фактом не становится — сторона
хоста модуля либо отдаёт отказ операции модуля, либо поле `None`.
"""
from __future__ import annotations

import re
from typing import Final, cast, get_args

from awgbot.core.job.model import JobKind
from awgbot.proto.errors import ApiError, HostCode, HostRefusal, RemoteError, clip
from awgbot.proto.types import sys_text

_CODES: Final = frozenset(get_args(HostCode))
_KINDS: Final = frozenset(get_args(JobKind))
_ERRNO: Final = re.compile(r"E[A-Z0-9]{2,15}")
_LATER: Final = frozenset({"absent", "connect", "unsent"})       # `unavailable`, повтор которого имеет смысл
_UNSURE: Final = frozenset({"io", "closed"})                    # `unavailable` после того, как вызов ушёл


class HostRefused(Exception):
    """Исключение стороны хоста модуля: несёт `HostRefusal`. Тело модуля либо разбирает его
    (по `code`/`why` — своим кодом отказа), либо отпускает — тогда хук диспетчера `refuse`
    отдаёт клиенту `api_error(refusal)`."""

    refusal: HostRefusal

    def __init__(self, refusal: HostRefusal) -> None:
        # текст — строка журнала: операция, вид и причина кодами; текст системы — отдельным полем
        super().__init__(f"{refusal.op}: {refusal.code}" + (f" ({refusal.why})" if refusal.why else ""))
        self.refusal = refusal


def os_word(e: ApiError) -> str:
    """Слово errno из данных отказа службы хоста (`ENOSPC`) или пусто."""
    word = e.data.get("os")
    return word if isinstance(word, str) and _ERRNO.fullmatch(word) else ""


def refusal(op: str, e: RemoteError) -> HostRefusal:
    """Перевод отказа провода службы хоста один в один: `code` — имя отказа, `why`, `detail` и
    `path` — из данных отказа (прочие данные не вливаются); у `busy{why: job}` — и `kind`, вид идущего
    задания, если он из перечня видов (`JobKind`; чужое слово — пусто: «вид не назван», не текст). Имя
    отказа вне видов службы хоста (`internal`, `version`, `frame`, …) — `unavailable` с этим именем в
    `why`: служба хоста операцию не исполнила, а что с ней, агенту не узнать."""
    why = e.data.get("why")
    code = e.name if e.name in _CODES else "unavailable"
    reason = (str(why) if isinstance(why, str) else "") if e.name in _CODES else e.name
    detail = " ".join(w for w in (os_word(e), e.data.get("detail")) if isinstance(w, str) and w)
    path = e.data.get("path")
    return HostRefusal(op=clip(op), code=cast(HostCode, code), why=clip(reason),
                       detail=sys_text(detail) if detail else "",
                       path=str(path)[:4096] if isinstance(path, str) and code == "failed" else "",
                       kind=job_kind(code, reason, e.data.get("kind")))


def job_kind(code: str, why: str, kind: object) -> str:
    """Вид идущего задания из данных отказа: только у `busy{why: job}` и только слово перечня `JobKind`; иное
    (чужое слово, не строка) — пусто. Одно сужение у перевода с провода службы хоста и у разбора вложенной формы
    `unavailable{via: core}`."""
    return kind if code == "busy" and why == "job" and isinstance(kind, str) and kind in _KINDS else ""


def host_part(refusal: HostRefusal) -> dict[str, object]:
    """Отказ службы хоста частью отказа модуля: `{op, code, why, detail}` (и `path`, `kind`, когда служба хоста
    их назвала). Одна форма у всех модулей — вложенным объектом `failed{why: …, host: host_part(r)}` и телом
    `unavailable{via: "core"}` (`api_error`): клиент разбирает отказ хоста одним разбором, где бы он ни лежал."""
    data: dict[str, object] = {"op": refusal.op, "code": refusal.code, "why": refusal.why, "detail": refusal.detail}
    if refusal.path:
        data["path"] = refusal.path
    if refusal.kind:
        data["kind"] = refusal.kind
    return data


def api_error(refusal: HostRefusal) -> ApiError:
    """Отказ операции модуля агента: `unavailable{via: "core", op, code, why, detail}` (и `path`, `kind`,
    когда служба хоста их назвала: `busy{why: job, kind}` доходит до клиента с видом задания)."""
    return ApiError("unavailable", {"via": "core", **host_part(refusal)})


def later(refusal: HostRefusal) -> bool:
    """Отказ временный — повтор имеет смысл: `busy` либо `unavailable{why: absent | connect |
    unsent}` (одно правило на все модули)."""
    return refusal.code == "busy" or (refusal.code == "unavailable" and refusal.why in _LATER)


def unsure(refusal: HostRefusal) -> bool:
    """Исход вызова не узнан: `timeout` либо `unavailable{why: io | closed}` — вызов ушёл, а ответ не пришёл,
    операция могла начаться. Такой отказ не «не удалось»: намерение не снимать, судить по факту ресурса."""
    return refusal.code == "timeout" or (refusal.code == "unavailable" and refusal.why in _UNSURE)


def unsettled(refusal: HostRefusal) -> bool:
    """Отказ — не итог работы: она не начата, временно (`later`), исход вызова не узнан (`unsure`) либо служба
    хоста не знает номера задания (`invalid{why: unknown}` от `job.wait` и чтения итога `*_result`: она
    перезапущена, реестр заданий — в памяти; работа могла дойти до конца или оборваться). Это не «удалось» и не
    «не удалось»: намерение владельца стоит до факта. Факт даёт чтение ресурса либо повтор — повторять можно
    только работу, которая сама приводит ресурс к цели, а второе её начало при идущем первом служба хоста
    отклоняет (`busy{why: job}`)."""
    lost = (refusal.code == "invalid" and refusal.why == "unknown"
            and (refusal.op == "job.wait" or refusal.op.endswith("_result")))
    return later(refusal) or unsure(refusal) or lost


# отказы транспорта: службы хоста на сокете нет или соединение с ней оборвалось — она пропала (перезапуск,
# падение), а не отказала живой (`internal`, `version`, `frame`, `parse`, `limit`, `scripts`, … — это сбой)
GONE: Final = _LATER | _UNSURE


def gone(r: HostRefusal) -> bool:
    """Служба хоста пропала, а не отказала: `unavailable` с причиной транспорта."""
    return r.code == "unavailable" and r.why in GONE


__all__ = ["GONE", "gone", "HostRefused", "api_error", "host_part", "job_kind", "later", "os_word", "refusal", "unsettled", "unsure"]
