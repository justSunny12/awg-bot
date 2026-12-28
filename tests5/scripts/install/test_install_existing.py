"""
Установщик поверх рабочей установки: одно меню обеим ролям — обновить с
сохранением данных (только вверх), снести и поставить заново, отмена.

Это то место, где человек повторно запускает «ту же команду из инструкции»
на живом хосте. Ошибка здесь стоит дорого в обе стороны: снести данные без
второго «да» — потерять пользователей и ключи; тихо ничего не сделать — оставить
шлюз со старым кодом и старой конфигурацией. Поэтому фрагменты установщика
и awg-bot.sh гоняются настоящим bash с подставными systemctl, nft, tar и
awg-bot.sh; все пути хоста уведены во временный корень.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, fake_cmd, flat, put_core_env, parts_life

ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "install" / "awg-bot-install.sh"
BOT_SCRIPT = ROOT / "awg-bot.sh"



def _func(src: str, name: str) -> str:
    """Тело функции целиком — от «name() {» до закрывающей скобки в начале строки."""
    head = f"{name}() {{"
    assert head in src, f"нет функции {name}() — тест устарел"
    return head + src.split(head, 1)[1].split("\n}\n", 1)[0] + "\n}\n"


def _existing_install_fragment() -> str:
    src = INSTALLER.read_text(encoding="utf-8")
    start = "# ── прошлая установка"
    end = "# Полу-остаток"
    assert start in src and end in src, "не нашли раздел про прошлую установку — тест устарел"
    return src[src.index(start):src.index(end)]


# ── ver_lt: сравнение версий X.Y.Z.P ─────────────────────────────────────────

def _ver_lt(a: str, b: str) -> bool:
    frag = _existing_install_fragment()
    prog = _func(frag, "ver_lt") + f'ver_lt "{a}" "{b}"\n'
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True,
                          timeout=10).returncode == 0


@pytest.mark.parametrize("a,b,lt", [
    ("2.25.2", "3.0.0", True),
    ("3.0.0", "2.25.2", False),
    ("3.0.0", "3.0.0.1", True),        # четвёртая цифра — тоже новее
    ("3.0.0.1", "3.0.0", False),
    ("3.0.0", "3.0.0", False),         # та же версия — не обновление
    ("3.0.0.2", "3.0.0.2", False),
    ("2.9.0", "2.10.0", True),         # числа, а не строки: «2.10» новее «2.9»
    ("3.0.0.9", "3.0.0.10", True),
    ("", "3.0.0", False),              # версию установки не прочитали
    ("3.0.0", "", False),              # версию поставки не прочитали
])
def test_version_order_is_numeric_and_four_digit(a, b, lt):
    """Ошибись сравнение — меню предложит «обновить» на ту же или более старую
    версию (откат кода поверх новой БД), или откажет в настоящем обновлении."""
    assert _ver_lt(a, b) is lt, f"ver_lt {a!r} {b!r} должно быть {lt}"


# ── подставной хост для меню ─────────────────────────────────────────────────

_HOST_PATHS = (
    "/etc/systemd/system/", "/usr/local/sbin/", "/etc/awg-gw", "/var/lib/awg-gw",
    "/etc/nftables.d/", "/etc/awgbot-dns",       # каталог AWG снос берёт из ответа установки (__awg_own)
    "/root/", "/etc/awg-bot/core/routing.env",
    "/var/lib/awg-u42",                        # незаконченный перенос с 4.2: случаи — test_install_unfinished.py
    "/var/lib/awg-core/prev-return",           # план возврата прерванного обновления: подсказка перед меню
)
# одним проходом: иначе «/root/» из уже подставленного корня подменился бы ещё раз
_HOST_RE = re.compile("|".join(re.escape(p) for p in sorted(_HOST_PATHS, key=len, reverse=True)))


class _Host:
    """Хост с рабочей установкой: /opt, /etc, /var под временным корнем,
    журнал вызовов systemctl/nft/tar/обвязки и подставной awg-bot.sh."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.root = tmp_path / "root"
        self.bin = tmp_path / "bin"; self.bin.mkdir()
        self.log = tmp_path / "calls.log"; self.log.write_text("")
        self.install = self.root / "opt" / "awg-bot"
        self.etc = self.root / "etc" / "awg-bot"
        self.data = self.root / "var" / "lib" / "awg-bot"
        self.link = self.root / "usr" / "local" / "bin" / "awg-bot"
        self.unit = self.root / "etc" / "systemd" / "system" / "awg-bot.service"
        self.sbin = self.root / "usr" / "local" / "sbin"
        self.gw_etc = self.root / "etc" / "awg-gw"
        self.gw_var = self.root / "var" / "lib" / "awg-gw"
        self.guard = self.root / "etc" / "nftables.d" / "awg-bot-guard.nft"
        self.amnezia = self.root / "etc" / "amnezia" / "amneziawg"
        self.dnsmasq_d = self.root / "etc" / "dnsmasq.d"        # каталог системной службы: снос его не трогает
        self.own_dns = self.root / "etc" / "awgbot-dns"         # свой экземпляр резолвера пользователей
        self.resolver_dropin = self.root / "etc" / "systemd" / "system" / "awgbot-dns.service"
        self.root_home = self.root / "root"
        self.tar_version = ""          # что «лежит» в архиве поставки
        self.tar_from = ""             # её линия совместимости (COMPAT_FLOOR); пусто — поставка без неё
        self.tmpdir = tmp_path / "tmpdir"; self.tmpdir.mkdir()
        for name, body in {
            "systemctl": 'echo "systemctl $*" >> "$CALLS"',
            "nft": 'echo "nft $*" >> "$CALLS"',
            "awg-quick": 'echo "awg-quick $*" >> "$CALLS"',
            # ip хоста не трогаем: правила, пространства и линки — в журнал; `ip rule del` — «нет правила»
            "ip": 'echo "ip $*" >> "$CALLS"; [ "$1 $2" = "rule del" ] && exit 1; exit 0',
            # mktemp у macOS не смотрит на TMPDIR — свой, чтобы не мусорить на хосте
            "mktemp": ('[ "$1" = -d ] || exit 2\n'
                       'd="$TMPDIR/mktemp.$$"; mkdir "$d" && echo "$d"'),
            "tar": (
                'echo "tar $*" >> "$CALLS"\n'
                'case "$1" in\n'
                # версия поставки и её минимум обновления (compat.py) — по имени запрошенного файла
                '  -xzOf) case "$*" in *compat.py) [ -n "$TAR_FROM" ] && printf \'COMPAT_FLOOR = "%s"\\n\' "$TAR_FROM" ;;\n'
                '           *) [ -n "$TAR_VERSION" ] && printf \'__version__ = "%s"\\n\' "$TAR_VERSION" ;; esac; exit 0 ;;\n'
                '  czf) : > "$2"; exit 0 ;;\n'
                'esac\nexit 2'),
        }.items():
            fake_cmd(self.bin / name, body + "\n")

    # ── состояние ──

    def installed(self, version: str, role: str) -> None:
        (self.install / "venv" / "bin").mkdir(parents=True)
        py = self.install / "venv" / "bin" / "python"
        py.write_text("#!/bin/sh\n"); py.chmod(0o755)
        (self.install / "awgbot").mkdir()
        (self.install / "awgbot" / "__version__.py").write_text(f'__version__ = "{version}"\n')
        bot = self.install / "awg-bot.sh"
        # перечень конфигов AWG продукта перед сносом (__awg_own) — каталог и все его конфиги: чужих здесь нет
        bot.write_text(
            '#!/bin/sh\n'
            f'if [ "$1" = __awg_own ]; then echo "{self.amnezia}"; for f in "{self.amnezia}"/*.conf; do '
            '[ -f "$f" ] && basename "$f" .conf; done; exit 0; fi\n'
            'echo "awg-bot $* KEEP=${AWG_UPDATE_KEEP-<unset>} '
            'JOIN=${AWG_UPDATE_THEN_JOIN-<unset>}" >> "$CALLS"\n', encoding="utf-8")
        bot.chmod(0o755)
        # раскладка 5.x: роль — в файле окружения службы хоста, настройки — в каталоге агента,
        # токен бота — в файле окружения юнита бота
        put_core_env(self.etc, role)
        (self.etc / "agent").mkdir()
        (self.etc / "agent" / "network.yaml").write_text("awg:\n  interface: awg0\n")
        (self.etc / "core" / "bot.env").write_text("BOT_TOKEN=DUMMY\n")
        self.data.mkdir(parents=True)
        (self.data / "awgbot.db").write_text("db")
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(bot)
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("[Unit]\n")
        if role == "gateway":
            self.sbin.mkdir(parents=True)
            for s in ("routing-gw-setup.sh", "awg-lan-lists.sh", "awg-lan-domain.sh", "awg-lan-services.sh"):
                (self.sbin / s).write_text(f'#!/bin/sh\necho "{s} $*" >> "$CALLS"\n')
                (self.sbin / s).chmod(0o755)
            self.gw_etc.mkdir(parents=True); (self.gw_etc / "firewall.env").write_text("X=1\n")
            self.gw_var.mkdir(parents=True); (self.gw_var / "lists.status").write_text("rc=0\n")
        else:
            self.guard.parent.mkdir(parents=True)
            self.guard.write_text("table inet awg_bot_guard {}\n")
            # всё, что бот ставит на ВПС: обвязка линков и хоста, резолвер,
            # интерфейсы awg (основной и два линка), файлы шлюзов в /root
            self.sbin.mkdir(parents=True)
            for s in ("routing-link-setup.sh", "routing-host-setup.sh"):
                (self.sbin / s).write_text(
                    f'#!/bin/sh\necho "{s} LINK_IF=${{LINK_IF-}} $*" >> "$CALLS"\n')
                (self.sbin / s).chmod(0o755)
            self.amnezia.mkdir(parents=True)
            for i in ("awg0", "awglink1", "awglink2"):
                (self.amnezia / f"{i}.conf").write_text("[Interface]\nPrivateKey = DUMMY\n")
            self.dnsmasq_d.mkdir(parents=True)
            (self.own_dns / "conf.d").mkdir(parents=True)
            (self.own_dns / "conf.d" / "awgbot-resolver.conf").write_text("listen-address=10.8.1.1\n")
            (self.dnsmasq_d / "local.conf").write_text("# чужой файл\n")
            self.resolver_dropin.parent.mkdir(parents=True, exist_ok=True)
            self.resolver_dropin.write_text("[Unit]\n")
            self.root_home.mkdir(parents=True)
            (self.root_home / "gw-awglink1.conf").write_text("[Interface]\n")
            (self.root_home / "notes.txt").write_text("чужое\n")

    def unpacked_delivery(self, version: str, floor: str = "") -> Path:
        src = self.tmp / "delivery"
        (src / "awgbot" / "core").mkdir(parents=True)
        (src / "awgbot" / "__version__.py").write_text(f'__version__ = "{version}"\n')
        if floor:
            (src / "awgbot" / "core" / "compat.py").write_text(f'COMPAT_FLOOR = "{floor}"\n')
        return src

    def archive(self, version: str, floor: str = "") -> Path:
        self.tar_version = version
        self.tar_from = floor
        tgz = self.tmp / "awg-bot.tgz"
        tgz.write_text("архив")
        return tgz

    def snapshot(self) -> set[str]:
        return {str(p.relative_to(self.root)) for p in self.root.rglob("*")}

    # ── прогон ──

    def run(self, answers: list[str], *, role: str = "server", extra: tuple[str, ...] = (),
            tgz: Path | None = None, src_root: Path | None = None, tty: bool = True, join: str = "") -> subprocess.CompletedProcess:
        frag = _existing_install_fragment()
        for p in _HOST_PATHS:
            assert p in frag, f"в фрагменте нет {p} — тест устарел"
        frag = _HOST_RE.sub(lambda m: f"{self.root}{m.group(0)}", frag)
        if not tty:                                         # проба терминала перед меню — мимо
            assert "{ : < /dev/tty; } 2>/dev/null" in frag
            frag = frag.replace("{ : < /dev/tty; } 2>/dev/null", f"{{ : < {self.tmp}/нет/tty; }} 2>/dev/null")
        assert "< /dev/tty" in frag
        frag = frag.replace("< /dev/tty", "<&3")
        ans = self.tmp / "answers"
        ans.write_text("".join(a + "\n" for a in answers), encoding="utf-8")
        extra_sh = " ".join(f'"{e}"' for e in extra)
        prog = (
            "set -euo pipefail\n"
            f'INSTALL_DIR="{self.install}"; ETC_DIR="{self.etc}"; DATA_DIR="{self.data}"\n'
            f'SELF_LINK="{self.link}"\n'
            "c_info=''; c_err=''; c_off=''\n"
            "log() { printf '[install] %s\\n' \"$*\"; }\n"
            "die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n"
            + _func(INSTALLER.read_text(encoding="utf-8"), "gw_join_missing") +
            f'ROLE="{role}"; EXTRA=({extra_sh})\n'
            f'TGZ="{tgz or ""}"; SRC_ROOT="{src_root or ""}"\n'
            f'JOIN_TOKEN="{join}"; JOIN_VER="5.0.0"; JOIN_ID=""\n'
            f'exec 3<"{ans}"\n'
            + frag +
            "echo CONTINUE_FRESH_INSTALL\n"
        )
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "CALLS": str(self.log),
               "TAR_VERSION": self.tar_version, "TAR_FROM": self.tar_from, "TMPDIR": str(self.tmpdir)}
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True,
                              timeout=30, env=env)

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]

    def changes(self) -> list[str]:
        """Вызовы, кроме чтения версии из архива: оно ничего не меняет."""
        return [c for c in self.calls() if not c.startswith("tar -xzOf")]

    def updates(self) -> list[str]:
        # вход сноса (__install_gate) — проба, не запуск: его случаи в test_install_wipe_gate.py; вынос прежних
        # конфигов интерфейсов перед сносом (__iface_prev_out) — шаг сноса, его случаи в test_wipe_own_confs.py
        return [c for c in self.calls() if c.startswith("awg-bot ")
                and not c.startswith(("awg-bot __install_gate", "awg-bot __iface_prev_out"))]


@pytest.fixture
def host(tmp_path):
    return _Host(tmp_path)


# ── меню ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["server", "gateway"])
def test_both_roles_get_the_same_three_item_menu(host, role):
    """Шлюз раньше молча применял файл, ВПС показывал четыре пункта. Теперь
    одно меню: без него повтор команды на шлюзе поверх другой версии ставил
    бы непонятно что, а «Восстановить» из установщика вело не туда."""
    host.installed("2.25.2", role)
    r = host.run(["3"], role=role, tgz=host.archive("3.0.0"))
    assert "версия 2.25.2, в поставке 3.0.0" in r.stderr, r.stderr
    if role == "server":
        assert "1) Обновить до 3.0.0, сохранив данные и настройки" in r.stderr
    else:                                                   # шлюз обновляется только с сервера AWG
        assert "1) Обновление — только с сервера AWG" in r.stderr and "1) Обновить" not in r.stderr, r.stderr
    assert "2) Удалить прошлую установку вместе с данными и настройками" in r.stderr
    assert "3) Отмена" in r.stderr
    assert "4)" not in r.stderr and "restore" not in r.stderr.split("Что делаем?")[1].split("[install:")[0], \
        "в меню остались прежние пункты"


def test_newer_delivery_updates_keeping_data_with_the_archive(host):
    """Пункт 1: `awg-bot update <архив>` с AWG_UPDATE_KEEP=1 — иначе update
    переспросит про удаление данных, и одна неосторожная «y» снесёт БД."""
    host.installed("2.25.2", "server")
    tgz = host.archive("3.0.0")
    before = host.snapshot()
    r = host.run(["1"], tgz=tgz)
    assert r.returncode == 0, r.stderr
    assert host.updates() == [f"awg-bot update {tgz} KEEP=1 JOIN=<unset>"], host.calls()
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout, "после exec установка не должна идти дальше"
    assert host.snapshot() == before, "обновление из меню что-то удалило до запуска update"
    assert not any(c.startswith(("systemctl", "nft")) for c in host.calls())


def test_four_digit_hotfix_is_offered_as_an_update(host):
    """3.0.0 → 3.0.0.1: хотфикс, выпущенный четвёртой цифрой, обязан ставиться
    тем же пунктом 1."""
    host.installed("3.0.0", "server")
    tgz = host.archive("3.0.0.1")
    r = host.run(["1"], tgz=tgz)
    assert r.returncode == 0, r.stderr
    assert host.updates() == [f"awg-bot update {tgz} KEEP=1 JOIN=<unset>"]


@pytest.mark.parametrize("have,new", [("3.0.0", "3.0.0"), ("3.0.1", "3.0.0"), ("3.0.0.1", "3.0.0")])
def test_same_or_older_delivery_refuses_to_update(host, have, new):
    """Обновление «вниз» — старый код поверх мигрированной БД; «на ту же» —
    лишний перезапуск ради ничего. Пункт 1 говорит, что обновлять нечего, и
    ничего не запускает."""
    host.installed(have, "server")
    before = host.snapshot()
    r = host.run(["1"], tgz=host.archive(new))
    assert r.returncode != 0, "отказ должен кончаться ненулевым кодом"
    assert "1) Обновление не нужно" in r.stderr, r.stderr
    assert "обновление не требуется" in r.stderr
    assert host.updates() == [], f"update запущен вопреки версии: {host.calls()}"
    assert host.snapshot() == before
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout


@pytest.mark.parametrize("how", ["archive", "unpacked"])
def test_an_install_below_the_line_of_the_delivery_is_refused_in_the_menu(host, how):
    """Хост 3.4.1, поставка 4.1.0 с COMPAT_FLOOR 4.0.0: пункт 1 обновления не
    предлагает и называет причину одной строкой без команд, выбор 1 — отказ,
    update не зовётся. Линия читается и из архива, и из распакованной поставки."""
    host.installed("3.4.1", "server")
    kw = {"tgz": host.archive("4.1.0", "4.0.0")} if how == "archive" \
        else {"src_root": host.unpacked_delivery("4.1.0", "4.0.0")}
    before = host.snapshot()
    r = host.run(["1"], **kw)
    assert r.returncode != 0, r.stderr
    assert "1) Обновление невозможно: установлена v3.4.1, а поставка v4.1.0 обновляет установки не ниже v4.0.0\n" in r.stderr, r.stderr
    assert "[install:ОШИБКА] установлена v3.4.1, а поставка v4.1.0 обновляет установки не ниже v4.0.0" in r.stderr and "curl" not in r.stderr, r.stderr
    assert host.updates() == [] and host.snapshot() == before
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout


def test_an_install_at_the_line_is_offered_the_update_as_before(host):
    host.installed("4.0.0", "server")
    tgz = host.archive("4.1.0", "4.0.0")
    r = host.run(["1"], tgz=tgz)
    assert r.returncode == 0 and "1) Обновить до 4.1.0, сохранив данные и настройки" in r.stderr, r.stderr
    assert host.updates() == [f"awg-bot update {tgz} KEEP=1 JOIN=<unset>"]


@pytest.mark.parametrize("have", ["3.0.0", "2.25.2"], ids=["same", "older"])
def test_the_update_item_on_a_gateway_refuses_with_its_own_words(host, have):
    """Шлюз обновляется только вместе с сервером AWG: выбор пункта 1 — отказ словами пункта, какой бы ни
    была поставка; ничего не запущено и не тронуто."""
    host.installed(have, "gateway")
    before = host.snapshot()
    r = host.run(["1"], role="gateway", tgz=host.archive("3.0.0"))
    assert r.returncode != 0 and host.updates() == [], host.calls()
    item = next(ln for ln in r.stderr.splitlines() if ln.startswith("  1) "))[len("  1) "):]
    assert r.stderr.rstrip().endswith(item), r.stderr
    assert host.snapshot() == before and host.changes() == [], host.calls()


def test_a_gateway_below_the_line_of_the_delivery_hears_the_line_not_the_server(host):
    """Шлюз ниже линии поставки: сервер новой линии его тоже не ведёт — пункт 1 и отказ называют линию, как у
    сервера, а не путь «с сервера AWG»."""
    host.installed("3.4.1", "gateway")
    before = host.snapshot()
    r = host.run(["1"], role="gateway", tgz=host.archive("4.1.0", "4.0.0"))
    assert r.returncode != 0 and host.updates() == [], host.calls()
    item = next(ln for ln in r.stderr.splitlines() if ln.startswith("  1) "))
    why = item.split(": ", 1)[1]
    assert "4.0.0" in why and "сервера AWG" not in item, item
    assert r.stderr.rstrip().endswith(why), r.stderr
    assert host.snapshot() == before and host.changes() == [], host.calls()


def test_refused_update_on_vps_has_no_gateway_hint(host):
    host.installed("3.0.0", "server")
    r = host.run(["1"], tgz=host.archive("3.0.0"))
    assert r.returncode != 0 and "обновление не требуется" in r.stderr
    assert "sudo sh <файл>" not in r.stderr, "подсказка шлюза ушла на ВПС"


def test_unreadable_installed_version_is_not_treated_as_older(host):
    """Версию установки не прочитали (файл побит) — «обновить» не предлагаем:
    сравнивать не с чем, а снести и поставить заново можно пунктом 2."""
    host.installed("3.0.0", "server")
    (host.install / "awgbot" / "__version__.py").write_text("мусор\n")
    r = host.run(["1"], tgz=host.archive("3.0.0.1"))
    assert r.returncode != 0 and host.updates() == []
    assert "версия ?, в поставке 3.0.0.1" in r.stderr, r.stderr


@pytest.mark.parametrize("second", ["", "n", "да"])
def test_wipe_without_an_explicit_y_changes_nothing(host, second):
    """Пункт 2 необратим: секреты, БД, копии. Без явного «y» на втором вопросе
    (Enter, «n», что-то ещё) — выход без единой правки. Шлюз — запуском без
    --role gateway: с ним и без команды подключения пункт 2 отклоняется раньше."""
    host.installed("2.25.2", "gateway")
    before = host.snapshot()
    r = host.run(["2", second], tgz=host.archive("3.0.0"))
    # отказ — не ошибка: строка лога и код 0, но установка дальше не идёт
    assert r.returncode == 0, r.stderr
    assert "отмена — ничего не изменено" in r.stdout, r.stdout + r.stderr
    assert host.snapshot() == before, "удалено без подтверждения"
    assert host.changes() == [], f"вызваны команды без подтверждения: {host.calls()}"
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout


def _core_table(call):
    """Команда nft про таблицу core — блокировок или VPN-транзита: они есть у обеих ролей."""
    return "awg_bot_drop" in call or "awg_bot_route" in call


def test_wipe_on_gateway_rolls_back_the_link_and_removes_its_state(host):
    """Снос шлюза — это ещё линк, юнит реассерта и таблицы: без --rollback
    обвязка осталась бы жить без агента, а /etc/awg-gw и /var/lib/awg-gw
    подсунули бы новой установке прошлое состояние. Запуск без --role gateway:
    с ним и без команды подключения снос не начинается вовсе."""
    host.installed("2.25.2", "gateway")
    r = host.run(["2", "y"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    calls = host.calls()
    assert "routing-gw-setup.sh --rollback" in calls, calls
    assert "systemctl disable --now awg-agent" in calls and "systemctl disable --now awg-bot" not in calls
    assert host.unit.exists(), "юнит awg-bot на шлюзе — не наш, а снос его убрал"
    # таблицы core (блокировки и VPN-транзит) есть у обеих ролей (core стоит и на шлюзе) — их снятие
    # не в счёт, но оно обязано быть: следующая установка начала бы с чужими наборами и метками
    assert "nft delete table inet awg_bot_drop" in calls, calls
    assert "nft delete table inet awg_bot_route" in calls, calls
    assert not any(c.startswith("nft ") and not _core_table(c) for c in calls), \
        "у шлюза нет таблицы awg_bot_guard"
    for p in (host.gw_etc, host.gw_var, host.install, host.etc, host.data,
              host.sbin / "routing-gw-setup.sh", host.sbin / "awg-lan-lists.sh",
              host.sbin / "awg-lan-domain.sh", host.sbin / "awg-lan-services.sh"):
        assert not p.exists(), f"после сноса осталось: {p}"
    assert not host.link.is_symlink(), "симлинк awg-bot остался"
    assert host.updates() == []
    assert "CONTINUE_FRESH_INSTALL" in r.stdout, "после сноса установка должна идти дальше"


def test_wipe_on_vps_removes_everything_the_bot_put_there(host):
    """Снос ВПС — всё, что ставил бот: линки до шлюзов и обвязка (своими
    --rollback, по одному на линк), резолвер пользователей, интерфейсы awg,
    файлы шлюзов в /root, таблица файервола. Останься что-то — новая
    установка начинала бы с чужими правилами, пирами и маршрутами."""
    host.installed("2.25.2", "server")
    r = host.run(["2", "y", "УДАЛИТЬ"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    calls = host.calls()
    links = [c for c in calls if c.startswith("routing-link-setup.sh")]
    assert sorted(links) == ["routing-link-setup.sh LINK_IF=awglink1 --rollback",
                             "routing-link-setup.sh LINK_IF=awglink2 --rollback"], calls
    assert "routing-host-setup.sh LINK_IF= --rollback" in calls, calls
    assert calls.index(max(links)) < calls.index("routing-host-setup.sh LINK_IF= --rollback"), \
        "обвязку хоста снимают после линков"
    for i in ("awg0", "awglink1", "awglink2"):
        assert f"systemctl disable --now awg-quick@{i}" in calls, calls
        assert f"awg-quick down {i}" in calls, calls
    assert "systemctl disable --now awgbot-dns" in calls and not [c for c in calls if c.split()[-1:] == ["dnsmasq"]], calls
    assert "nft delete table inet awg_bot_guard" in calls, calls
    # маркировка транзита core: оставшись, метила бы трафик устройств новой установки по чужим наборам
    assert "nft delete table inet awg_bot_route" in calls, calls
    assert not any(c.startswith("routing-gw-setup.sh") for c in calls)
    for p in (host.guard, host.install, host.etc, host.data, host.unit, host.amnezia,
              host.sbin / "routing-link-setup.sh", host.sbin / "routing-host-setup.sh",
              host.own_dns, host.resolver_dropin,
              host.root_home / "gw-awglink1.conf"):
        assert not p.exists(), f"после сноса осталось: {p}"
    assert (host.dnsmasq_d / "local.conf").exists(), "снесён чужой файл dnsmasq"
    assert (host.root_home / "notes.txt").exists(), "снесён чужой файл в /root"
    assert "CONTINUE_FRESH_INSTALL" in r.stdout


@pytest.mark.parametrize("word", ["", "удалить", "y", "УДАЛИТЬ!"])
def test_wipe_on_vps_needs_the_typed_word(host, word):
    """На ВПС одного «y» мало: снос отрезает всех пользователей. Без слова
    «УДАЛИТЬ» дословно — отмена без единой правки."""
    host.installed("2.25.2", "server")
    before = host.snapshot()
    r = host.run(["2", "y", word], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "отмена — ничего не изменено" in r.stdout, r.stdout + r.stderr
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout, "после отказа установка пошла дальше"
    assert host.snapshot() == before, "ВПС снесён без слова УДАЛИТЬ"
    assert host.changes() == [], host.calls()


def test_gateway_wipe_needs_only_one_confirmation(host):
    """Шлюзу слово не нужно: снос агента пользователей ВПС не трогает, а лишний
    вопрос на шлюзе только мешает переустановке."""
    host.installed("2.25.2", "gateway")
    r = host.run(["2", "y"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "УДАЛИТЬ" not in r.stderr and "CONTINUE_FRESH_INSTALL" in r.stdout


def _gw_join_missing_text() -> str:
    """Что пишет отказ «нет команды подключения» — той же функцией установщика."""
    prog = ("die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n"
            + _func(INSTALLER.read_text(encoding="utf-8"), "gw_join_missing") + "gw_join_missing\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10)
    assert r.returncode == 1 and r.stderr.startswith("[install:ОШИБКА]"), r.stderr
    return r.stderr


@pytest.mark.parametrize("installed", ["gateway", "server"])
def test_wipe_run_as_gateway_without_a_join_command_is_refused_before_anything(host, installed):
    """--role gateway без команды подключения: после сноса поставить шлюз нечем, и хост
    остался бы без него (а ВПС, куда скопировали команду для шлюза, — ещё и без
    пользователей). Пункт 2 отказывает тем же отказом, что чистый хост, раньше
    предупреждения и вопросов: ни одна команда не запущена, ни один файл не тронут."""
    host.installed("5.0.0", installed)
    src = host.unpacked_delivery("5.0.1")
    before = host.snapshot()
    r = host.run(["2", "y", "УДАЛИТЬ"], role="gateway", src_root=src)
    assert r.returncode == 1, r.stdout + r.stderr
    assert r.stderr.count("[install:ОШИБКА]") == 1 and r.stderr.endswith(_gw_join_missing_text()), r.stderr
    assert "[install:!]" not in r.stderr, "предупреждение о сносе показано — вопросы пошли"
    assert host.snapshot() == before and host.calls() == [], host.calls()
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout and "отмена" not in r.stdout


def test_wipe_follows_the_installed_role_not_the_flag(host):
    """На шлюзе запустили установщик без --role gateway (скопировали команду
    ВПС) — сносить нужно то, что стоит: обвязку шлюза, а не таблицу ВПС."""
    host.installed("2.25.2", "gateway")
    r = host.run(["2", "y", "УДАЛИТЬ"], role="server", tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "routing-gw-setup.sh --rollback" in host.calls(), host.calls()
    assert not any(c.startswith("nft ") and not _core_table(c) for c in host.calls()), host.calls()
    assert not host.gw_etc.exists()


def test_wipe_survives_missing_pieces_and_failing_commands(host):
    """Прошлая установка могла быть снята наполовину: нет юнита, нет обвязки,
    systemctl, nft, awg-quick и скрипты обвязки отвечают ошибкой.
    Снос не должен падать под `set -e` — иначе человек застревает между
    старой и новой установкой."""
    host.installed("2.25.2", "server")
    host.unit.unlink(); host.guard.unlink(); host.resolver_dropin.unlink()
    for name in ("systemctl", "nft", "awg-quick"):
        fake_cmd(host.bin / name, f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\nexit 1\n')
    for s in ("routing-link-setup.sh", "routing-host-setup.sh"):
        (host.sbin / s).write_text(f'#!/bin/sh\necho "{s} $*" >> "$CALLS"\nexit 3\n')
    r = host.run(["2", "y", "УДАЛИТЬ"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert not host.install.exists() and not host.data.exists() and not host.amnezia.exists()
    assert "CONTINUE_FRESH_INSTALL" in r.stdout


def test_wipe_on_a_bare_vps_without_interfaces_or_scripts(host):
    """Ни конфигов awg, ни скриптов обвязки (снимали руками) — глобы пусты,
    снос проходит и установка идёт дальше."""
    host.installed("2.25.2", "server")
    import shutil
    shutil.rmtree(host.amnezia); shutil.rmtree(host.sbin)
    r = host.run(["2", "y", "УДАЛИТЬ"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith(("awg-quick", "routing-")) for c in host.calls()), host.calls()
    assert "CONTINUE_FRESH_INSTALL" in r.stdout


@pytest.mark.parametrize("answer", ["3", "", "7"])
def test_cancel_changes_nothing(host, answer):
    """«Отмена» (и Enter, и ерунда) — выход без правок и без запусков."""
    host.installed("2.25.2", "server")
    before = host.snapshot()
    r = host.run([answer], tgz=host.archive("3.0.0"))
    # отмена — не ошибка: обычная строка лога и код 0
    assert r.returncode == 0, r.stderr
    assert "отмена — ничего не изменено" in r.stdout, r.stdout + r.stderr
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout, "после отмены установка пошла дальше"
    assert host.snapshot() == before and host.changes() == [], host.calls()
    assert "sudo sh <файл>" not in r.stdout + r.stderr, "подсказка шлюза ушла на ВПС"


def test_a_server_without_the_token_file_is_told_how_to_finish_the_install(host):
    """Первая установка оборвалась на шаге токена: меню и отмена говорят, как её закончить."""
    host.installed("2.25.2", "server")
    (host.etc / "core" / "bot.env").unlink()
    r = host.run(["3"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert r.stderr.count("awg-bot reconfigure --bot") == 1 and "awg-bot reconfigure --bot" in r.stdout, \
        r.stdout + r.stderr
    assert host.changes() == [], host.calls()


@pytest.mark.parametrize("role, token_file", [("server", True), ("gateway", False)])
def test_a_finished_server_or_a_gateway_hears_no_unfinished_install(host, role, token_file):
    host.installed("2.25.2", role)
    if not token_file:
        (host.etc / "core" / "bot.env").unlink()
    r = host.run(["3"], role=role, tgz=host.archive("3.0.0"))
    assert r.returncode == 0 and "reconfigure --bot" not in r.stdout + r.stderr, r.stdout + r.stderr
    assert "restore" not in r.stdout, "отмена называет команду, которой нет"


@pytest.mark.parametrize("plan", [True, False], ids=["plan", "no-plan"])
def test_a_plan_left_by_an_update_is_named_before_the_menu_and_nothing_changes(host, plan):
    """Лежит план возврата прерванного обновления: версия установки прочитана, возможно, из смеси — перед меню
    строка, что лечит запуск службы хоста; установщик сам ничего не трогает."""
    host.installed("2.25.2", "server")
    if plan:
        state = host.root / "var" / "lib" / "awg-core"
        state.mkdir(parents=True)
        (state / "prev-return").write_text("WHO=update\n", encoding="utf-8")
    r = host.run(["3"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stdout + r.stderr
    hint = r.stderr.find("sudo systemctl start awg-core")
    assert (hint >= 0) is plan, r.stderr
    if plan:
        assert hint < r.stderr.index("  1) "), r.stderr
    assert host.changes() == [], host.calls()


def test_a_journal_of_another_kind_is_not_called_an_interrupted_update(host):
    """Журнал прерванного возврата другого вида (rollback, сторож) — подсказка своими словами, не словами плана
    обновления."""
    host.installed("2.25.2", "server")
    state = host.root / "var" / "lib" / "awg-core"
    state.mkdir(parents=True)
    lines = {}
    for who in ("update", "rollback"):
        (state / "prev-return").write_text(f"WHO={who}\n", encoding="utf-8")
        r = host.run(["3"], tgz=host.archive("3.0.0"))
        assert r.returncode == 0, r.stdout + r.stderr
        hint = [ln for ln in r.stderr.splitlines() if "sudo systemctl start awg-core" in ln]
        assert len(hint) == 1, r.stderr
        lines[who] = hint[0]
    assert lines["update"] != lines["rollback"], lines
    assert host.changes() == [], host.calls()



def test_an_install_without_its_version_file_under_an_update_plan_says_so_instead_of_exiting_silently(tmp_path):
    """Обрыв обновления после переноса кода в копию прежнего: в каталоге установки нет `__version__.py`, план
    возврата лежит. Чтение версии без запасного пустого значения роняло установщик под `set -e` без единого слова
    — человек не узнавал, что лечит запуск службы хоста. Строка — та же, что при прочитанной версии."""
    lines = {}
    for case in ("version", "no-version"):
        (tmp_path / case).mkdir()
        host = _Host(tmp_path / case)
        host.installed("5.0.0", "server")
        state = host.root / "var" / "lib" / "awg-core"
        state.mkdir(parents=True)
        (state / "prev-return").write_text("WHO=update\n", encoding="utf-8")
        if case == "no-version":
            (host.install / "awgbot" / "__version__.py").unlink()
        r = host.run(["3"], tgz=host.archive("5.0.1"))
        assert r.returncode == 0, f"{case}: установщик вышел кодом {r.returncode}: {r.stdout + r.stderr}"
        hint = [ln for ln in r.stderr.splitlines() if "sudo systemctl start awg-core" in ln]
        assert len(hint) == 1 and "  1) " in r.stderr, f"{case}: нет строки о прерванном обновлении или меню: {r.stderr}"
        lines[case] = hint[0]
        assert host.changes() == [], host.calls()
    assert lines["no-version"] == lines["version"], lines

def _layout_fragment() -> str:
    """Раскладка кода новой установки — от каталогов до ссылки на скрипт."""
    src = INSTALLER.read_text(encoding="utf-8")
    start, end = 'log "создаю каталоги', 'log "симлинк'
    assert start in src and end in src, "не нашли раскладку кода — тест устарел"
    return src[src.index(start):src.index(end)]


def test_laying_out_a_whole_code_drops_the_plan_and_the_engine_of_the_previous_install(tmp_path):
    """Иначе новая установка отдала бы любую свою команду исполнителю прошлой."""
    state = tmp_path / "root" / "var" / "lib" / "awg-core"
    (state / "prev-return.run" / "install").mkdir(parents=True)
    (state / "prev-return").write_text("WHO=update\n", encoding="utf-8")
    (state / "jobs.lock").write_text("", encoding="utf-8")            # прочее в каталоге службы хоста остаётся
    src = tmp_path / "delivery"
    (src / "awgbot").mkdir(parents=True)
    (src / "awgbot" / "__main__.py").write_text("", encoding="utf-8")
    (src / "awg-bot.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    frag = _layout_fragment()
    assert "/var/lib/awg-core/" in frag
    frag = frag.replace("/var/lib/awg-core/", f"{state}/")
    (tmp_path / "bin").mkdir()
    fake_cmd(tmp_path / "bin" / "chown", "exit 0\n")
    prog = ("set -euo pipefail\n"
            f'INSTALL_DIR="{tmp_path / "opt"}"; ETC_DIR="{tmp_path / "etc"}"; DATA_DIR="{tmp_path / "data"}"\n'
            "c_info=''; c_err=''; c_off=''\nlog() { :; }\n"
            "die() { printf 'DIE %s\\n' \"$*\" >&2; exit 1; }\n"
            "verify_archive() { :; }; note_installed_digest() { :; }\n"
            f'TGZ="{tmp_path / "awg-bot.tgz"}"; SRC_ROOT="{src}"\n' + frag + "echo LAID\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"})
    assert r.returncode == 0 and "LAID" in r.stdout, r.stdout + r.stderr
    assert sorted(p.name for p in state.iterdir()) == ["jobs.lock"]


def test_cancel_on_gateway_says_how_to_reconnect(host):
    """Отмена на шлюзе — подсказка: конфигурацию везёт канал, подключить
    устройство заново — командой подключения из бота сервера."""
    host.installed("2.25.2", "gateway")
    before = host.snapshot()
    r = host.run(["3"], role="gateway", tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "командой подключения из бота сервера AWG" in r.stdout, r.stdout + r.stderr
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout
    assert host.snapshot() == before and host.changes() == [], host.calls()


def test_a_gateway_without_a_terminal_is_not_told_to_update_by_hand(host):
    """Без терминала отказ называет путь роли: у шлюза — сервер AWG, не `awg-bot update`."""
    host.installed("2.25.2", "gateway")
    r = host.run([], role="gateway", tgz=host.archive("3.0.0"), tty=False)
    assert r.returncode != 0 and host.updates() == [], r.stderr
    assert "awg-bot update" not in r.stderr and "сервера AWG" in r.stderr, r.stderr


def test_unpacked_delivery_without_an_archive_is_packed_for_update(host):
    """Обычный путь — поставку распаковали и запустили установщик изнутри, а
    архив удалили. `awg-bot update` ждёт архив: без сборки пункт 1 падал бы."""
    host.installed("2.25.2", "server")
    src = host.unpacked_delivery("3.0.0")
    r = host.run(["1"], src_root=src)
    assert r.returncode == 0, r.stderr
    packs = [c for c in host.calls() if c.startswith("tar czf")]
    assert len(packs) == 1 and packs[0].endswith(f"-C {src} ."), host.calls()
    built = packs[0].split()[2]
    assert built.startswith(str(host.tmpdir)), "архив собран не во временном каталоге"
    assert Path(built).is_file()
    assert host.updates() == [f"awg-bot update {built} KEEP=1 JOIN=<unset>"], host.calls()
    assert not any(c.startswith("tar -xzOf") for c in host.calls()), \
        "версию распакованной поставки читают из файла, а не из архива"


def test_version_of_an_archive_only_delivery_is_read_from_the_archive(host):
    """Скрипт вытащили отдельно, рядом только архив — версия поставки из него.
    Не прочитай её — меню не предложит обновление вовсе."""
    host.installed("2.25.2", "server")
    tgz = host.archive("3.0.0")
    r = host.run(["1"], tgz=tgz)
    assert r.returncode == 0, r.stderr
    assert any(c.startswith(f"tar -xzOf {tgz}") for c in host.calls()), host.calls()
    assert not any(c.startswith("tar czf") for c in host.calls()), "архив уже есть — собирать нечего"


def test_without_a_working_install_there_is_no_menu(host):
    """Чистая машина (или только что снесённая пунктом 2) — никаких вопросов,
    сразу установка."""
    r = host.run([], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "Что делаем?" not in r.stderr and "CONTINUE_FRESH_INSTALL" in r.stdout
    assert host.calls() == []


def _previous_line(host, role: str) -> None:
    import shutil
    host.installed("4.2.0", role)
    shutil.rmtree(host.etc / "core"); shutil.rmtree(host.etc / "agent")
    (host.etc / "conf").mkdir()
    (host.etc / "env").write_text("BOT_TOKEN=DUMMY\n")


@pytest.mark.parametrize("role", ["server", "gateway"])
@pytest.mark.parametrize("code", [0, 1])
def test_an_install_of_the_previous_line_goes_to_the_move(host, role, code):
    """Код стоит, файла окружения службы хоста нет — прежняя линия (4.2.x): ни меню, ни установки поверх, всё решает
    перенос из поставки; его код выхода — код установщика."""
    _previous_line(host, role)
    src = host.tmp / "src"
    (src / "install/lib").mkdir(parents=True)
    (src / "install/lib/upgrade42-switch.sh").write_text("")
    (src / "awg-bot.sh").write_text(f'echo "MOVE $*"; exit {code}\n')
    before = host.snapshot()
    r = host.run(["1"], role=role, tgz=host.archive("5.0.0"), src_root=src)
    assert r.returncode == code and f"MOVE __u42 go {host.archive('5.0.0')}" in r.stdout, r.stdout + r.stderr
    assert host.snapshot() == before and host.updates() == []
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout and "1)" not in r.stderr, "меню показано"


def test_a_join_command_does_not_start_the_move(host):
    """Команда подключения несёт токен: на прежней линии он ни к чему, сначала перенос."""
    _previous_line(host, "gateway")
    before = host.snapshot()
    r = host.run(["1"], role="gateway", tgz=host.archive("5.0.0"), join="AWGJ1DUMMY")
    assert r.returncode == 1 and "сначала перенесите" in r.stderr and "DUMMY" not in r.stderr + r.stdout
    assert host.snapshot() == before and host.changes() == []


def test_a_delivery_without_the_move_touches_nothing(host):
    _previous_line(host, "server")
    (host.tmp / "src").mkdir()
    before = host.snapshot()
    r = host.run(["1"], tgz=host.archive("5.0.0"), src_root=host.tmp / "src")
    assert r.returncode == 1 and "нет программы переноса" in r.stderr and host.snapshot() == before


# ── awg-bot.sh: update и post_update ─────────────────────────────────────────

def _run_update(tmp_path: Path, keep: str | None, answers: str = "y", gateway: bool = False) -> subprocess.CompletedProcess:
    """cmd_update до решения про данные: ensure_python — первая команда после
    вопроса, на ней и останавливаемся, печатая решение."""
    src = flat()
    prog = (
        "set -euo pipefail\n"
        "INSTALL_DIR=/x; DATA_DIR=/x; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; CORE_SERVICE=awg-core\n"
        + etc_globals(None, etc="/x") + "\n"
        f"is_gateway_role() {{ return {0 if gateway else 1}; }}\n"
        "log() { echo \"LOG $*\"; }\n"
        "die() { echo \"DIE $*\"; exit 1; }\n"
        "require_root() { :; }; require_installed() { :; }; update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }\n"
        "update_first_exit() { :; }\n"                   # ловушка первой половины — test_update_sig_on_failure.py
        "prev_return_settle() { :; }; prev_return_left_refuse() { :; }\n"   # прерванного возврата нет — его доводка в test_return_settle.py
        'locate_tgz() { echo "$2"; }\n'
        # распаковка и проверка версии поставки идут ДО вопросов об удалении
        # данных (отказ «откат невозможен» — раньше вопросов): поставка подставная
        'tar() { mkdir -p "$4/x/awgbot"; : > "$4/x/awgbot/__main__.py"; }\n'   # tar xzf <tgz> -C <dir> …
        "chown() { :; }; compat_floor() { echo 3.4.0; }; tree_version() { echo 3.4.0; }; note_installed_digest() { :; }\n"
        "update_signature_gate() { :; }\n"         # ворота подписи зовутся всегда — их случаи в test_update_signature.py
        f'confirm() {{ echo "ASKED $1"; [[ "{answers}" == y ]]; }}\n'
        'ensure_python() { echo "WIPE=$wipe"; exit 0; }\n'
        + _func(src, "cmd_update") +
        'cmd_update /tmp/awg-bot.tgz\n'
    )
    env = {"PATH": "/usr/bin:/bin"}
    if keep is not None:
        env["AWG_UPDATE_KEEP"] = keep
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, env=env)


def test_the_installer_update_does_not_ask_about_deleting_data(tmp_path):
    """Человек уже выбрал «обновить, сохранив данные». Второй вопрос про
    удаление — ловушка: «y» по привычке снесла бы БД и секреты."""
    r = _run_update(tmp_path, "1")
    assert r.returncode == 0, r.stderr
    assert "ASKED" not in r.stdout, f"вопрос задан при KEEP=1: {r.stdout}"
    assert "WIPE=0" in r.stdout, r.stdout


@pytest.mark.parametrize("keep", [None, "0", ""])
def test_plain_update_still_asks_about_data(tmp_path, keep):
    """`sudo awg-bot update` руками — вопрос остаётся: это единственный путь
    обновиться с чистого листа без переустановки."""
    r = _run_update(tmp_path, keep)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("ASKED") == 2, r.stdout
    assert "WIPE=1" in r.stdout


@pytest.mark.parametrize("gateway", [False, True], ids=["server", "gateway"])
def test_the_question_names_the_bot_only_where_there_is_one(tmp_path, gateway):
    asked = next(ln for ln in _run_update(tmp_path, None, gateway=gateway).stdout.splitlines() if ln.startswith("ASKED"))
    assert "/x/agent" in asked and ("/x/bot" in asked) is not gateway, asked


class _PostUpdate:
    """cmd_post_update с подставными шагами сборки и подставным awg-bot.sh,
    который записывает, с чем его перезапустили."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.log = tmp_path / "calls.log"; self.log.write_text("")
        self.self_path = tmp_path / "awg-bot.sh"
        # токен подключения идёт окружением, не аргументом (ps, журнал sudo) — пишем и его
        fake_cmd(self.self_path, '#!/bin/sh\necho "self $*${AWG_JOIN_TOKEN:+ tok=$AWG_JOIN_TOKEN}" >> "$CALLS"\n')

    def run(self, bundle: str | None, wipe: str = "0", join: str = "") -> subprocess.CompletedProcess:
        src = flat()
        stubs = " ".join(f"{n}() {{ :; }};" for n in (
            "require_root", "rescue_arm", "post_update_rescue", "ensure_python", "ensure_ping", "ensure_time_sync", "build_venv",
            "parts_users", "parts_dirs", "install_unit", "ensure_host_autostart", "ensure_awg_module_loaded",
            "adopt_resolver", "seed_conf",
            "prune_old_kernel_builds", "update_done", "sleep",
            "prev_data_begin", "release_keep",             # снимок данных и пара выпуска — test_update_prev_data.py
            "ui_store_drop",                               # хранилище бота прежнего вида — test_snapshot_ui.py
            "update_work_drop",                            # каталог службы хоста с архивом — test_jobs_lock_probe.py
            "update_cleanup_drop",                         # свой временный каталог установщика — test_update_cleanup_dots.py
            "prev_units_save",                             # юниты рядом с прежним кодом — test_update_units_back.py
            "prev_release_save",                           # пара выпуска рядом с прежним кодом — test_update_release_back.py
            "link_unit_refresh",                           # шаблон юнита линков — test_update_link_unit.py
            "update_post_mark"))                           # отметка второй половины — test_update_post_reboot.py
        prog = (
            "set -euo pipefail\n"
            f'SELF_PATH="{self.self_path}"; SERVICE=awg-bot\n'
            f'DATA_DIR="{self.tmp}/data"; BOT_DATA_DIR="{self.tmp}/ui"\n' + etc_globals(None, etc=self.tmp / "etc") + "\n"
            f'UPDATE_POST="{self.tmp}/data/update-post"\n'
            + stubs + "\n"
            "install_role() { echo server; }\n"
            "update_guard_due() { return 1; }\n"      # сторож — tests/unit/test_update_guard.py
            "hold_id() { echo 0; }; update_hold_drop() { :; }; update_crosses_floor() { return 1; }\n"
            "systemctl() { return 0; }\n"
            + parts_life(src) + "\n"
            "log() { echo \"LOG $*\"; }; ok() { echo \"OK $*\"; }; warn() { echo \"WARN $*\"; }\n"
            "die() { echo \"DIE $*\"; exit 1; }\n"
            + _func(src, "update_env_steps") + _func(src, "cmd_post_update") +
            f'cmd_post_update {wipe}\necho AFTER_POST_UPDATE\n'
        )
        env = {"PATH": "/usr/bin:/bin", "CALLS": str(self.log)}
        if bundle is not None:
            env["AWG_UPDATE_THEN_BUNDLE"] = bundle           # прежний выпуск ставил — больше ничего не значит
        if join:
            env["AWG_UPDATE_THEN_JOIN"] = join
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, env=env)

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]


def test_post_update_joins_the_gateway_with_the_new_code(tmp_path):
    """Шлюз, подключаемый командой поверх агента другой версии: после
    «Обновление завершено» тот же процесс подключается уже новым кодом —
    служебным `__join`, токен — окружением, сменой процесса."""
    pu = _PostUpdate(tmp_path)
    r = pu.run(None, join="AWGJ1.DUMMYTOKEN")
    assert r.returncode == 0, r.stdout + r.stderr
    assert pu.calls() == ["self __join tok=AWGJ1.DUMMYTOKEN"], pu.calls()
    assert "Обновление завершено" in r.stdout
    assert "AFTER_POST_UPDATE" not in r.stdout, "join должен сменить процесс (exec)"


@pytest.mark.parametrize("bundle", [None, ""])
def test_post_update_without_a_join_just_finishes(tmp_path, bundle):
    """Обычное обновление (ВПС, шлюз без команды подключения) — никакого
    reconfigure и join."""
    pu = _PostUpdate(tmp_path)
    r = pu.run(bundle)
    assert r.returncode == 0, r.stdout + r.stderr
    assert pu.calls() == [], pu.calls()
    assert "Обновление завершено" in r.stdout and "AFTER_POST_UPDATE" in r.stdout


def test_post_update_ignores_a_first_run_file_from_an_old_installer(tmp_path):
    """Установщик прежнего выпуска мог передать файл первого применения
    (AWG_UPDATE_THEN_BUNDLE): файлов больше нет — обновление просто
    завершается, файл не применяется."""
    pu = _PostUpdate(tmp_path)
    bundle = tmp_path / "awg-gw-bundle.sh"; bundle.write_text("#!/bin/sh\n")
    r = pu.run(str(bundle))
    assert r.returncode == 0, r.stdout + r.stderr
    assert pu.calls() == [] and "AFTER_POST_UPDATE" in r.stdout


def test_post_update_with_wiped_data_does_not_join(tmp_path):
    """Данные удалены по запросу — дальше только ручной reconfigure;
    подключаться поверх пустой установки из хвоста обновления нельзя."""
    pu = _PostUpdate(tmp_path)
    r = pu.run(None, wipe="1", join="AWGJ1.DUMMYTOKEN")
    assert r.returncode != 0 and "DIE запусти: sudo awg-bot reconfigure" in r.stdout, r.stdout
    assert pu.calls() == []


def test_wipe_hands_the_routing_values_to_the_rollback(host):
    """Снос установщиком отдаёт откату обвязки значения из routing.env (своих умолчаний у скрипта нет), в
    том числе адрес IPv6; строка не по форме до окружения не доходит."""
    host.installed("2.25.2", "server")
    (host.etc / "core").mkdir(exist_ok=True)
    (host.etc / "core" / "routing.env").write_text(
        "# шапка\nCLIENT_SUBNET=10.8.1.0/24\nCLIENT_DNS_ADDR=2001:db8::53\nBAD=a;b\n", encoding="utf-8")
    script = host.sbin / "routing-host-setup.sh"
    script.write_text('#!/bin/sh\necho "routing-host-setup.sh NET=${CLIENT_SUBNET-} DNS=${CLIENT_DNS_ADDR-} '
                      'BAD=${BAD-} $*" >> "$CALLS"\n', encoding="utf-8")
    script.chmod(0o755)
    r = host.run(["2", "y", "УДАЛИТЬ"], tgz=host.archive("3.0.0"))
    assert r.returncode == 0, r.stderr
    assert "routing-host-setup.sh NET=10.8.1.0/24 DNS=2001:db8::53 BAD= --rollback" in host.calls(), host.calls()
