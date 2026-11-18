"""allow.py — белый список ключей конфигов, которые ездят каналом сервер ↔ шлюз, и их текст.

Граница «что вправе лечь в конфиг, который исполняет awg-quick от root»: awg-quick исполняет
PreUp/PostUp/PreDown/PostDown от root, DNS перепишет резолвер системы, Table у линка увёл
бы весь трафик шлюза в туннель. Белый список — данными в файле поставки `gw-wg-allow.list`
(каталог скриптов): тот же файл читает второй рубеж в скрипте обвязки (`wg_conf_check`),
расхождение «что собрала служба хоста» и «что примет скрипт» невозможно по построению.
Файла нет — закрыто: ни один конфиг не принимается.

Строки конфига приходят параметрами (`Conf`): служба хоста собирает текст сама (`render`) и
отдаёт скрипту файлом; читая стоящий конфиг, разбирает его обратно в строки (`lines_of`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

if TYPE_CHECKING:
    from awgbot.core.link.model import Conf, ConfKind, ConfSection

# файл поставки: awgbot/core/link → корень поставки → install/
ALLOW_PATH: Final = Path(__file__).resolve().parents[3] / "install" / "gw-wg-allow.list"
KINDS: Final = ("link", "uplink", "rsvlink")
SECTIONS: Final = ("Interface", "Peer")
STAMP_RE: Final = re.compile(r"^#\s*awg-bot:\s*контракт линка\s+(\d+)\s*$")
STAMP_LINE: Final = "# awg-bot: контракт линка {}\n"
_STAMP: Final = re.compile(r"[0-9]{1,32}")            # штамп — номер контракта линка
_KEY_RE: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
VALUE_MAX: Final = 1024                  # знаков значения строки (`ConfValue`)
LINES_MAX: Final = 64                    # строк конфига (`CONF_LINES`)
INDEX_MAX: Final = 16                    # номер секции (`ConfLine.index`)
_POLICY: Final = frozenset({"postup", "postdown"})


@dataclass
class Allow:
    """Ключи по видам и секциям в порядке файла."""
    keys: dict[str, dict[str, list[str]]] = field(default_factory=dict)


def parse_list(text: str) -> Allow:
    """Содержимое `gw-wg-allow.list`; строка не по форме, пустой список вида — `ValueError`.
    Пределы правила `AllowedIPs` (`allowed_*`) — у второго рубежа и у правила стороны."""
    got = Allow({k: {s: [] for s in SECTIONS} for k in KINDS})
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if parts[0] in ("allowed_max", "allowed_min_prefix", "allowed_nets"):
            continue
        if len(parts) == 3 and parts[0] in KINDS and parts[1] in SECTIONS and _KEY_RE.match(parts[2]):
            got.keys[parts[0]][parts[1]].append(parts[2])
            continue
        raise ValueError(f"gw-wg-allow.list: непонятная строка «{raw.strip()[:60]}»")
    for kind in KINDS:
        if not got.keys[kind]["Interface"] or not got.keys[kind]["Peer"]:
            raise ValueError(f"gw-wg-allow.list: пустой белый список {kind}")
    return got


_cached: Allow | None = None


def allow() -> Allow:
    """Белый список из поставки (читается один раз); файла нет — `ValueError`: закрыто."""
    global _cached
    if _cached is None:
        try:
            _cached = parse_list(ALLOW_PATH.read_text(encoding="utf-8"))
        except OSError as e:
            raise ValueError(f"нет {ALLOW_PATH.name} в поставке — конфиги каналом не принимаются") from e
    return _cached


def _canon(kind: str, section: str, key: str) -> str | None:
    for k in allow().keys[kind][section]:
        if k.lower() == key.lower():
            return k
    return None


def _sections(conf: "Conf") -> list[tuple[str, list[tuple[str, str]]]]:
    by_index: dict[tuple[str, int], list[tuple[str, str]]] = {}
    order: list[tuple[str, int]] = []
    for line in conf.lines:
        key = (str(line.section), int(line.index))
        if key not in by_index:
            by_index[key] = []
            order.append(key)
        by_index[key].append((str(line.key), str(line.value)))
    return [(section, by_index[(section, i)]) for section, i in order]


def check(conf: "Conf") -> None:
    """Белый список: каждый ключ каждой секции назван для вида; ровно одна `[Interface]` и
    ровно один `[Peer]`; ключ не повторяется; штамп — только номер (он ложится в текст
    первой строкой как есть, и перевод строки в нём дал бы лишнюю строку мимо списка).
    Не так — `ValueError` с местом."""
    if conf.kind not in KINDS:
        raise ValueError(f"неизвестный вид конфига {conf.kind}")
    if conf.stamp and _STAMP.fullmatch(conf.stamp) is None:
        raise ValueError("штамп контракта — не номер")
    sections = _sections(conf)
    if sum(1 for s, _ in sections if s == "Interface") != 1 or sum(1 for s, _ in sections if s == "Peer") != 1:
        raise ValueError("нужны ровно одна секция [Interface] и один [Peer]")
    for section, items in sections:
        if section not in SECTIONS:
            raise ValueError(f"секция [{section[:20]}] не из конфига интерфейса")
        seen: set[str] = set()
        for key, _value in items:
            canon = _canon(conf.kind, section, key)
            if canon is None:
                raise ValueError(f"[{section}] {key[:32]}: ключ вне белого списка")
            if canon in seen:
                raise ValueError(f"[{section}] {canon}: ключ повторяется")
            seen.add(canon)


def render(conf: "Conf") -> str:
    """Текст конфига (строки уже прошли `check`): секции в порядке `[Interface]`, `[Peer]`,
    ключи — в порядке белого списка, значения со схлопнутыми пробелами; штамп — первой строкой."""
    sections = dict(_sections(conf))
    out: list[str] = []
    for section in SECTIONS:
        if out:
            out.append("")
        out.append(f"[{section}]")
        for canon in allow().keys[conf.kind][section]:
            for key, value in sections.get(section, []):
                if key.lower() == canon.lower():
                    out.append(f"{canon} = {' '.join(value.split())}")
    head = STAMP_LINE.format(conf.stamp) if conf.stamp else ""
    return head + "\n".join(out) + "\n"


def lines_of(text: str, kind: "ConfKind") -> "Conf":
    """Стоящий конфиг → строки вида `kind`. Строка вне секции, без «=», ключ вне белого
    списка, лишний комментарий у линка — `ValueError`. У аплинка строки политики «метка →
    таблица» (`PostUp`, `PostDown` — их дописывает скрипт обвязки при установке) не отдаются."""
    from awgbot.core.link.model import Conf, ConfLine
    stamp = ""
    lines: list[ConfLine] = []
    section: str | None = None
    counts = {s: -1 for s in SECTIONS}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            m = STAMP_RE.match(line)
            if m:
                stamp = m.group(1)
            elif kind == "link":
                raise ValueError("в конфиге линка допустим только штамп контракта")
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section not in SECTIONS:
                raise ValueError(f"неизвестная секция [{section[:20]}]")
            counts[section] += 1
            continue
        key, sep, value = line.partition("=")
        if section is None or not sep:
            raise ValueError("строка вне секции или без «=»")
        if kind == "uplink" and section == "Interface" and key.strip().lower() in _POLICY:
            continue                                     # строки политики «метка → таблица» дописывает сам скрипт
        canon = _canon(kind, section, key.strip())
        if canon is None:
            raise ValueError(f"[{section}] {key.strip()[:32]}: ключ вне белого списка")
        if len(value.strip()) > VALUE_MAX or len(lines) == LINES_MAX or counts[section] > INDEX_MAX:
            raise ValueError("конфиг больше пределов договора")
        lines.append(ConfLine(cast("ConfSection", section), counts[section], canon, value.strip()))
    conf = Conf(kind, tuple(lines), stamp)
    check(conf)
    return conf


__all__ = ["ALLOW_PATH", "KINDS", "SECTIONS", "Allow", "parse_list", "allow", "check", "render", "lines_of"]
