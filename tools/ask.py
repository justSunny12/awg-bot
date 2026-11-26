"""
tools/ask.py — `awg-bot ask [accept <раздел> | keep <раздел>]` на шлюзе: вопросы
канала конфигурации.

Сервер AWG ведёт шлюз документом конфигурации, но то, что на шлюзе стоит своё и
отличается от присланного (ключи линка, конфиг аплинка, администраторы шлюза,
почта, настройки шлюза из резервной копии), молча не меняет: решает человек на
шлюзе — администратор в чате бота шлюза или root здесь. Кто ответил первым, тот
и решил.

  без аргументов    висящие вопросы: что отличается и как ответить
  accept <раздел>   принять присланное сервером — с подтверждением: набрать имя
                    этого шлюза; подтвердить можно только в терминале
  keep <раздел>     оставить своё — то же значение сервер больше не предложит

Ответ относится к тому значению, которое команда показала: вопрос уже решён или
сервер с тех пор прислал другое — ничего не меняется. Коды: 0 — готово, 1 —
отказ, 2 — не по форме, 3 — служба не принимает команды, 4 — вопрос уже решён.
"""
from __future__ import annotations

import sys
from typing import Final, TextIO, get_args

from awgbot.agent.gw.model import Answer, Binding, Question, Section
from awgbot.proto.errors import RemoteError
from tools import agentcli

USAGE = "usage: awg-bot ask [accept <раздел> | keep <раздел>]"
RC_STALE: Final = 4                              # вопрос уже решён или сервер прислал другое значение
SECTIONS: Final[tuple[str, ...]] = get_args(Section)
HOST: Final = "шлюза"                            # чей терминал — в отказах агента

_NAME = {"link": "Ключи линка", "uplink": "Конфиг аплинка", "admin": "Администраторы шлюза", "mail": "Почта",
         "keep": "Настройки шлюза из резервной копии", "keep_dev": "Настройки прежнего устройства",
         "keep_same": "Настройки этого шлюза на сервере AWG"}
_ACCEPT_WORD = {"keep": "вернуть из копии", "keep_dev": "перенести", "keep_same": "применить с сервера"}
_KEEP_WORD = {"link": "оставить прежние", "uplink": "оставить свой", "admin": "оставить как есть",
              "mail": "оставить свою", "keep": "оставить текущие", "keep_dev": "оставить по умолчанию",
              "keep_same": "оставить текущие"}
_ACCEPTED = {"link": "линк переключится по команде сервера AWG", "uplink": "конфиг аплинка применён",
             "admin": "аккаунты администратора шлюза заменены", "mail": "почта с сервера AWG сохранена на шлюзе"}
_MAIL_PART = {"box": "ящик", "servers": "серверы"}
_CHECK = "сверь с карточкой шлюза в боте сервера AWG"


# ── вопрос словами ───────────────────────────────────────────────────────────

def _date(iso: str | None) -> str:
    from tools._timeutil import timeutil
    return timeutil.iso_date_ui(iso or "", "?")


def _accounts(items: tuple[Binding, ...]) -> str:
    return ", ".join(f"Telegram {b.subject}" + (f" (@{b.handle})" if b.handle else "") for b in items)


def describe(q: Question) -> list[str]:
    """Что отличается — строками, без значений секретов: отпечатки, номера аккаунтов, группы настроек."""
    if q.section == "link":
        price = ("Линк переключится — РФ-доступ у всех прервётся на секунды; не поднимется за 90 с — вернутся "
                 "прежние ключи" if q.carries else "Линк переключится; не поднимется за 90 с — вернутся прежние ключи")
        return [f"Ключи линка: сервер AWG предлагает новые, отпечаток {q.key_print or '—'} — {_CHECK}", price]
    if q.section == "uplink":
        device = f"{q.device}…" if q.device else "—"
        return [f"Конфиг аплинка: на шлюзе свой, сервер AWG прислал другой — ключ устройства {device}, "
                f"отпечаток {q.key_print or '—'} ({_CHECK})",
                "Аплинк переподнимется; не поднимется за 60 с — вернётся прежний"]
    if q.section == "admin":
        lines = ["Администраторы шлюза: сервер AWG предлагает сменить аккаунты Telegram администратора шлюза"]
        if q.adds:
            lines.append(f"добавятся: {_accounts(q.adds)}")
        if q.drops:
            lines.append(f"уберутся: {_accounts(q.drops)}")
        lines.append("Принятые аккаунты получат управление шлюзом в чате его бота; доступ root на шлюзе остаётся")
        return lines
    if q.section == "mail":
        parts = ", ".join(_MAIL_PART.get(p, p) for p in q.mail) or "ящик"
        return [f"Почта: на шлюзе свой ящик, сервер AWG прислал другую почту — различаются: {parts}"]
    what = ", ".join(q.keep_groups) or "настройки бота шлюза"
    if q.section == "keep_same":
        return [f"Настройки этого шлюза на сервере AWG от {_date(q.keep_at)} отличаются от текущих: {what}"]
    if q.section == "keep_dev":
        return ["Настройки прежнего устройства: у сервера AWG есть настройки устройства, которое стояло в этом "
                f"слоте до замены (на {_date(q.keep_at)}): {what}"]
    if q.keep_other:
        return [f"Настройки шлюза из резервной копии: сервер AWG восстановлен из копии от {_date(q.keep_from)} — "
                f"тогда в этом слоте было другое устройство, и настройки у него другие: {what}"]
    return [f"Настройки шлюза из резервной копии: сервер AWG восстановлен из копии от {_date(q.keep_from)}, "
            f"настройки этого шлюза в ней другие: {what}"]


def how(section: str) -> str:
    return (f"{_ACCEPT_WORD.get(section, 'принять')} — sudo awg-bot ask accept {section}, "
            f"{_KEEP_WORD[section]} — sudo awg-bot ask keep {section}")


def listing(questions: list[Question]) -> str:
    if not questions:
        return "Вопросов нет"
    blocks = []
    for n, q in enumerate(questions, 1):
        head, *rest = describe(q)
        blocks.append("\n".join([f"{n}. {head}", *(f"   {ln}" for ln in rest), f"   {how(q.section)}"]))
    return "\n\n".join(blocks)


# ── ответ ────────────────────────────────────────────────────────────────────

def parse(argv: list[str]) -> tuple[bool, str] | None:
    """(принять ли, раздел) для ответа; пусто — `None` (список); не по форме — `ValueError`."""
    if not argv:
        return None
    if len(argv) != 2 or argv[0] not in ("accept", "keep"):
        raise ValueError(USAGE)
    if argv[1] not in SECTIONS:
        raise ValueError(f"раздел — один из: {', '.join(SECTIONS)}: {argv[1]}")
    return argv[0] == "accept", argv[1]


def _confirmed(stdin: TextIO | None) -> bool:
    """Согласие на присланное сервером — набранным именем шлюза; без терминала — отказ."""
    host = agentcli.hostname()
    got = agentcli.typed(f"Для подтверждения набери имя этого шлюза ({host}):", stdin)
    if got != host:
        agentcli.say("имя не совпало — ничего не изменено")
        return False
    return True


def outcome(got: Answer) -> tuple[int, str]:
    """Код и строка итога ответа."""
    if got.state == "stale":
        return RC_STALE, "Этот вопрос уже решён — ничего не изменено. Что ждёт ответа сейчас: sudo awg-bot ask"
    if got.state == "busy":
        return agentcli.RC_REFUSED, "обвязка шлюза сейчас применяется — ничего не изменено, повтори через минуту"
    if got.state == "failed":
        return agentcli.RC_REFUSED, f"⚠️ не вышло: {got.why or 'причина не названа'}"
    if not got.accepted:
        return agentcli.RC_OK, "Оставлено как есть"
    if got.why:
        what = "Почта с сервера AWG принята" if got.section == "mail" else "Принято"
        return agentcli.RC_OK, f"⚠️ {what}, но не работает: {got.why}"
    return agentcli.RC_OK, f"Принято — {_ACCEPTED.get(got.section, 'настройки применены')}"


def _answer(link: agentcli.Keyed, accept: bool, section: str, stdin: TextIO | None) -> int:
    gw = agentcli.gw(link)
    try:
        pending = gw.questions()
    except RemoteError as e:
        agentcli.say(agentcli.refusal("gw.questions", e, host=HOST))
        return agentcli.RC_REFUSED
    q = next((x for x in pending if x.section == section), None)
    if q is None:
        agentcli.say(f"Вопроса «{_NAME[section]}» сейчас нет — что ждёт ответа: sudo awg-bot ask")
        return RC_STALE
    print("\n".join(describe(q)))
    if accept and not _confirmed(stdin):
        return agentcli.RC_REFUSED
    rc, text = outcome(gw.answer(q.section, q.server_print, accept))
    if rc == agentcli.RC_OK:
        print(text)
    else:
        agentcli.say(text)
    return rc


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         stdin: TextIO | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    try:
        want = parse(args)
    except ValueError as e:
        agentcli.say(str(e))
        return agentcli.RC_USAGE
    if want is not None and want[0] and not agentcli.terminal(stdin):
        # согласие — человеком: труба и сценарий его не дают; агент не зовётся вовсе
        agentcli.say("подтверждение возможно только в терминале — запусти команду в SSH-сессии. Ничего не изменено")
        return agentcli.RC_REFUSED
    op = "gw.questions" if want is None else "gw.answer"
    try:
        link = caller if caller is not None else agentcli.connect()
        if want is None:
            print(listing(agentcli.gw(link).questions()))
            return agentcli.RC_OK
        return _answer(link, want[0], want[1], stdin)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(agentcli.refusal(op, e, host=HOST))
        return agentcli.RC_REFUSED


if __name__ == "__main__":
    sys.exit(main())
