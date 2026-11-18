"""Сверка пометок правил и перечня `SERVED` договора модуля области «сеть сервера» с тем, что названо словами.

Таблица ожиданий пишется в тесте модуля рядом с договором: роль, вход, владение и вид операции (чтение,
действие, секрет). Расхождение — правило сменилось без решения: операция открылась тому, кому не названа, или
закрылась тому, кому названа.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from awgbot.agent.access.model import ANY, NOBODY, Roles, Rule, Vias, table
from awgbot.proto.ops import kind_of, ops_of, secret_of


@dataclass(frozen=True)
class Want:
    """Ожидаемое правило операции: `kind` — `read`/`act`; `secret` — ответ-секрет."""
    kind: str
    roles: Roles = NOBODY
    via: Vias = ANY
    owning: str = "none"
    arg: str = ""
    secret: bool = False


def rules_of(module: str, api: type) -> Mapping[str, Rule]:
    return table({module: api})


def problems(module: str, api: type, want: Mapping[str, Want]) -> list[str]:
    """Чем договор расходится с ожиданием; пусто — сходится."""
    out: list[str] = []
    got = rules_of(module, api)
    ops = ops_of(api, module)
    names = {k.split(".", 1)[1] for k in got}
    if names != set(want):
        out.append(f"операции: лишние {sorted(names - set(want))}, нет {sorted(set(want) - names)}")
    for name, w in want.items():
        rule = got.get(f"{module}.{name}")
        fn = ops.get(name)
        if rule is None or fn is None:
            continue
        if kind_of(fn) != w.kind:
            out.append(f"{name}: вид {kind_of(fn)}, а не {w.kind}")
        if secret_of(fn) is not w.secret:
            out.append(f"{name}: секрет {secret_of(fn)}, а не {w.secret}")
        if (rule.roles, rule.via, rule.owning, rule.arg) != (w.roles, w.via, w.owning, w.arg):
            out.append(f"{name}: {sorted(rule.roles)} через {sorted(rule.via)} ({rule.owning}/{rule.arg}), "
                       f"а не {sorted(w.roles)} через {sorted(w.via)} ({w.owning}/{w.arg})")
        if rule.anyone or rule.unclaimed or rule.fenced:
            out.append(f"{name}: открыта шире роли (anyone/unclaimed/fenced)")
    return out


__all__ = ["Want", "problems", "rules_of"]
