"""linkscripts.py — скрипты линков стороны сервера у core: линк слота до шлюза
(`routing-link-setup.sh`, операция `link.slot_run`) и линк пары резерва
(`reserve-pair-setup.sh`, операция `link.pair_run`).

Скрипты запускает core: режим — из его закрытого перечня, параметры —
окружением по перечню ключей скрипта и форме значений; окружение этого
процесса скрипту не достаётся. Здесь — перевод вызова и отказов словами:
сервисы получают прежние тексты («не уложился в N с», «не отработал: ОШИБКА:
…»), отказ самой службы хоста — общими словами (`corewords`), временный — с
«повтори позже». Что случилось, фасад узнаёт по кодам ответа (имя и причина
отказа, `how` итога), а не по словам вывода: слова — только человеку.
Гостевой экземпляр этих скриптов не зовёт — отказ до core.
"""
from __future__ import annotations

import re
from typing import Mapping

from awgbot.common import config, scriptout
from awgbot.infra import corewords

SLOT = "скрипт линка"
PAIR = "скрипт линка пары"
GUEST_REFUSED = "гостевой экземпляр линками сервера не управляет"
# ключи слота, которые читает обвязка шлюза, а не скрипт линка: приходят общим словарём окружения слота
_NOT_FOR_LINK = frozenset({"LAN_MODE", "LAN_SUBNETS", "RESOLVER"})
_KEEPALIVE = re.compile(r"[0-9]{1,5}(-[0-9]{1,5})?")


class LinkScriptError(RuntimeError):
    """Скрипт линка отказал, не уложился в срок или его не запустила служба
    хоста; текст — для человека и журнала. `later` — служба хоста занята или
    недоступна: ничего не исполнено, повтор имеет смысл."""
    later = False


def _refused(what: str, e) -> LinkScriptError:
    why = str(e.data.get("why") or "")
    text = corewords.refusal(what, e)
    if e.name == "invalid" and e.data.get("path"):
        text += f" — {e.data.get('path')}"
    err = LinkScriptError(text)
    if e.name == "busy" or (e.name == "unavailable" and why in ("absent", "connect", "unsent")):
        err = LinkScriptError(text + " — повтори позже")
        err.later = True
    return err


def _call(label: str, mode: str, call):
    """Вызов core и разбор итога: отказ службы, срок, отказ скрипта —
    `LinkScriptError`; удался — ответ core. Гостя отводят вызывающие, до обращения."""
    from awgbot.core.link.model import HOW_TIMEOUT
    from awgbot.core.link.run import SCRIPT_S
    from awgbot.proto.errors import RemoteError
    what = f"{label} ({mode})"
    try:
        got = call(mode[2:] if mode.startswith("--") else mode)
    except RemoteError as e:
        raise _refused(what, e) from None
    except ValueError as e:                               # режим или значение не прошли кодек договора
        raise LinkScriptError(f"{what}: {e}") from None
    if got.ok:
        return got
    if got.how == HOW_TIMEOUT:
        # срок скрипту отмеряет служба хоста — его же и называем человеку
        raise LinkScriptError(f"{what} не уложился в {int(SCRIPT_S)} с")
    # причину скрипт пишет строкой «ОШИБКА: …»; нет её — хвост вывода (в нём и сбои команд)
    raise LinkScriptError(f"{what} не отработал: " + (scriptout.error_line(got.out) or got.out.strip())[-200:])


def slot(mode: str, env: Mapping[str, str] | None = None) -> None:
    """Режим скрипта линка слота (`--rekey-stage`, `--join-stage`, …) у core.
    Пустые значения не идут (для скрипта пусто и «нет» — одно), ключи обвязки
    шлюза из общего словаря слота — тоже. Keepalive не по форме не идёт:
    скрипт такой и сам заменял умолчанием, а служба хоста отказала бы всему
    прогону."""
    from awgbot.core.link.model import SlotEnvLine
    from awgbot.infra import coreclient
    if config.GUEST:
        raise LinkScriptError(f"{SLOT} ({mode}): {GUEST_REFUSED}")
    lines = tuple(SlotEnvLine(str(k), str(v)) for k, v in (env or {}).items()
                  if v and k not in _NOT_FOR_LINK and (k != "LINK_KEEPALIVE" or _KEEPALIVE.fullmatch(str(v))))
    _call(SLOT, mode, lambda m: coreclient.link().slot_run(m, lines))


def pair(mode: str, env: Mapping[str, str] | None = None) -> dict:
    """Режим скрипта линка пары у core; ответ — значения, которые режим создал
    для второй стороны (`--stage`, `--rekey-stage`: ключи, PSK, обфускация),
    словарём; у прочих режимов — пусто."""
    from awgbot.core.link.model import EnvLine
    from awgbot.infra import coreclient
    if config.GUEST:
        raise LinkScriptError(f"{PAIR} ({mode}): {GUEST_REFUSED}")
    lines = tuple(EnvLine(str(k), str(v)) for k, v in (env or {}).items() if v)
    got = _call(PAIR, mode, lambda m: coreclient.link().pair_run(m, lines))
    return {ln.key: ln.value for ln in got.values}
