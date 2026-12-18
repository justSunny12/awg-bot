"""events.py — шаблоны событий: реестр на тройку (событие, вариант, адресат).

Событие несёт только имя, вариант и поля; слова для человека рисует шаблон.
Шаблон — функция «что показать → размеченный текст»: разметка — та же, что
понимают интерфейсы (HTML Telegram), ссылки на сущности — метками
`<a data-ref="profile:12">…</a>` (адрес подставляет интерфейс: у ссылки в
Telegram он строится по имени бота; где ссылку поставить нельзя, метка
снимается). Простая форма — для письма: размеченная без тегов; шаблон может
дать свою.

Ветвлений по причине и адресату в шаблоне нет: выбор шаблона — по трём ключам
из закрытых списков каталога, и сторож доказывает, что таблица полна. Шаблоны
областей лежат модулями `render/<область>…` и называются декоратором
`template`; `load()` импортирует эти модули один раз (перечень — в ней самой:
импорт по имени-строке частям без состояния закрыт).

Пакет зависит только от `proto` и `common`.
"""
from __future__ import annotations

import threading

import html
import re
from dataclasses import dataclass
from datetime import tzinfo
from typing import Callable, Final, Iterable, Mapping

from awgbot.proto import events_load

_TAG: Final = re.compile(r"<[^>]+>")
_REF: Final = re.compile(r'<a data-ref="([a-z_]+):(-?[0-9]+)">(.*?)</a>', re.S)
_REF_KIND: Final = re.compile(r"[a-z_]+")


@dataclass(frozen=True)
class Shown:
    """Что рисует шаблон: событие, адресат и то, что нужно знать об установке."""

    kind: str
    variant: str
    role: str
    fields: Mapping[str, object]
    tz: tzinfo                                        # пояс показа установки

    def get(self, name: str, default: object = None) -> object:
        """Поле события; необязательного поля может не быть."""
        return self.fields.get(name, default)


TemplateFn = Callable[[Shown], str]


@dataclass(frozen=True)
class Template:
    """Шаблон тройки: размеченная форма и простая."""

    kind: str
    variant: str
    role: str
    fn: TemplateFn
    plain_fn: TemplateFn | None = None

    def marked(self, fields: Mapping[str, object], tz: tzinfo) -> str:
        return self.fn(Shown(self.kind, self.variant, self.role, fields, tz))

    def plain(self, fields: Mapping[str, object], tz: tzinfo) -> str:
        shown = Shown(self.kind, self.variant, self.role, fields, tz)
        return self.plain_fn(shown) if self.plain_fn is not None else plain(self.fn(shown))


_REGISTRY: dict[tuple[str, str, str], Template] = {}
_loaded: list[bool] = []
_loading: list[bool] = []                 # импорт шаблонов идёт (в этой же нити — повторный вход из импорта)
_LOAD_LOCK = threading.RLock()
_stale: set[tuple[str, str, str]] = set()   # тройки сорванной загрузки: модуль назовёт их ещё раз при повторе


class TemplateError(ValueError):
    """Шаблон назван не по каталогу или дважды."""


def template(kind: str, *, variants: Iterable[str] | None = None, roles: Iterable[str] | None = None,
             plain_fn: TemplateFn | None = None) -> Callable[[TemplateFn], TemplateFn]:
    """Назвать функцию шаблоном события `kind`: для вариантов `variants` (не названы — для всех
    вариантов записи; у события без вариантов — для него самого) и ролей `roles` (не названы —
    для всех адресатов варианта по каталогу). Тройка вне каталога и тройка, названная дважды, —
    отказ при импорте модуля шаблонов."""
    def register(fn: TemplateFn) -> TemplateFn:
        record = events_load.catalog().get(kind)
        if record is None:
            raise TemplateError(f"шаблон события {kind!r}: имени нет в каталоге")
        names = tuple(variants) if variants is not None else (record.variants or ("",))
        for variant in names:
            if variant not in record.variants and (variant or record.variants):
                raise TemplateError(f"шаблон события {kind!r}: варианта {variant!r} нет в перечне")
            audience = record.resolved(variant).audience
            for role in (tuple(roles) if roles is not None else audience):
                if role not in audience:
                    raise TemplateError(f"шаблон события {kind}.{variant}: роли {role!r} нет среди адресатов")
                key = (kind, variant, role)
                if key in _REGISTRY and key not in _stale:
                    raise TemplateError(f"шаблон тройки {key} назван дважды")
                _REGISTRY[key] = Template(kind, variant, role, fn, plain_fn)
        return fn
    return register


def load() -> None:
    """Импортировать модули шаблонов (один раз на процесс). Отметка «загружено» ставится после
    импортов и под замком: вторая нить, пришедшая за шаблоном, пока первая импортирует, ждёт
    полного реестра, а не получает «шаблона нет» (человеку ушла бы запасная строка с именем).

    Всё или ничего: пока загрузка не дошла до конца, `find` и `registered` отказывают тем же
    отказом, а не отдают половину реестра. Модуль, упавший на середине, уже назвал свои первые
    тройки и при повторе импортируется заново: эти тройки помечены как оставшиеся от сорванной
    попытки и называются ещё раз без отказа «назван дважды» — иначе отказ стал бы вечным и
    заслонил настоящую причину."""
    if _loaded:
        return
    with _LOAD_LOCK:
        if _loaded or _loading:           # уже загружено; или повторный вход из самого импорта
            return
        _loading.append(True)
        keys = set(_REGISTRY)
        try:
            from awgbot.render import backup  # noqa: F401 — модуль называет свои шаблоны при импорте
            from awgbot.render import (device, dns, firewall, health, interface, migration, profile,  # noqa: F401
                                       service, subscription, traffic)
            from awgbot.render import restore  # noqa: F401
            from awgbot.render import updates  # noqa: F401
            from awgbot.render import regional  # noqa: F401
            from awgbot.render.gateway import drift, server  # noqa: F401
            from awgbot.render.gateway import doc, own  # noqa: F401
            from awgbot.render.gateway import join  # noqa: F401
            from awgbot.render import fleet  # noqa: F401
            from awgbot.render import remarks  # noqa: F401
        except BaseException:
            _stale.update(set(_REGISTRY) - keys)
            raise
        finally:
            _loading.clear()
        _stale.clear()
        _loaded.append(True)


def find(kind: str, variant: str, role: str) -> Template | None:
    """Шаблон тройки; `None` — тройка ещё не переведена на шаблоны."""
    load()
    return _REGISTRY.get((kind, variant, role))


def registered() -> Mapping[tuple[str, str, str], Template]:
    """Все названные тройки (сторожу полноты и эталонам)."""
    load()
    return dict(_REGISTRY)


def triples() -> list[tuple[str, str, str]]:
    """Все допустимые тройки каталога: событие, вариант (у события с вариантами — каждый), адресат."""
    out = []
    for kind, record in events_load.catalog().items():
        for variant in (record.variants or ("",)):
            out += [(kind, variant, role) for role in record.resolved(variant).audience]
    return out


# ── формы ────────────────────────────────────────────────────────────────────

def plain(marked: str) -> str:
    """Простая форма из размеченной: без тегов, сущности — знаками."""
    return html.unescape(_TAG.sub("", marked))


def ref(kind: str, ident: int, text: str) -> str:
    """Ссылка на сущность меткой: адрес подставит интерфейс (`resolve_refs`). `text` — уже
    размеченный (экранированный) текст ссылки."""
    if _REF_KIND.fullmatch(kind) is None:
        raise ValueError(f"вид ссылки {kind!r} не по форме")
    return f'<a data-ref="{kind}:{int(ident)}">{text}</a>'


def resolve_refs(marked: str, href: Callable[[str, int], str | None]) -> str:
    """Метки ссылок — адресами интерфейса: `href(вид, номер)` даёт адрес или `None` (ссылку
    поставить нельзя — остаётся текст)."""
    def put(found: re.Match[str]) -> str:
        url = href(found.group(1), int(found.group(2)))
        if not url:
            return found.group(3)
        return f'<a href="{html.escape(url, quote=True)}">{found.group(3)}</a>'
    return _REF.sub(put, marked)


def from_gateway(text: str, slot: int, name: str = "", label: str = "", gone: bool = False) -> str:
    """Простая форма события шлюза, которое приняла очередь сервера (письмо и строка терминала сервера): первой
    строкой — какой шлюз сказал; имени не узнать — номер слота; шлюза, сказавшего это, больше нет (`gone`: слот
    снят или номер уже у другого шлюза) — номер с пометкой."""
    if gone:
        who = f"Шлюз {slot} (снят)"
    else:
        who = (f"Шлюз «{name}»" + (f" ({label})" if label else "")) if name else f"Шлюз {slot}"
    return f"{who}:\n{text}"


def fallback(name: str) -> str:
    """Запасной шаблон: событие не сошлось с каталогом или его тройка ещё без шаблона —
    человеку говорится, что случилось что-то с этим именем и где смотреть."""
    return f"⚠️ Событие <code>{html.escape(name, quote=False)}</code> — подробности в журнале службы"
