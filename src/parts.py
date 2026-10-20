"""
Catalogo de componentes da campanha (``data/parts.json``).

Cada componente descreve uma peça do setup (instrumento, cabo, filtro, LNA...)
com os valores de catalogo e os medidos, para que os relatórios possam comparar
**apenas componentes idênticos** entre execuções:

    {
      "label": "FILTER_01",          // usado nas campanhas e no layout
      "name": "Phase2 Filter_01",
      "type": "filter",              // cable | filter | lna | isolator | ...
      "model": "Phase2",
      "RF": "passive",               // passive | active
      "NominalGain": null,           // dB (negativo = perda)
      "NominalNF": null,             // dB
      "NominalTemperature": null,    // K
      "MeasuredGain": -0.165,        // dB
      "MeasuredNF": 0.165,           // dB
      "MeasuredTemp": null,          // K
      "reference": null              // URL do datasheet
    }

Os nomes em CamelCase do JSON são normalizados para os atributos em snake_case
do :class:`Part` (`NominalGain` -> ``nominal_gain_db``).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PARTS = ROOT / "data" / "parts.json"

RF_TYPES = ("passive", "active")

#: aliases aceitos por campo (JSON do usuario -> atributo)
_ALIASES: dict[str, tuple[str, ...]] = {
    "label": ("label", "Label", "id"),
    "name": ("name", "Name", "description", "descricao"),
    "type": ("type", "Type"),
    "model": ("model", "Model"),
    "rf": ("RF", "rf", "Rf"),
    "nominal_gain_db": ("NominalGain", "nominal_gain_db", "nominalgain"),
    "nominal_nf_db": ("NominalNF", "nominal_nf_db", "nominalnf"),
    "nominal_temperature_k": (
        "NominalTemperature",
        "nominal_temperature_k",
        "nominaltemperature",
    ),
    "measured_gain_db": ("MeasuredGain", "measured_gain_db", "measuredgain"),
    "measured_nf_db": ("MeasuredNF", "measured_nf_db", "measurednf"),
    "measured_temperature_k": (
        "MeasuredTemp",
        "MeasuredTemperature",
        "measured_temperature_k",
        "measuredtemp",
    ),
    "reference": ("reference", "Reference", "url", "datasheet"),
}


def _pick(data: dict[str, Any], campo: str) -> Any:
    for chave in _ALIASES[campo]:
        if chave in data:
            return data[chave]
    return None


def _numero(valor: Any) -> float | None:
    if valor is None or valor == "":
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Part:
    """Um componente do setup (valores de catálogo e medidos)."""

    label: str
    name: str = ""
    type: str = ""
    model: str | None = None
    rf: str = ""  # "passive" | "active"
    nominal_gain_db: float | None = None
    nominal_nf_db: float | None = None
    nominal_temperature_k: float | None = None
    measured_gain_db: float | None = None
    measured_nf_db: float | None = None
    measured_temperature_k: float | None = None
    reference: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Part:
        rf = str(_pick(data, "rf") or "").strip().lower()
        return cls(
            label=str(_pick(data, "label") or "").strip(),
            name=str(_pick(data, "name") or "").strip(),
            type=str(_pick(data, "type") or "").strip().lower(),
            model=(str(_pick(data, "model")).strip() if _pick(data, "model") else None),
            rf=rf if rf in RF_TYPES else "",
            nominal_gain_db=_numero(_pick(data, "nominal_gain_db")),
            nominal_nf_db=_numero(_pick(data, "nominal_nf_db")),
            nominal_temperature_k=_numero(_pick(data, "nominal_temperature_k")),
            measured_gain_db=_numero(_pick(data, "measured_gain_db")),
            measured_nf_db=_numero(_pick(data, "measured_nf_db")),
            measured_temperature_k=_numero(_pick(data, "measured_temperature_k")),
            reference=(
                str(_pick(data, "reference")) if _pick(data, "reference") else None
            ),
        )

    # -- apresentacao ------------------------------------------------------
    @property
    def is_active(self) -> bool:
        return self.rf == "active"

    def gain(self, nominal: bool = False) -> float | None:
        """Ganho medido (ou nominal) em dB; ``None`` quando não informado."""
        return self.nominal_gain_db if nominal else self.measured_gain_db

    def describe(self) -> str:
        partes = [f"{self.label:<14}", f"{self.name or '-':<22}"]
        partes.append(f"{self.type or '-':<16}")
        partes.append(f"{self.rf or '-':<8}")
        partes.append(f"{_fmt_db(self.nominal_gain_db):>8}")
        partes.append(f"{_fmt_db(self.nominal_nf_db):>8}")
        partes.append(f"{_fmt_db(self.measured_gain_db):>8}")
        partes.append(f"{_fmt_db(self.measured_nf_db):>8}")
        return " ".join(partes)


def _fmt_db(valor: float | None) -> str:
    return "n/d" if valor is None else f"{valor:.2f}"


@dataclass
class PartsBook:
    """O catálogo completo (lista de componentes indexada por label)."""

    parts: list[Part] = field(default_factory=list)
    source: str | None = None
    _index: dict[str, Part] = field(default_factory=dict, repr=False)

    # -- construcao --------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any], source: str | None = None) -> PartsBook:
        itens = data.get("components", data if isinstance(data, list) else [])
        partes = [Part.from_dict(item) for item in itens]
        livro = cls(parts=[p for p in partes if p.label], source=source)
        livro._reindexar()
        return livro

    @classmethod
    def from_file(cls, path: str | Path = DEFAULT_PARTS) -> PartsBook:
        caminho = Path(path)
        with open(caminho, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle), source=str(caminho))

    def _reindexar(self) -> None:
        self._index = {part.label.lower(): part for part in self.parts}

    # -- consulta ----------------------------------------------------------
    def __iter__(self):
        return iter(self.parts)

    def __len__(self) -> int:
        return len(self.parts)

    def get(self, label: str) -> Part | None:
        """Componente pelo label (sem diferenciar maiúsculas/minúsculas)."""
        return self._index.get(str(label).strip().lower())

    def __contains__(self, label: object) -> bool:
        return str(label).strip().lower() in self._index

    @property
    def labels(self) -> list[str]:
        return [part.label for part in self.parts]

    def of_type(self, tipo: str) -> list[Part]:
        return [p for p in self.parts if p.type == tipo.strip().lower()]

    # -- comparacao --------------------------------------------------------
    def same_component(self, a: str, b: str) -> bool:
        """Dois nomes (*labels* ou descrições) apontam para o mesmo componente.

        A regra segue o plano da campanha:

        * se o texto casa com um ``label`` do catálogo, é o mesmo componente
          quando o label é o mesmo (``LNA_01_01`` != ``LNA_01_02``);
        * sem informação de parts, a **mesma descrição** (ignorando
          maiúsculas/espaços) é considerada o mesmo componente.
        """
        texto_a, texto_b = str(a).strip(), str(b).strip()
        parte_a, parte_b = self.get(texto_a), self.get(texto_b)
        if parte_a is not None and parte_b is not None:
            return parte_a.label == parte_b.label
        return _normalizar(texto_a) == _normalizar(texto_b)

    def component_key(self, texto: str) -> str:
        """Chave de identidade usada para agrupar medidas.

        ``FILTER_01`` -> ``label:filter_01``; texto livre -> ``desc:<texto>``.
        """
        parte = self.get(texto)
        if parte is not None:
            return f"label:{parte.label.lower()}"
        return f"desc:{_normalizar(texto)}"

    # -- apresentacao ------------------------------------------------------
    def describe(self) -> str:
        cabecalho = (
            f"{'LABEL':<14} {'NOME':<22} {'TIPO':<16} {'RF':<8} "
            f"{'G. NOM':>8} {'NF NOM':>8} {'G. MED':>8} {'NF MED':>8}"
        )
        linhas = [cabecalho, "-" * len(cabecalho)]
        linhas.extend(part.describe() for part in self.parts)
        return "\n".join(linhas)

    def datasheet_urls(self) -> dict[str, str]:
        return {part.label: part.reference for part in self.parts if part.reference}


def _normalizar(texto: str) -> str:
    return " ".join(str(texto).strip().lower().split())


def load_parts(path: str | Path | None = None) -> PartsBook:
    """Carrega ``data/parts.json`` (ou o caminho indicado).

    Sem arquivo, devolve um catálogo vazio — o resto do sistema continua
    funcionando e a comparação cai na regra "mesma descrição = mesmo
    componente".
    """
    caminho = Path(path) if path else DEFAULT_PARTS
    if not caminho.exists():
        return PartsBook()
    return PartsBook.from_file(caminho)


def find_labels(texto: str, book: PartsBook) -> list[str]:
    """Labels citados num texto de layout/descrição, na ordem em que aparecem."""
    encontrados: list[str] = []
    for parte in book:
        if parte.label and parte.label.lower() in texto.lower():
            encontrados.append(parte.label)
    return encontrados


def unknown_labels(labels: Iterable[str], book: PartsBook) -> list[str]:
    """Labels do layout que não existem no catálogo."""
    return [label for label in labels if book.get(label) is None]
