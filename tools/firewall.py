"""
tools/firewall.py — `awg-bot firewall …`: аварийные команды фильтра входа по SSH.

  status        фильтр входа, список, идущая проверка входа, таблица на хосте
  confirm       подтвердить идущую проверку входа: настройки записываются,
                таблица становится принятой
  rollback      откатить идущую проверку входа сейчас
  off           снять фильтр: вход по SSH откроется со всех адресов
  setup --allow "<адреса>" [--yes] [--rollback-seconds N]
                шаг установки: включить фильтр с этим списком проверкой входа
                (без --yes — с подтверждением в терминале)

Список адресов, прочие порты и включение без проверки — в боте. Проверка входа —
страховка от самозапирания: таблица с фильтром ставится только в ядро и только
на срок (срок держит служба хоста), настройки до подтверждения не меняются. Вход
новым подключением прошёл — `confirm`; не прошёл или подтверждения не было — по
сроку возвращается прежнее. Пока проверка идёт, в чате администратора висит её
сообщение с кнопками «Подтвердить» и «Откатить сейчас»: кто первым подтвердил
или откатил — того итог.
"""
from __future__ import annotations

# Команда ходит к модулю файервола агента по его сокету (`tools/agentcli.py`) от имени терминала: базу и
# настройки не открывает, таблицу не ставит, в Telegram не пишет — сообщения о проверке входа шлёт процесс
# службы. Всё, что команда печатает и на чём решает, — из ответов агента. Номер пробы, которую подтверждают и
# откатывают, — из её состояния у агента: чужая кнопка или номер прошлой пробы идущую не трогают.

import contextlib
import getpass
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Final, Iterator, Mapping, TextIO, cast

from awgbot.agent.firewall import api as fw_api
from awgbot.agent.firewall.model import (ENTRY, NOT_ACCEPTED, TRIAL_DEFAULT, TRIAL_GONE, TRIAL_RUNNING, TRY_MAX,
                                         TRY_MIN, Plan, Trial, TrialEnd)
from awgbot.common.nets import classify
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller, Result
from awgbot.render.units import plural_ru
from tools import agentcli

USAGE: Final = ("usage: awg-bot firewall status | confirm | rollback | off\n"
                "       awg-bot firewall setup --allow \"<адреса>\" [--yes] [--rollback-seconds N]")
# с — сколько ждать агента перед проверкой входа: установщик зовёт команду сразу после запуска службы.
# Срок — не меньше наихудшего старта до сокета. Служба поднимает сокет, как только открыта база, собраны
# сервисы и агент и у терминала есть роль, — до первого запроса к Bot API: запросов к Telegram до сокета
# ноль, и от Telegram срок не зависит. Расчёт: открытие базы, шаги схемы, сборка и отпечаток поставки на
# слабом хосте — до 60 с (прежний срок ожидания целиком); запас — два запроса к Bot API по наихудшему
# сроку, если какой-то шаг старта окажется раньше сокета: две неудачные попытки соединения по 5 с с паузой
# 0,5 с и сам запрос 10 с — 21 с на запрос. 60 + 2 × 21 = 102 — с запасом 120
READY_WAIT: Final = 120
PAUSE: Final = 1.0
RECENT: Final = 3600     # с: `confirm` в этот срок после конца неподтверждённой проверки — о ней, а не «просто так»
CONFIRMED, ROLLED, EXPIRED, CUT = "confirmed", "rolled", "expired", "cut"
_YES: Final = frozenset({"y", "yes", "д", "да"})
_IN_BOT: Final = "в боте: ⚙️ Настройки → 🛡 SSH-доступ → «Фильтр снаружи»"
_BUSY: Final = ("проверка входа уже идёт: awg-bot firewall confirm — подтвердить, "
                "awg-bot firewall rollback — откатить")


def who() -> str:
    """Кто действует из терминала (начал проверку входа, откатил её, выключил фильтр) — для слов итога:
    под sudo — тот, кто вошёл, а не root."""
    return (os.environ.get("SUDO_USER") or getpass.getuser())[:32]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── связь с агентом ─────────────────────────────────────────────────────────

class _Named:
    """Вызывающая сторона, которая помнит последнюю операцию — её имя стоит в словах отказа."""

    def __init__(self, inner: Caller, link: "Link") -> None:
        self._inner = inner
        self._link = link

    @property
    def via(self) -> str:
        return self._inner.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, **kw: Any) -> Result:
        self._link.op = method
        return self._inner.call(method, params, **kw)


class Link:
    """Связь команды с агентом. Соединение — при первом вызове; `ready` ещё и ждёт агента, если он не слушает.
    `op` — последняя позванная операция."""

    def __init__(self, caller: agentcli.Keyed | None = None, *,
                 connect: Callable[[], agentcli.Keyed] | None = None, wait: float | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._caller = caller
        self._connect = connect if connect is not None else agentcli.connect
        self._wait = READY_WAIT if wait is None else wait
        self._sleep = sleep
        self._api: fw_api.Api | None = None
        self._keyed: agentcli.Keyed | None = None
        self.op = "firewall"

    def fw(self) -> fw_api.Api:
        """Договор модуля файервола у агента. Агент не принимает команды — `Absent`."""
        if self._api is None:
            caller = self._caller if self._caller is not None else self._connect()
            self._keyed = caller
            self._api = cast(fw_api.Api, remote(cast("type[Any]", fw_api.Api), "firewall", _Named(caller, self),
                                                actor=lambda: agentcli.ACTOR))
        return self._api

    @contextlib.contextmanager
    def impatient(self) -> Iterator[None]:
        """Вызовы внутри — без повтора после срока ответа (`Keyed.impatient`)."""
        keyed = self._keyed
        if keyed is None:
            yield
            return
        with keyed.impatient():
            yield

    def ready(self) -> fw_api.Api:
        """То же, дождавшись агента (не дольше `READY_WAIT`): служба могла стартовать только что. Готовность —
        ответ на чтение идущей проверки."""
        deadline = time.monotonic() + self._wait
        said = False
        while True:
            try:
                api = self.fw()
                api.trial()
                return api
            except agentcli.Absent as e:
                self._api = None
                if e.sent or time.monotonic() >= deadline:
                    raise
                if not said:
                    print(f"жду запуска службы {agentcli.SERVICE}…")
                    said = True
                self._sleep(PAUSE)


@dataclass(frozen=True)
class _Run:
    link: Link
    stdin: TextIO | None
    now: Callable[[], datetime]


# ── слова ───────────────────────────────────────────────────────────────────

def span(seconds: int) -> str:
    """Срок словами в винительном падеже: «3 минуты»; не целое число минут — секундами («90 секунд»)."""
    s = max(1, int(seconds))
    if s % 60:
        return f"{s} {plural_ru(s, 'секунду', 'секунды', 'секунд')}"
    n = s // 60
    return f"{n} {plural_ru(n, 'минуту', 'минуты', 'минут')}"


# операция службы хоста → что не вышло
_WHAT: Final = {
    "host_put": "таблица файервола",
    "host_try": "пробная таблица файервола",
    "host_try_end": "снятие пробы файервола",
    "host_state": "состояние файервола",
    "host_set": "набор устройств администратора",
}
# вид и причина отказа службы хоста → почему; имена её кодов до человека не доходят
_WHY: Final = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}
_FACTS: Final = "facts"          # операция в отказе: таблица не собралась по фактам хоста (слова — в detail)


def core_words(op: str, code: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста словами: что не вышло (по её операции) и почему; `detail` — её слова."""
    what = _WHAT.get(op.removeprefix("fw."), _WHAT["host_put"])
    said = _WHY.get((code, why or None)) or _WHY.get((code, None))
    text = f"{what}: {said}" if said else f"{what}: служба хоста отказала ({code}{', ' + why if why else ''})"
    return text + (f" — {detail}" if detail else "")


def _s(data: Mapping[str, Any], key: str) -> str:
    return str(data.get(key) or "")


def words(e: RemoteError, op: str) -> str:
    """Отказ агента на операцию `op` словами: служба хоста не ответила или не приняла таблицу — что не вышло и
    почему; запись списка не по форме — какая; прочее — код и причина, как пришли."""
    d = e.data
    if e.name == "unavailable" and d.get("via") == "core" and d.get("op") == _FACTS:
        return _s(d, "detail")
    if e.name == "unavailable" and d.get("via") == "core":
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == NOT_ACCEPTED:
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "host_why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == ENTRY:
        return f"запись «{_s(d, 'entry')}» — не адрес, не сеть и не имя хоста"
    return agentcli.refusal(op, e, host=agentcli.where())


def _refused(e: RemoteError, why: str) -> bool:
    return e.name == "failed" and e.data.get("why") == why


def _off_hung() -> str:
    """Выключение: служба приняла запрос и не ответила в срок — повторять бесполезно, человеку — что проверить."""
    return (f"служба {agentcli.SERVICE} приняла команду и не ответила в срок — снят ли фильтр, неизвестно. "
            f"Проверь: awg-bot firewall status; служба: systemctl status {agentcli.SERVICE}")


def _left(until: str, now: datetime) -> int:
    return max(0, int((datetime.fromisoformat(until) - now).total_seconds()))


def _started(trial: Trial) -> None:
    print(f"\n⏱ Проверка входа: {span(trial.seconds)}. Проверь вход НОВЫМ подключением.")
    print("   Проходит — подтверди:  awg-bot firewall confirm")
    print("   Откатить сейчас:      awg-bot firewall rollback")
    print("   Если бот уже отвечает — то же кнопками под сообщением о проверке в чате.")
    print("Не подтвердишь — по сроку вернётся прежнее; в настройках до подтверждения ничего не меняется.")


def _plan(plan: Plan) -> None:
    r = plan.resolved
    outside = ", ".join([*r.allow4, *r.allow6])
    print("Встанет на проверку входа:")
    print(f"  порт SSH          : {plan.ssh_port}")
    print(f"  вход снаружи      : {'со всех адресов (адресов в списке нет)' if r.open_to_all else outside}")
    if r.unresolved:
        print(f"  [!] не разрешаются: {', '.join(r.unresolved)} — в таблицу не попадут")
    print(f"  из туннеля        : устройства администратора — {', '.join(plan.admins) or '—'}")
    if plan.udp_ports:
        print(f"  порты AWG (udp)   : {', '.join(map(str, plan.udp_ports))}")
    else:
        print("  [!] порт AWG не найден ни в одном интерфейсе — входящий порт AWG НЕ будет открыт, "
              "пользователи не подключатся")


# ── команды ──────────────────────────────────────────────────────────────────

def _status(_args: list[str], run: _Run) -> int:
    fw = run.link.fw()
    f = fw.filter()
    t = fw.trial()
    print(f"фильтр входа     : {'включён' if f.enabled else 'выключен — вход по SSH снаружи открыт со всех адресов'}")
    print(f"список входа     : {', '.join(f.allow) or '—'}")
    print(f"порт SSH         : {f.ssh_port}")
    if t is None:
        print("проверка входа   : нет")
    elif left := _left(t.until, run.now()):
        print(f"проверка входа   : идёт, осталось {span(left)} — подтвердить: awg-bot firewall confirm, "
              "откатить: awg-bot firewall rollback")
    else:
        print("проверка входа   : срок вышел — возвращается прежнее")
    try:
        tab = fw.table()
        line = ("нет" if not tab.present else "стоит пробная (идёт проверка входа)" if tab.trial_left else
                "стоит" if tab.current else "стоит, но расходится с настройками — служба поставит должную сама")
    except RemoteError as e:
        line = f"не узнать — {words(e, run.link.op)}"
    print(f"таблица на хосте : {line}")
    ufw = fw.rivals().ufw
    print(f"ufw              : {'не узнать' if ufw is None else 'активен — второй владелец правил' if ufw else 'нет'}")
    return agentcli.RC_OK


def _nothing_to_confirm(run: _Run) -> int:
    fw = run.link.fw()
    print("проверки входа нет — подтверждать нечего")
    done = fw.last()
    if done is not None and done.outcome != CONFIRMED \
            and (run.now() - datetime.fromisoformat(done.until)).total_seconds() < RECENT:
        # проверка кончилась только что (срок, другое действие, откат) — человек подтверждает её
        agentcli.say("последняя проверка входа не подтверждена — изменения НЕ применены (итог — в чате бота)")
        return agentcli.RC_REFUSED
    if not fw.filter().enabled:
        agentcli.say(f"фильтр входа не включён — включить {_IN_BOT}")
        return agentcli.RC_REFUSED
    return agentcli.RC_OK


_NOT_CONFIRMED: Final = {
    EXPIRED: "срок проверки входа вышел — изменения НЕ применены, возвращено прежнее",
    CUT: ("проверку входа прервало другое действие (сменилась таблица файервола или список адресов) — "
          "изменения НЕ применены"),
    ROLLED: "проверку входа уже откатили — изменения НЕ применены",
}


def _confirm(_args: list[str], run: _Run) -> int:
    fw = run.link.fw()
    t = fw.trial()
    if t is None:
        return _nothing_to_confirm(run)
    try:
        outcome = str(fw.confirm(t.id).outcome)
    except RemoteError as e:
        if not _refused(e, TRIAL_GONE):
            raise
        outcome = str(e.data.get("outcome") or "")
    if outcome != CONFIRMED:
        agentcli.say(_NOT_CONFIRMED.get(outcome, _NOT_CONFIRMED[CUT]))
        return agentcli.RC_REFUSED
    print("✓ вход подтверждён: настройки записаны, фильтр включён насовсем")
    if fw.rivals().ufw:
        print("[i] ufw активен — второй владелец правил; таблица awg_bot_guard держит всё сама, выключить: ufw disable")
    return agentcli.RC_OK


_ROLLED: Final = {
    ROLLED: "откат: проверка входа снята, возвращено прежнее; в настройках ничего не менялось",
    EXPIRED: "срок проверки входа уже вышел — прежнее возвращено и без отката",
    CUT: "проверку входа уже прервала другая смена таблицы файервола — откатывать нечего",
    CONFIRMED: "проверку входа уже подтвердили — откатывать нечего; снять фильтр: awg-bot firewall off",
}


def _rollback(_args: list[str], run: _Run) -> int:
    fw = run.link.fw()
    t = fw.trial()
    end: TrialEnd | None = None
    if t is not None:
        try:
            end = fw.rollback(t.id, who())
        except RemoteError as e:
            if not _refused(e, TRIAL_GONE):
                raise
    if end is None:
        print("проверки входа нет — откатывать нечего")
    else:
        print(_ROLLED.get(str(end.outcome), _ROLLED[CUT]))
    return agentcli.RC_OK


def _off(_args: list[str], run: _Run) -> int:
    """Снять фильтр. Агент принял запрос и не ответил в срок — одна попытка, без повторов: исход неизвестен, и
    человеку сразу говорится, что проверить."""
    fw = run.link.fw()
    try:
        with run.link.impatient():
            off = fw.disable(who())
    except RemoteError as e:
        if e.name != "timeout":
            raise
        agentcli.say(_off_hung())
        return agentcli.RC_REFUSED
    if off.trial is not None:                        # шла проверка входа — она снята вместе с фильтром
        print("проверка входа снята")
    print("  фильтр снят, выход пользователей в интернет (NAT) оставлен" if off.applied else
          "  таблица без фильтра ещё не встала — служба поставит её сама")
    print("Фильтр выключен — вход по SSH открыт со всех адресов (доступ не потерян).")
    print("Старые слои (ufw и т.п.) не возвращаются сами.")
    return agentcli.RC_OK


def _flag(args: list[str], name: str) -> str | None:
    """Значение флага `--name X` или None. Пустая строка — флаг без значения."""
    for i, a in enumerate(args):
        if a == name:
            return args[i + 1] if i + 1 < len(args) else ""
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def _entries(raw: str) -> list[str]:
    out: list[str] = []
    for tok in raw.replace(",", " ").split():
        _kind, val = classify(tok)                   # ValueError → наружу
        if val not in out:
            out.append(val)
    return out


def _setup(args: list[str], run: _Run) -> int:
    """Шаг установки: `--allow "<список>" --yes` (пустой список — осознанно открытый вход), `--rollback-seconds N`
    — время на проверку входа: при установке человек ещё занят, и трёх минут ему мало. Установщик зовёт команду
    сразу после запуска службы — агента она ждёт (`Link.ready`)."""
    raw = _flag(args, "--allow")
    if raw is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    try:
        seconds = int(_flag(args, "--rollback-seconds") or TRIAL_DEFAULT)
    except ValueError:
        seconds = 0
    if not TRY_MIN <= seconds <= TRY_MAX:
        agentcli.say(f"--rollback-seconds: число секунд от {TRY_MIN} до {TRY_MAX}")
        return agentcli.RC_USAGE
    try:
        allow = _entries(raw)
    except ValueError as e:
        agentcli.say(f"--allow: {e}")
        return agentcli.RC_REFUSED
    yes = "--yes" in args
    if not yes and not agentcli.terminal(run.stdin):
        agentcli.say("подтверждение возможно только в терминале — запусти команду в SSH-сессии или добавь --yes. "
                     "Фильтр не тронут")
        return agentcli.RC_REFUSED
    fw = run.link.ready()
    _plan(fw.preview(allow, True))
    if not yes and agentcli.typed("Поставить на проверку входа? [y/N]", run.stdin).lower() not in _YES:
        agentcli.say("отменено — фильтр не тронут")
        return agentcli.RC_REFUSED
    try:
        trial = fw.trial_start(allow, seconds, who())
    except RemoteError as e:
        if not _refused(e, TRIAL_RUNNING):
            raise
        agentcli.say(_BUSY)
        return agentcli.RC_REFUSED
    _started(trial)
    return agentcli.RC_OK


COMMANDS: Final[Mapping[str, Callable[[list[str], _Run], int]]] = {
    "status": _status, "confirm": _confirm, "rollback": _rollback, "off": _off, "setup": _setup,
}


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None, link: Link | None = None,
         stdin: TextIO | None = None, now: Callable[[], datetime] | None = None) -> int:
    """`caller` или `link` — связь с агентом (тесты); не названы — сокет агента."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    cmd = COMMANDS.get(args[0]) if args else None
    if cmd is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    run = _Run(link if link is not None else Link(caller), stdin, now or _utcnow)
    try:
        return cmd(args[1:], run)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(words(e, run.link.op))
        return agentcli.RC_REFUSED


if __name__ == "__main__":
    sys.exit(main())
