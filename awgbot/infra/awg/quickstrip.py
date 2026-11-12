"""quickstrip.py — часть пакета awg (см. __init__): конфиг интерфейса без
расширений awg-quick — для `awg syncconf` гостевого экземпляра.

Гостевой экземпляр работает не от root, а `awg-quick strip` требует root (не от
root перезапускает себя через sudo, а под NoNewPrivileges sudo прав не
поднимет). Поэтому строки срезаются кодом — ровно так, как их срезает разбор
awg-quick (`parse_options` wg-quick, от которого он происходит): каждая
строка читается без пробелов и табуляций по краям; ключ — до первого «=» без
комментария и пробелов; в секции `[Interface]` (имя секции и ключи — без учёта
регистра) уходят Address, MTU, DNS, Table, PreUp, PostUp, PreDown, PostDown и
SaveConfig, остальное — как прочитано; вывод — строки с переводом строки и ещё
одна пустая в конце (так печатает `echo`).
"""
from __future__ import annotations

# ключи awg-quick, которых `awg setconf` / `syncconf` не знают (только в [Interface])
QUICK_KEYS = frozenset({"address", "mtu", "dns", "table", "preup", "predown", "postup", "postdown", "saveconfig"})
_IFS = " \t\n"                           # что `read -r` снимает по краям строки
_SPACE = " \t\n\r\v\f"                   # [[:space:]] — чем обрезается ключ


def strip_quick(text: str) -> str:
    """Текст конфига без расширений awg-quick — тот же, что печатал `awg-quick strip`."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()                      # перевод строки в конце — не ещё одна строка (read её не видит)
    out: list[str] = []
    interface = False
    for raw in lines:
        line = raw.strip(_IFS)
        key = line.split("#", 1)[0].split("=", 1)[0].strip(_SPACE)
        if key.startswith("["):
            interface = False
        if key.lower() == "[interface]":
            interface = True
        if interface and key.lower() in QUICK_KEYS:
            continue
        out.append(line + "\n")
    return "".join(out) + "\n"
