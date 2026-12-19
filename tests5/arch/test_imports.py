"""Сторож направления импортов между частями.

Части говорят друг с другом только по проводу: `proto` — сам провод и словарь
типов, `common` — помощники без состояния, `render` — тексты событий; `core`
(хост, root) и `agent` (данные и логика) друг друга не исполняют. Правила:

    proto  → proto, common            и стандартная библиотека, ничего стороннего
    common → common                   и стандартная библиотека, yaml / ruamel
    render → proto, common, render
    core   → proto, common, core      и стандартная библиотека, только PyNaCl
    agent  → proto, common, render, agent и договоры модулей core
             (`core.<модуль>….api` / `….model`, не общий слой, не `_…`)
             и общий договор службы хоста `core.model` (исход `Ran`, причины)
    bot    → proto, common, render, bot и договоры модулей агента
             (`agent.<модуль>….api` / `….model`: не `needs`, не тела, не `agent.serve`,
             `agent.kernel`, `agent.wire`, `agent.roles`); сторонние — aiogram и aiohttp
    upgrade42 → proto, common, upgrade42   и стандартная библиотека: разовая программа переноса с 4.2.0;
             её саму не импортирует ни одна часть; объявления 5.0.0 (роли, сбор схемы и настроек) — только её `target`
    aiogram — только часть бота; агент и прочие части бота не импортируют

В счёт идут ленивые импорты внутри функций, относительные и строковые
(`importlib.import_module("…", "пакет")`, `__import__("…")`, позиционно и по
имени), а также цепочки атрибутов от импортированных имён
(`devices.store.insert()` после `from awgbot.agent import devices`).

Внутри частей с модулями (agent, core) чужой модуль — только `api` и `model`:
ни сам пакет `<X>` (его `__init__`), ни `<X>.store`, `<X>.jobs`, `<X>.events` и
прочее — импортом и цепочкой атрибутов. Ядро агента (`agent.kernel`), провод агента
(`agent.wire`), общие слои core и плоские файлы частей — не модули: у них закрыты только
`store` и `_…`. Сборка части (`core/server.py`, `main.py`, пакет `agent/roles/`) берёт исполнение
модулей своей части, а из закрытого — только исполнителей портов `_host`, `_net`, `_files`.

Найденное нарушение не прикрывается ничем: перечня исключений нет.
Механика загрузки кода — `test_imports_loader.py`, договоры агента —
`test_imports_contract.py`, опасные средства хоста — `test_imports_host.py`.

Цена ошибки: импорт агента из core затянет в процесс root всю логику с её
зависимостями — то, ради чего root отделён, теряется молча.
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, breaks, imports, module_name
from tests5.kit.arch.parts import THIRD_PARTY_AT


def _sources() -> list[Path]:
    return [p for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts]


def _violations() -> dict[str, list[str]]:
    """{«источник -> цель»: [«файл:строка (почему)», …]} по всему пакету."""
    out: dict[str, list[str]] = {}
    for path in _sources():
        mod = module_name(path)
        for imp in imports(path):
            why = breaks(mod, imp.target)
            if why is not None:
                out.setdefault(f"{mod} -> {imp.target}", []).append(f"{path.relative_to(ROOT)}:{imp.line} ({why})")
    return out


def test_no_import_breaks_the_direction():
    found = _violations()
    assert not found, ("импорт против направления частей или мимо договора чужого модуля — разведи через провод "
                       "(proto) или договор модуля:\n  "
                       + "\n  ".join(f"{k}: {', '.join(v)}" for k, v in sorted(found.items())))


def test_the_walk_sees_the_whole_package():
    """Сторож не зелёный по пустоте: обход видит пакет целиком, и подложенное нарушение в
    настоящем файле части ловится."""
    files = _sources()
    assert len(files) >= 800, f"обход видит {len(files)} файлов пакета"
    sample = next(p for p in files if module_name(p).startswith("awgbot.proto."))
    src = sample.read_text(encoding="utf-8") + "\nfrom awgbot.agent.kernel import db\n"
    assert any(breaks(module_name(sample), i.target) for i in imports(sample, src))


def test_the_scan_sees_lazy_relative_type_checking_and_string_imports():
    """Сторож сторожа: ленивый, относительный, под TYPE_CHECKING и строковый импорт
    находятся; упоминание в строке-докстринге и пакет с похожим именем — нет."""
    probe = PKG / "proto" / "probe.py"
    src = ('"""Раньше бралось из awgbot.agent.notify."""\n'
           "from typing import TYPE_CHECKING\n"
           "if TYPE_CHECKING:\n    from awgbot.agent.kernel.db import Kernel\n"
           "def f():\n    from awgbot.core import dispatch\n    return dispatch\n"
           "def g():\n    from ..render import clock\n    return clock\n"
           "def h():\n    import importlib\n    return importlib.import_module('awgbot.agent.users.api')\n"
           "def k():\n    return __import__('aiogram')\n"
           "def m():\n    from . import codec\n    from awgbot.botany import leaf\n    return codec, leaf\n")
    found = [i.target for i in imports(probe, src)]
    assert "awgbot.agent.kernel.db" in found, found
    assert "awgbot.core.dispatch" in found, found
    assert "awgbot.render.clock" in found, "относительный «..render» разрешается от пакета файла"
    assert "awgbot.agent.users.api" in found and "aiogram" in found, found
    assert "awgbot.proto.codec" in found, found
    mod = module_name(probe)
    hits = sorted(t for t in found if breaks(mod, t))
    assert hits == ["aiogram", "awgbot.agent.kernel.db", "awgbot.agent.users.api", "awgbot.botany.leaf",
                    "awgbot.core.dispatch", "awgbot.render.clock"], hits
    assert not any("notify" in t for t in found), "докстринг — не импорт"


def test_string_imports_resolve_against_the_named_package():
    """`import_module('.store', 'пакет')` и `package=` разрешаются от названного
    пакета, а не от пакета файла; имя по ключу `name=` — тоже импорт."""
    probe = PKG / "agent" / "zzscr" / "probe.py"
    src = textwrap.dedent("""
        import importlib
        importlib.import_module('.store', 'awgbot.agent.devices')
        importlib.import_module('..zzfw.ops', package='awgbot.core.zziface')
        importlib.import_module(name='awgbot.core.zziface.store')
        __import__(name='aiogram')
        importlib.import_module('.texts')
    """)
    found = [i.target for i in imports(probe, src)][1:]          # первый — сам importlib
    assert found == ["awgbot.agent.devices.store", "awgbot.core.zzfw.ops", "awgbot.core.zziface.store",
                     "aiogram", "awgbot.agent.zzscr.texts"], found
    assert all(breaks(module_name(probe), t) for t in found[:4]), "ни чужое хранилище, ни исполнение core"
    assert breaks(module_name(probe), found[4]) is None, "своё — можно"


@pytest.mark.parametrize("source, target, bad", [
    ("awgbot.proto.frame", "awgbot.common.log", False),
    ("awgbot.proto.frame", "awgbot.render", True),
    ("awgbot.proto.frame", "awgbot.__version__", True),
    ("awgbot.common.version", "awgbot.__version__", False),
    ("awgbot.render.fmt", "awgbot.agent.devices.model", True),
    ("awgbot.proto.frame", "yaml", True),
    ("awgbot.common.conflayout", "ruamel.yaml", True),
    ("awgbot.common.conflayout", "yaml", True),
    ("awgbot.common.conflayout", "awgbot.proto.types", True),
    ("awgbot.common.config", "requests", True),
    ("awgbot.render", "awgbot.proto.types", False),
    ("awgbot.render.fmt", "awgbot.agent", True),
    ("awgbot.core.fw", "awgbot.agent.enums", True),
    ("awgbot.core.fw", "awgbot.agent.devices.api", True),
    ("awgbot.core.fw", "yaml", True),
    ("awgbot.core.fw", "nacl.signing", False),
    ("awgbot.core.fw", "subprocess", False),
    ("awgbot.agent.users", "awgbot.render.fmt", False),
    ("awgbot.agent.users", "awgbot.core", True),
    ("awgbot.agent.users", "aiogram.types", True),
    ("awgbot.__main__", "aiogram", True),
    # config читает окружение установки при импорте
    ("awgbot.proto.hello", "awgbot.common.config", True),
    ("awgbot.core.fw", "awgbot.common.config", True),
    ("awgbot.render.fmt", "awgbot.common.config", True),
    ("awgbot.proto.hello", "awgbot.common.version", False),
    ("awgbot.core.fw", "awgbot.common.clock", False),
    ("awgbot.render.fmt", "awgbot.common.timeouts", False),
    ("awgbot.agent.users.jobs", "awgbot.common.config", False),
    # Имена модулей в самопроверках — заведомо несуществующие (zz…): разбор ветвится
    # по существованию модуля на диске, и настоящие agent/devices/ его не сдвинут.
    # чужое хранилище и закрытое
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store.rows", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev._apply", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzslot.link._wire", True),
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev.store", False),
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev._apply", False),
    ("awgbot.agent.zzdev.api", "awgbot.agent.zzusr.api", False),
    ("awgbot.agent.zzdev.api", "awgbot.agent.zzusr.model", False),
    ("awgbot.agent.enums", "awgbot.agent.zzdev.store", False),            # плоский файл агента
    ("awgbot.core.zzfw.api", "awgbot.core.zziface._apply", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zzfw._rules", False),
    # чужой модуль — только договор: api и model, в том числе вложенного модуля
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev", True),
    ("awgbot.agent.zzusr", "awgbot.agent.zzdev", True),
    ("awgbot.agent", "awgbot.agent.zzdev", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent._shared", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.api", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.model", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.jobs", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.events", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.rules", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.api._x", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzchan.zztg.api", False),    # вложенный модуль
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzres.zzquo.model", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzres.zzquo", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store.model", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.jobs.api", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.events.api", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev._in.api", True),
    ("awgbot.agent.zzres.zzpair", "awgbot.agent.zzres.zzquo.store", False),  # свой модуль — верхний пакет
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.apply", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.api", False),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.model", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.kernel", False),            # ядро агента — не модуль
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.kernel.db", False),
    ("awgbot.core.zzfw.api", "awgbot.core.os", False),                    # общие слои core — не модули
    ("awgbot.core.zzfw.api", "awgbot.core.os.run", False),
    ("awgbot.core.zzfw.api", "awgbot.core.keys", False),
    ("awgbot.core.zzfw.api", "awgbot.core.os._spawn", True),              # закрытое — и у общего слоя
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.enums", False),             # плоский файл агента
    ("awgbot.core.zzfw.api", "awgbot.core.compat", False),                # плоский файл части
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev", False),             # свой модуль
    # агент из core — тот же договор: он клиент core, исполнение core ему не нужно
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.api", False),
    ("awgbot.agent.kernel.zzclient", "awgbot.core.zziface.model", False),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zzfw.host.api", False),       # вложенный модуль
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.ops", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface", True),              # пакет модуля целиком
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.store.model", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.api._x", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.os", True),                   # общий слой core — не модуль с договором
    ("awgbot.agent.zzdev.ops", "awgbot.core.os.api", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.server", True),               # плоский файл части
    ("awgbot.agent.zzdev.ops", "awgbot.core.compat", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core._x.api", True),
    ("awgbot.core.zzfw.ops", "awgbot.agent.zzdev.api", True),             # обратно — нельзя: core агента не знает
    ("awgbot.render.zzx", "awgbot.core.zziface.api", True),
    # сборка части (ASSEMBLY): плоский файл прямо в пакете части берёт исполнение своих модулей
    ("awgbot.core.server", "awgbot.core.zziface.ops", False),
    ("awgbot.core.main", "awgbot.core.zziface.ops", False),
    ("awgbot.agent.main", "awgbot.agent.zzdev.ops", False),
    ("awgbot.core.server", "awgbot.core.zzfw.host.apply", False),
    ("awgbot.core.server", "awgbot.core.zziface._impl", True),            # закрытое — и сборке нельзя
    ("awgbot.core.main", "awgbot.core.zziface._impl", True),
    ("awgbot.agent.main", "awgbot.agent.zzdev._apply", True),
    ("awgbot.core.server", "awgbot.core.zzfw.host._apply", True),
    ("awgbot.core.server", "awgbot.core._x", True),
    ("awgbot.core.server", "awgbot.agent.zzdev.ops", True),               # чужая часть — отказ направления
    ("awgbot.core.zzfw.server", "awgbot.core.zziface.ops", True),         # то же имя глубже — не сборка
    ("awgbot.core.zzfw.main", "awgbot.core.zziface.ops", True),
    ("awgbot.core.tick", "awgbot.core.zziface.ops", True),                # другое имя — не сборка
    # провод агента — общий слой: словари провода берут обе стороны канала, закрытое и store — нет
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire.zzchan", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire.zzchan.words", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire.envelope", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire.gwchan._shape", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire._shape", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.wire.zzchan.store", True),
    # общий договор службы хоста — ровно core.model, не прочие плоские файлы core
    ("awgbot.agent.zzdev.ops", "awgbot.core.model", False),
    ("awgbot.agent.zzdev.ops", "awgbot.core.model.Ran", False),
    ("awgbot.agent.kernel.zzclient", "awgbot.core.model.HostWhy", False),
    ("awgbot.agent.zzdev.ops", "awgbot.core.model._x", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.dispatch", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.dispatch.classify", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zzmodel", True),
    ("awgbot.render.zzx", "awgbot.core.model", True),                     # исключение — только агенту
    # сборка агента roles: исполнение своих модулей и исполнители их портов (_host, _net, _files)
    ("awgbot.agent.roles", "awgbot.agent.zzdev.ops", False),
    ("awgbot.agent.roles", "awgbot.agent.zzgw.zzlan._host.core.Core", False),
    ("awgbot.agent.roles", "awgbot.agent.zznotify.zzmail._net.Smtp", False),
    ("awgbot.agent.roles", "awgbot.agent.zzset._files.Files", False),
    ("awgbot.agent.roles", "awgbot.agent.zzdev._host", False),
    ("awgbot.core.server", "awgbot.core.zziface._host.Run", False),
    ("awgbot.agent.roles", "awgbot.agent.zzdev._ctx", True),              # прочее закрытое — нельзя
    ("awgbot.agent.roles", "awgbot.agent.zzdev._relay.Relay", True),
    ("awgbot.agent.roles", "awgbot.agent.zzdev._ctx._host", True),
    ("awgbot.agent.roles", "awgbot.agent._host", True),                   # закрытое на месте модуля
    ("awgbot.agent.roles", "awgbot.core.zziface._host", True),            # чужая часть
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev._host", True),        # не сборка — чужой исполнитель нельзя
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzgw.zzlan._host.core.Core", True),
    ("awgbot.agent.zzusr.roles", "awgbot.agent.zzdev._host", True),       # то же имя глубже — не сборка
    # сборка ролей — пакет: каждый его файл — сборка; сборка-файл core глубже не бывает
    ("awgbot.agent.roles.gateway", "awgbot.agent.zzdev._host", False),
    ("awgbot.agent.roles.server", "awgbot.agent.zznotify.zzmail._net.Smtp", False),
    ("awgbot.agent.roles.server", "awgbot.agent.zzdev.build", False),
    ("awgbot.agent.roles.gateway", "awgbot.agent.zzdev._ctx", True),
    ("awgbot.agent.roles.server", "awgbot.core.zziface._host", True),
    ("awgbot.core.server.zz", "awgbot.core.zziface._host", True),
    # договорную часть пакета ролей берут провод и ядро агента, закрытое пакета — нет
    ("awgbot.agent.zzserve", "awgbot.agent.roles.Assembled", False),
    ("awgbot.agent.zzserve", "awgbot.agent.roles._apis", True),
    # бот — клиент агента: от агента только договоры модулей, тела и общие слои — нет
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr.api", False),
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr.model", False),
    ("awgbot.bot.zzshow", "awgbot.agent.zzchan.zztg.api", False),         # вложенный модуль
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr.needs", True),              # порт — между модулями агента
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr.ops", True),                # тело агента
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr", True),
    ("awgbot.bot.zzshow", "awgbot.agent", True),
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr.store.api", True),
    ("awgbot.bot.zzshow", "awgbot.agent.zzusr._x.model", True),
    ("awgbot.bot.zzshow", "awgbot.agent.serve", True),                    # провод агента
    ("awgbot.bot.zzshow", "awgbot.agent.serve.model", True),              # плоский файл — не модуль с договором
    ("awgbot.bot.zzshow", "awgbot.agent.kernel.api", True),
    ("awgbot.bot.zzshow", "awgbot.agent.wire.envelope", True),
    ("awgbot.bot.zzshow", "awgbot.agent.roles.api", True),
    ("awgbot.bot.zzshow", "awgbot.agent.enums", True),
    ("awgbot.bot.zzshow", "awgbot.core.zziface.api", True),               # core — не боту
    ("awgbot.bot.zzshow", "awgbot.core.model", True),
    ("awgbot.bot.zzshow", "awgbot.proto.client", False),
    ("awgbot.bot.zzshow", "awgbot.render.textfmt", False),
    ("awgbot.bot.zzshow", "awgbot.common.log", False),
    ("awgbot.bot.zzshow", "awgbot.bot.zzstore", False),
    ("awgbot.bot.zzshow", "aiogram.types", False),
    ("awgbot.bot.zzshow", "aiohttp", False),
    ("awgbot.bot.zzshow", "yaml", True),
    ("awgbot.bot.zzshow", "qrcode", True),
    ("awgbot.bot.qr", "qrcode", False),                                   # QR выдачи — только этому модулю
    ("awgbot.bot.qr", "PIL", False),
    ("awgbot.bot.display", "ruamel.yaml", False),                         # свой файл показа — только этому модулю
    ("awgbot.bot.display", "yaml", True),                                 # PyYAML — не боту
    ("awgbot.bot.show", "ruamel.yaml", True),
    # агент и прочие части бота не знают; aiogram — только боту
    ("awgbot.agent.zzusr.ops", "awgbot.bot", True),
    ("awgbot.agent.zzusr.api", "awgbot.bot.zzshow", True),
    ("awgbot.core.zzfw", "awgbot.bot.zzshow", True),
    ("awgbot.render.zzx", "awgbot.bot", True),
    ("awgbot.render.zzx", "aiogram", True),
    ("awgbot.proto.zzx", "aiogram.types", True),
    ("awgbot.proto.zzx", "aiohttp", True),
    # программа переноса: ни исполнения, ни договоров частей, и никто не берёт её
    ("awgbot.upgrade42.check", "awgbot.upgrade42.source.db", False),
    ("awgbot.upgrade42.check", "awgbot.proto.types", False),
    ("awgbot.upgrade42.check", "awgbot.common.net4", False),
    ("awgbot.upgrade42.check", "awgbot.common.config", True),
    ("awgbot.upgrade42.check", "awgbot.core.model", True),
    ("awgbot.upgrade42.check", "awgbot.core.zzfw.api", True),
    ("awgbot.upgrade42.check", "awgbot.agent.zzusr.model", True),
    ("awgbot.upgrade42.check", "awgbot.agent.kernel.schema", True),
    ("awgbot.upgrade42.check", "awgbot.render", True),
    ("awgbot.upgrade42.check", "aiogram", True),
    ("awgbot.upgrade42.check", "yaml", True),
    ("awgbot.upgrade42.source.conf", "yaml", False),                      # настройки 4.2.0 — только этому модулю
    ("awgbot.upgrade42.source.conf", "ruamel.yaml", True),
    ("awgbot.upgrade42.target", "awgbot.agent.roles", False),              # объявления 5.0.0 — только этому модулю
    ("awgbot.upgrade42.target", "awgbot.agent.kernel.schema", False),
    ("awgbot.upgrade42.target", "awgbot.agent.settings.model", False),
    ("awgbot.upgrade42.target", "awgbot.core.link.allow", False),
    ("awgbot.upgrade42.target", "awgbot.core.link.slot", True),
    ("awgbot.upgrade42.check", "awgbot.core.link.allow", True),
    ("awgbot.upgrade42.target", "awgbot.agent.settings.api", True),
    ("awgbot.upgrade42.target", "awgbot.agent.kernel.db", False),          # пробная сборка роли над копией базы
    ("awgbot.upgrade42.target", "awgbot.agent.roles.server", False),
    ("awgbot.upgrade42.target", "awgbot.agent.kernel.events.Queue", False),
    ("awgbot.upgrade42.target", "awgbot.agent.kernel.idem", True),
    ("awgbot.upgrade42.target", "awgbot.agent.main", True),
    ("awgbot.upgrade42.verify", "awgbot.agent.kernel.db", True),
    ("awgbot.upgrade42.verify.files", "yaml", False),
    ("awgbot.upgrade42.verify.state", "yaml", True),
    ("awgbot.upgrade42.target", "awgbot.agent.users.store.schema", True),
    ("awgbot.upgrade42.move.db", "awgbot.agent.roles", True),
    ("awgbot.agent.backups", "awgbot.upgrade42.source.db", True),
    ("awgbot.core.zzfw", "awgbot.upgrade42", True),
    ("awgbot.bot.zzshow", "awgbot.upgrade42.check", True),
    ("awgbot.common.config", "awgbot.upgrade42.check", True),
])
def test_the_rules_follow_the_table(source, target, bad):
    """Таблица правил — по шапке файла: часть, цель, сторонний пакет, договор модуля."""
    assert (breaks(source, target) is not None) is bad, (source, target, breaks(source, target))


def test_every_package_granted_to_one_module_is_really_imported_there():
    """Исключение «сторонний пакет одному модулю» не переживает своего модуля: пакет из записи модуль на деле
    импортирует, иначе запись — дыра для следующего, кто придёт с тем же пакетом."""
    assert THIRD_PARTY_AT, "перечень пуст — проверке не на чем стоять"
    for mod, packages in THIRD_PARTY_AT.items():
        path = ROOT / (mod.replace(".", "/") + ".py")
        assert path.is_file(), f"{mod}: модуля записи нет"
        tops = {imp.target.split(".")[0] for imp in imports(path)}
        assert packages <= tops, f"{mod}: не импортирует {sorted(packages - tops)}"


def test_assembly_does_not_lift_the_direction_between_parts():
    """Сборка core не тянет исполнение агента: отказ — по направлению частей,
    исключение сборки его не снимает."""
    why = breaks("awgbot.core.server", "awgbot.agent.zzdev.ops")
    assert why is not None and why.startswith("core → agent"), why


FOREIGN_SOURCE = PKG / "agent" / "zzusr" / "probe.py"
BOT_SOURCE = PKG / "bot" / "zzshow" / "probe.py"


@pytest.mark.parametrize("src, flagged", [
    ("from awgbot.agent.zzusr import api\napi.Api.get\n", []),
    ("from awgbot.agent.zzusr import api\napi._cache.clear()\n", ["awgbot.agent.zzusr.api._cache.clear"]),
    ("import awgbot.agent.zzusr.api\nawgbot.agent.zzusr.store.insert()\n", ["awgbot.agent.zzusr.store.insert"]),
    # пакет агента целиком — тоже не договор: боту он нарушение и сам по себе
    ("from awgbot.agent import zzusr\nzzusr.ops.run()\n",
     ["awgbot.agent", "awgbot.agent.zzusr", "awgbot.agent.zzusr.ops.run"]),
    ("from awgbot.agent.zzusr import needs\n", ["awgbot.agent.zzusr.needs"]),
])
def test_the_bot_reaches_the_agent_only_through_contracts(src, flagged):
    """Импорт договора агента боту законен, а закрытое и тела за ним, достанные цепочкой атрибутов, —
    нет: цепочка от импортированного имени судится как импорт."""
    mod = module_name(BOT_SOURCE)
    got = [i.target for i in imports(BOT_SOURCE, src) if breaks(mod, i.target)]
    assert got == flagged, (src, got)


@pytest.mark.parametrize("src, flagged", [
    # чужой модуль импортом пакета (целиком), хранилище — атрибутом
    ("from awgbot.agent import zzdev\nzzdev.store.insert()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.insert"]),
    ("from awgbot.agent import zzdev as d\nd.store.rows.insert()\n",
     ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.rows.insert"]),
    # законный договор импортом, хранилище — полным путём атрибута
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.store.insert()\n", ["awgbot.agent.zzdev.store.insert"]),
    ("import awgbot.agent.zzdev.api as dev\ndev._apply()\n", ["awgbot.agent.zzdev.api._apply"]),
    ("from awgbot.agent.zzdev import api\napi._cache.clear()\n", ["awgbot.agent.zzdev.api._cache.clear"]),
    ("from .. import zzdev\nzzdev.store.insert()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.insert"]),
    ("def f():\n    from awgbot.agent import zzslot\n    return zzslot.link._wire\n",
     ["awgbot.agent.zzslot", "awgbot.agent.zzslot.link._wire"]),
    # чужой модуль целиком
    ("import awgbot.agent.zzdev\n", ["awgbot.agent.zzdev"]),
    # чисто: договор чужого модуля (и вложенного), своё хранилище, ядро, чужие имена без импорта
    ("from awgbot.agent.zzdev import api\napi.list_devices()\n", []),
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.api.list_devices()\n", []),
    ("from awgbot.agent.zzchan.zztg import api\napi.Api.send\n", []),
    ("from awgbot.agent.zzusr import store\nstore.insert()\n", []),
    ("from . import store\nstore.insert()\n", []),
    ("from awgbot.agent.kernel import db\ndb.connect()\n", []),
    # чужой модуль — только api и model: jobs, events и прочее — нет
    ("from awgbot.agent.zzdev import jobs\njobs.run()\n", ["awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev.jobs.run"]),
    ("from awgbot.agent import zzdev\nzzdev.jobs.run()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.jobs.run"]),
    ("import awgbot.agent.zzdev.events\n", ["awgbot.agent.zzdev.events"]),
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.events.emit()\n", ["awgbot.agent.zzdev.events.emit"]),
    ("from awgbot.core.zziface import apply\n", ["awgbot.core.zziface.apply"]),
    ("zzdev.store.insert()\n", []),
    # общий договор службы хоста: имя из него — договор, закрытое — нет
    ("from awgbot.core.model import Ran\nRan(end='ok')\n", []),
    ("from awgbot.core import model\nmodel.Ran\nmodel._x\n", ["awgbot.core.model._x"]),
    ("self.store.insert()\n", []),
])
def test_attribute_chains_resolve_to_the_foreign_store(src, flagged):
    """Импорт законный, а хранилище, такты или события чужого модуля достаются
    атрибутом: цепочка от импортированного имени разворачивается в полный путь
    и судится как импорт (от чужого модуля — только api и model); без связи с
    импортом (`self.store`, имя ниоткуда) — не путь."""
    mod = module_name(FOREIGN_SOURCE)
    got = [i.target for i in imports(FOREIGN_SOURCE, src) if breaks(mod, i.target)]
    assert got == flagged, (src, got)


@pytest.fixture
def real_contract(tmp_path):
    """Подставное дерево с настоящими файлами договора: имя, взятое из `api.py`,
    разбор отличает от подмодуля только по диску."""
    for rel in ("__init__.py", "agent/__init__.py", "agent/zzdev/__init__.py", "agent/zzdev/api.py",
                "agent/zzdev/store.py", "agent/zzusr/__init__.py"):
        f = tmp_path / "awgbot" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("src, flagged", [
    ("from awgbot.agent.zzdev.api import store\nhelper(store)\n", ["awgbot.agent.zzdev.api.store"]),
    ("from awgbot.agent.zzdev.api import _impl\n", ["awgbot.agent.zzdev.api._impl"]),
    ("from awgbot.agent.zzdev.api import Api\n", []),
    ("from awgbot.agent.zzdev import store\n", ["awgbot.agent.zzdev.store"]),
])
def test_names_taken_from_a_contract_are_judged_like_paths(real_contract, src, flagged):
    """Договор импортирован законно, а из него берут то, что он лишь
    переэкспортирует, — хранилище или закрытое."""
    root = real_contract
    path = root / "awgbot" / "agent" / "zzusr" / "probe.py"
    mod = module_name(path, root)
    got = [i.target for i in imports(path, src, root=root) if breaks(mod, i.target)]
    assert got == flagged, (src, got)
