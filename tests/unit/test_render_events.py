"""Шаблоны событий (`awgbot/render/events.py`): реестр на тройку (событие, вариант, адресат),
две формы, метки ссылок, эталоны текста.

Эталон тройки — `tests/events/<событие>[.<вариант>].<роль>.{marked,plain}.txt`: рендер образца
полей каталога в постоянном поясе показа. Правка слов меняет эталон — дифф читает вычитка;
переснять: `python -m tests.unit.test_render_events`.

Цена ошибки: тройка каталога без шаблона — событие уходит человеку запасной строкой «событие
такое-то» вместо слов; шаблон назван не для того варианта или роли — адресат читает чужой
текст; слова поменялись незаметно — вычитка их не видела.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from pathlib import Path

import pytest

from awgbot.proto import events_load
from awgbot.render import events as rev

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ETALONS = ROOT / "tests" / "events"
TZ = timezone(timedelta(hours=5))
# троек каталога без шаблона: только убывает; ноль — когда переведены все области
MISSING_MAX = 2


def _stem(kind: str, variant: str, role: str) -> str:
    return f"{kind}.{variant}.{role}" if variant else f"{kind}.{role}"


def _render(key: tuple[str, str, str]) -> dict[str, str]:
    kind, variant, role = key
    tpl = rev.registered()[key]
    sample = events_load.catalog()[kind].sample(variant)
    return {"marked": tpl.marked(sample, TZ), "plain": tpl.plain(sample, TZ)}


# ── полнота ──────────────────────────────────────────────────────────────────

def test_every_template_is_for_a_triple_of_the_catalog():
    assert set(rev.registered()) <= set(rev.triples())


def test_the_number_of_triples_without_a_template_only_goes_down():
    missing = len(set(rev.triples()) - set(rev.registered()))
    assert missing <= MISSING_MAX, f"троек без шаблона {missing} при потолке {MISSING_MAX}: новому событию нужен шаблон"
    assert missing == MISSING_MAX, f"троек без шаблона стало {missing} — опусти потолок MISSING_MAX"


def test_every_template_has_its_etalon_in_both_forms():
    bad = []
    for key in sorted(rev.registered()):
        for form, text in _render(key).items():
            path = ETALONS / f"{_stem(*key)}.{form}.txt"
            if not path.is_file() or path.read_text(encoding="utf-8") != text + "\n":
                bad.append(path.name)
    assert not bad, "эталоны разошлись с шаблонами — пересними: python -m tests.unit.test_render_events\n" + "\n".join(bad)


def test_there_is_no_etalon_without_a_template():
    want = {f"{_stem(*key)}.{form}.txt" for key in rev.registered() for form in ("marked", "plain")}
    have = {p.name for p in ETALONS.glob("*.txt")}
    assert have <= want, f"лишние эталоны: {sorted(have - want)}"


# ── реестр ───────────────────────────────────────────────────────────────────

@pytest.fixture
def registry(monkeypatch):
    rev.load()
    monkeypatch.setattr(rev, "_REGISTRY", {})
    return rev


def _kind_with_variants() -> str:
    return next(k for k, r in events_load.catalog().items() if len(r.variants) > 1)


def test_a_template_without_variants_and_roles_serves_the_whole_record(registry):
    kind = _kind_with_variants()
    record = events_load.catalog()[kind]

    @registry.template(kind)
    def _all(s):
        return f"{s.variant}:{s.role}"

    want = {(kind, v, role) for v in record.variants for role in record.resolved(v).audience}
    assert set(registry._REGISTRY) == want
    variant = record.variants[0]
    role = record.resolved(variant).audience[0]
    assert registry._REGISTRY[(kind, variant, role)].marked({}, TZ) == f"{variant}:{role}"


def test_a_template_may_be_narrowed_to_variants_and_roles(registry):
    kind = _kind_with_variants()
    record = events_load.catalog()[kind]
    variant = record.variants[1]
    role = record.resolved(variant).audience[0]
    registry.template(kind, variants=[variant], roles=[role])(lambda s: "DUMMY")
    assert set(registry._REGISTRY) == {(kind, variant, role)}


def test_a_template_out_of_the_catalog_or_named_twice_is_refused(registry):
    kind = _kind_with_variants()
    with pytest.raises(rev.TemplateError):
        registry.template("evt_health_no_such_fact")(lambda s: "")
    with pytest.raises(rev.TemplateError):
        registry.template(kind, variants=["no_such"])(lambda s: "")
    with pytest.raises(rev.TemplateError):
        registry.template(kind, roles=["nobody"])(lambda s: "")
    registry.template(kind)(lambda s: "")
    with pytest.raises(rev.TemplateError):
        registry.template(kind, variants=[events_load.catalog()[kind].variants[0]])(lambda s: "")


def test_a_triple_without_a_template_is_not_found(registry):
    assert registry.find(_kind_with_variants(), "", "admin") is None


# ── формы и ссылки ───────────────────────────────────────────────────────────

def test_the_plain_form_drops_tags_and_keeps_the_signs(registry):
    kind = next(k for k, r in events_load.catalog().items() if not r.variants)
    role = events_load.catalog()[kind].resolved().audience[0]
    registry.template(kind)(lambda s: "<b>A &amp; B</b> &lt;c&gt;\n<code>d</code>")
    tpl = registry._REGISTRY[(kind, "", role)]
    assert tpl.plain({}, TZ) == "A & B <c>\nd"


def test_a_template_may_give_its_own_plain_form(registry):
    kind = next(k for k, r in events_load.catalog().items() if not r.variants)
    role = events_load.catalog()[kind].resolved().audience[0]
    registry.template(kind, plain_fn=lambda s: "DUMMY-plain")(lambda s: "<b>DUMMY</b>")
    tpl = registry._REGISTRY[(kind, "", role)]
    assert (tpl.marked({}, TZ), tpl.plain({}, TZ)) == ("<b>DUMMY</b>", "DUMMY-plain")


def test_reference_marks_become_addresses_or_plain_text():
    text = "x " + rev.ref("profile", 12, "«A &amp; B»") + " y " + rev.ref("slot", 3, "S")
    got = rev.resolve_refs(text, lambda kind, ident: f"https://example.org/{kind}?id={ident}&x=1" if kind == "profile"
                           else None)
    assert got == 'x <a href="https://example.org/profile?id=12&amp;x=1">«A &amp; B»</a> y S'
    assert rev.plain(text) == "x «A & B» y S"
    with pytest.raises(ValueError):
        rev.ref("Bad kind", 1, "x")


def test_the_fallback_names_the_event_and_escapes_it():
    assert "<code>evt_x&lt;y&gt;</code>" in rev.fallback("evt_x<y>")


# ── пересъёмка эталонов ──────────────────────────────────────────────────────

def _rewrite() -> int:
    ETALONS.mkdir(exist_ok=True)
    want = {}
    for key in sorted(rev.registered()):
        for form, text in _render(key).items():
            want[f"{_stem(*key)}.{form}.txt"] = text + "\n"
    for path in ETALONS.glob("*.txt"):
        if path.name not in want:
            path.unlink()
    for name, text in want.items():
        (ETALONS / name).write_text(text, encoding="utf-8")
    return len(want)


if __name__ == "__main__":
    print(f"эталонов событий: {_rewrite()} — {ETALONS.relative_to(ROOT)}")


def test_a_second_thread_waits_for_the_whole_registry_instead_of_missing_a_template(monkeypatch):
    """Две нити доставки впервые после старта берут шаблон разом: вторая ждёт, пока первая
    импортирует шаблоны, и видит полный реестр — иначе человеку ушла бы запасная строка."""
    import threading
    from awgbot.render import events as rev
    rev.load()
    full = len(rev.registered())
    monkeypatch.setattr(rev, "_loaded", [])              # как в начале процесса: ещё не загружено
    seen: list[int] = []
    with rev._LOAD_LOCK:                                 # «первая нить» посреди импорта шаблонов
        other = threading.Thread(target=lambda: seen.append(len(rev.registered())))
        other.start()
        other.join(0.3)
        assert other.is_alive() and seen == [], "вторая нить не дождалась загрузки шаблонов"
    other.join(5)
    assert seen == [full] and rev._loaded


def test_a_template_lookup_from_inside_the_load_does_not_hang(monkeypatch):
    from awgbot.render import events as rev
    rev.load()
    monkeypatch.setattr(rev, "_loaded", [])
    monkeypatch.setattr(rev, "_loading", [True])          # повторный вход из импорта той же нити
    rev.load()
    assert rev._loaded == []
