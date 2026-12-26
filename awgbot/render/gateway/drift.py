"""drift.py — часть пакета gateway (см. __init__): конфигурация шлюза разошлась
с выданной сервером AWG — что разошлось именами, отказ шлюза словами второй строкой
(текст системы — под ней), устройства администратора группами, прочее — «у сервера
…, на шлюзе …».

Слова те же, что у прежних функций текста (`domain/services/gwchannel`, модуль
линка слотов агента): там они теперь берутся отсюда. Ссылки «весь список» и
«и ещё N» ведут на экран всего расхождения слота (`drift`).
"""
from __future__ import annotations

import html as _html
from typing import Any, Callable, Final, Sequence

from awgbot.proto import events as ev
from awgbot.render.events import Shown, ref, template
from awgbot.render.gateway.doc import unreverted_left
from awgbot.render.gateway.why import cfg_why
from awgbot.render.words import entity, esc_blank as esc, items, num, os_line, text

ALL_LIST: Final = "весь список"                # метка ссылки на полный список расхождений
DRIFT_MAX_LINES: Final = 20                  # строк на группу устройств в уведомлении; дальше «…и ещё N»

# ключ обвязки элемента `env` → (ключ обвязки, имя для человека); `contract` — конфиг линка
ENV_KEYS: Final = {
    "admin_ips": ("ADMIN_IPS", "устройства администратора"),
    "lan_subnets": ("LAN_SUBNETS", "локальные подсети"),
    "lan_mode": ("LAN_MODE", "VPN-транзит"),
    "resolver": ("RESOLVER", "резолвер"),
    "peer_lan_nets": ("PEER_LAN_NETS", "локальные подсети других шлюзов"),
}
LINK_ROW: Final = ("link", "конфиг линка", "", "")
ENV_ROW: Final = ("env", "настройки обвязки", "", "")
# элементы «не применил и не вернул прежнее» → строка заголовка и раздел документа
UNREVERTED: Final = {"env_unreverted": (ENV_ROW, "env"), "link_unreverted": (LINK_ROW, "link")}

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
    esc_ = _esc(html)
    return [f"{esc_(human)}: {drift_value(key, mine, theirs, html)}" for key, human, mine, theirs in rows]


def _esc(html: bool) -> Callable[[Any], str]:
    return (lambda s: _html.escape(str(s), quote=False)) if html else (lambda s: str(s))


def drift_value(key: str, mine: Any, theirs: Any, html: bool) -> str:
    """«у сервера …, на шлюзе …» одной настройки обвязки (`key` — её ключ, `LAN_MODE` — словами): то же в строке
    уведомления и в ячейке экрана расхождений."""
    esc_ = _esc(html)
    fmt: Callable[[Any, str], str]
    if key == "LAN_MODE":
        fmt = lambda v, empty: {"1": "включён", "0": "выключен"}.get(v, esc_(v) if v else empty)   # noqa: E731
    elif html:
        fmt = lambda v, empty: f"<code>{esc_(v)}</code>" if v else empty     # noqa: E731
    else:
        fmt = lambda v, empty: f"«{v}»" if v else empty                       # noqa: E731
    return f"у сервера {fmt(mine, 'нет')}, на шлюзе {fmt(theirs, 'нет')}"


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


def drift_text(link: str, rows: Sequence[Any], why: str, admin: Sequence[str], whole: str,
               unreverted: Sequence[str] = (), os: str = "", refused: bool = False) -> str:
    """Конфигурация неактуальна: `rows` — (ключ, имя, у сервера, на шлюзе); `why` — отказ
    шлюза словами (разметка, пусто — слов нет); `admin` — строки устройств администратора
    (на месте их ключа); `whole` — ссылка «весь список», когда значения в строках обрезаны
    (пусто — не обрезаны); `unreverted` — разделы (`env`, `link`), которые шлюз не применил
    и не вернул прежними; `os` — строка текста системы (разметка); `refused` — шлюз назвал
    причину, но слов для неё нет: тогда говорится общая фраза, а не код."""
    names = ", ".join(_html.escape(human, quote=False) for _k, human, _m, _t in rows)
    left = unreverted_left(unreverted)
    # (строка, ставится ли точка в середине): текст системы — моноширинный, точка к нему не приписывается
    block: list[tuple[str, bool]] = []
    if why:
        block += [(f"Шлюз не применил: {why}", True), (os, False)]
        if left:
            block.append((f"Вернуть прежнюю не удалось: на шлюзе {left}", True))
    else:
        if left:
            block.append((f"Шлюз не применил конфигурацию и не вернул прежнюю: на нём {left}", True))
        elif refused:
            block.append(("Шлюз не применил конфигурацию", True))
        block.append((os, False))
    rest: list[str] = []
    for key, human, mine, theirs in rows:
        if key == "ADMIN_IPS":
            rest += list(admin)
        elif key in ("link", "env"):
            continue                                  # назван в заголовке, значений у него нет
        else:
            rest.append(drift_lines([(key, human, mine, theirs)], html=True)[0])
    if whole:
        # значения обрезаны до 160 знаков — молча не режем: целиком на экране расхождения
        rest.append("Значения целиком — " + whole)
    said = [(line, dot) for line, dot in block if line]
    # середина многострочного уведомления — с точкой, последняя строка — без
    mid = [line + ("." if dot and (i < len(said) - 1 or rest) else "") for i, (line, dot) in enumerate(said)]
    return "\n".join([f"🛰 {link}: конфигурация неактуальна — {names}", *mid, *rest])


# ── шаблон ───────────────────────────────────────────────────────────────────

def _rows(found: Sequence[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Строки расхождения (ключ, имя, у сервера, на шлюзе) из элементов `env`, `contract` и `*_unreverted` по
    порядку."""
    rows = []
    for item in found:
        kind = item.get("kind")
        if kind == "env" and str(item.get("key") or "") in ENV_KEYS:
            key, human = ENV_KEYS[str(item["key"])]
            rows.append((key, human, str(item.get("mine") or ""), str(item.get("theirs") or "")))
        elif kind == "contract":
            rows.append(LINK_ROW)
        elif kind in UNREVERTED:
            rows.append(UNREVERTED[str(kind)][0])
    return rows


@template(ev.evt_gateway_config_drift)
def _drift(s: Shown) -> str:
    slot, name = entity(s.get("slot"))
    found = [i for i in items(s, "items") if isinstance(i, dict)]

    def more(n: int) -> str:
        return ref("drift", slot, f"и ещё {n}")
    admin: list[str] = []
    for group, words in (("admin_missing", ADMIN_MISSING), ("admin_alien", ADMIN_ALIEN), ("admin_gone", ADMIN_GONE)):
        # адрес — там, где он есть: у сервера (`mine`) у недостающих, на шлюзе (`theirs`) у лишних; имени в
        # элементе нет — строка называет один адрес
        named = {str(i.get("mine") or i.get("theirs") or ""): str(i.get("name") or "")
                 for i in found if i.get("kind") == group}
        admin += admin_group(list(named), named, words, DRIFT_MAX_LINES, more)
    back = [UNREVERTED[str(i["kind"])][1] for i in found if i.get("kind") in UNREVERTED]
    reason = text(s, "reason")
    why = cfg_why(reason, text(s, "key"), num(s, "n")) if reason else ""
    return drift_text(ref("slot", slot, esc(name)), _rows(found), why, admin,
                      ref("drift", slot, ALL_LIST) if s.get("cut") else "", back, os_line(s), bool(reason))
