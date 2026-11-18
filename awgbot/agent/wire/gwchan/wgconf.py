"""wgconf.py — текст конфига WireGuard как значение провода: разбор, сборка, канонический вид, перевод
«текст ↔ строки `core.link.model.Conf`».

Текстом конфиг едет только по каналу (раздел `link` и `uplink` документа, тело `link_next`, линк к резерву
раздела `reserve`); службе хоста агент отдаёт строки `Conf`, и белый список ключей по видам конфига держит
она (`core.link.model.conf_check`, тот же файл читает второй рубеж в sh) — здесь его нет. Правила «какими
должны быть `AllowedIPs`» здесь тоже нет: собирает их сервер (`slots/cfg`), проверяет шлюз (`gw/cfg`);
сходимость держит эталон «сервер собрал — шлюз принял». Штамп контракта линка — первая строка-комментарий
`# awg-bot: контракт линка N` (литерал штампа — константа провода прежних выпусков, байт в байт).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final, Iterable, Literal, cast

from awgbot.core.link.model import CONF_LINES, Conf, ConfKind, ConfLine, ConfSection

SECTIONS: Final = ("Interface", "Peer")
STAMP_RE: Final = r"^#\s*awg-bot:\s*контракт линка\s+(\d+)\s*$"
TEXT_MAX: Final = 16 * 1024
STAMP_LINE: Final = "# awg-bot: контракт линка {}\n"
_STAMP: Final = re.compile(STAMP_RE)
_KEY: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*\Z")
_PUBKEY: Final = re.compile(r"^[A-Za-z0-9+/]{43}=\Z")
_VALUE_MAX: Final = 1024                 # `core.link.model.ConfValue`
_KEY_MAX: Final = 32                     # `core.link.model.ConfLine.key`
_INDEX_MAX: Final = 16                   # `core.link.model.ConfLine.index`
_STAMP_MAX: Final = 32                   # `core.link.model.Stamp`

# text — не разобрать (строка вне секции, секция не из двух); key — ключ не по форме; dup — ключ повторён в
# секции; lines — строк больше `core.link.model.CONF_LINES`; value — значение не помещается в строку `Conf`
WgWhy = Literal["text", "key", "dup", "lines", "value"]


class WgConfError(ValueError):
    def __init__(self, why: WgWhy, where: str = "") -> None:
        super().__init__(why)
        self.why: WgWhy = why
        self.where = where                       # «секция.ключ» либо номер строки — для журнала


@dataclass
class Parsed:
    """Разобранный текст: секции по порядку файла, номер контракта из штампа, прочие комментарии (у линка
    из канала их быть не должно)."""
    sections: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    stamp: str = ""
    comments: list[str] = field(default_factory=list)

    def get(self, section: str, key: str) -> str:
        """Значение первого ключа (без учёта регистра) первой такой секции; нет — пусто."""
        for name, items in self.sections:
            if name == section:
                for k, v in items:
                    if k.lower() == key.lower():
                        return v
                return ""
        return ""

    def count(self, section: str) -> int:
        return sum(1 for name, _ in self.sections if name == section)

    def section(self, name: str) -> list[tuple[str, str]]:
        """Ключи первой такой секции (нет — пусто)."""
        for n, items in self.sections:
            if n == name:
                return items
        return []


def norm(val: object) -> str:
    """Значение к сравнению: пробелы по краям срезаны, подряд идущие внутри — схлопнуты в один (запятые не
    трогаются: «a ,b» остаётся «a ,b»; элементы списка — `split_list`); `None` — пусто."""
    return " ".join(str(val if val is not None else "").split())


def parse(text: str) -> Parsed:
    """Текст → разобранный; не по форме — `WgConfError`."""
    if len(text or "") > TEXT_MAX:
        raise WgConfError("text")
    conf = Parsed()
    cur: list[tuple[str, str]] | None = None
    seen: set[str] = set()
    for n, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            m = _STAMP.match(line)
            if m:
                conf.stamp = m.group(1)
            else:
                conf.comments.append(line)
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip()
            if name not in SECTIONS:
                raise WgConfError("text", str(n))
            cur, seen = [], set()
            conf.sections.append((name, cur))
            continue
        if cur is None or "=" not in line:
            raise WgConfError("text", str(n))         # в журнал — номер строки, не значение: строка могла быть ключом
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if _KEY.match(key) is None:
            raise WgConfError("key", str(n))
        if key.lower() in seen:
            raise WgConfError("dup", f"{conf.sections[-1][0]}.{key[:32]}")
        seen.add(key.lower())
        cur.append((key, val))
    return conf


def render(conf: Parsed, kind: ConfKind, stamp: str = "") -> str:
    """Разобранный → текст (штамп первой строкой, если назван)."""
    out: list[str] = []
    for name, items in conf.sections:
        if out:
            out.append("")
        out.append(f"[{name}]")
        out.extend(f"{k} = {norm(v)}" for k, v in items)
    head = STAMP_LINE.format(stamp) if stamp else ""
    return head + "\n".join(out) + "\n"


def canonical(conf: Parsed, kind: ConfKind) -> str:
    """Канонический текст без штампа и комментариев: основа отпечатков разделов `link`, `uplink`."""
    out: list[str] = []
    for section in SECTIONS:
        out.append(f"[{section}]")
        items = sorted(conf.section(section), key=lambda kv: kv[0].lower())
        out.extend(f"{k.lower()} = {norm(v)}" for k, v in items)
    return "\n".join(out) + "\n"


def set_value(conf: Parsed, section: str, key: str, value: str) -> None:
    """Поставить значение ключа первой такой секции (нет ключа — дописать)."""
    items = conf.section(section)
    if not conf.count(section):
        items = []
        conf.sections.append((section, items))
    for i, (k, _v) in enumerate(items):
        if k.lower() == key.lower():
            items[i] = (k, value)
            return
    items.append((key, value))


def drop_keys(conf: Parsed, keys: Iterable[str]) -> Parsed:
    """Копия без названных ключей (во всех секциях)."""
    low = {k.lower() for k in keys}
    out = Parsed(stamp=conf.stamp, comments=list(conf.comments))
    for name, items in conf.sections:
        out.sections.append((name, [(k, v) for k, v in items if k.lower() not in low]))
    return out


def split_list(val: str) -> list[str]:
    """Список через запятую — элементами без пробелов."""
    return [t for t in re.split(r"[,\s]+", str(val or "").strip()) if t]


def is_pubkey(val: str) -> bool:
    """base64 от 32 байт с «=» на конце."""
    return isinstance(val, str) and _PUBKEY.match(val) is not None


def to_lines(text: str, kind: ConfKind) -> Conf:
    """Текст конфига из канала — строками `Conf` для службы хоста (секция, номер секции, ключ, значение;
    штамп — полем `stamp`). Белый список служба хоста сверит сама; форму строк — здесь."""
    conf = parse(text)
    lines: list[ConfLine] = []
    counts: dict[str, int] = {}
    for section, items in conf.sections:
        idx = counts.get(section, 0)
        counts[section] = idx + 1
        if idx > _INDEX_MAX:
            raise WgConfError("lines", section)
        for key, val in items:
            if len(key) > _KEY_MAX:
                raise WgConfError("key", section)
            if len(val) > _VALUE_MAX:
                raise WgConfError("value", f"{section}.{key}")
            lines.append(ConfLine(cast(ConfSection, section), idx, key, val))
    if len(lines) > CONF_LINES:
        raise WgConfError("lines")
    if len(conf.stamp) > _STAMP_MAX:
        raise WgConfError("value", "stamp")
    return Conf(kind, tuple(lines), conf.stamp)


def from_lines(conf: Conf) -> str:
    """Строки `Conf` от службы хоста (шлюзовая сторона линка слота, стоящий конфиг шлюза) — текстом для
    канала и для отпечатка."""
    out = Parsed(stamp=conf.stamp)
    where: dict[tuple[str, int], list[tuple[str, str]]] = {}
    for line in conf.lines:
        at = (str(line.section), int(line.index))
        if at not in where:
            where[at] = []
            out.sections.append((at[0], where[at]))
        where[at].append((str(line.key), str(line.value)))
    return render(out, conf.kind, conf.stamp)
