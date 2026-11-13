"""backups.py — слова отказов модуля резервных копий: восстановление отложенной копии из чата, осмотр
присланного файла, письмо с копией кнопкой.

Те же, что говорил прежний слой, когда отказ проходил через его обёртку: замок установки занят,
пользователи пары на втором сервере (или его пользователи — здесь), ждём правки журнала пары,
выпуск копии не получить — словами плана выпуска, служба хоста запуск не приняла — её ответ как
есть. Кнопка «♻️ Восстановить» подставляет их в «⚠️ Восстановление не запущено: …», как прежде.

Осмотр файла из чата — слова тела осмотра, правила приёма копии и шага схемы копии 4.x (причина —
словами ядра из данных отказа); вопрос подставляет их в «⚠️ Файл не принят: …». Письмо с копией не
ушло — слова почты как есть.

«Уже восстанавливаю» и «файла уже нет» кнопка узнаёт до подготовки отдельным чтением и говорит
всплывашкой; здесь их нет.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.refusals.migration import AWAY, HOSTING
from awgbot.common import compat
from awgbot.render.words import ver

# как `refusals.Entry`: строка или слова от данных отказа (реестр импортирует этот файл сам)
Entry = Union[str, Callable[[Mapping[str, object]], str]]

INSTALL_BUSY: Final = "сейчас идёт обновление, фиксация или откат — нажми «♻️ Восстановить» через несколько минут"
WHAT: Final = "восстановление"                 # действие в отказе ожидания журнала — то же слово, что у сторожа терминала
TAIL: Final = ("Изменения, сделанные здесь перед переездом на «{name}», ещё переносятся туда — {what} станет "
               "возможным после завершения")
JOURNAL: Final = ("Жду журнал изменений после потери связи от «{name}» — {what} станет возможным после его получения "
                  "(либо отмени ожидание)")


def _peer(data: Mapping[str, object]) -> str:
    return str(data.get("peer") or "")


def _away(data: Mapping[str, object]) -> str:
    return AWAY.format(name=_peer(data))


def _hosting(data: Mapping[str, object]) -> str:
    return HOSTING.format(name=_peer(data))


def _waiting(data: Mapping[str, object]) -> str:
    """Мои правки ещё переносятся ко второму серверу — или жду его журнал после потери связи."""
    return (TAIL if data.get("wait") == "tail" else JOURNAL).format(name=_peer(data), what=WHAT)


def _v(data: Mapping[str, object]) -> str:
    return ver(data.get("version") or "")


def _not_release(data: Mapping[str, object]) -> str:
    return f"резервная копия снята на сборке не из выпуска ({_v(data)}) — восстановить её можно только на той же версии"


def _no_release(data: Mapping[str, object]) -> str:
    v = _v(data)
    return f"выпуска {v} на GitHub нет — восстановить эту резервную копию можно только на {v}, поставив её вручную"


def _other_digest(data: Mapping[str, object]) -> str:
    return (f"выпуск {_v(data)} на GitHub не совпадает с тем, на котором снята резервная копия (sha256 другой) — "
            "переходить на него не буду")


def _github_down(data: Mapping[str, object]) -> str:
    return f"не удалось проверить выпуск {_v(data)} на GitHub — попробуй позже"


def _fetch_failed(data: Mapping[str, object]) -> str:
    return f"выпуск {_v(data)} с GitHub не скачался — попробуй позже"


def _meta_bad(data: Mapping[str, object]) -> str:
    return f"метаданные выпуска {_v(data)} на GitHub не прочитаны — переходить на него не буду"


def _up_requires(data: Mapping[str, object]) -> str:
    req = ver(data.get("requires") or "")
    return (f"выпуск {_v(data)} ставится только с {req} и новее — сначала обнови сервер AWG до "
            f"{req} кнопкой «⬆️ Обновить», затем восстанови резервную копию")


def _other_generation(data: Mapping[str, object]) -> str:
    gen, here = int(str(data.get("generation") or 0)), int(str(data.get("here") or 0))
    return (f"выпуск {_v(data)} несёт AmneziaWG поколения {gen}, на сервере AWG — поколения {here}: "
            "восстановление с переходом между поколениями не ведётся")


def _launch(data: Mapping[str, object]) -> str:
    """Служба хоста запуск не приняла: её ответ как есть (ничего не запущено)."""
    return str(data.get("detail") or "")


_PREPARE: Final[Mapping[str, Entry]] = {
    "install_busy": INSTALL_BUSY,
    "reserve_away": _away,
    "reserve_hosting": _hosting,
    "reserve_waiting": _waiting,
    "not_release": _not_release,
    "no_release": _no_release,
    "other_digest": _other_digest,
    "github_down": _github_down,
    "fetch_failed": _fetch_failed,
    "meta_bad": _meta_bad,
    "up_requires": _up_requires,
    "other_generation": _other_generation,
}

# ── осмотр присланного файла ─────────────────────────────────────────────────

TERMINAL: Final = "sudo awg-bot restore <файл>"
OPEN: Final = "резервная копия не зашифрована — восстанавливаются только шифрованные резервные копии (.tgz.enc)"
NOT_BACKUP: Final = "не похоже на резервную копию сервера AWG"
RANDOM_KEY: Final = ("это резервная копия прежних версий (шлюза или сервера), зашифрованная случайным ключом, — "
                     "восстановиться из неё не получится")
NO_PHRASE: Final = ("резервная копия зашифрована, а ключевая фраза здесь не задана — задай её в «🔐 Шифрование» "
                    "и пришли файл снова")
WRONG_PHRASE: Final = ("не удалось расшифровать — ключевая фраза не подходит: резервную копию, снятую "
                       f"с прежней фразой, восстанови в терминале сервера: {TERMINAL}")
UNREADABLE: Final = "база в резервной копии не читается"
GW_COPY: Final = ("это резервная копия шлюза прежних версий — шлюзы теперь восстанавливаются из резервной копии "
                  "сервера AWG")
COPY_GENERATION: Final = "резервная копия снята на другом поколении AmneziaWG — восстановление из него невозможно"
OTHER_ADMIN: Final = f"резервная копия другого администратора — из чата её не восстановить; на сервере: {TERMINAL}"
BUILD_COPY: Final = "резервная копия снята промежуточной сборкой — восстановить её можно только на той же сборке"


def _version(data: Mapping[str, object]) -> str:
    return str(data.get("version") or "")


def _too_old(data: Mapping[str, object]) -> str:
    """Копия ниже линии — та линия, по которой отказано: граница копий 4.x (`floor`) или линия совместимости."""
    ver_, line = _version(data), str(data.get("floor") or "") or compat.COMPAT_FLOOR
    if not ver_:
        return f"резервная копия снята версией до {line} — восстановиться из неё не получится"
    return f"резервная копия снята версией {ver_} — резервные копии версий до {line} не применяются"


def _schema_newer(data: Mapping[str, object]) -> str:
    v = _version(data)
    if v:
        return f"резервная копия снята версией {v}: её база новее, чем у этой версии, — сначала обнови сервер до {v}"
    return "резервная копия снята более новой версией: её база новее, чем у этой версии, — сначала обнови сервер"


def _schema_older(data: Mapping[str, object]) -> str:
    v = _version(data)
    if v:
        return (f"резервная копия снята версией {v}: её база старше, чем у этой версии, — восстановить её можно "
                f"только на версии {v}")
    return ("резервная копия снята более старой версией: её база старше, чем у этой версии, — восстановить её "
            "здесь не получится")


def _step_failed(data: Mapping[str, object]) -> str:
    """База копии 4.x не перевелась шагом схемы: причина словами ядра, нет слов — её код."""
    return f"базу резервной копии не перевести на эту версию: {data.get('detail') or data.get('cause') or ''}"


def _detail(data: Mapping[str, object]) -> str:
    return str(data.get("detail") or "")


_INSPECT: Final[Mapping[str, Entry]] = {
    "open": OPEN,
    "not_backup": NOT_BACKUP,
    "random_key": RANDOM_KEY,
    "no_phrase": NO_PHRASE,
    "wrong_phrase": WRONG_PHRASE,
    "db_unreadable": UNREADABLE,
    "gw_copy": GW_COPY,
    "too_old": _too_old,
    "copy_generation": COPY_GENERATION,
    "other_admin": OTHER_ADMIN,
    "build_copy": BUILD_COPY,
    "schema_newer": _schema_newer,
    "schema_older": _schema_older,
    "step_failed": _step_failed,
    **{why: entry for why, entry in _PREPARE.items() if why != "install_busy"},
}

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    **{("backups.restore_prepare", why): entry for why, entry in _PREPARE.items()},
    ("backups.restore_start", "launch"): _launch,
    **{("backups.inspect", why): entry for why, entry in _INSPECT.items()},
    ("backups.mail", "mail"): _detail,
}

__all__ = ["BUILD_COPY", "COPY_GENERATION", "GW_COPY", "INSTALL_BUSY", "JOURNAL", "NOT_BACKUP", "NO_PHRASE", "OPEN",
           "OTHER_ADMIN", "RANDOM_KEY", "TAIL", "TERMINAL", "UNREADABLE", "WHAT", "WORDS", "WRONG_PHRASE"]
