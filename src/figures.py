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


def _unicos(results: Iterable[StepResult], tipo: str) -> list[StepResult]:
    """Uma medida por *label* (fica a **ultima**), para nao repetir tracos.

    Repeticoes da mesma etapa no mesmo dia (ex.: duas varreduras de
    ``VSWR_cabo_longo_02``) apareciam como curvas e barras duplicadas nas
    figuras. A comparacao entre execucoes continua em ``src.analysis``.
    """
    escolhidos: dict[str, StepResult] = {}
    for resultado in results:
        if resultado.result is None or resultado.step.tipo != tipo:
            continue
        escolhidos[resultado.step.label] = resultado
    return list(escolhidos.values())


def _repeticoes(results: Iterable[StepResult], tipo: str) -> dict[str, int]:
    """``label -> quantas vezes a etapa foi executada``."""
    contagem: dict[str, int] = {}
    for resultado in results:
        if resultado.result is None or resultado.step.tipo != tipo:
            continue
        contagem[resultado.step.label] = contagem.get(resultado.step.label, 0) + 1
    return contagem


def _sa(results: Iterable[StepResult]) -> list[StepResult]:
    return _unicos(results, "SA")


def _vswr(results: Iterable[StepResult]) -> list[StepResult]:
    return _unicos(results, "VSWR")


def _yfactor(results: Iterable[StepResult]) -> list[StepResult]:
    return _unicos(results, "YFACTOR")


def _rotulo(result: StepResult) -> str:
    label = result.step.label
    for prefixo in ("SA_", "VSWR_", "YFACTOR_"):
        label = label.removeprefix(prefixo)
    return label.replace("_load", "")


def _mhz(frequencies: Sequence[float]):
    return [value / 1e6 for value in frequencies]


def _medida_invalida(resultado) -> bool:
    """True quando o traco de VSWR nao representa o DUT (porta aberta/sem cal)."""
    try:
        from . import report as report_mod
    except ImportError:  # execucao como script
        import report as report_mod  # type: ignore
    return report_mod.vswr_is_open(resultado)


#: cor/estilo das curvas de aquisicao invalida (nao avaliam o DUT)
_COR_INVALIDA = "#7f7f7f"


def spectra_overlay(
    results: Iterable[StepResult], title: str | None = None, metric="max_hold_dbm"
):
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
        traco = getattr(medida.result, metric)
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

    resultados = list(results)
    medidas = _sa(resultados)
    repeticoes = _repeticoes(resultados, "SA")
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
        vezes = repeticoes.get(medida.step.label, 1)
        extra = f" [{vezes}x]" if vezes > 1 else ""
        ax.set_title(
            f"{medida.step.label}: pico {pico_p:.1f} dBm @ {pico_f / 1e6:.0f} MHz{extra}"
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

    invalidas = [_medida_invalida(m.result) for m in medidas]
    for medida, aberta in zip(medidas, invalidas):
        resultado = medida.result
        ax1.plot(
            _mhz(resultado.frequencies),
            resultado.vswr,
            lw=1.2,
            ls="--" if aberta else "-",
            color=_COR_INVALIDA if aberta else None,
            label=medida.step.label + (" [invalida]" if aberta else ""),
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
    cores = [
        _COR_INVALIDA if aberta else ("#2ca02c" if v <= limite else "#d62728")
        for v, aberta in zip(valores, invalidas)
    ]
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


def s11_plot(
    results: Iterable[StepResult],
    min_return_loss_db: float | None = None,
):
    """|S11| em dB ao longo da faixa + pior S11 por medida.

    As medidas de cabo ja' gravam a perda de retorno, e ``S11_dB = -RL``: o
    grafico sai do mesmo arquivo, sem remedir e sem mudar o modo do
    instrumento. A linha de criterio fica em ``-min_return_loss_db`` (ex.:
    RL >= 9,5 dB  ->  S11 <= -9,5 dB).
    """
    plt = _pyplot()

    medidas = _vswr(results)
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(13, 4.5), gridspec_kw={"width_ratios": [2.2, 1]}
    )
    limite = -abs(float(min_return_loss_db)) if min_return_loss_db is not None else -9.5

    if not medidas:
        ax1.text(0.5, 0.5, "sem medidas de S11", ha="center", transform=ax1.transAxes)
        ax2.axis("off")
        return fig

    invalidas = [_medida_invalida(m.result) for m in medidas]
    for medida, aberta in zip(medidas, invalidas):
        resultado = medida.result
        s11 = [-abs(valor) for valor in resultado.return_loss_db]
        ax1.plot(
            _mhz(resultado.frequencies),
            s11,
            lw=1.2,
            ls="--" if aberta else "-",
            color=_COR_INVALIDA if aberta else None,
            label=medida.step.label + (" [invalida]" if aberta else ""),
        )
    ax1.axhline(
        limite, color="#d62728", ls="--", lw=1.2, label=f"limite {limite:.1f} dB"
    )
    ax1.set_xlabel("Frequencia (MHz)")
    ax1.set_ylabel("S11 (dB)")
    ax1.set_title("S11 ao longo da faixa (magnitude, pior caso)")
    fundo = min([min(s11_of(m.result)) for m in medidas] + [limite])
    ax1.set_ylim(min(fundo - 3.0, limite - 3.0), 0.0)
    ax1.grid(alpha=0.3)
    ax1.legend(loc="lower right", fontsize=8)

    nomes = [_rotulo(m) for m in medidas]
    valores = [max(s11_of(m.result)) for m in medidas]  # pior = mais perto de 0
    cores = [
        _COR_INVALIDA if aberta else ("#2ca02c" if valor <= limite else "#d62728")
        for valor, aberta in zip(valores, invalidas)
    ]
    ax2.barh(nomes, valores, color=cores)
    ax2.axvline(limite, color="#d62728", ls="--", lw=1.1)
    ax2.set_xlim(min(min(valores), limite) * 1.08, 0.0)
    ax2.set_xlabel("pior S11 (dB)")
    ax2.set_title(f"Limite S11 <= {limite:.1f} dB")
    ax2.invert_yaxis()

    fig.tight_layout()
    return fig


def s11_of(resultado) -> list[float]:
    """|S11| em dB a partir da perda de retorno gravada (``-RL``)."""
    return [-abs(valor) for valor in resultado.return_loss_db]


def yfactor_plot(
    results: Iterable[StepResult],
    title: str | None = None,
    com_y: bool = False,
):
    """Temperatura do sistema (K) e figura de ruido (dB) por frequencia.

    Uma linha por etapa Y-factor. As linhas tracejadas sao os limites de
    ``pass_criteria`` (``max_system_temp_k`` / ``max_noise_figure_db``).

    Somente medidas com diagnostico ``ok`` (``report.diagnose_noise``) entram
    nos paineis de T_sys/NF: uma medida com fases invertidas, fonte desligada
    ou ganho de caminho inconsistente produz T_sys de 10^5-10^6 K e achataria
    a escala das medidas boas. As excluidas aparecem no painel de Y (metrica
    que **nao** depende de calibracao) e no titulo, com o motivo.

    Com ``com_y=True`` um painel extra mostra ``Y = P_hot/P_cold`` (dB), que
    **nao depende de calibracao**: ``Y <= 0`` revela na hora que a fase quente
    foi adquirida com a fonte desligada (ou as fases invertidas).
    """
    plt = _pyplot()
    medidas = _yfactor(results)
    if com_y:
        fig, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True)
        ax_y, ax_t, ax_nf = axes
    else:
        fig, (ax_t, ax_nf) = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
        ax_y = None
    if not medidas:
        ax_t.text(
            0.5,
            0.5,
            "sem medidas de ruido (Y-factor)",
            ha="center",
            transform=ax_t.transAxes,
        )
        ax_t.set_axis_off()
        ax_nf.set_axis_off()
        if ax_y is not None:
            ax_y.set_axis_off()
        return fig

    try:
        from . import report as report_mod
    except ImportError:  # execucao como script
        import report as report_mod  # type: ignore

    limite_t: float | None = None
    limite_nf: float | None = None
    validas: list[StepResult] = []
    excluidas: list[str] = []

    for medida in medidas:
        resultado = medida.result
        freq = _mhz(resultado.frequencies)
        criterios = medida.step.pass_criteria or {}
        if criterios.get("max_system_temp_k") is not None:
            limite_t = float(criterios["max_system_temp_k"])
        if criterios.get("max_noise_figure_db") is not None:
            limite_nf = float(criterios["max_noise_figure_db"])

        diagnostico = report_mod.diagnose_outcome(medida)
        if not diagnostico.valid:
            excluidas.append(f"{medida.step.label} ({diagnostico.status})")
            if ax_y is not None:
                ax_y.plot(
                    freq,
                    resultado.y_db,
                    lw=1.0,
                    ls="--",
                    color=_COR_INVALIDA,
                    label=f"{medida.step.label} (invalida)",
                )
            continue

        validas.append(medida)
        linha_t = ax_t.plot(
            freq,
            resultado.system_temp_k,
            lw=1.3,
            label=f"{medida.step.label} (T_sys {diagnostico.t_sys_k:.0f} K)",
        )[0]
        cor = linha_t.get_color()
        ax_nf.plot(
            freq,
            resultado.noise_figure_db,
            lw=1.3,
            color=cor,
            label=f"{medida.step.label} (NF {diagnostico.nf_db:.2f} dB)",
        )
        if ax_y is not None:
            ax_y.plot(
                freq,
                resultado.y_db,
                lw=1.3,
                color=cor,
                label=f"{medida.step.label} (Y {diagnostico.y_median_db:.2f} dB)",
            )

    if limite_t is not None:
        ax_t.axhline(limite_t, color="#d62728", ls="--", lw=1.1, label="limite")
    if limite_nf is not None:
        ax_nf.axhline(limite_nf, color="#d62728", ls="--", lw=1.1, label="limite")

    # Eixo limitado pelas medidas VALIDAS: T_sys/NF de uma aquisicao invalida
    # (10^5 K) nao entra na escala nem no resumo.
    diagnosticos_validos = [report_mod.diagnose_outcome(medida) for medida in validas]
    medianas_t = [d.t_sys_k for d in diagnosticos_validos if d.t_sys_k == d.t_sys_k]
    medianas_nf = [d.nf_db for d in diagnosticos_validos if d.nf_db == d.nf_db]
    topo_t = 5.0 * max(medianas_t) if medianas_t else 0.0
    topo_nf = 4.0 * max(medianas_nf) if medianas_nf else 0.0
    if limite_t is not None:
        topo_t = max(topo_t, 1.25 * limite_t)
    if limite_nf is not None:
        topo_nf = max(topo_nf, 1.25 * limite_nf)
    if topo_t > 0:
        ax_t.set_ylim(0.0, topo_t)
    if topo_nf > 0:
        ax_nf.set_ylim(0.0, topo_nf)

    if not validas:
        ax_t.text(
            0.5,
            0.5,
            "nenhuma medida de ruido utilizavel\n(ver painel de Y e o diagnostico)",
            ha="center",
            transform=ax_t.transAxes,
        )

    rotulo = f"Ruido (Y-factor): {len(validas)} de {len(medidas)} medidas utilizaveis"
    if excluidas:
        rotulo += " | excluidas: " + ", ".join(excluidas)
    ax_t.set_ylabel("T_sys (K)")
    ax_t.set_title(title or rotulo, fontsize=9)
    ax_t.grid(alpha=0.3)
    if ax_t.get_legend_handles_labels()[0]:
        ax_t.legend(fontsize=8, loc="upper right")

    ax_nf.set_xlabel("Frequencia (MHz)")
    ax_nf.set_ylabel("Figura de ruido (dB)")
    ax_nf.grid(alpha=0.3)
    if ax_nf.get_legend_handles_labels()[0]:
        ax_nf.legend(fontsize=8, loc="upper right")

    if ax_y is not None:
        ax_y.axhline(0.0, color="#d62728", ls="--", lw=1.1)
        ax_y.set_ylabel("Y = P_hot/P_cold (dB)")
        ax_y.set_title(
            "Y medido (independe de calibracao: Y <= 0 = fonte OFF na fase quente)"
        )
        ax_y.grid(alpha=0.3)
        ax_y.legend(fontsize=8, loc="upper right")

    fig.tight_layout()
    return fig


def overview(
    results: Iterable[StepResult],
    info: dict[str, Any] | None = None,
    s11: bool = False,
):
    """Painel final: picos, nivel medio, VSWR (ou S11) e resumo textual."""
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
        if s11:
            limite_s11 = -abs(float(info.get("min_return_loss_db", 9.5)))
            valores = [max(s11_of(m.result)) for m in vswr]
            cores = ["#2ca02c" if v <= limite_s11 else "#d62728" for v in valores]
            ax.bar(nomes_v, valores, color=cores)
            ax.axhline(limite_s11, color="#d62728", ls="--", lw=1.1)
            ax.set_ylim(min(min(valores), limite_s11) * 1.12, 0.0)
            ax.set_ylabel("S11 (dB)")
            ax.set_title(f"(c) Pior S11 (limite {limite_s11:.1f} dB)")
        else:
            valores = [m.result.max_vswr for m in vswr]
            cores = ["#2ca02c" if v <= limite else "#d62728" for v in valores]
            ax.bar(nomes_v, valores, color=cores)
            ax.axhline(limite, color="#d62728", ls="--", lw=1.1)
            ax.set_ylim(1.0, max(max(valores), limite * 1.05) * 1.12)
            ax.set_title(f"(c) VSWR maximo (limite {limite:.1f})")
        ax.tick_params(axis="x", rotation=40)
    else:
        ax.text(0.5, 0.5, "sem medidas VSWR", ha="center", transform=ax.transAxes)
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
        f"Ruido (T_sys mediana) ..: {info.get('t_sys', '-')}",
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
    s11: bool = False,
    com_y: bool = False,
) -> list[Path]:
    """Grava as quatro figuras em disco (uso da CLI).

    Com ``s11=True`` grava ``03_s11.png`` (|S11| em dB) no lugar de
    ``03_vswr.png``, e o painel final mostra S11. Com ``com_y=True`` a figura
    de ruido ganha o painel de Y medido.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plt = _pyplot()

    medidas = list(results)
    info = info or {}
    caminhos: list[Path] = []
    figuras = {
        "01_espectros_sobrepostos": spectra_overlay(medidas),
        "02_espectros_individuais": spectra_grid(medidas),
    }
    if s11:
        figuras["03_s11"] = s11_plot(medidas, info.get("min_return_loss_db"))
    else:
        figuras["03_vswr"] = vswr_plot(
            medidas, info.get("max_vswr"), info.get("min_return_loss_db")
        )
    figuras["04_painel_final"] = overview(medidas, info, s11=s11)
    if _yfactor(medidas):
        figuras["05_ruido_yfactor"] = yfactor_plot(medidas, com_y=com_y)
    for nome, figura in figuras.items():
        caminho = out_dir / f"{nome}.png"
        figura.savefig(caminho, dpi=dpi, bbox_inches="tight")
        plt.close(figura)
        caminhos.append(caminho)
    return caminhos
