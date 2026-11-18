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

from dataclasses import dataclass, field
from typing import Final, Iterable, Literal

from awgbot.core.link.model import Conf, ConfKind

SECTIONS: Final = ("Interface", "Peer")
STAMP_RE: Final = r"^#\s*awg-bot:\s*контракт линка\s+(\d+)\s*$"
TEXT_MAX: Final = 16 * 1024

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
        ...

    def count(self, section: str) -> int:
        ...


def norm(val: object) -> str:
    """Значение к сравнению: пробелы по краям и внутри списков через запятую — один вид."""
    ...


def parse(text: str) -> Parsed:
    """Текст → разобранный; не по форме — `WgConfError`."""
    ...


def render(conf: Parsed, kind: ConfKind, stamp: str = "") -> str:
    """Разобранный → текст (штамп первой строкой, если назван)."""
    ...


def canonical(conf: Parsed, kind: ConfKind) -> str:
    """Канонический текст без штампа и комментариев: основа отпечатков разделов `link`, `uplink`."""
    ...


def set_value(conf: Parsed, section: str, key: str, value: str) -> None:
    """Поставить значение ключа первой такой секции (нет ключа — дописать)."""
    ...


def drop_keys(conf: Parsed, keys: Iterable[str]) -> Parsed:
    """Копия без названных ключей (во всех секциях)."""
    ...


def split_list(val: str) -> list[str]:
    """Список через запятую — элементами без пробелов."""
    ...


def is_pubkey(val: str) -> bool:
    """base64 от 32 байт с «=» на конце."""
    ...


def to_lines(text: str, kind: ConfKind) -> Conf:
    """Текст конфига из канала — строками `Conf` для службы хоста (секция, номер секции, ключ, значение;
    штамп — полем `stamp`). Белый список служба хоста сверит сама; форму строк — здесь."""
    ...


def from_lines(conf: Conf) -> str:
    """Строки `Conf` от службы хоста (шлюзовая сторона линка слота, стоящий конфиг шлюза) — текстом для
    канала и для отпечатка."""
    ...
