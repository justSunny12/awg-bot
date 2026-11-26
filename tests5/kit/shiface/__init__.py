"""shiface — разбор интерфейса скриптов поставки: что скрипт принимает (режимы,
окружение), чем отвечает (коды выхода, итоговые слова) и кто его зовёт (служба
хоста, юниты, установщик, команды терминала).

Разбор — текстом, без запуска: скрипт режется лёгким лексером sh на «код»
(без комментариев, тел heredoc в кавычках и содержимого строк в одинарных
кавычках) и «полный текст» (то же, но строки в одинарных кавычках на месте);
вызовы службы хоста — деревом Python (`ast`) её модулей. Здесь только разбор;
что с чем сверять — `tests5/scripts/links/test_sh_iface_frozen.py`, данные —
`tests5/fixtures/sh_iface.toml`.

Части: `script` — разбор скрипта (лексер, режимы, окружение, коды, итоги); `calls` — сверка
стыка (вызовы скриптов из скриптов и из службы хоста); `data` — данные сверки и значения по
ссылке `модуль:имя`.
"""
from __future__ import annotations

from .data import DATA, ROOT, literal_of, load, names_of
from .script import (NAME, SHELL_VARS, UPPER, Views, dispatch_modes, env_reads, exits, how_words, lex, results,
                     script_text, unit_modes)
from .calls import (CoreUse, ShellCall, core_uses, helper_scripts, mentions, module_constants, script_names_in,
                    self_calls, shell_calls)

__all__ = ["CoreUse", "DATA", "NAME", "ROOT", "SHELL_VARS", "ShellCall", "UPPER", "Views", "core_uses",
           "dispatch_modes", "env_reads", "exits", "helper_scripts", "how_words", "lex", "literal_of", "load",
           "mentions", "module_constants", "names_of", "results", "script_names_in", "script_text", "self_calls",
           "shell_calls", "unit_modes"]
