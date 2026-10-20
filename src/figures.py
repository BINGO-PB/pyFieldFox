"""
Figuras da campanha (matplotlib), compartilhadas pela CLI e pelo notebook.

Todas as funcoes recebem a lista de resultados do `CampaignRunner` e devolvem
um `matplotlib.figure.Figure` (quem chama decide entre `plt.show()`,
`display(fig)` ou `fig.savefig(...)`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

try:
    from .campaign import StepResult
except ImportError:  # execucao como script
    from src.campaign import StepResult


def _pyplot():
    import matplotlib.pyplot as plt  # import tardio: define o backend so' no uso

    return plt


def _sa(results: Iterable[StepResult]) -> list[StepResult]:
    return [r for r in results if r.step.tipo == "SA" and r.result is not None]


def _vswr(results: Iterable[StepResult]) -> list[StepResult]:
    return [r for r in results if r.step.tipo == "VSWR" and r.result is not None]


def _rotulo(result: StepResult) -> str:
    label = result.step.label
    for prefixo in ("SA_", "VSWR_"):
        label = label.removeprefix(prefixo)
    return label.replace("_load", "")


def _mhz(frequencies: Sequence[float]):
    return [value / 1e6 for value in frequencies]


def spectra_overlay(results: Iterable[StepResult], title: str | None = None):
    """Todos os espectros sobrepostos (max-hold)."""
    plt = _pyplot()
    import numpy as np

    medidas = _sa(results)
    fig, ax = plt.subplots(figsize=(12, 5))
    if not medidas:
        ax.text(
            0.5, 0.5, "sem medidas de espectro", ha="center", transform=ax.transAxes
        )
        return fig

    cores = plt.cm.viridis(np.linspace(0, 0.9, len(medidas)))
    for indice, (cor, medida) in enumerate(zip(cores, medidas)):
        traco = medida.result.max_hold_dbm or medida.result.power_dbm
        ax.plot(
            _mhz(medida.result.frequencies),
            traco,
            lw=1.3,
            color=cor,
            label=medida.step.label,
        )
        pico_f, pico_p = medida.result.peak()
        ax.annotate(
            f"{pico_p:.1f}",
            (pico_f / 1e6, pico_p),
            fontsize=7,
            color=cor,
            xytext=(8 * (1 if indice % 2 else -1), 2),
            textcoords="offset points",
            ha="center",
        )

    ax.set_xlabel("Frequencia (MHz)")
    ax.set_ylabel("Potencia (dBm) - max-hold")
    ax.set_title(title or f"Espectros sobrepostos ({len(medidas)} medidas)")
    ax.grid(alpha=0.3)
    ax.legend(ncol=3, loc="lower center")
    fig.tight_layout()
    return fig


def spectra_grid(results: Iterable[StepResult], ncols: int = 2):
    """Um painel por espectro, com faixa min-max e media."""
    plt = _pyplot()
    import numpy as np

    medidas = _sa(results)
    fig, axes = plt.subplots(
        int(np.ceil(max(len(medidas), 1) / ncols)),
        ncols,
        figsize=(12, 2.5 * int(np.ceil(max(len(medidas), 1) / ncols))),
        sharex=True,
        squeeze=False,
    )
    for ax, medida in zip(axes.flat, medidas):
        resultado = medida.result
        freq = _mhz(resultado.frequencies)
        ax.fill_between(
            freq,
            resultado.min_hold_dbm or resultado.power_dbm,
            resultado.max_hold_dbm or resultado.power_dbm,
            color="#1f77b4",
            alpha=0.25,
            label="min-max hold",
        )
        ax.plot(
            freq,
            resultado.mean_dbm or resultado.power_dbm,
            color="#ff7f0e",
            lw=0.9,
            label="media",
        )
        pico_f, pico_p = resultado.peak()
        ax.plot([pico_f / 1e6], [pico_p], "v", color="#d62728")
        ax.set_title(
            f"{medida.step.label}: pico {pico_p:.1f} dBm @ {pico_f / 1e6:.0f} MHz"
        )
        ax.set_ylabel("dBm")
        ax.grid(alpha=0.3)

    for ax in axes.flat[len(medidas) :]:
        ax.set_visible(False)
    for ax in axes[-1]:
        ax.set_xlabel("Frequencia (MHz)")
    fig.suptitle("Espectros individuais - estabilidade entre varreduras", fontsize=11)
    fig.tight_layout()
    return fig


def vswr_plot(
    results: Iterable[StepResult],
    max_vswr: float | None = None,
    min_return_loss_db: float | None = None,
):
    """VSWR ao longo da faixa (pior caso) + barras do pior VSWR por medida."""
    plt = _pyplot()

    medidas = _vswr(results)
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(13, 4.5), gridspec_kw={"width_ratios": [2.2, 1]}
    )
    limite = float(max_vswr) if max_vswr is not None else 2.0

    if not medidas:
        ax1.text(0.5, 0.5, "sem medidas de VSWR", ha="center", transform=ax1.transAxes)
        ax2.axis("off")
        return fig

    for medida in medidas:
        resultado = medida.result
        ax1.plot(
            _mhz(resultado.frequencies), resultado.vswr, lw=1.2, label=medida.step.label
        )
    ax1.axhline(limite, color="#d62728", ls="--", lw=1.2)
    ax1.set_xlabel("Frequencia (MHz)")
    ax1.set_ylabel("VSWR")
    ax1.set_title("VSWR ao longo da faixa (pior caso)")
    topo = max([m.result.max_vswr for m in medidas] + [limite])
    ax1.set_ylim(1.0, topo * 1.15)
    ax1.grid(alpha=0.3)
    ax1.legend(loc="upper right")

    nomes = [_rotulo(m) for m in medidas]
    valores = [m.result.max_vswr for m in medidas]
    cores = ["#2ca02c" if v <= limite else "#d62728" for v in valores]
    ax2.barh(nomes, valores, color=cores)
    ax2.axvline(limite, color="#d62728", ls="--", lw=1.1)
    ax2.set_xlim(1.0, max(max(valores), limite * 1.05) * 1.05)
    ax2.set_xlabel("VSWR maximo")
    titulo = f"Limite {limite:.1f}"
    if min_return_loss_db is not None:
        titulo += f" / RL >= {min_return_loss_db:.1f} dB"
    ax2.set_title(titulo)
    ax2.invert_yaxis()

    fig.tight_layout()
    return fig


def overview(results: Iterable[StepResult], info: dict[str, Any] | None = None):
    """Painel final: picos, nivel medio, VSWR e resumo textual."""
    plt = _pyplot()
    import numpy as np

    medidas = list(results)
    sa = _sa(medidas)
    vswr = _vswr(medidas)
    info = info or {}
    limite = float(info.get("max_vswr", 2.0))

    fig, axes = plt.subplots(2, 2, figsize=(13, 8))

    ax = axes[0, 0]
    if sa:
        nomes = [_rotulo(m) for m in sa]
        picos = [m.result.peak()[1] for m in sa]
        ax.bar(nomes, picos, color="#1f77b4")
        ax.set_ylim(min(picos) - 6, max(picos) + 4)
        ax.tick_params(axis="x", rotation=40)
    else:
        ax.text(0.5, 0.5, "sem medidas SA", ha="center", transform=ax.transAxes)
    ax.set_title("(a) Pico (max-hold) por medida de espectro")
    ax.set_ylabel("dBm")
    ax.grid(alpha=0.3)

    ax = axes[0, 1]
    if sa:
        medias = [float(np.mean(m.result.mean_dbm or m.result.power_dbm)) for m in sa]
        ax.bar(nomes, medias, color="#ff7f0e")
        ax.set_ylim(min(medias) - 12, max(medias) + 6)
        ax.tick_params(axis="x", rotation=40)
    else:
        ax.text(0.5, 0.5, "sem medidas SA", ha="center", transform=ax.transAxes)
    ax.set_title("(b) Nivel medio na banda")
    ax.set_ylabel("dBm")
    ax.grid(alpha=0.3)

    ax = axes[1, 0]
    if vswr:
        nomes_v = [_rotulo(m) for m in vswr]
        valores = [m.result.max_vswr for m in vswr]
        cores = ["#2ca02c" if v <= limite else "#d62728" for v in valores]
        ax.bar(nomes_v, valores, color=cores)
        ax.axhline(limite, color="#d62728", ls="--", lw=1.1)
        ax.set_ylim(1.0, max(max(valores), limite * 1.05) * 1.12)
        ax.tick_params(axis="x", rotation=40)
    else:
        ax.text(0.5, 0.5, "sem medidas VSWR", ha="center", transform=ax.transAxes)
    ax.set_title(f"(c) VSWR maximo (limite {limite:.1f})")
    ax.grid(alpha=0.3)

    ax = axes[1, 1]
    ax.axis("off")
    aprovadas = [m for m in medidas if m.passed is not None]
    ok = sum(1 for m in aprovadas if m.passed)
    linhas = [
        "RESUMO DA CAMPANHA",
        "",
        f"Campanha ...............: {info.get('campanha', '-')}",
        f"Medidas executadas .....: {len(medidas)}/{info.get('total', len(medidas))}",
        f"Modo ...................: {info.get('modo', '-')}",
        f"Faixa ..................: {info.get('faixa', '-')}",
        f"Duracao por medida .....: {info.get('duracao', '-')}",
        f"Verificacao SCPI .......: {info.get('scpi', '-')}",
        f"Testes com criterio ....: {len(aprovadas)}",
        f"Aprovados ..............: {ok}/{len(aprovadas)}",
        f"Com erro ...............: {sum(1 for m in medidas if m.error)}",
    ]
    for indice, texto in enumerate(linhas):
        ax.text(
            0.02,
            0.95 - 0.075 * indice,
            texto,
            transform=ax.transAxes,
            fontsize=10,
            family="monospace",
            weight="bold" if indice in (0, 10) else "normal",
        )

    fig.suptitle("Painel final da campanha", fontsize=13)
    fig.tight_layout()
    return fig


def save_all(
    results: Iterable[StepResult],
    out_dir: str | Path,
    info: dict[str, Any] | None = None,
    dpi: int = 130,
) -> list[Path]:
    """Grava as quatro figuras em disco (uso da CLI)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plt = _pyplot()

    medidas = list(results)
    info = info or {}
    caminhos: list[Path] = []
    figuras = {
        "01_espectros_sobrepostos": spectra_overlay(medidas),
        "02_espectros_individuais": spectra_grid(medidas),
        "03_vswr": vswr_plot(
            medidas, info.get("max_vswr"), info.get("min_return_loss_db")
        ),
        "04_painel_final": overview(medidas, info),
    }
    for nome, figura in figuras.items():
        caminho = out_dir / f"{nome}.png"
        figura.savefig(caminho, dpi=dpi, bbox_inches="tight")
        plt.close(figura)
        caminhos.append(caminho)
    return caminhos
