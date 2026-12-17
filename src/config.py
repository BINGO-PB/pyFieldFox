"""
Leitura do ``config.ini`` do projeto.

Formato simples, sem secoes: ``CHAVE = valor``. Aceita comentarios com ``#``
no fim da linha e valores entre aspas.

Por que este modulo existe:

    O painel (``notebooks/uirapuru_panel.ipynb``) lia o ``config.ini`` com um
    ``partition("=")`` cru, sem remover as aspas. Com ``HOST = "192.168.10.150"``
    o host virava ``'"192.168.10.150"'`` e o ``getaddrinfo`` falhava com
    ``[Errno -2] Name or service not known`` — o painel entao caia, sem aviso
    claro, no FieldFox simulado. Centralizar a leitura evita que cada notebook
    reimplemente (e erre) essa conversao.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "config.ini"

_QUOTES = "\"'"


def parse_value(raw: str) -> int | float | str:
    """Converte um valor do ini em int, float ou str.

    Exemplos::

        "5025"              -> 5025
        "10.0"              -> 10.0
        '"192.168.10.150"'  -> '192.168.10.150'
        "POS  # detector"   -> 'POS'
    """
    value = raw.split("#")[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in _QUOTES:
        value = value[1:-1].strip()
    try:
        number = float(value)
    except ValueError:
        return value
    integral = number.is_integer() and "." not in value and "e" not in value.lower()
    return int(number) if integral else number


def load_config(path: str | Path | None = None) -> dict[str, int | float | str]:
    """Le o ``config.ini`` e devolve as chaves ja convertidas.

    Um arquivo ausente devolve ``{}`` (os chamadores usam os defaults).
    """
    file = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    values: dict[str, int | float | str] = {}
    if not file.exists():
        return values
    for raw in file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key:
            values[key] = parse_value(value)
    return values


def clean_host(host: object) -> str:
    """Normaliza um host: sem espacos e sem aspas residuais."""
    return str(host).strip().strip(_QUOTES).strip()
