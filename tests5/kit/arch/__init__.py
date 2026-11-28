"""Помощники сторожей архитектуры (`tests5/arch/`).

Здесь то, что сторожа разбирают в дереве продукта:
- корень, имя модуля и пакета файла, разобранные деревья продукта и набора,
  подложенные тексты вместо дерева (`paths`);
- импорты файла на любом уровне вложенности: относительные — от пакета файла,
  строкой (`import_module`, `__import__`), цепочки атрибутов до чужого закрытого
  (`imports`) и под границей `wanted` по разобранному дереву (`chains`);
- обращения к механике загрузки и исполнения кода (`loaders`);
- части пакета, направление импортов между ними, чужой модуль и его договор (`parts`);
- опасные средства хоста и кто берёт `sqlite3` (`host`);
- наследование не от типа данных и не от исключения (`inherit`);
- образец значения любого допустимого типа провода и dataclass, достижимые с провода (`samples`);
- закрытые перечни и потолки «только вниз»: места «файл:строка что» (`lists`);
- где объявлен класс, форма файла одним проходом (`classes`); что лежит в словаре,
  отданном вызову, и что стоит за значением (`flow`);
- данные отказа провода (`reasons`), таблицы в литералах SQL (`sqlscan`), ключи
  состояния, которые называет продукт (`statekeys`), поля каталога событий текстом (`evcatalog`) —
  модулями, по имени модуля.

Сторожа берут имена отсюда: `from tests5.kit.arch import ROOT, planted, …`.
"""
from __future__ import annotations

from .paths import (CYRILLIC, PKG, ROOT, _is_module, _is_product, _relative, data_lines, group_of, module_name,
                    module_of, package_of, planted, product_trees, suite_trees)
from .syntax import _arg, _call_name, _import_time, _is_type_checking, _literal, last_name, module_level
from .parts import (AGENT_FLAT, ASSEMBLY, ASSEMBLY_EXECUTORS, CLOSED, CONTRACT, CORE_SHARED_CONTRACT, HEAVY_COMMON,
                    MODULE_PARTS, NO_HEAVY_COMMON, NOT_MODULES, OWN_PACKAGES, RULES, STDLIB, THIRD_PARTY, _private, breaks, contract_problem, foreign_private,
                    is_agent_contract, is_core_contract, is_core_shared_contract, is_heavy_common, part_of)
from .imports import contract_imports, imports, tree_imports
from .chains import Imp, Known, imports_of, known_of
from .loaders import LOADER_ATTRS, LOADER_MODULES, LOADER_NAMES, LOADER_STRINGS, dynamic_tricks, loader_tokens
from .samples import NoSample, sample, wire_dataclasses
from .host import BANNED_MODULES, PROCESS_HOME, PROCESS_MODULES, _under, host_problems, sqlite_allowed, sqlite_use
from .inherit import DATA_BASES, EXCEPTION_BASES, _base_tail, _module_file, inherit_bases, inherit_problems
from .lists import Place, ceiling_problems, closed_list_problems, counted_list_problems, total_problems
from .classes import ClassHome, Shape, class_home, shape_of
from .flow import Flow, flow_of, reach
from . import evcatalog, reasons, sqlscan, statekeys

__all__ = [
    "CYRILLIC", "PKG", "ROOT", "_is_module", "_is_product", "_relative", "data_lines", "group_of", "module_name",
    "module_of", "package_of", "planted", "product_trees", "suite_trees",
    "_arg", "_call_name", "_import_time", "_is_type_checking", "_literal", "last_name", "module_level",
    "AGENT_FLAT", "ASSEMBLY", "ASSEMBLY_EXECUTORS", "CLOSED", "CONTRACT", "CORE_SHARED_CONTRACT", "HEAVY_COMMON",
    "MODULE_PARTS", "NO_HEAVY_COMMON", "NOT_MODULES",
    "OWN_PACKAGES", "RULES", "STDLIB", "THIRD_PARTY", "_private", "breaks", "contract_problem", "foreign_private",
    "is_agent_contract", "is_core_contract", "is_core_shared_contract", "is_heavy_common", "part_of",
    "contract_imports", "imports", "tree_imports",
    "Imp", "Known", "imports_of", "known_of",
    "LOADER_ATTRS", "LOADER_MODULES", "LOADER_NAMES", "LOADER_STRINGS", "dynamic_tricks", "loader_tokens",
    "NoSample", "sample", "wire_dataclasses",
    "BANNED_MODULES", "PROCESS_HOME", "PROCESS_MODULES", "_under", "host_problems", "sqlite_allowed", "sqlite_use",
    "DATA_BASES", "EXCEPTION_BASES", "_base_tail", "_module_file", "inherit_bases", "inherit_problems",
    "Place", "ceiling_problems", "closed_list_problems", "counted_list_problems", "total_problems",
    "ClassHome", "Shape", "class_home", "shape_of",
    "Flow", "flow_of", "reach",
    "evcatalog", "reasons", "sqlscan", "statekeys",
]
