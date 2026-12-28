"""join.py — часть пакета gateway (см. __init__): сервер AWG о подключении шлюза
командой — ход подключения (обновляемое сообщение подключения) и линия выпусков
шлюза слота.

Слова хода — те же, что у прежних функций текста (`bot/texts/routing/join`): там
они теперь берутся отсюда. Команды с токеном, срока заявки, вида заявки (новый шлюз
или замена устройства) событие хода не несёт: абзаца с командой,
часа срока и слов замены здесь нет — команду показывает
интерфейс по ответу операции, которая её выпустила. Имя шлюза в заголовке — текстом,
в итогах — меткой ссылки на карточку слота.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import entity, esc_q, gw_ref, items, num, text, ver

# ── ход подключения ──────────────────────────────────────────────────────────

ISSUED_TAIL: Final = ("В конце шлюз покажет код подтверждения — введи его здесь, чтобы завершить подключение. "
                      "Команда действует час и только для этого слота")
# просьба о коде там, где приглашения под строкой хода нет: сообщение собрано из одного события
ASK: Final = "Пришли код с экрана шлюза сюда сообщением"


def head(name: str) -> str:
    """Заголовок сообщения подключения; `name` — имя слота как есть."""
    return f"🛰 <b>Подключение шлюза «{esc_q(name)}»</b>"


def _host_tail(host: str) -> str:
    return f" (hostname: {esc_q(host)})" if host else ""


def connected(addr: str, host: str, again: bool) -> str:
    """Шлюз подключился (заново — код на его экране сменился)."""
    if again:
        return (f"🟢 Шлюз подключился заново с адреса <code>{esc_q(addr)}</code>{_host_tail(host)} — "
                "код на экране шлюза сменился, нужен новый")
    return f"🟢 Шлюз подключился с адреса <code>{esc_q(addr)}</code>{_host_tail(host)}"


def two_hosts(a: tuple[str, str], b: tuple[str, str]) -> str:
    return (f"⚠️ К слоту подключались с двух адресов: <code>{esc_q(a[0])}</code>{_host_tail(a[1])} и "
            f"<code>{esc_q(b[0])}</code>{_host_tail(b[1])}. Если один из них не твой — отмени "
            "подключение и начни заново")


def code_wrong(left: int) -> str:
    return f"⚠️ Код не совпал — сверь с экраном шлюза и пришли ещё раз. Осталось попыток: {int(left)}"


def accepted(name: str) -> str:
    """Код верный — команды в сообщении больше нет; `name` — «имя» разметкой."""
    return f"✅ Код верный — подключаю {name}: постоянные ключи линка, аплинк…"


def done(name: str, version: str) -> str:
    ver_tail = f": агент v{esc_q(version)}" if version else ""
    return f"✅ Шлюз {name} подключён{ver_tail}"


def refused_release(version: str, need: str) -> str:
    """В сессию сопряжения пришёл шлюз другой линии выпусков; заявка ждёт до срока."""
    came = f"с агентом {esc_q(ver(version))}" if version else "с агентом другой линии выпусков"
    return (f"⚠️ К слоту подключился шлюз {came}, а нужен {esc_q(ver(need))} — поставь на шлюз агента "
            f"{esc_q(ver(need))}; команда действует до конца своего срока")


def cancelled(name: str) -> str:
    return f"ℹ️ Подключение {name} отменено — команда больше не действует"


def refused(name: str) -> str:
    """Попытки кода кончились."""
    return (f"⛔ Код не совпал трижды — подключение {name} закрыто, команда больше не действует. Если на экране "
            "шлюза был твой код, выпусти новую команду: «🛰 Шлюзы» → «🛰 Подключить шлюз»")


def expired(name: str) -> str:
    return f"⚠️ Подключение {name} не завершилось за час — команда больше не действует"


def closed(name: str) -> str:
    """Заявка закрыта не отменой, не кодом и не сроком (подробности — отдельным уведомлением)."""
    return f"ℹ️ Подключение {name} закрыто — команда больше не действует"


def _name(s: Shown) -> str:
    slot, name = entity(s.get("slot"))
    return gw_ref(name, slot=slot)


def _msg(s: Shown, *tail: str) -> str:
    return "\n\n".join([head(entity(s.get("slot"))[1]), *tail])


def _hosts(s: Shown) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for h in items(s, "hosts"):
        if isinstance(h, dict):
            out.append((str(h.get("addr") or ""), str(h.get("host") or "")))
    return out


def _last(s: Shown) -> tuple[str, str]:
    return (_hosts(s) or [("", "")])[-1]


@template(ev.evt_gateway_join_progress, variants=["issued"])
def _issued(s: Shown) -> str:
    return _msg(s, ISSUED_TAIL)


@template(ev.evt_gateway_join_progress, variants=["connected"])
def _connected(s: Shown) -> str:
    return _msg(s, connected(*_last(s), again=False), ASK)


@template(ev.evt_gateway_join_progress, variants=["reconnected"])
def _reconnected(s: Shown) -> str:
    return _msg(s, connected(*_last(s), again=True), ASK)


@template(ev.evt_gateway_join_progress, variants=["two_hosts"])
def _two_hosts(s: Shown) -> str:
    got = _hosts(s)
    if len(got) < 2:                                     # второго адреса в событии нет — как обычное подключение
        return _msg(s, connected(*_last(s), again=False), ASK)
    return _msg(s, two_hosts(got[-2], got[-1]), ASK)


@template(ev.evt_gateway_join_progress, variants=["wrong_code"])
def _wrong_code(s: Shown) -> str:
    return _msg(s, code_wrong(num(s, "left")))


# после кода и до итога сообщение одно: «код верный — подключаю» (линк на постоянных ключах — ещё не итог)
@template(ev.evt_gateway_join_progress, variants=["accepted", "linked"])
def _accepted(s: Shown) -> str:
    return accepted(_name(s))


@template(ev.evt_gateway_join_progress, variants=["done"])
def _done(s: Shown) -> str:
    return done(_name(s), text(s, "version"))


@template(ev.evt_gateway_join_progress, variants=["refused_release"])
def _refused_release(s: Shown) -> str:
    return _msg(s, refused_release(text(s, "version"), text(s, "need")))


_CLOSED: Final[dict[str, Callable[[str], str]]] = {"cancel": cancelled, "code": refused, "expired": expired}


@template(ev.evt_gateway_join_progress, variants=["closed"])
def _closed(s: Shown) -> str:
    return _CLOSED.get(text(s, "close"), closed)(_name(s))


# ── линия выпусков шлюза слота ───────────────────────────────────────────────

def line_other_gateway(gw: str, version: str, need: str) -> str:
    """Шлюз пришёл с выпуском другой линии: обновляться шлюзу (`need` — выпуск сервера)."""
    on = f"на выпуске {esc_q(ver(version))} другой линии" if version else "на выпуске другой линии"
    return f"⚠️ Шлюз {gw} {on} — сервер AWG с ним не работает. Обнови агента шлюза до {esc_q(ver(need))}"


def line_other_server(gw: str, version: str, need: str) -> str:
    """У шлюза линия новее: обновляться серверу до `need`."""
    on = f"на выпуске {esc_q(ver(version))} новой линии" if version else "на выпуске новой линии"
    return f"⚠️ Шлюз {gw} {on} — сервер AWG с ним не работает. Обнови сервер AWG до {esc_q(ver(need))}"


def line_back(gw: str, version: str) -> str:
    return f"🟢 Шлюз {gw} снова на одной линии выпусков с сервером AWG: {esc_q(ver(version))}"


@template(ev.evt_gateway_line_other, variants=["gateway"])
def _line_gateway(s: Shown) -> str:
    return line_other_gateway(_name(s), text(s, "version"), text(s, "need"))


@template(ev.evt_gateway_line_other, variants=["server"])
def _line_server(s: Shown) -> str:
    return line_other_server(_name(s), text(s, "version"), text(s, "need"))


@template(ev.evt_gateway_line_back)
def _line_back(s: Shown) -> str:
    return line_back(_name(s), text(s, "version"))
