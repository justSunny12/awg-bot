"""
tools/events.py — `awg-bot events [--last N] [--area X] [--pending]`: события этой
установки (сервера AWG или шлюза) — о чём служба говорила, кому и дошло ли.

  без флагов, --last N   последние N событий (по умолчанию 20), последнее внизу:
                         момент, имя события, адресат, исход доставки и первая
                         строка текста; ничего не отмечает
  --area X               только области X (gateway, backup, reservePair, …)
  --pending              уведомления администратору, которые ещё не подтвердил
                         ни бот, ни этот терминал, — целиком, по порядку.
                         Показанные в терминале считаются прочитанными: больше
                         не ждут, как доставленные ботом. Вывод не в терминал
                         (труба, расписание, вход без терминала) — показывает,
                         но не отмечает

Слова о событии — его шаблон, тот же, что у сообщения бота и письма (простым
текстом); событие без шаблона — строкой с его именем. Команда зовёт службу по
её сокету и сама базу не открывает. Коды: 0 — готово, 1 — отказ, 2 — не по
форме, 3 — служба не принимает команды.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Final, TextIO

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq.model import PAGE, Entry, Waiting
from awgbot.proto.errors import RemoteError
from awgbot.proto.events import AREAS
from tools._timeutil import timeutil
from awgbot.render.timeutil.fmt import fmt_dt_ui
from tools import agentcli

USAGE = "usage: awg-bot events [--last N] [--area <область>] [--pending]"
LAST: Final = 20
LAST_MAX: Final = 100_000
INDENT: Final = "   "

ROLE: Final = {"admin": "администратор", "peer_admin": "администратор второго сервера", "user": "пользователь",
               "holder": "держатель устройства"}
URGENCY: Final = {"critical": "срочное", "silent": "без звука"}
MAILED: Final = "ушло письмом"
NOT_SHOWN: Final = ("вывод не в терминал — уведомления не отмечены прочитанными; отметит их показ в терминале: "
                    "sudo awg-bot events --pending")


@dataclass(frozen=True)
class Want:
    last: int = LAST
    area: str = ""
    pending: bool = False


def parse(argv: list[str]) -> Want:
    """Флаги команды; не по форме — `ValueError` со словами."""
    last, area, pending, seen = str(LAST), "", False, set()
    i = 0
    while i < len(argv):
        flag, eq, val = argv[i].partition("=")
        if flag == "--pending" and not eq:
            pending = True
            i += 1
            continue
        if flag not in ("--last", "--area") or flag in seen:
            raise ValueError(USAGE)
        seen.add(flag)
        if not eq:
            if i + 1 >= len(argv):
                raise ValueError(f"{flag}: нет значения")
            i += 1
            val = argv[i]
        if flag == "--last":
            last = val
        else:
            area = val
        i += 1
    if pending and "--last" in seen:
        raise ValueError(USAGE)
    try:
        n = int(last)
    except ValueError:
        raise ValueError(f"--last: целое число, а не {last}") from None
    if not 1 <= n <= LAST_MAX:
        raise ValueError(f"--last: от 1 до {LAST_MAX}")
    if area and area not in AREAS:
        raise ValueError(f"--area — одна из: {', '.join(AREAS)}: {area}")
    return Want(last=n, area=area, pending=pending)


# ── строки ───────────────────────────────────────────────────────────────────

def when(at: str) -> str:
    """Момент в поясе показа установки: «05.11 14:05», год — только не текущий."""
    try:
        return fmt_dt_ui(timeutil.parse_iso(at), label=False)
    except ValueError:
        return at


def outcome(e: Entry) -> str:
    """Исход доставки словами."""
    if e.state == "acked":
        word = f"доставлено ({e.by})"
    elif e.state == "failed":
        word = f"не доставить ({e.by})" if e.by else "не доставить"
    elif e.state == "expired":
        word = "снято по сроку"
    elif e.state == "replaced":
        word = "вытеснено более поздним"
    else:
        word = "ждёт"
    return f"{word}, {MAILED}" if e.mailed else word


def _title(e: Entry) -> str:
    urgency = URGENCY.get(e.urgency)
    return f"{when(e.at)} {e.name}" + (f" ({urgency})" if urgency else "")


def _lines(text: str) -> list[str]:
    return [ln.rstrip() for ln in text.strip().splitlines()]


def line(e: Entry) -> str:
    """Строка `--last`: момент, имя, адресат, исход; под ней — первая строка текста."""
    head = f"{_title(e)} → {ROLE.get(e.role, e.role)}: {outcome(e)}"
    first = next(iter(_lines(e.text)), "")
    return head + (f"\n{INDENT}{first}" if first else "")


def last_text(rows: list[Entry], area: str) -> str:
    if not rows:
        return f"Событий в области {area} нет" if area else "Событий нет"
    return "\n".join(line(e) for e in rows)


def note(e: Entry) -> str:
    """Уведомление `--pending` целиком: момент и имя, за тире — первая строка, дальше — остальные."""
    first, *rest = _lines(e.text) or [""]
    head = _title(e) + (f" — {first}" if first else "")
    return "\n".join([head, *(f"{INDENT}{ln}" if ln else "" for ln in rest)])


def pending_text(w: Waiting, area: str, *, shown: bool) -> str:
    """Вывод `--pending`; `shown` — вывод в терминал (показ отмечает прочитанным)."""
    if not w.items:
        return f"Непрочитанных уведомлений в области {area} нет" if area else "Непрочитанных уведомлений нет"
    total = len(w.items) + w.more
    out = [f"Ждут прочтения: {total}", *(note(e) for e in w.items)]
    if w.more:
        tail = " — остальные покажет следующий запуск" if shown else ""
        out.append(f"Показаны первые {len(w.items)} из {total}{tail}")
    return "\n\n".join(out)


# ── запросы ──────────────────────────────────────────────────────────────────

def collect(q: eventq_api.Api, last: int, area: str) -> list[Entry]:
    """Последние `last` событий страницами вглубь; по порядку выпуска."""
    got: list[Entry] = []
    before = 0
    while len(got) < last:
        ask = min(PAGE, last - len(got))
        page = q.recent(ask, area, before)
        got = page + got
        if len(page) < ask or not page:
            break
        before = page[0].seq
    return got


def _tty(out: TextIO) -> bool:
    try:
        return bool(out.isatty())
    except (AttributeError, ValueError):
        return False


def _pending(q: eventq_api.Api, area: str, out: TextIO, host: str) -> int:
    w = q.pending(area)
    shown = _tty(out)
    try:
        print(pending_text(w, area, shown=shown), file=out, flush=True)
    except OSError as e:                                 # труба закрыта раньше конца — показа не было
        agentcli.say(f"вывод не дошёл ({e}) — уведомления не отмечены прочитанными")
        return agentcli.RC_REFUSED
    if not w.items:
        return agentcli.RC_OK
    if not shown:
        agentcli.say(NOT_SHOWN)
        return agentcli.RC_OK
    try:
        q.ack([e.seq for e in w.items])                  # ровно показанные: пришедшие за время показа ждут
    except RemoteError as e:
        agentcli.say(agentcli.refusal("notify.eventq.ack", e, host=host)
                     + " — уведомления показаны, но не отмечены прочитанными")
        return agentcli.RC_REFUSED
    return agentcli.RC_OK


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         out: TextIO | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print((__doc__ or "").strip())
        return agentcli.RC_OK
    try:
        want = parse(args)
    except ValueError as e:
        agentcli.say(str(e))
        return agentcli.RC_USAGE
    dest = out if out is not None else sys.stdout
    host = agentcli.where()
    op = "notify.eventq.pending" if want.pending else "notify.eventq.recent"
    try:
        q = agentcli.eventq(caller if caller is not None else agentcli.connect())
        if want.pending:
            return _pending(q, want.area, dest, host)
        print(last_text(collect(q, want.last, want.area), want.area), file=dest)
        return agentcli.RC_OK
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(agentcli.refusal(op, e, host=host))
        return agentcli.RC_REFUSED


if __name__ == "__main__":
    sys.exit(main())
