"""conf.py — настройки 4.2.0 (`/etc/awg-bot/conf/*.yaml`): листья «основа.путь», как их видел код 4.2.0.

Разбор — PyYAML, тот же, что у 4.2.0: правила YAML 1.1 (`on`, `yes` — логические, `23:30` — число) дают то значение, с
которым установка работала; писатель 5.0.0 (ruamel, YAML 1.2) прочёл бы эти же строки иначе. Строже 4.2.0 в одном: ключ,
записанный дважды, — отказ (4.2.0 молча брала последний, а человек видит в файле оба).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Final, Iterator

import yaml

from ..errors import SourceError
from .files import Tree

DIR: Final = "/etc/awg-bot/conf"
MOVED: Final = "reserve.moved_from"            # отметка переноса раздела самой 4.2.0: {имя файла: отпечатки} — один лист
_FILE_KEY: Final = re.compile(r"[a-z_]+\.yaml")
Leaf = str | int | float | bool | bytes | date | list["Leaf"] | dict[str, "Leaf"] | None


class _Loader(yaml.SafeLoader):  # type: ignore[misc]   # у PyYAML нет описания типов
    """SafeLoader, который не принимает повтор ключа и ключ, не годный в «основа.путь». Имя файла (`app.yaml`) ключом
    проходит: такие 4.2.0 пишет сама в `MOVED`, в прочих местах их отвергает `_leaves`."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[object, object]:
        seen: set[object] = set()
        for key, _value in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                continue
            name = self.construct_object(key, deep=True)
            if not isinstance(name, str) or not name or name in seen or ("." in name and not _FILE_KEY.fullmatch(name)):
                raise yaml.constructor.ConstructorError(None, None, "key", key.start_mark)
            seen.add(name)
        return dict(super().construct_mapping(node, deep))


def _file(path: str, text: str) -> dict[str, Leaf]:
    try:
        found = yaml.load(text, _Loader)                                                       # noqa: S506 — SafeLoader
    except (yaml.YAMLError, ValueError, LookupError, TypeError, AttributeError, RecursionError) as e:
        mark = getattr(e, "problem_mark", None)
        raise SourceError(path, "unreadable", f"line {mark.line + 1}" if mark else "yaml") from None
    if found is None:
        return {}
    if not isinstance(found, dict):
        raise SourceError(path, "unreadable", "not_mapping") from None
    return found


def _leaves(prefix: str, value: Leaf) -> Iterator[tuple[str, Leaf]]:
    if isinstance(value, dict) and value and prefix != MOVED:
        for key, inner in value.items():
            if "." in key:
                raise SourceError(f"{DIR}/{prefix.partition('.')[0]}.yaml", "unreadable", "key") from None
            yield from _leaves(f"{prefix}.{key}", inner)
    else:
        yield prefix, value


class Conf:
    """Настройки целиком. `files` — основы прочитанных файлов; лист без значения (`ключ:`) — есть и равен `None`."""

    def __init__(self, files: dict[str, dict[str, Leaf]]) -> None:
        self.files: Final = tuple(sorted(files))
        self._all: Final = files
        self.leaves: Final[dict[str, Leaf]] = {
            name: value for stem in self.files for name, value in _leaves(stem, files[stem]) if name != stem}

    def has(self, name: str) -> bool:
        return self._find(name)[0]

    def get(self, name: str) -> Leaf:
        """Значение листа или раздела; `None` — нет его или он пуст (различает `has`)."""
        return self._find(name)[1]

    def _find(self, name: str) -> tuple[bool, Leaf]:
        at: Leaf = dict(self._all)
        for part in name.split("."):
            if not isinstance(at, dict) or part not in at:
                return False, None
            at = at[part]
        return True, at


def read(tree: Tree, where: str = DIR) -> Conf | None:
    """Все `*.yaml` каталога; `None` — каталога нет."""
    names = tree.names(where)
    if names is None:
        return None
    files: dict[str, dict[str, Leaf]] = {}
    for name in names:
        if name.endswith(".yaml") and not name.startswith("."):
            path = f"{where}/{name}"
            files[name.removesuffix(".yaml")] = _file(path, tree.text(path) or "")
    return Conf(files)
