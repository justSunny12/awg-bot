"""Общее для случаев эталонов: заглушки ключей, конфиги, исходное состояние хоста."""
from __future__ import annotations


def key(tag: str) -> str:
    """Заглушка ключа: 43 знака base64 и «=», словом DUMMY."""
    body = f"DUMMY{tag}"
    return body + "A" * (43 - len(body)) + "="


OBF = "Jc = 5\nJmin = 10\nJmax = 50\nS1 = 20\nS2 = 30\nS3 = 40\nS4 = 50\n" \
      "H1 = 100000-150000\nH2 = 600000000-600100000\nH3 = 1100000000-1100100000\nH4 = 1600000000-1600100000\n"
OBF_ENV = {"JC": "5", "JMIN": "10", "JMAX": "50", "S1": "20", "S2": "30", "S3": "40", "S4": "50",
           "H1": "100000-150000", "H2": "600000000-600100000", "H3": "1100000000-1100100000",
           "H4": "1600000000-1600100000"}

APP_YAML = ('network:\n  subnet_cidr: "10.8.1.0/24"\nawg:\n  interface: "awg0"\n'
            '  migration_interface: "awgmig"\nclient_config:\n  dns1: "1.1.1.1"\n  dns2: "9.9.9.9"\n'
            '  admin_dns: "10.255.53.53"\n  keepalive_seconds: "20-30"\nrouting:\n  gw_interface: "awglink"\n')
