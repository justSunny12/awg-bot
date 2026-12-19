"""site.py — установка 4.2.0 целиком: то, что читают и допуск, и перенос. База открывается отдельно, на время разбора."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .catalog import Role
from .errors import SourceError
from .rules.net import Window
from .source import conf as settings
from .source import env, interfaces
from .source.conf import Conf
from .source.env import Env
from .source.files import Tree

DATA: Final = "/var/lib/awg-bot"
DB: Final = f"{DATA}/bot.db"
_ROLES: Final[dict[str, Role]] = {"": "server", "client": "server", "gateway": "gateway"}


@dataclass(frozen=True, slots=True)
class Site:
    root: Path
    tree: Tree
    conf: Conf
    role: Role
    awg_dir: str
    env: Env

    @property
    def db(self) -> Path:
        return self.root / DB.lstrip("/")

    @property
    def window(self) -> Window:
        return Window(interfaces.setting(self.conf, "app.awg.migration_interface", ""),
                      interfaces.setting(self.conf, "app.awg.migration_subnet_prefix", ""))


def conf(tree: Tree) -> Conf:
    found = settings.read(tree)
    if found is None:
        raise SourceError(settings.DIR, "missing")
    return found


def role(found: Conf) -> Role | None:
    """Роль, как её читала 4.2.0; `None` — слово незнакомо."""
    return _ROLES.get(interfaces.setting(found, "app.role", ""))


def site(root: Path, tree: Tree, found: Conf, who: Role) -> Site:
    secrets = env.read(tree)
    if secrets is None:
        raise SourceError(env.ENV, "missing")
    return Site(root, tree, found, who, interfaces.directory(found, who), secrets)
