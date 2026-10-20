"""
Executa uma campanha de medidas no FieldFox e gera figuras + relatorio.

A CLI e' **generica** (click + typer): o que sera' medido vem de um arquivo de
campanha (JSON) e/ou de parametros. Nada especifico de uma campanha no codigo.

Exemplos (a partir da raiz do projeto):

    python -m src.main                              # campanha padrao
    python -m src.main --list                       # apenas lista as etapas
    python -m src.main --layout                     # diagrama Mermaid do setup
    python -m src.main --parts                      # catalogo de componentes
    python -m src.main --simulate                   # sem hardware
    python -m src.main --duration 60                # 60 s por etapa SA
    python -m src.main --sweeps 20                   # 20 varreduras nas etapas de cabo
    python -m src.main --only VSWR_cabo_teste,SA_filtro01_load
    python -m src.main --campaign campaigns/outra.json
    python -m src.main --start 2.4e9 --stop 2.5e9 --rbw 1e6 --points 1001
    python -m src.main --vswr-mode NA                # medidas de cabo no modo NA
    python -m src.main --no-pause                    # sem espera entre etapas
    python -m src.main --no-figures --no-save
    python -m src.main --host 192.168.10.150 --port 5025 --timeout 20 -v

Janela de aquisicao:

* etapa **SA** -> ``duration_sec`` (segundos, varrendo em repeticao);
* etapa de **cabo** (CAT/NA) -> ``sweeps`` (numero fixo de varreduras).

A primeira etapa comeca assim que a campanha inicia; as opcoes
``Stop this test and Continue / Skip / Abort`` aparecem quando o operador
interrompe (Ctrl+C) ou quando a etapa falha. Entre etapas a CLI **espera** a
confirmacao do operador (troca fisica de cabos) — ``--no-pause`` desativa.

Codigos de saida: 0 = nenhuma falha, 1 = etapa reprovada/erro, 2 = campanha
invalida.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path

import typer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import figures, report
from src import layout as layout_mod
from src import parts as parts_mod
from src.campaign import DEFAULT_CAMPAIGN, Campaign, CampaignRunner
from src.measurements import Measurements
from src.scpi_client import SCPIClient, SCPIConfig

logger = logging.getLogger("campanha")
DATA_DIR = ROOT / "data"

app = typer.Typer(
    add_completion=False,
    no_args_is_help=False,
    help="Executa uma campanha de medidas no FieldFox N9912A (Keysight).",
)


# ---------------------------------------------------------------------------
# apoio
# ---------------------------------------------------------------------------
def load_config(path: Path) -> dict:
    """Le o config.ini (chave = valor, sem secoes)."""
    values: dict = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split("#")[0].strip()
        try:
            number = float(value)
            inteiro = (
                number.is_integer() and "." not in value and "e" not in value.lower()
            )
            values[key.strip()] = int(number) if inteiro else number
        except ValueError:
            values[key.strip()] = value.strip('"').strip("'")
    return values


def connect(
    host: str | None,
    port: int | None,
    timeout: float | None,
    simulate: bool = False,
    fallback: bool = True,
    cfg: dict | None = None,
) -> tuple[SCPIClient | None, bool, str | None]:
    """Conecta no hardware; se nao houver resposta, usa o simulador."""
    cfg = cfg or {}
    host = host or str(cfg.get("HOST", "192.168.10.150"))
    port = int(port or cfg.get("PORT", 5025))
    timeout = float(timeout or cfg.get("TIMEOUT", 10.0))

    if not simulate:
        client = SCPIClient(SCPIConfig(host=host, port=port, timeout=timeout))
        client.set_timeout(min(timeout, 3.0))
        if client.connect() and client.get_idn():
            client.set_timeout(timeout)
            idn = client.get_idn()
            print(f"Instrumento: {idn}  ({host}:{port})")
            return client, False, idn
        client.disconnect()
        if not fallback:
            print(f"Sem resposta do FieldFox em {host}:{port} (use --simulate).")
            return None, False, None
        print(f"Sem resposta de {host}:{port} - usando o FieldFox simulado.")

    simulado = SCPIClient(
        SCPIConfig(host="simulado", port=port, timeout=timeout, simulate=True)
    )
    simulado.connect()
    idn = simulado.get_idn()
    print(f"Instrumento: {idn}  (simulado)")
    return simulado, True, idn


def perguntar_acao(outcome, politica: str = "ask") -> str:
    """Pergunta o que fazer quando uma etapa falha ou e' interrompida.

    Opcoes: 1) Stop this test and Continue  2) Skip  3) Abort.
    """
    if politica != "ask":
        return politica
    if not sys.stdin.isatty():
        return "continue"

    print("\n" + "-" * 74)
    if outcome.error:
        print(f"Etapa '{outcome.step.label}' falhou: {outcome.error}")
    elif outcome.passed is False:
        print(f"Etapa '{outcome.step.label}' nao atendeu ao criterio de aceitacao.")
    else:
        print(f"Etapa '{outcome.step.label}' foi interrompida antes do tempo previsto.")
    print("  [1] Stop this test and Continue   (mantem o resultado parcial e segue)")
    print("  [2] Skip                          (descarta esta etapa e segue)")
    print("  [3] Abort                         (encerra a campanha)")

    while True:
        try:
            resposta = input("opcao [1/2/3]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "abort"
        if resposta in ("", "1", "c", "continue"):
            return "continue"
        if resposta in ("2", "s", "skip"):
            return "skip"
        if resposta in ("3", "a", "abort"):
            return "abort"
        print("resposta invalida: use 1, 2 ou 3")


def print_steps(campanha: Campaign) -> None:
    print(f"\nCampanha '{campanha.name}' - {campanha.description}")
    print(f"{len(campanha.steps)} etapas ({campanha.source}):\n")
    print(
        f"{'#':>2}  {'ETAPA':<32}{'TIPO':<6}{'FAIXA':<18}{'JANELA':>12}  "
        f"{'COMPONENTE':<16}  DESCRICAO"
    )
    print("-" * 118)
    for indice, step in enumerate(campanha.steps, start=1):
        config = step.to_config(campanha.defaults)
        faixa = f"{config.start_freq_hz / 1e6:.0f}-{config.stop_freq_hz / 1e6:.0f} MHz"
        if config.sweeps:
            janela = f"{config.sweeps} x varredura"
        elif config.duration_sec:
            janela = f"{config.duration_sec:.0f} s"
        else:
            janela = "1 varredura"
        print(
            f"{indice:>2}  {step.label:<32}{step.tipo:<6}{faixa:<18}{janela:>11}  "
            f"{step.component or '-':<16}  {step.descricao}"
        )


def aguardar_operador(runner: CampaignRunner) -> str:
    """Espera o operador liberar a proxima etapa (troca fisica de cabos).

    O programa NUNCA avanca sozinho: cada etapa exige uma confirmacao no
    terminal. Retorna ``run``, ``skip`` ou ``abort``.
    """
    step = runner.next_step
    if step is None:
        return "run"
    config = step.to_config(runner.campaign.defaults)
    faixa = f"{config.start_freq_hz / 1e6:.0f}-{config.stop_freq_hz / 1e6:.0f} MHz"
    janela = (
        f"{config.sweeps} varreduras"
        if config.sweeps
        else f"{config.duration_sec:.0f} s de aquisicao"
    )

    print("\n" + "=" * 74)
    print(
        f"ETAPA {runner.index + 1}/{runner.total} pronta: {step.label}  ({step.tipo})"
    )
    print(f"  {step.descricao}")
    print(
        f"  faixa {faixa} | RBW {config.rbw_hz / 1e3:.0f} kHz | "
        f"{config.num_points} pontos | {janela}"
    )
    if step.tipo == "VSWR":
        print(f"  modo do instrumento: {config.vswr_mode} (medida de cabo)")
    print("  >> Faca a troca fisica de cabos/conectores e confirme.")
    print("  [Enter] iniciar aquisicao    [s] pular etapa    [a] abortar")

    while True:
        try:
            resposta = input("confirmar: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "abort"
        if resposta in ("", "1", "c", "continuar", "enter"):
            return "run"
        if resposta in ("2", "s", "skip", "pular"):
            return "skip"
        if resposta in ("3", "a", "abort", "abortar", "q"):
            return "abort"
        print("resposta invalida: Enter inicia, s pula, a aborta")


def print_parts() -> None:
    """Mostra o catalogo de componentes (``data/parts.json``)."""
    book = parts_mod.load_parts()
    if not len(book):
        print(f"catalogo ausente ou vazio: {parts_mod.DEFAULT_PARTS}")
        return
    print(f"\nComponentes ({book.source}):\n")
    print(book.describe())


def print_layout(campanha: Campaign) -> None:
    """Mostra o diagrama Mermaid do layout da observacao."""
    if not campanha.layout:
        print("campanha sem 'layout' (nada a desenhar)")
        return
    book = parts_mod.load_parts()
    edges = layout_mod.parse_layout(campanha.layout)
    desconhecidos = layout_mod.unknown_labels(edges, book)
    print(f"\nCadeia: {layout_mod.chain_text(edges)}\n")
    print(layout_mod.to_mermaid(edges, book, title=campanha.name))
    if desconhecidos:
        print(
            f"\n! labels fora do catalogo (data/parts.json): {', '.join(desconhecidos)}"
        )


# ---------------------------------------------------------------------------
# comando principal
# ---------------------------------------------------------------------------
@app.command()
def main(
    campaign: Path = typer.Option(
        DEFAULT_CAMPAIGN, "--campaign", "-c", help="arquivo JSON da campanha"
    ),
    only: str = typer.Option("", "--only", help="labels separados por virgula"),
    duration: float = typer.Option(
        None, "--duration", "-d", help="segundos de aquisicao nas etapas SA"
    ),
    sweeps: int = typer.Option(
        None, "--sweeps", "-n", help="numero de varreduras nas etapas de cabo"
    ),
    start: float = typer.Option(None, "--start", help="frequencia inicial (Hz)"),
    stop: float = typer.Option(None, "--stop", help="frequencia final (Hz)"),
    rbw: float = typer.Option(None, "--rbw", help="RBW/IFBW (Hz)"),
    points: int = typer.Option(None, "--points", help="numero de pontos"),
    vswr_mode: str = typer.Option(
        None, "--vswr-mode", help="CAT (padrao) | NA | AUTO nas medidas de cabo"
    ),
    host: str = typer.Option(None, "--host", help="IP do FieldFox"),
    port: int = typer.Option(None, "--port", help="porta SCPI (padrao 5025)"),
    timeout: float = typer.Option(None, "--timeout", help="timeout SCPI (s)"),
    simulate: bool = typer.Option(False, "--simulate", help="usa o FieldFox simulado"),
    fallback: bool = typer.Option(
        True,
        "--fallback/--no-fallback",
        help="cai no simulador quando o hardware nao responde",
    ),
    save: bool = typer.Option(
        True, "--save/--no-save", help="grava CSV das medidas e o relatorio"
    ),
    save_figures: bool = typer.Option(
        True, "--figures/--no-figures", help="gera as figuras"
    ),
    check: bool = typer.Option(
        True, "--check/--no-check", help="verificacao SCPI antes da campanha"
    ),
    pause: bool = typer.Option(
        True,
        "--pause/--no-pause",
        help="espera o operador entre etapas (troca de cabos)",
    ),
    stop_on_error: bool = typer.Option(
        False, "--stop-on-error", help="interrompe na primeira falha"
    ),
    on_error: str = typer.Option(
        "ask", "--on-error", help="ask | continue | skip | abort"
    ),
    list_steps: bool = typer.Option(False, "--list", help="lista as etapas e sai"),
    show_layout: bool = typer.Option(
        False, "--layout", help="mostra o diagrama Mermaid do setup e sai"
    ),
    show_parts: bool = typer.Option(
        False, "--parts", help="mostra o catalogo de componentes e sai"
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="log detalhado"),
) -> None:
    """Executa a campanha (veja `--help` e o README)."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    if show_parts:
        print_parts()
        raise typer.Exit(0)

    if on_error not in ("ask", "continue", "skip", "abort"):
        print(f"--on-error invalido: {on_error!r} (ask|continue|skip|abort)")
        raise typer.Exit(2)
    if vswr_mode and vswr_mode.upper() not in ("CAT", "NA", "AUTO"):
        print(f"--vswr-mode invalido: {vswr_mode!r} (CAT|NA|AUTO)")
        raise typer.Exit(2)

    try:
        campanha = Campaign.from_file(campaign)
        if only:
            campanha = campanha.subset([item for item in only.split(",") if item])
        campanha.apply_overrides(
            duration_sec=duration,
            start_freq_hz=start,
            stop_freq_hz=stop,
            rbw_hz=rbw,
            num_points=points,
            vswr_mode=vswr_mode.upper() if vswr_mode else None,
            sweeps=sweeps,
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"erro na campanha: {exc}")
        raise typer.Exit(2)

    if list_steps:
        print_steps(campanha)
        raise typer.Exit(0)

    if show_layout:
        print_layout(campanha)
        raise typer.Exit(0)

    cfg = load_config(ROOT / "config.ini")
    client, simulado, idn = connect(host, port, timeout, simulate, fallback, cfg)
    if client is None:
        raise typer.Exit(1)

    measurements = Measurements(client, data_dir=str(DATA_DIR))
    runner = CampaignRunner(measurements, campanha, save=save)

    print_steps(campanha)
    print()

    verificacao = None
    if check:
        from src.scpi_check import run_scpi_check

        print("verificando comandos SCPI...")
        verificacao = run_scpi_check(
            client,
            measurements=measurements,
            config=campanha.steps[0].to_config(campanha.defaults),
        )
        if verbose or not verificacao.ok:
            print(verificacao.format_table())
        else:
            tracos = "; ".join(
                f"{modo}: {desc}" for modo, desc in verificacao.trace_by_mode.items()
            )
            print(f"verificacao SCPI: OK  ({tracos})\n")

    ultimo_progresso = [-1e9]

    def ao_terminar_etapa(outcome) -> None:
        if outcome.skipped:
            status = "SKIP"
        else:
            status = (
                "" if outcome.passed is None else ("PASS" if outcome.passed else "FAIL")
            )
        print(f"[{status:<4}] {outcome.describe()}", flush=True)
        ultimo_progresso[0] = -1e9

    def ao_progredir(indice: int, decorrido: float, restante: float) -> None:
        if decorrido - ultimo_progresso[0] < 5.0 and restante > 0:
            return
        ultimo_progresso[0] = decorrido
        print(
            f"    .. varredura {indice}: {decorrido:5.1f} s decorridos, "
            f"{restante:5.1f} s restantes",
            flush=True,
        )

    runner.on_step = ao_terminar_etapa
    runner.progress = ao_progredir

    # a campanha nunca avanca sozinha: entre etapas o operador precisa
    # trocar os cabos e confirmar no terminal
    pausar = pause
    if pausar and not sys.stdin.isatty():
        print(
            "stdin nao e' interativo: as etapas seguirao sem pausa "
            "(use um terminal para confirmar cada etapa)"
        )
        pausar = False

    parar = threading.Event()

    def _interromper(signum, frame) -> None:
        parar.set()
        print(
            "\n>> parada solicitada: encerrando a aquisicao desta etapa...", flush=True
        )

    codigo = 0
    try:
        primeira = True
        while not runner.done:
            if not primeira and pausar:
                acao = aguardar_operador(runner)
                if acao == "abort":
                    print("campanha encerrada pelo operador")
                    break
                if acao == "skip":
                    if runner.skip_next_step("pulada pelo operador") is None:
                        break
                    continue
            primeira = False

            parar.clear()
            anterior = signal.signal(signal.SIGINT, _interromper)
            try:
                outcome = runner.run_next_step(should_stop=parar.is_set)
            finally:
                signal.signal(signal.SIGINT, anterior)
            if outcome is None:
                break

            problema = (
                outcome.error is not None
                or outcome.passed is False
                or outcome.interrupted
            )
            if not problema:
                continue

            # se esta e' a ultima etapa nao ha' motivo para perguntar
            if runner.done and on_error == "ask":
                continue

            decisao = perguntar_acao(outcome, on_error)
            if decisao == "abort":
                print("campanha encerrada pelo usuario")
                break
            if decisao == "skip":
                outcome.skipped = True
                outcome.passed = None
                print(f"etapa '{outcome.step.label}' marcada como PULADA")
            if stop_on_error:
                break

        resultados = runner.results
        print("\n" + report.format_summary(resultados, campanha))

        info = {
            "campanha": campanha.name,
            "total": len(campanha.steps),
            "modo": "simulado" if simulado else "hardware",
            "faixa": f"{campanha.defaults.get('start_freq_hz', 0) / 1e6:.0f}-"
            f"{campanha.defaults.get('stop_freq_hz', 0) / 1e6:.0f} MHz",
            "duracao": f"{campanha.defaults.get('duration_sec', 0):.0f} s",
            "max_vswr": float(campanha.defaults.get("max_vswr", 2.0)),
            "min_return_loss_db": float(
                campanha.defaults.get("min_return_loss_db", 9.5)
            ),
            "scpi": "-"
            if verificacao is None
            else ("OK" if verificacao.ok else "REVISAR"),
        }

        if save:
            partes = parts_mod.load_parts()
            relatorio = report.build_report(
                campanha,
                resultados,
                instrument=idn,
                modo=info["modo"],
                extra={
                    "comandos_aceitos": dict(measurements.accepted_commands),
                    "nao_aplicaveis": list(measurements.unsupported),
                    "verificacao_scpi_ok": None
                    if verificacao is None
                    else verificacao.ok,
                    "componentes": [parte.label for parte in partes],
                    "layout": campanha.layout,
                },
            )
            caminho = report.save_report(relatorio, DATA_DIR)
            print(f"\nrelatorio: {caminho}")

        if save_figures:
            carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
            destino = DATA_DIR / "CAT" / f"figuras_{carimbo}"
            caminhos = figures.save_all(resultados, destino, info)
            print(f"figuras  : {destino} ({len(caminhos)} arquivos)")

        if measurements.unsupported:
            print(f"comandos nao aplicaveis: {measurements.unsupported}")

        falhas = [
            r for r in resultados if not r.skipped and (r.error or r.passed is False)
        ]
        codigo = 0 if not falhas else 1
    except KeyboardInterrupt:
        print("\ninterrompido pelo usuario")
        codigo = 1
    except Exception as exc:
        logger.error("erro na execucao da campanha: %s", exc, exc_info=verbose)
        print(f"erro na execucao da campanha: {exc}")
        codigo = 1
    finally:
        try:
            measurements.continuous_mode(True)  # devolve INIT:CONT ON
        except Exception:  # pragma: no cover
            pass
        client.disconnect()

    raise typer.Exit(codigo)


if __name__ == "__main__":
    app()
