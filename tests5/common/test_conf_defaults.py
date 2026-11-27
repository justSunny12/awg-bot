"""Умолчание каждой объявленной настройки равно её значению в шаблоне поставки `conf/agent/**`, `conf/bot/**`.

Цена ошибки: администратор убирает ключ из файла (или файл приходит без него после правки руками) и получает
не то, что стояло в шаблоне, а умолчание кода — например, ни одного предупреждения о конце подписки;
расхождение видно только на хосте, где ключа нет.

Сравнение — по значению: перечень в файле (список YAML) и кортеж в коде — одно и то же. Исключения — закрытым
перечнем с причиной; потолок только снижается.
"""
from __future__ import annotations

from typing import Final

import yaml

from awgbot.agent.kernel.conf import Files
from tests5.common._declared import ROOT, declared

CONF = ROOT / "conf"

EXCEPTIONS: Final = {
    # настройка ящика: в шаблоне — пример, без него ящика нет вовсе
    "email.imap_host": "умолчание пустое: ящик не подключён",
    "email.smtp_host": "умолчание пустое: ящик не подключён",
    # значения этого хоста: в шаблоне без значения, заполняет установщик
    "app.network.server_host": "в шаблоне без значения",
    "app.network.self_host": "в шаблоне без значения",
    "app.network.server_port": "в шаблоне без значения",
    # пустое умолчание несёт смысл, которого нет у значения шаблона
    "app.network.subnet_cidr": "пусто — вывести подсеть из префикса app.network.subnet_prefix",
    "subscription.period_labels": "слова — из файла, в агенте слов нет",
}
CEILING: Final = 7


def _same(value: object) -> object:
    if isinstance(value, (list, tuple)):
        return [_same(v) for v in value]
    if isinstance(value, dict):
        return {k: _same(v) for k, v in value.items()}
    return value


def _leaves(doc: object, path: str) -> list[tuple[str, object]]:
    if isinstance(doc, dict) and doc:
        return [leaf for k, v in doc.items() for leaf in _leaves(v, f"{path}.{k}" if path else str(k))]
    return [(path, doc)]


def _shipped() -> dict[str, object]:
    """Ключ «основа.путь» → значение шаблона: агента — через ядро настроек (как его читает агент), бота — листьями
    файла под основой его раздела."""
    decls = declared()
    files = Files(CONF)
    files.declare(list(decls.values()))
    out: dict[str, object] = {k: v for content in files.files().values() for k, v in content.items()}
    assert files.broken() == {}
    for path in sorted((CONF / "bot").glob("*.yaml")):
        out.update(_leaves(yaml.safe_load(path.read_text(encoding="utf-8")), ""))
    return out


def test_the_default_of_every_declared_key_is_its_value_in_the_template():
    decls = declared()
    shipped = {k: v for k, v in _shipped().items() if k in decls}
    # в шаблонах агента 95 объявленных ключей (на 11.2026); ключи показа бота объявлений пока не имеют
    assert len(shipped) >= 90, "сторож видит мало ключей шаблона — сбор устарел"
    wrong = sorted(f"{k}: в шаблоне {v!r}, умолчание {getattr(decls[k], 'default')!r}"
                   for k, v in shipped.items()
                   if k not in EXCEPTIONS and _same(v) != _same(getattr(decls[k], "default")))
    assert wrong == []


def test_the_exceptions_are_real_and_only_go_down():
    decls = declared()
    shipped = _shipped()
    assert len(EXCEPTIONS) <= CEILING, "перечень исключений растёт — умолчание должно равняться шаблону"
    stale = sorted(k for k in EXCEPTIONS
                   if k not in shipped or _same(shipped[k]) == _same(getattr(decls[k], "default")))
    assert stale == [], "исключение без расхождения — убери его и снизь потолок"


def test_the_subnet_default_is_empty_and_the_thresholds_default_to_the_template():
    from awgbot.agent.peers import model as peers_model
    from awgbot.agent.subscription import model as sub_model
    # пустая подсеть — «вывести из префикса», а не «подсети нет»
    assert peers_model.SUBNET_CIDR.default == ""
    assert sub_model.KIND_LABELS.default == {}
    assert [m for m, _ in sub_model.THRESHOLDS.default] == [43200, 20160, 10080, 1440, 120]
