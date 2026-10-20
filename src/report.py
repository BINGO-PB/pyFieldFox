"""
Relatorios da campanha: resumo em texto e JSON em ``data/CAT``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from .campaign import Campaign, StepResult
except ImportError:  # execucao como script
    from src.campaign import Campaign, StepResult


def format_summary(
    results: Sequence[StepResult], campaign: Campaign | None = None
) -> str:
    """Tabela de resumo, uma linha por etapa."""
    linhas = ["=" * 100]
    if campaign is not None:
        linhas.append(
            f"CAMPANHA: {campaign.name} - {campaign.description}".rstrip(" -")
        )
    else:
        linhas.append("RESUMO DA CAMPANHA")
    linhas.append("=" * 100)

    aprovadas = [r for r in results if r.passed is not None and not r.skipped]
    puladas = [r for r in results if r.skipped]
    ok = sum(1 for r in aprovadas if r.passed)
    linhas.append(
        f"Etapas executadas: {len(results)} | com criterio: {len(aprovadas)} | "
        f"aprovadas: {ok} | reprovadas: {len(aprovadas) - ok} | "
        f"puladas: {len(puladas)} | com erro: {sum(1 for r in results if r.error)}"
    )
    linhas.append("-" * 100)

    for outcome in results:
        if outcome.skipped:
            status = "SKIP"
        else:
            status = (
                "" if outcome.passed is None else ("PASS" if outcome.passed else "FAIL")
            )
        linhas.append(f"[{status:<4}] {outcome.describe()}")

    linhas.append("=" * 100)
    return "\n".join(linhas)


def build_report(
    campaign: Campaign,
    results: Iterable[StepResult],
    instrument: str | None = None,
    modo: str = "hardware",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Monta o relatorio (serializavel) da campanha."""
    resultados = list(results)
    aprovadas = [r for r in resultados if r.passed is not None and not r.skipped]
    puladas = [r for r in resultados if r.skipped]
    relatorio: dict[str, Any] = {
        "campanha": campaign.name,
        "descricao": campaign.description,
        "arquivo_campanha": campaign.source,
        "instrumento": instrument,
        "modo": modo,
        "data": datetime.now().isoformat(timespec="seconds"),
        "defaults": campaign.defaults,
        "resumo": {
            "etapas": len(resultados),
            "com_criterio": len(aprovadas),
            "aprovadas": sum(1 for r in aprovadas if r.passed),
            "reprovadas": sum(1 for r in aprovadas if not r.passed),
            "puladas": len(puladas),
            "com_erro": sum(1 for r in resultados if r.error),
        },
        "medidas": [r.to_dict() for r in resultados],
    }
    if extra:
        relatorio.update(extra)
    return relatorio


def save_report(
    report: dict[str, Any], data_dir: str | Path, name: str | None = None
) -> Path:
    """Grava o relatorio em ``data/CAT/<nome>_<timestamp>.json``."""
    destino = Path(data_dir) / "CAT"
    destino.mkdir(parents=True, exist_ok=True)
    rotulo = (name or report.get("campanha") or "campanha").replace(" ", "_")
    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    caminho = destino / f"{rotulo}_{carimbo}.json"
    with open(caminho, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    return caminho
