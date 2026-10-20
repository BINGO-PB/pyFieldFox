"""
Layout da observação: ligações entre componentes do setup + diagrama Mermaid.

O manifesto da campanha pode trazer uma string de layout usando os **labels de
``data/parts.json``**::

    "layout": "SA --> CABLE; CABLE --> FILTER_01; FILTER_01 --> CHAIN_01"

Aceita ``;``, ``->``, ``-->``, ``→`` e quebras de linha como separadores, e
ignora comentários com ``#``. A partir disso:

* :func:`parse_layout` -> lista de arestas ``(origem, destino)``;
* :func:`to_mermaid` -> texto ``flowchart LR`` pronto para o notebook (célula
  mermaid) e para a documentação;
* :func:`unknown_labels` -> labels citados que não existem no catálogo.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

try:
    from .parts import PartsBook, load_parts
except ImportError:  # execucao como script
    from src.parts import PartsBook, load_parts

#: separadores entre arestas
_SEPARADORES = re.compile(r"[;\n]+")
#: formatos de seta aceitos (do mais longo para o mais curto, para nao casar
#: "==>" como "=>" nem "-->" como "->")
_SETAS = ("==>", "-->", "=>", "->", "→")

#: caracteres que o lexer do mermaid aceita como id de nó
_ID_SEGURO = re.compile(r"[^0-9A-Za-z_]")


@dataclass(frozen=True)
class Edge:
    """Uma ligação ``origem --> destino`` do setup."""

    source: str
    target: str

    def describe(self) -> str:
        return f"{self.source} --> {self.target}"


def parse_layout(text: str | None) -> list[Edge]:
    """Converte a string de layout em arestas (ignora linhas vazias e ``#``)."""
    if not text:
        return []
    edges: list[Edge] = []
    for trecho in _SEPARADORES.split(str(text)):
        linha = trecho.split("#")[0].strip()
        if not linha:
            continue
        seta = next((s for s in _SETAS if s in linha), None)
        if seta is None:
            continue
        origem, _, destino = linha.partition(seta)
        origem, destino = origem.strip(), destino.strip()
        if origem and destino:
            edges.append(Edge(origem, destino))
    return edges


def node_id(label: str) -> str:
    """Id válido no Mermaid para o label (``HORN_CABLE_01`` -> ``HORN_CABLE_01``)."""
    seguro = _ID_SEGURO.sub("_", label.strip())
    return seguro if seguro and seguro[0].isalpha() else f"n_{seguro}"


def _rotulo(label: str, book: PartsBook | None) -> str:
    if book is None:
        return label
    parte = book.get(label)
    if parte is None or not parte.name or parte.name == parte.label:
        return label
    return f"{parte.label} · {parte.name}"


def to_mermaid(
    edges: Iterable[Edge],
    book: PartsBook | None = None,
    direction: str = "LR",
    title: str | None = None,
) -> str:
    """Gera o texto Mermaid (``flowchart``) do layout.

    Usa ``flowchart`` (não ``architecture-beta``): aceita rótulos com hífen,
    números, espaços e ``·``.
    """
    arestas = list(edges)
    linhas = [f"flowchart {direction}"]
    nos: dict[str, str] = {}
    for edge in arestas:
        for label in (edge.source, edge.target):
            if label not in nos:
                nos[label] = f'    {node_id(label)}["{_rotulo(label, book)}"]'
    linhas.extend(nos.values())
    for edge in arestas:
        linhas.append(f"    {node_id(edge.source)} --> {node_id(edge.target)}")
    if title:
        linhas.insert(0, f"---\ntitle: {title}\n---")
    return "\n".join(linhas)


def unknown_labels(edges: Iterable[Edge], book: PartsBook | None = None) -> list[str]:
    """Labels citados no layout que não estão no catálogo (na ordem de uso)."""
    if book is None:
        return []
    desconhecidos: list[str] = []
    for edge in edges:
        for label in (edge.source, edge.target):
            if book.get(label) is None and label not in desconhecidos:
                desconhecidos.append(label)
    return desconhecidos


def chain_text(edges: Iterable[Edge]) -> str:
    """Resumo linear do caminho (``SA -> CABLE -> FILTER_01``)."""
    arestas = list(edges)
    if not arestas:
        return ""
    caminho = [arestas[0].source]
    for edge in arestas:
        caminho.append(edge.target)
    return " -> ".join(caminho)


def render(
    layout: str | None,
    parts_path: str | None = None,
    title: str | None = None,
) -> str:
    """Atalho: layout em texto -> diagrama Mermaid (catálogo opcional)."""
    book = load_parts(parts_path)
    edges = parse_layout(layout)
    return to_mermaid(edges, book, title=title)
