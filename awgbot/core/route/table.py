"""table.py — таблица транзита nftables: образ, текст операции, разбор ядра.

    table inet awg_bot_route {
        set vpn_u2 { type ipv4_addr }                     # адреса назначений — наполняет резолвер
        set rt_src_u2 { type ipv4_addr; elements = {…} }  # адреса устройств
        chain rt_marking {                                # правило на пару наборов
            ip saddr @rt_src_u2 ip daddr @vpn_u2 meta mark set meta mark | 0x1
        }
        chain prerouting {                                # рубильник: есть переход — маркировка включена
            type filter hook prerouting priority mangle; policy accept;
            ip saddr 10.8.1.0/24 jump rt_marking
        }
        chain forward {                                   # подрезка MSS на линках шлюзов
            type filter hook forward priority mangle; policy accept;
            oifname "awglink" tcp flags syn / syn,rst tcp option maxseg size set rt mtu
        }
    }

Таблица ставится одной операцией ядра, но не «новая вместо прежней», как
таблица блокировок: набор назначений хранит наученное резолвером, а тот,
отвечая из своего кэша, адрес в набор не возвращает — стёртое вернулось бы
только с истечением записи в кэше. Поэтому операция такова: наборы
назначений только создаются, если их нет; наборы устройств, цепочки и
правила сбрасываются и наполняются заново — в той же операции, так что окна
без маркировки нет; наборы, которых в образе больше нет, удаляются
последними, когда на них уже не ссылается ни одно правило.

Имя цепочки — `rt_marking`: `mark` в языке правил занято, а слов с подчерком
в нём нет ни в одной версии. Текст правил разные
версии nft печатают по-разному, поэтому ядро с образом сверяется по строению
(наборы, состав наборов устройств, число правил, переходы, подрезки), а не
по тексту. Образ и его сборка — чистые: ими пользуется и core на хосте, и
гостевой экземпляр в своём сетевом пространстве.
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Collection, Final, Mapping, Sequence

FAMILY: Final = "inet"
TABLE: Final = "awg_bot_route"
MARKING: Final = "rt_marking"
PREROUTING: Final = "prerouting"
FORWARD: Final = "forward"
_T: Final = f"{FAMILY} {TABLE}"
_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,30}")
_LINK: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,14}")
_WORDS: Final = frozenset({MARKING, PREROUTING, FORWARD, "mark", "set", "map", "chain", "table", "rule", "element",
                           "flush", "add", "delete", "list", "type", "flags", "elements", "counter", "ct", "ip", "ip6",
                           "meta", "tcp", "udp", "accept", "drop", "jump", "goto", "return", "dnat", "snat"})


def is_name(text: str) -> bool:
    """Годится ли имя набора: буквы, цифры и подчерк, с буквы, не слово языка правил."""
    return _NAME.fullmatch(text) is not None and text not in _WORDS


def is_link(text: str) -> bool:
    return _LINK.fullmatch(text) is not None


def _must_name(name: str) -> None:
    """Образ не принимает имя не по форме, кто бы его ни правил: имя идёт в текст правил."""
    if not is_name(name):
        raise ValueError(f"имя набора не по форме: {name!r}")


def _addrs(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(str(a) for a in sorted({ipaddress.IPv4Address(a) for a in items}))


def _nets(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(str(n) for n in sorted({ipaddress.IPv4Network(n) for n in items}))


@dataclass(frozen=True)
class Image:
    """Образ таблицы транзита — то, к чему приводится ядро."""
    mark: int = 1                                           # бит метки транзита
    dst: tuple[str, ...] = ()                               # наборы назначений (имена): создаются, не чистятся
    src: Mapping[str, tuple[str, ...]] = field(default_factory=dict)   # наборы устройств: имя → адреса
    rules: tuple[tuple[str, str], ...] = ()                 # правила маркировки: (набор устройств, набор назначений)
    hooks: tuple[str, ...] = ()                             # подсети с переходом в маркировку; пусто — выключена
    clamps: tuple[str, ...] = ()                            # линки с подрезкой MSS

    # ── правки: новый образ или тот же, если менять нечего ────────────────────
    def with_dst(self, name: str) -> "Image":
        _must_name(name)
        if name in self.dst:
            return self
        return replace(self, dst=tuple(sorted({*self.dst, name})), src={k: v for k, v in self.src.items() if k != name})

    def with_src(self, name: str, addrs: Sequence[str]) -> "Image":
        _must_name(name)
        members = _addrs(addrs)
        if self.src.get(name) == members and name not in self.dst:
            return self
        return replace(self, src={**self.src, name: members}, dst=tuple(n for n in self.dst if n != name))

    def without(self, name: str) -> "Image":
        if name not in self.dst and name not in self.src:
            return self
        return replace(self, dst=tuple(n for n in self.dst if n != name),
                       src={k: v for k, v in self.src.items() if k != name})

    def with_rules(self, rules: Sequence[tuple[str, str]], mark: int) -> "Image":
        for pair in rules:
            for name in pair:
                _must_name(name)
        if not 1 <= int(mark) <= 0x7FFFFFFF:
            raise ValueError(f"метка не по форме: {mark!r}")
        wanted = tuple(dict.fromkeys((s, d) for s, d in rules))
        return self if (wanted, mark) == (self.rules, self.mark) else replace(self, rules=wanted, mark=mark)

    def with_hooks(self, subnets: Sequence[str]) -> "Image":
        wanted = _nets(subnets)
        return self if wanted == self.hooks else replace(self, hooks=wanted)

    def with_clamp(self, link: str) -> "Image":
        if not is_link(link):
            raise ValueError(f"имя линка не по форме: {link!r}")
        return self if link in self.clamps else replace(self, clamps=tuple(sorted({*self.clamps, link})))

    # ── что с образом не так ─────────────────────────────────────────────────
    def problem(self) -> str | None:
        """Кодовое слово, если образ нельзя поставить: правило на набор,
        которого нет, или не того вида."""
        for s, d in self.rules:
            if s not in self.src:
                return "rule_src"
            if d not in self.dst:
                return "rule_dst"
        return None

    def uses(self, name: str) -> bool:
        return any(name in pair for pair in self.rules)

    # ── хранение ─────────────────────────────────────────────────────────────
    def body(self) -> dict[str, Any]:
        return {"mark": self.mark, "dst": list(self.dst), "src": {k: list(v) for k, v in sorted(self.src.items())},
                "rules": [list(r) for r in self.rules], "hooks": list(self.hooks), "clamps": list(self.clamps)}

    @staticmethod
    def of(body: object) -> "Image":
        """Образ из сохранённого; не той формы — `ValueError`."""
        try:
            if not isinstance(body, dict):
                raise TypeError("не словарь")
            image = Image(mark=int(body["mark"]), dst=tuple(str(n) for n in body["dst"]),
                          src={str(k): _addrs(list(v)) for k, v in body["src"].items()},
                          rules=tuple((str(s), str(d)) for s, d in body["rules"]),
                          hooks=_nets(list(body["hooks"])), clamps=tuple(str(c) for c in body["clamps"]))
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"образ транзита не по форме: {type(e).__name__}") from None
        names = [*image.dst, *image.src, *(n for pair in image.rules for n in pair)]
        if not all(is_name(n) for n in names) or not all(is_link(c) for c in image.clamps) or image.mark < 1:
            raise ValueError("образ транзита не по форме: имена")
        if image.problem() is not None:           # правило на набор, которого в образе нет: такой образ не поставить
            raise ValueError("образ транзита не по форме: правила")
        return image


def render(image: Image, have: Collection[str] = ()) -> str:
    """Текст для `nft -f -`: привести таблицу к образу. `have` — наборы, что
    стоят в таблице сейчас: лишние удаляются.

    Форма проверяется и здесь, у самого текста: имя набора или линка не по
    форме стало бы в нём командой, каким бы путём образ ни собрали (у гостя
    образ строит не core, и кодека провода перед ним нет)."""
    for name in (*image.dst, *image.src, *(n for pair in image.rules for n in pair)):
        if not is_name(name):
            raise ValueError("образ транзита не по форме: имена")
    if not all(is_link(link) for link in image.clamps):
        raise ValueError("образ транзита не по форме: линки")
    lines = [f"add table {_T}"]
    for name in sorted(image.dst):
        lines.append(f"add set {_T} {name} {{ type ipv4_addr; }}")
    for name in sorted(image.src):
        lines.append(f"add set {_T} {name} {{ type ipv4_addr; }}")
        lines.append(f"flush set {_T} {name}")
        if image.src[name]:
            lines.append(f"add element {_T} {name} {{ " + ", ".join(image.src[name]) + " }")
    lines += [f"add chain {_T} {MARKING}", f"flush chain {_T} {MARKING}"]
    for s, d in image.rules:
        lines.append(f"add rule {_T} {MARKING} ip saddr @{s} ip daddr @{d} meta mark set meta mark or 0x{image.mark:x}")
    lines += [f"add chain {_T} {PREROUTING} {{ type filter hook prerouting priority mangle; policy accept; }}",
              f"flush chain {_T} {PREROUTING}"]
    for net in image.hooks:
        lines.append(f"add rule {_T} {PREROUTING} ip saddr {net} jump {MARKING}")
    lines += [f"add chain {_T} {FORWARD} {{ type filter hook forward priority mangle; policy accept; }}",
              f"flush chain {_T} {FORWARD}"]
    for link in image.clamps:
        lines.append(f'add rule {_T} {FORWARD} oifname "{link}" tcp flags syn / syn,rst '
                     "tcp option maxseg size set rt mtu")
    keep = {*image.dst, *image.src}
    for name in sorted(n for n in have if n not in keep and is_name(n)):
        lines.append(f"delete set {_T} {name}")    # последними: правила на них уже сброшены выше
    return "\n".join(lines) + "\n"


def render_add(name: str, addrs: Sequence[str]) -> str:
    """Текст для `nft -f -`: добавить в набор адреса (повтор стоящих — не ошибка)."""
    members = _addrs(addrs)
    return f"add element {_T} {name} {{ " + ", ".join(members) + " }\n" if members else ""


@dataclass(frozen=True)
class View:
    """Что стоит в таблице."""
    sets: dict[str, tuple[str, ...]]               # набор → адреса
    rules: int                                     # правил в цепочке маркировки
    hooks: tuple[str, ...]                         # подсети с переходом в маркировку
    clamps: tuple[str, ...]                        # линки с подрезкой MSS
    pairs: tuple[tuple[str, str], ...] = ()        # правила маркировки, которые удалось прочитать: (устройства, назначения)

    def image(self, mark: int) -> "Image":
        """Образ по тому, что стоит в ядре, — для того, кто своего образа не
        хранит. Набор, стоящий в правиле источником, — набор устройств; прочие
        считаются наборами назначений: их состав не трогается, а набор
        устройств, не попавший ни в одно правило, станет таковым с первой же
        записью его состава."""
        pairs = tuple((s, d) for s, d in self.pairs if s in self.sets and d in self.sets)
        owned = {s for s, _d in pairs}
        return Image(mark=mark, dst=tuple(sorted(n for n in self.sets if n not in owned and is_name(n))),
                     src={n: self.sets[n] for n in sorted(owned) if is_name(n)},
                     rules=tuple(p for p in pairs if is_name(p[0]) and is_name(p[1])),
                     hooks=self.hooks, clamps=tuple(c for c in self.clamps if is_link(c)))

    def differs(self, image: Image) -> bool:
        """Разошлось ли ядро с образом — по строению. Состав наборов
        назначений не сверяется: его ведёт резолвер."""
        if any(name not in self.sets for name in image.dst):
            return True
        if any(self.sets.get(name) != members for name, members in image.src.items()):
            return True
        return (self.rules, self.hooks, self.clamps) != (len(image.rules), image.hooks, image.clamps)


def parse(text: str) -> View:
    """Разбор `nft -j list table inet awg_bot_route`. Ответ не по форме — `ValueError`."""
    try:
        items = json.loads(text)["nftables"]
        sets: dict[str, tuple[str, ...]] = {}
        rules = 0
        hooks: list[str] = []
        clamps: list[str] = []
        pairs: list[tuple[str, str]] = []
        for item in items:
            if "set" in item:
                elems = item["set"].get("elem", [])
                sets[str(item["set"]["name"])] = _addrs([e for e in elems if isinstance(e, str)])
            elif "rule" in item:
                chain = str(item["rule"]["chain"])
                if chain == MARKING:
                    rules += 1
                    refs = dict(r for r in (_set_ref(e) for e in item["rule"].get("expr", [])) if r is not None)
                    if "saddr" in refs and "daddr" in refs:
                        pairs.append((refs["saddr"], refs["daddr"]))
                for expr in item["rule"].get("expr", []):
                    found = _match(expr)
                    if chain == PREROUTING and found is not None and found[0] == "saddr":
                        hooks.append(found[1])
                    if chain == FORWARD and found is not None and found[0] == "oifname":
                        clamps.append(found[1])
        return View(sets, rules, _nets(hooks), tuple(sorted(set(clamps))), tuple(pairs))
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"ответ nft не по форме: {type(e).__name__}") from None


def _set_ref(expr: object) -> tuple[str, str] | None:
    """Из выражения правила — сравнение адреса с набором: (`saddr`|`daddr`, имя набора)."""
    if not isinstance(expr, dict) or not isinstance(expr.get("match"), dict):
        return None
    left, right = expr["match"].get("left"), expr["match"].get("right")
    payload = left.get("payload") if isinstance(left, dict) else None
    if isinstance(payload, dict) and payload.get("field") in ("saddr", "daddr") \
            and isinstance(right, str) and right.startswith("@"):
        return str(payload["field"]), right[1:]
    return None


def _match(expr: object) -> tuple[str, str] | None:
    """Из выражения правила — что с чем сравнивается: подсеть источника или имя
    исходящего интерфейса. Иное — `None`."""
    if not isinstance(expr, dict) or not isinstance(expr.get("match"), dict):
        return None
    left, right = expr["match"].get("left"), expr["match"].get("right")
    if not isinstance(left, dict):
        return None
    payload, meta = left.get("payload"), left.get("meta")
    if isinstance(payload, dict) and payload.get("field") == "saddr":
        if isinstance(right, dict) and isinstance(right.get("prefix"), dict):
            return "saddr", f"{right['prefix']['addr']}/{right['prefix']['len']}"
        if isinstance(right, str) and not right.startswith("@"):
            return "saddr", f"{right}/32"
    if isinstance(meta, dict) and meta.get("key") == "oifname" and isinstance(right, str):
        return "oifname", right
    return None
