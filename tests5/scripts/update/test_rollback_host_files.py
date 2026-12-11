"""awg-bot.sh: файлы настроек хоста, которыми владеет продукт, — в снимке данных
и при возврате на прежнюю версию (install/lib/prevetc.sh).

Переезд на второй интерфейс переписывает адрес прослушивания резолвера
пользователей; снимок без этого файла возвращал базу и конфиги AWG, а резолвер
оставался на адресе снятого интерфейса и не стартовал — у пользователей нет DNS.
Теперь перечень prev_host_files (резолверы, пересылка пакетов, таблица
файервола) идёт в снимок с sha256 и расчётом места, возврат кладёт файлы рядом,
потом заменяет, лишнее по шаблонам перечня убирает, а службы, чьи настройки
вернулись другими, перезапускает до старта бота прежней версии.

Цена ошибки: файл резолвера не вернулся — пользователи без DNS; убран чужой файл
из тех же каталогов — сломана чужая служба; перезапуск неизменившейся службы —
оборванные запросы на пустом месте; перезапуск резолвера до подъёма интерфейсов —
резолвер падает на адресе, которого ещё нет. Скрипт настоящий целиком;
systemctl, ip, awg-quick и sysctl — подставные с журналом вызовов.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

import pytest

from tests5.kit.shell import ROOT, host_path, put_core_env
from tests5.scripts.update.test_rollback_host_state import LINK_UNIT, _Net
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

RESOLVER = "listen-address=192.0.2.1\nno-resolv\n"
RESOLVER_MIGRATED = "listen-address=192.0.2.1\nlisten-address=198.51.100.1\nno-resolv\n"
MAIN = "bind-interfaces\nconf-dir=/etc/awgbot-dns/conf.d,*.conf\n"
INTERCEPT = "listen-address=203.0.113.53\n"
UNIT = "[Unit]\nStartLimitIntervalSec=0\n[Service]\nRestart=on-failure\nAmbientCapabilities=CAP_NET_ADMIN\n"
ADMIN_CONF = "listen-address=203.0.113.250\nbind-interfaces\n"
SYSCTL = "net.ipv4.ip_forward=1\n"
GUARD = "table inet awg_bot_guard {\n}\n"
SYSCTL_STUB = '#!/bin/sh\necho "sysctl $*" >> "$CALLS"\nexit "${SYSCTL_RC:-0}"\n'
DNSMASQ, ADMIN = "awgbot-dns.service", "awgbot-admin-dns.service"


class _Host(_Net):
    """Сервер с файлами настроек хоста продукта и чужими файлами в тех же каталогах."""

    def __init__(self, tmp: Path, *, admin: bool = True):
        self.d = {n: Path(host_path(tmp, n)) for n in
                  ("USERS_DNS_DIR", "ADMIN_DNS_DIR", "SYSCTL_D_DIR", "NFT_D_DIR")}
        self.dns_unit = Path(host_path(tmp, "USERS_DNS_UNIT"))
        dns, adm, sysd, nft = (self.d[n] for n in self.d)
        for p in (dns / "conf.d", self.dns_unit.parent, sysd, nft):
            p.mkdir(parents=True, exist_ok=True)
        self.put(dns / "dnsmasq.conf", MAIN)
        self.put(dns / "conf.d" / "awgbot-resolver.conf", RESOLVER); self.put(dns / "conf.d" / "awgbot-intercept.conf", INTERCEPT)
        self.put(self.dns_unit, UNIT)
        # чужой юнит рядом со своим: в снимок не идёт и возвратом не трогается
        self.put(self.dns_unit.parent / "other.service", "DUMMY unit of the administrator\n")
        if admin:
            (adm / "records.d").mkdir(parents=True); adm.chmod(0o750)
            self.put(adm / "dnsmasq.conf", ADMIN_CONF); self.put(adm / "records.d" / "gw1.conf", "DUMMY records\n")
        self.put(sysd / "99-awg-bot.conf", SYSCTL); self.put(sysd / "10-other.conf", "DUMMY vm.swappiness=10\n")
        self.put(nft / "awg-bot-guard.nft", GUARD); self.put(nft / "other.nft", "DUMMY table of the administrator\n")
        super().__init__(tmp)
        _exe(self.bin / "sysctl", SYSCTL_STUB)
        self.host_before = self.host_files()

    @staticmethod
    def put(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")

    def host_files(self) -> dict:
        out = {}
        for name, d in self.d.items():
            out[name] = _files(d) if d.exists() else None
            if d.exists():
                out[name + ":mode"] = d.stat().st_mode & 0o777
        out["USERS_DNS_UNIT"] = self.dns_unit.read_bytes() if self.dns_unit.exists() else None
        out["other.service"] = (self.dns_unit.parent / "other.service").read_bytes()
        return out

    def meta_lines(self) -> list[str]:
        return (self.snap / "meta").read_text(encoding="utf-8").splitlines()


def _migrated(host: _Host) -> None:
    """Новая версия поработала: резолвер слушает адрес второго интерфейса, у неё свой
    файл списков, правлены записи резолвера администратора и таблица файервола."""
    host.live()
    dns, adm, nft = host.d["USERS_DNS_DIR"] / "conf.d", host.d["ADMIN_DNS_DIR"], host.d["NFT_D_DIR"]
    host.put(dns / "awgbot-resolver.conf", RESOLVER_MIGRATED)
    host.put(dns / "awgbot-routing.conf", "nftset=/example.org/4#inet#awg_bot_route#ru4\n")
    host.put(adm / "records.d" / "gw2.conf", "DUMMY records of a new gateway\n")
    host.put(nft / "awg-bot-guard.nft", GUARD.replace("{", "{ # DUMMY new rules"))


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_takes_the_host_files_of_the_product_and_only_them(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    h = host.snap / "host"
    assert _files(h / "users-dns") == {"dnsmasq.conf": MAIN.encode(), "conf.d/awgbot-resolver.conf": RESOLVER.encode(),
                                       "conf.d/awgbot-intercept.conf": INTERCEPT.encode()}
    assert _files(h / "users-dns-unit") == {"awgbot-dns.service": UNIT.encode()}
    assert _files(h / "admin-dns") == {"dnsmasq.conf": ADMIN_CONF.encode(), "records.d/gw1.conf": b"DUMMY records\n"}
    assert (h / "admin-dns").stat().st_mode & 0o777 == 0o750, "режим каталога резолвера администратора не снят"
    assert _files(h / "sysctl") == {"99-awg-bot.conf": SYSCTL.encode()}
    assert _files(h / "nft") == {"awg-bot-guard.nft": GUARD.encode()}
    meta = host.meta()
    for name in ("users-dns/conf.d/awgbot-resolver.conf", "users-dns-unit/awgbot-dns.service",
                 "admin-dns/records.d/gw1.conf", "sysctl/99-awg-bot.conf"):
        assert meta["SHA"]["host/" + name] == hashlib.sha256((h / name).read_bytes()).hexdigest(), name
    listed = {str(p.relative_to(host.snap)) for p in host.snap.rglob("*") if p.is_file()} - {"meta"}
    assert set(meta["SHA"]) == listed
    assert [ln for ln in host.meta_lines() if ln.startswith("HOST=")] == [
        "HOST=users-dns 1", "HOST=users-dns-unit 1", "HOST=admin-dns 1", "HOST=sysctl 1", "HOST=nft 1"]


def test_a_directory_that_did_not_exist_is_remembered_as_absent(tmp_path):
    host = _Host(tmp_path, admin=False)
    host.post_update()
    assert "HOST=admin-dns 0" in host.meta_lines() and not (host.snap / "host" / "admin-dns").exists()


def test_the_host_files_count_towards_the_space_the_snapshot_needs(tmp_path):
    host = _Host(tmp_path)
    _exe(host.bin / "df", "#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted on'\n"
                          "echo '/dev/DUMMY 100000 50000 50000 50% /'\n")
    big = host.d["NFT_D_DIR"] / "awg-bot-guard.nft"
    _exe(host.bin / "du", f'#!/bin/sh\ncase "$2" in "{big}") echo "40000 $2"; exit 0 ;; esac\nexec /usr/bin/du "$@"\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and f"для снимка данных не хватает места в {host.inst}: нужно" in r.stderr, r.stdout + r.stderr


def test_a_gateway_takes_only_its_plumbing_and_none_of_the_server_files(tmp_path):
    """Шлюз: каталог обвязки и юнит обвязки (test_rollback_gw_files.py), файлов настроек хоста сервера — нет."""
    host = _Host(tmp_path)
    put_core_env(host.etc, "gateway", AWG_CORE_AWG_DIR=str(host.awg))
    host.post_update()
    assert [ln for ln in host.meta_lines() if ln.startswith("HOST=")] == ["HOST=awg-gw 0", "HOST=gw-unit 1"]
    assert sorted(p.name for p in (host.snap / "host").iterdir()) == ["gw-unit"]
    assert not any((host.snap / "host" / "gw-unit").iterdir())


# ── возврат ──────────────────────────────────────────────────────────────────

def test_rollback_puts_the_host_files_back_and_drops_what_the_new_version_added(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.host_files() == host.host_before, "файлы настроек хоста не прежние (или тронуты чужие)"
    assert not (host.d["USERS_DNS_DIR"] / "conf.d" / "awgbot-routing.conf").exists()
    for d in host.d.values():
        assert not list(d.parent.glob(".*prev-data-*")) and not list(d.glob(".*prev-data-*")), d


def test_only_services_whose_settings_came_back_different_are_restarted(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    r = host.rollback()
    did = host.did()
    assert f"systemctl restart {DNSMASQ}" in did and f"systemctl restart {ADMIN}" in did, did
    assert not [c for c in did if c.startswith("sysctl")], "пересылка пакетов не менялась — sysctl незачем"
    assert not [c for c in did if "nftables" in c], "таблицу файервола сверяет прежняя версия на старте"
    assert "резолвер пользователей перезапущен: его настройки вернулись из снимка" in r.stdout
    assert "резолвер администратора перезапущен: его настройки вернулись из снимка" in r.stdout


def test_nothing_changed_means_no_restart(tmp_path):
    host = _Host(tmp_path).updated()
    host.live()
    host.rollback()
    did = host.did()
    assert not [c for c in did if DNSMASQ in c or ADMIN in c or c.startswith("sysctl")], did


def test_the_resolver_restarts_after_the_interfaces_and_before_the_bot(tmp_path):
    """Резолвер слушает адреса интерфейсов: перезапуск — после того, как возврат привёл
    их к снимку, и до запуска бота прежней версии и подмены его юнита."""
    host = _Host(tmp_path).updated()
    _migrated(host)
    host.conf_put("awglink", host.awg.joinpath("awglink.conf").read_text(encoding="utf-8").replace("51821", "51999"))
    host.rollback()
    did = host.did()
    assert did.index(f"systemctl restart {LINK_UNIT}") < did.index(f"systemctl restart {DNSMASQ}") \
        < did.index("systemctl daemon-reload") < did.index("systemctl start awg-bot"), did


def test_a_changed_unit_reloads_systemd_before_the_resolver_restarts(tmp_path):
    host = _Host(tmp_path).updated()
    host.live()
    host.put(host.dns_unit, UNIT + "RestartSec=1\n")
    host.rollback()
    did = host.did()
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl restart {DNSMASQ}"), did
    assert host.host_files() == host.host_before


def test_a_changed_sysctl_file_is_applied_again(tmp_path):
    host = _Host(tmp_path).updated()
    host.live()
    sysd = host.d["SYSCTL_D_DIR"]
    host.put(sysd / "99-awg-bot.conf", SYSCTL + "net.ipv4.conf.all.rp_filter=2\n")
    r = host.rollback()
    assert f"sysctl -q -p {sysd}/99-awg-bot.conf" in host.did(), host.did()
    assert f"параметры ядра из {sysd}/99-awg-bot.conf применены заново" in r.stdout
    assert host.host_files() == host.host_before


def test_a_resolver_of_the_administrator_that_did_not_exist_is_stopped(tmp_path):
    host = _Host(tmp_path, admin=False).updated()
    host.live()
    adm = host.d["ADMIN_DNS_DIR"]
    (adm / "records.d").mkdir(parents=True)
    host.put(adm / "dnsmasq.conf", ADMIN_CONF)
    r = host.rollback()
    assert r.returncode == 0 and not adm.exists(), r.stdout + r.stderr
    assert f"systemctl disable --now {ADMIN}" in host.did()
    assert "резолвер администратора остановлен и снят с автозагрузки: на момент снимка его не было" in r.stdout


def test_a_resolver_that_does_not_restart_is_told(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    _exe(host.bin / "systemctl", (host.bin / "systemctl").read_text(encoding="utf-8").replace(
        'echo "systemctl $*" >> "$CALLS"\n',
        'echo "systemctl $*" >> "$CALLS"\n[ "$1 $2" = "restart awgbot-dns.service" ] && exit 1\n', 1))
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("резолвер пользователей не перезапустился после возврата его настроек — journalctl -u awgbot-dns -e "
            "-o short-iso") in r.stderr, r.stderr


def test_a_returned_resolver_with_addresses_is_enabled_before_the_restart(tmp_path):
    """Новая версия могла снять экземпляр с автозагрузки (ему было нечего слушать): вернувшийся с адресами без
    включения не встал бы после перезагрузки."""
    host = _Host(tmp_path).updated()
    _migrated(host)
    r = host.rollback()
    did = host.did()
    assert r.returncode == 0, r.stdout + r.stderr
    assert did.index(f"systemctl enable {DNSMASQ}") < did.index(f"systemctl restart {DNSMASQ}"), did


def test_a_resolver_that_is_not_enabled_is_told_and_still_restarted(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    _exe(host.bin / "systemctl", (host.bin / "systemctl").read_text(encoding="utf-8").replace(
        'echo "systemctl $*" >> "$CALLS"\n',
        'echo "systemctl $*" >> "$CALLS"\n[ "$1 $2" = "enable awgbot-dns.service" ] && exit 1\n', 1))
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl enable awgbot-dns.service" in r.stderr, r.stderr
    assert f"systemctl restart {DNSMASQ}" in host.did()


def test_the_guard_brings_the_host_files_back_the_same_way(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    _migrated(host)
    host.guard()
    assert host.host_files() == host.host_before and f"systemctl restart {DNSMASQ}" in host.did()


def test_a_copy_that_fails_leaves_the_host_files_as_they_are(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    was = host.host_files()
    _exe(host.bin / "cp", '#!/bin/sh\ncase "$*" in *"/.prev-data/host/"*) exit 1 ;; esac\nexec /bin/cp "$@"\n')
    r = host.rollback()
    assert r.returncode == 1 and "данные снимка не легли рядом с нынешними" in r.stderr, r.stdout + r.stderr
    assert host.whose() == "new", "прежний код поставлен, а его данные не легли"
    assert host.host_files() == was
    assert not [c for c in host.did() if DNSMASQ in c or c.startswith("systemctl disable --now awg-")]
    for d in host.d.values():
        assert not list(d.parent.glob(".*prev-data-in*")) and not list(d.glob(".*prev-data-in*")), d


def test_a_snapshot_that_lost_its_host_files_is_refused(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in host.meta_lines() if " host/users-dns/" not in ln), encoding="utf-8")
    shutil.rmtree(host.snap / "host" / "users-dns")
    r = host.rollback()
    assert r.returncode == 1 and "не сошёлся с записанным sha256: host/users-dns" in r.stderr, r.stderr


def test_a_snapshot_of_the_former_layout_leaves_the_host_files_alone(tmp_path):
    """Снимок, снятый до этих правил (ни строк HOST=, ни раздела host/), — возврат как
    прежде: файлы настроек хоста не трогаются, службы не перезапускаются."""
    host = _Host(tmp_path).updated()
    _migrated(host)
    was = host.host_files()
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in host.meta_lines()
                            if not ln.startswith("HOST=") and " host/" not in ln), encoding="utf-8")
    shutil.rmtree(host.snap / "host")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.host_files() == was and not [c for c in host.did() if DNSMASQ in c or ADMIN in c]


# ── сторож перечня ───────────────────────────────────────────────────────────
# Каталоги настроек хоста на сервере, куда пишет продукт; запись в них ищется в
# скриптах поставки и в службе хоста — строкой пути или переменной с каталогом.
KNOWN = {"/etc/awgbot-dns": "users-dns", "/etc/sysctl.d": "sysctl", "/etc/nftables.d": "nft",
         "/etc/awgbot-admin-dns": "admin-dns"}
# Каталоги системного dnsmasq: сервер в них больше не пишет (свой экземпляр — в /etc/awgbot-dns), запись туда —
# находка сторожа, кроме исключений шлюза ниже. Юнит своего экземпляра лежит среди всех юнитов (раздел
# users-dns-unit): каталог юнитов сторож не обходит.
WATCHED = ("/etc/dnsmasq.d", "/etc/systemd/system/dnsmasq.service.d")
UNIT_DIR = "/etc/systemd/system"
# файл (или шаблон) → почему его нет в перечне снимка
EXCEPTIONS: dict[str, str] = {
    "/etc/sysctl.d/99-awgbot-gw.conf": "шлюз: каталоги и файлы шлюза — отдельный проход",
    "/etc/sysctl.d/98-awg-gw-lan.conf": "шлюз: каталоги и файлы шлюза — отдельный проход",
    "/etc/systemd/system/dnsmasq.service.d/awg-gw.conf": "шлюз: каталоги и файлы шлюза — отдельный проход",
    "/etc/dnsmasq.d/awg-gw-*": "шлюз: фиды, свои списки и записи соседей — отдельный проход",
    "/etc/dnsmasq.d": "шлюз: каталог фидов обвязки шлюза (core/lan, routing-gw-setup.sh) — отдельный проход",
    "/etc/dnsmasq.d/*": "снятие шлюза перебирает файлы системной службы в поисках чужих настроек — чтение, не запись",
}
def _excepted(entry: str, path: str) -> bool:
    """Исключение покрывает путь: «каталог/*» — перебор каталога целиком, сверяется буквально (как шаблон он
    покрыл бы любой файл каталога); иное со звёздочкой — шаблон имени."""
    if path == entry or entry.endswith("/*"):
        return path == entry
    return re.fullmatch(re.escape(entry).replace(r"\*", ".*"), path) is not None


_DIRS = "|".join(re.escape(d) for d in sorted((*KNOWN, *WATCHED), key=len, reverse=True))
_DIR_ALT = r"(?:/etc/systemd/system/\$\{?DNSMASQ_SERVICE\}?\.service\.d)"
_FILE = r"/(?:[A-Za-z0-9_.*-]|\$\{?[A-Za-z_]+\}?)+"              # имя файла: буквы, шаблон, переменная
_LITERAL = re.compile(rf"(?:{_DIRS}|{_DIR_ALT})(?:{_FILE})?")
_SH_VAR = re.compile(r'^\s*(?:local\s+)?([A-Z_][A-Z0-9_]*)="(?:\$\{[A-Z_]+:-)?(' + _DIRS + r')\}?"', re.M)


def _norm(path: str) -> str:
    path = re.sub(r"\$\{?DNSMASQ_SERVICE\}?", "dnsmasq", path)
    return re.sub(r"\$\{?[A-Za-z_]+\}?|\{[^}]*\}", "*", path)


def _code_lines(path: Path) -> str:
    """Текст без строк-комментариев: путь в комментарии — не запись."""
    keep = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    return "\n".join(keep)


def _found() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    files = sorted((ROOT / "install").rglob("*.sh")) + sorted((ROOT / "awgbot" / "core").rglob("*.py")) \
        + [ROOT / "awg-bot.sh"]
    for f in files:
        text = _code_lines(f)
        rel = str(f.relative_to(ROOT))
        for m in _LITERAL.finditer(text):
            out.setdefault(_norm(m.group(0)), set()).add(rel)
        # переменная с каталогом и файл под ней: D="${AWG_DNSMASQ_D:-/etc/dnsmasq.d}" … "$D/x.conf"
        for var, d in _SH_VAR.findall(text):
            for m in re.finditer(rf"\$\{{?{var}\}}?({_FILE})", text):
                out.setdefault(_norm(d + m.group(1)), set()).add(rel)
        # Python: ИМЯ: Final = "<каталог>…" и ИМЯ + "/файл"
        for var, d in re.findall(rf'^([A-Z_][A-Z0-9_]*)(?::\s*Final)?\s*=\s*"({_DIRS})"', text, re.M):
            for m in re.finditer(rf'\b{var}\s*\+\s*"(/[A-Za-z0-9_.-]+)"', text):
                out.setdefault(d + m.group(1), set()).add(rel)
    return out


def _covered(path: str, entries: list[tuple[str, list[str]]]) -> bool:
    import fnmatch
    for d, pats in entries:
        if pats == ["-"] and (path == d or path.startswith(d + "/")):
            return True
        if path.rsplit("/", 1)[0] == d and any(fnmatch.fnmatch(path.rsplit("/", 1)[1], p) or
                                                 fnmatch.fnmatch(p, path.rsplit("/", 1)[1]) for p in pats):
            return True
    return False


def _entries(tmp_path: Path) -> list[tuple[str, list[str]]]:
    """Перечень prev_host_files сервера — с настоящими каталогами (как в awg-bot.sh)."""
    import subprocess
    from tests5.kit.shell import core_value, flat
    src = flat()
    start = src.index("prev_host_files() {")
    func = src[start:src.index("\n}\n", start) + 3]
    names = ("USERS_DNS_DIR", "USERS_DNS_UNIT", "ADMIN_DNS_DIR", "SYSCTL_D_DIR", "NFT_D_DIR")
    prog = "\n".join(["set -euo pipefail", *(f'{n}="{core_value(n)}"' for n in names),
                      "is_gateway_role() { return 1; }", func, "prev_host_files"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    out = []
    for ln in r.stdout.splitlines():
        _key, d, *pats = ln.split()
        out.append((d, pats))
    return out


def test_every_host_settings_file_the_product_writes_is_in_the_snapshot_or_named_as_an_exception(tmp_path):
    entries = _entries(tmp_path)
    assert {d for d, _ in entries} - {UNIT_DIR} == set(KNOWN), "перечень снимка и каталоги сторожа разошлись"
    assert (UNIT_DIR, ["awgbot-dns.service"]) in entries, "юнит своего резолвера пользователей не в снимке"
    found = _found()
    assert "/etc/awgbot-dns/conf.d" in found and "/etc/nftables.d/awg-bot-guard.nft" in found, \
        "сторож не находит заведомые записи — его разбор сломан"
    loose = {p: sorted(w) for p, w in found.items()
             if p not in KNOWN and not _covered(p, entries)
             and not any(_excepted(e, p) for e in EXCEPTIONS)}
    assert loose == {}, f"файлы настроек хоста вне перечня снимка (prev_host_files) и вне исключений: {loose}"


def test_the_exceptions_are_still_found_in_the_code():
    """Исключение, которое больше нигде не пишется, — снимается: перечень закрыт в обе стороны."""
    found = _found()
    stale = [e for e in EXCEPTIONS if not any(_excepted(e, p) for p in found)]
    assert stale == [], stale


def test_a_directory_glob_exception_covers_only_itself():
    assert _excepted("/etc/dnsmasq.d/*", "/etc/dnsmasq.d/*")
    assert not _excepted("/etc/dnsmasq.d/*", "/etc/dnsmasq.d/awgbot-resolver.conf")
    assert _excepted("/etc/dnsmasq.d/awg-gw-*", "/etc/dnsmasq.d/awg-gw-*.conf")


def _rolled_back_without_addresses(tmp_path, *, instance: bool):
    """На момент снимка экземпляр был без адресов (только файл списков) или его не было вовсе; новая версия завела
    резолвер с адресами — возврат."""
    host = _Host(tmp_path)
    conf_d = host.d["USERS_DNS_DIR"] / "conf.d"
    for name in ("awgbot-resolver.conf", "awgbot-intercept.conf"):
        (conf_d / name).unlink()
    if instance:
        host.put(conf_d / "awgbot-routing.conf", "nftset=/example.org/4#inet#awg_bot_route#ru4\n")
    else:
        shutil.rmtree(host.d["USERS_DNS_DIR"])
        host.dns_unit.unlink()
    host.updated()
    host.live()
    conf_d.mkdir(parents=True, exist_ok=True)
    host.put(host.d["USERS_DNS_DIR"] / "dnsmasq.conf", MAIN)
    host.put(conf_d / "awgbot-resolver.conf", RESOLVER_MIGRATED)
    host.put(host.dns_unit, UNIT)
    return host, host.rollback()


@pytest.mark.parametrize("instance", [True, False], ids=["without-addresses", "absent"])
def test_a_returned_resolver_with_nothing_to_listen_is_stopped_not_restarted(tmp_path, instance):
    """Экземпляр с bind-interfaces без единого адреса сел бы на все адреса хоста: возврат его не поднимает."""
    host, r = _rolled_back_without_addresses(tmp_path, instance=instance)
    did = host.did()
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"systemctl restart {DNSMASQ}" not in did, did
    assert f"systemctl stop {DNSMASQ}" in did and f"systemctl disable {DNSMASQ}" in did, did
    assert "резолвер пользователей остановлен и снят с автозагрузки" in r.stdout
