"""drift.py — часть пакета gateway (см. __init__): конфигурация шлюза разошлась
с выданной сервером AWG — что разошлось именами, отказ шлюза второй строкой,
устройства администратора группами, прочее — «у сервера …, на шлюзе …».

Слова те же, что у прежних функций текста (`domain/services/gwchannel`, модуль
линка слотов агента): там они теперь берутся отсюда. Ссылки «весь список» и
«и ещё N» ведут на экран всего расхождения слота (`drift`).
"""
from __future__ import annotations

import html as _html
from typing import Any, Callable, Final, Sequence

from awgbot.proto import events as ev
from awgbot.render.events import Shown, ref, template
from awgbot.render.words import entity, esc_blank as esc, items, nth, text

DRIFT_MAX_LINES: Final = 20                  # строк на группу устройств в уведомлении; дальше «…и ещё N»

# группы устройств администратора: (одно, несколько)
ADMIN_MISSING: Final = ("На шлюзе не помечено как устройство администратора:",
                        "На шлюзе не помечены как устройства администратора:")
ADMIN_ALIEN: Final = ("На шлюзе как устройство администратора помечено устройство другого профиля:",
                      "На шлюзе как устройства администратора помечены устройства других профилей:")
ADMIN_GONE: Final = ("На шлюзе как устройство администратора помечено удалённое устройство:",
                     "На шлюзе как устройства администратора помечены удалённые устройства:")


def drift_lines(rows: Sequence[Any], html: bool) -> list[str]:
    """Строки расхождения «что выдаёт сервер — что стоит на шлюзе» из структуры
    (ключ, человеческое имя, у сервера, на шлюзе). Режим без VPN — словами, а
    не 1/0; подсети и адреса — в <code>, когда строка идёт в HTML; пустое
    значение — словом «нет» (род у полей разный — «не задан» с «подсетями» не
    согласуется): «—» в ёлочках читалось бы присланным прочерком."""
    esc_: Callable[[Any], str] = (lambda s: _html.escape(str(s), quote=False)) if html else (lambda s: str(s))
    out = []
    for key, human, mine, theirs in rows:
        fmt: Callable[[Any, str], str]
        if key == "LAN_MODE":
            fmt = lambda v, empty: {"1": "включён", "0": "выключен"}.get(v, esc_(v) if v else empty)   # noqa: E731
        elif html:
            fmt = lambda v, empty: f"<code>{esc_(v)}</code>" if v else empty     # noqa: E731
        else:
            fmt = lambda v, empty: f"«{v}»" if v else empty                       # noqa: E731
        out.append(f"{esc_(human)}: у сервера {fmt(mine, 'нет')}, на шлюзе {fmt(theirs, 'нет')}")
    return out


def admin_group(addrs: Sequence[str], names: dict[str, str], words: tuple[str, str], cap: int,
                more: Callable[[int], str]) -> list[str]:
    """Группа устройств администратора: строка на устройство (имя, адрес), длиннее
    `cap` — «… и ещё N» (`more(N)` — ссылкой на экран всего расхождения)."""
    if not addrs:
        return []

    def line(addr: str, name: str) -> str:
        code = f"<code>{_html.escape(addr, quote=False)}</code>"
        return f" · {_html.escape(name, quote=False)} ({code})" if name else f" · {code}"
    out = [words[0] if len(addrs) == 1 else words[1]]
    out += [line(a, names.get(a, "")) for a in addrs[:cap]]
    if len(addrs) > cap:
        out.append(" · … " + more(len(addrs) - cap))
    return out


def drift_text(link: str, rows: Sequence[Any], why: str, admin: Sequence[str], whole: str) -> str:
    """Конфигурация неактуальна: `rows` — (ключ, имя, у сервера, на шлюзе); `why` — отказ
    шлюза; `admin` — строки устройств администратора (на месте их ключа); `whole` —
    ссылка «весь список», когда значения в строках обрезаны (пусто — не обрезаны)."""
    names = ", ".join(_html.escape(human, quote=False) for _k, human, _m, _t in rows)
    lines = [f"🛰 {link}: конфигурация неактуальна — {names}"]
    if why:
        lines.append(f"Шлюз не применил: {_html.escape(why, quote=False)}")
    for key, human, mine, theirs in rows:
        if key == "ADMIN_IPS":
            lines += list(admin)
        elif key == "link":
            continue                                  # конфиг линка назван в заголовке, значений у него нет
        else:
            lines.append(drift_lines([(key, human, mine, theirs)], html=True)[0])
    if whole:
        # значения обрезаны до 160 знаков — молча не режем: целиком на экране расхождения
        lines.append("Значения целиком — " + whole)
    return "\n".join(lines)


# ── шаблон ───────────────────────────────────────────────────────────────────

@template(ev.evt_gateway_config_drift)
def _drift(s: Shown) -> str:
    slot, name = entity(s.get("slot"))
    keys, server, gateway = items(s, "keys"), items(s, "server"), items(s, "gateway")
    rows = [(str(nth(keys, i)), str(human), str(nth(server, i)), str(nth(gateway, i)))
            for i, human in enumerate(items(s, "changed"))]

    def more(n: int) -> str:
        return ref("drift", slot, f"и ещё {n}")
    admin: list[str] = []
    for group, words in (("admin_missing", ADMIN_MISSING), ("admin_alien", ADMIN_ALIEN), ("admin_gone", ADMIN_GONE)):
        addrs = [str(a) for a in items(s, group)]
        names = {a: str(nth(items(s, group + "_names"), i)) for i, a in enumerate(addrs)}
        admin += admin_group(addrs, names, words, DRIFT_MAX_LINES, more)
    return drift_text(ref("slot", slot, esc(name)), rows, text(s, "reason"), admin,
                      ref("drift", slot, "весь список") if s.get("cut") else "")
