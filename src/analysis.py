"""
Fusão de medidas de várias execuções, comparando **apenas componentes idênticos**.

Uma campanha pode ser repetida (antes/depois de trocar um cabo, por exemplo).
As medidas ficam em ``data/SA`` e ``data/VSWR`` com o *label* da etapa no nome;
este módulo:

1. descobre todas as medidas (:func:`load_runs`);
2. resolve de qual componente cada uma é — campo ``component`` da etapa da
   campanha (label de ``data/parts.json``) ou, quando não há essa informação,
   a própria descrição/label da etapa (mesma descrição = mesmo componente);
3. agrupa por componente (:func:`group_runs`) e resume/compara
   (:func:`compare_table`).

Assim nunca se compara ``LNA_01_01`` com ``LNA_01_02``: os *labels* do catálogo
são a identidade do componente.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from . import report as report_mod
    from .data_loader import (
        DATA_DIR,
        ROOT,
        MeasurementFile,
        discover,
        list_reports,
        load_report,
        load_result,
    )
    from .parts import PartsBook, load_parts
except ImportError:  # execucao como script
    import report as report_mod
    from src.data_loader import (
        DATA_DIR,
        ROOT,
        discover,
        list_reports,
        load_report,
        load_result,
    )
    from src.parts import PartsBook, load_parts

CAMPAIGNS_DIR = ROOT / "campaigns"


# ---------------------------------------------------------------------------
# componentes de cada label
# ---------------------------------------------------------------------------
def component_map(
    campaigns_dir: str | Path = CAMPAIGNS_DIR,
    data_dir: str | Path = DATA_DIR,
) -> dict[str, str]:
    """``label -> componente`` a partir das campanhas e dos relatórios.

    Prioridade: ``component`` da etapa na campanha > ``componente`` do relatório
    > a própria descrição/label.
    """
    mapa: dict[str, str] = {}

    for caminho in sorted(Path(campaigns_dir).glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for step in dados.get("steps", []):
            label = str(step.get("label", "")).strip()
            if not label:
                continue
            componente = step.get("component") or step.get("descricao") or label
            mapa.setdefault(label.lower(), str(componente))

    for caminho in list_reports(data_dir):
        for medida in load_report(caminho).get("medidas", []):
            label = str(medida.get("label", "")).strip()
            if not label:
                continue
            componente = medida.get("componente") or medida.get("descricao") or label
            mapa.setdefault(label.lower(), str(componente))

    return mapa


# ---------------------------------------------------------------------------
# medidas e grupos
# ---------------------------------------------------------------------------
@dataclass
class Run:
    """Uma execução de uma medida (arquivo em ``data/``)."""

    label: str
    component: str
    kind: str  # "SA" | "VSWR"
    when: datetime
    path: Path
    result: Any
    campaign: str | None = None

    # -- metricas ----------------------------------------------------------
    @property
    def noise_diagnosis(self):
        """Diagnostico Y-factor (``None`` para os outros tipos)."""
        if self.kind != "YFACTOR" or self.result is None:
            return None
        return report_mod.diagnose_noise(self.result, self.label)

    @property
    def metric(self) -> float | None:
        """Valor principal da medida (pior caso, para comparação).

        VSWR -> VSWR maximo; Y-factor -> figura de ruido mediana (dB);
        SA -> pico (dBm). Medida Y-factor invalida (fases trocadas, fonte
        OFF, ganho inconsistente) devolve ``None``: o NF/T_sys dela nao
        descreve o DUT e nao deve entrar na comparacao.
        """
        if self.result is None:
            return None
        if self.kind == "VSWR":
            return float(getattr(self.result, "max_vswr", 0.0))
        if self.kind == "YFACTOR":
            diagnostico = self.noise_diagnosis
            if diagnostico is None or not diagnostico.valid:
                return None
            return float(diagnostico.nf_db)
        _, potencia = self.result.peak()
        return float(potencia)

    @property
    def secondary(self) -> float | None:
        if self.result is None:
            return None
        if self.kind == "VSWR":
            return float(getattr(self.result, "min_return_loss_db", 0.0))
        if self.kind == "YFACTOR":
            diagnostico = self.noise_diagnosis
            if diagnostico is None or not diagnostico.valid:
                return None
            return float(diagnostico.t_sys_k)
        return None

    def describe(self, unidade: str = "") -> str:
        if self.result is None:
            return f"{self.when:%d/%m %H:%M}  sem dados"
        if self.kind == "VSWR":
            texto = (
                f"VSWR {self.metric:.3f} | RL {self.secondary:.2f} dB"
                f" | {self.result.sweep_count} varreduras"
            )
        elif self.kind == "YFACTOR":
            diagnostico = self.noise_diagnosis
            varreduras = (
                f"{self.result.sweep_count_hot}+{self.result.sweep_count_cold} "
                "varreduras"
            )
            if diagnostico is None or not diagnostico.valid:
                status = "sem dados" if diagnostico is None else diagnostico.status
                texto = f"medida invalida ({status}) | {varreduras}"
            else:
                texto = (
                    f"NF {diagnostico.nf_db:.2f} dB | "
                    f"T_sys {diagnostico.t_sys_k:.0f} K | {varreduras}"
                )
        else:
            freq, potencia = self.result.peak()
            texto = (
                f"pico {potencia:.2f} dBm @ {freq / 1e6:.0f} MHz"
                f" | {self.result.sweep_count} varreduras"
            )
        return f"{self.when:%d/%m %H:%M}  {texto}{unidade}"


@dataclass
class ComponentGroup:
    """Todas as execuções de um mesmo componente."""

    key: str
    component: str
    kind: str
    runs: list[Run] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{self.component} ({self.kind})"

    def metrics(self) -> list[float]:
        # NaN ocorre em Y-factor com fases invertidas: fora da comparacao
        return [
            valor
            for run in self.runs
            if (valor := run.metric) is not None and math.isfinite(valor)
        ]

    @property
    def best(self) -> float | None:
        """Melhor valor: menor VSWR / menor NF / maior pico."""
        valores = self.metrics()
        if not valores:
            return None
        return max(valores) if self.kind == "SA" else min(valores)

    @property
    def worst(self) -> float | None:
        valores = self.metrics()
        if not valores:
            return None
        return min(valores) if self.kind == "SA" else max(valores)

    @property
    def spread(self) -> float | None:
        """Variação entre a melhor e a pior execução."""
        if self.best is None or self.worst is None:
            return None
        return abs(self.worst - self.best)

    def by_component_name(self, book: PartsBook | None) -> str:
        if book is None:
            return self.component
        parte = book.get(self.component)
        if parte is None or not parte.name or parte.name == parte.label:
            return self.component
        return f"{parte.label} · {parte.name}"


def load_runs(
    data_dir: str | Path = DATA_DIR,
    parts: PartsBook | None = None,
    campaigns_dir: str | Path = CAMPAIGNS_DIR,
) -> list[Run]:
    """Todas as medidas gravadas, com o componente resolvido."""
    book = parts if parts is not None else load_parts()
    mapa = component_map(campaigns_dir, data_dir)
    runs: list[Run] = []
    for item in discover(data_dir):
        componente = mapa.get(item.label.lower(), item.label)
        runs.append(
            Run(
                label=item.label,
                component=componente,
                kind=item.tipo,
                when=item.criado,
                path=item.path,
                result=load_result(item),
            )
        )
    # o catalogo so' e' usado para a chave de identidade
    for run in runs:
        run.component = run.component or run.label
    return runs


def group_runs(
    runs: Iterable[Run], parts: PartsBook | None = None
) -> list[ComponentGroup]:
    """Agrupa as execuções por componente idêntico (ordem por tipo/nome)."""
    book = parts if parts is not None else load_parts()
    grupos: dict[str, ComponentGroup] = {}
    for run in runs:
        chave = book.component_key(run.component)
        grupo = grupos.get(chave)
        if grupo is None:
            grupo = ComponentGroup(
                key=chave, component=run.component, kind=run.kind, runs=[]
            )
            grupos[chave] = grupo
        grupo.runs.append(run)
    for grupo in grupos.values():
        grupo.runs.sort(key=lambda run: run.when)
    return sorted(grupos.values(), key=lambda g: (g.kind, g.component))


def merge(
    data_dir: str | Path = DATA_DIR,
    parts: PartsBook | None = None,
    min_runs: int = 1,
) -> list[ComponentGroup]:
    """Funde todas as execuções gravadas, agrupando por componente."""
    grupos = group_runs(load_runs(data_dir, parts), parts)
    return [grupo for grupo in grupos if len(grupo.runs) >= min_runs]


def comparable(groups: Sequence[ComponentGroup]) -> list[ComponentGroup]:
    """Só os grupos com mais de uma execução (o que dá para comparar)."""
    return [grupo for grupo in groups if len(grupo.runs) > 1]


# ---------------------------------------------------------------------------
# relatorios
# ---------------------------------------------------------------------------
def compare_table(
    groups: Sequence[ComponentGroup], book: PartsBook | None = None
) -> str:
    """Tabela de comparação, uma linha por componente."""
    livro = book if book is not None else load_parts()
    cabecalho = (
        f"{'COMPONENTE':<38}{'TIPO':<6}{'N':>3}  {'MELHOR':>9}{'PIOR':>9}"
        f"{'VARIACAO':>10}  PECAS"
    )
    linhas = [cabecalho, "-" * len(cabecalho)]
    for grupo in groups:
        melhor = f"{'-':>9}" if grupo.best is None else f"{grupo.best:9.3f}"
        pior = f"{'-':>9}" if grupo.worst is None else f"{grupo.worst:9.3f}"
        variacao = f"{'-':>10}" if grupo.spread is None else f"{grupo.spread:10.3f}"
        linhas.append(
            f"{grupo.by_component_name(livro):<38}{grupo.kind:<6}"
            f"{len(grupo.runs):>3}  {melhor}{pior}{variacao}  "
            f"{grupo.runs[-1].path.name}"
        )
    return "\n".join(linhas)


def runs_table(grupo: ComponentGroup) -> str:
    """Detalhe das execuções de um componente."""
    linhas = [f"{grupo.by_component_name(None)} - {len(grupo.runs)} execucao(oes)"]
    for indice, run in enumerate(grupo.runs, start=1):
        linhas.append(f"  {indice}. {run.describe()}")
    if grupo.spread is not None:
        linhas.append(
            f"  variacao: {grupo.spread:.3f} "
            f"(melhor {grupo.best:.3f} / pior {grupo.worst:.3f})"
        )
    return "\n".join(linhas)
