"""
Carrega medidas ja' gravadas em ``data/`` (CSV + JSON) e relatorios de campanha.

Cada medida e' gravada em dois arquivos com o mesmo nome-base:

    data/SA/<label>_<timestamp>.csv    Frequency (Hz), Power (dBm), Max Hold,
                                       Min Hold, Mean
    data/SA/<label>_<timestamp>.json   metadados (faixa, RBW, pontos, duracao...)

    data/VSWR/<label>_<timestamp>.csv  Frequency (Hz), VSWR, Return Loss (dB)
    data/VSWR/<label>_<timestamp>.json metadados (+ max_vswr, instrument_mode)

O relatorio da campanha (`data/CAT/<campanha>_<timestamp>.json`) guarda o
resumo de cada etapa, mas **nao** os traços. Este modulo junta as duas coisas e
devolve `StepResult` prontos para `src.figures` / `src.report`.

Exemplo (notebook ou script):

    from src.data_loader import latest_report, load_campaign
    relatorio, resultados = load_campaign(latest_report())
    figures.spectra_overlay(resultados)
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from .campaign import Campaign, CampaignRunner, CampaignStep, StepResult
    from .measurements import SpectrumResult, VSWRTraceResult, YFactorResult
except ImportError:  # execucao como script
    from src.campaign import CampaignRunner, CampaignStep, StepResult
    from src.measurements import SpectrumResult, VSWRTraceResult, YFactorResult

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

#: subdiretorios onde as medidas sao gravadas
FOLDERS = ("SA", "VSWR", "YFACTOR")


@dataclass
class MeasurementFile:
    """Um par CSV+JSON encontrado em ``data/``."""

    meta: dict[str, Any]
    path: Path

    @property
    def label(self) -> str:
        return str(self.meta.get("label", "?"))

    @property
    def tipo(self) -> str:
        return str(self.meta.get("measurement_type", "?")).upper()

    @property
    def criado(self) -> datetime:
        texto = str(self.meta.get("created", ""))
        try:
            return datetime.fromisoformat(texto)
        except ValueError:
            return datetime.fromtimestamp(self.path.stat().st_mtime)

    @property
    def csv_path(self) -> Path:
        nome = self.meta.get("data_file")
        if nome:
            candidato = self.path.parent / nome
            if candidato.exists():
                return candidato
        return self.path.with_suffix(".csv")


# ---------------------------------------------------------------------------
# descoberta
# ---------------------------------------------------------------------------
def discover(data_dir: str | Path = DATA_DIR) -> list[MeasurementFile]:
    """Lista todas as medidas gravadas (metadados + caminho), em ordem de data."""
    base = Path(data_dir)
    encontrados: list[MeasurementFile] = []
    for pasta in FOLDERS:
        for meta_path in sorted((base / pasta).glob("*.json")):
            try:
                with open(meta_path, encoding="utf-8") as handle:
                    meta = json.load(handle)
            except (OSError, ValueError):
                continue
            encontrados.append(MeasurementFile(meta=meta, path=meta_path))
    encontrados.sort(key=lambda item: item.criado)
    return encontrados


def list_reports(
    data_dir: str | Path = DATA_DIR, prefixo: str | None = None
) -> list[Path]:
    """Relatorios de campanha em ``data/CAT/`` (mais recente por ultimo)."""
    base = Path(data_dir) / "CAT"
    if not base.exists():
        return []
    relatorios = [
        caminho
        for caminho in base.glob("*.json")
        if "comandos_aceitos" in _ler(caminho)
    ]
    if prefixo:
        relatorios = [
            caminho for caminho in relatorios if caminho.name.startswith(prefixo)
        ]
    return sorted(relatorios, key=lambda caminho: caminho.stat().st_mtime)


def latest_report(
    data_dir: str | Path = DATA_DIR,
    prefixo: str | None = None,
    com_dados: bool = True,
) -> Path | None:
    """Relatorio mais recente da campanha.

    Com ``com_dados=True`` (padrao) devolve o mais recente que tenha pelo menos
    uma etapa **executada com dados** (tem ``max_vswr`` ou ``pico_dbm``) —
    evita abrir um relatorio de campanha abortada.
    """
    relatorios = list_reports(data_dir, prefixo)
    if not relatorios:
        return None
    if not com_dados:
        return relatorios[-1]
    for caminho in reversed(relatorios):
        medidas = _ler(caminho).get("medidas") or []
        if any(
            not medida.get("pulado")
            and (
                medida.get("max_vswr") is not None
                or medida.get("pico_dbm") is not None
                or medida.get("t_sys_mediana_k") is not None
            )
            for medida in medidas
        ):
            return caminho
    return relatorios[-1]


def _ler(path: Path) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def load_report(path: str | Path) -> dict[str, Any]:
    """Le o JSON do relatorio de campanha."""
    return _ler(Path(path))


# ---------------------------------------------------------------------------
# leitura das medidas
# ---------------------------------------------------------------------------
def _ler_csv(path: Path) -> tuple[list[str], list[list[float]]]:
    with open(path, newline="", encoding="utf-8") as handle:
        leitor = csv.reader(handle)
        cabecalho = next(leitor, [])
        linhas: list[list[float]] = []
        for linha in leitor:
            if not linha:
                continue
            try:
                linhas.append([float(valor) for valor in linha])
            except ValueError:
                continue
    return cabecalho, linhas


def load_spectrum(item: MeasurementFile) -> SpectrumResult | None:
    """Reconstroi um `SpectrumResult` a partir do CSV + JSON gravados."""
    cabecalho, linhas = _ler_csv(item.csv_path)
    if not linhas:
        return None
    colunas = {nome.strip().lower(): indice for indice, nome in enumerate(cabecalho)}

    def coluna(*nomes: str, padrao: int | None = None) -> int | None:
        for nome in nomes:
            if nome in colunas:
                return colunas[nome]
        return padrao

    i_freq = coluna("frequency (hz)", "freq", padrao=0)
    i_pot = coluna("power (dbm)", "power", padrao=1)
    i_max = coluna("max hold (dbm)", "max hold")
    i_min = coluna("min hold (dbm)", "min hold")
    i_med = coluna("mean (dbm)", "mean")
    if i_freq is None or i_pot is None:
        return None

    meta = item.meta
    return SpectrumResult(
        frequencies=[linha[i_freq] for linha in linhas],
        power_dbm=[linha[i_pot] for linha in linhas],
        rbw_hz=float(meta.get("rbw_hz", 0.0)),
        detector_mode=str(meta.get("detector", "POS")),
        timestamp=item.criado.timestamp(),
        max_hold_dbm=[linha[i_max] for linha in linhas] if i_max is not None else None,
        min_hold_dbm=[linha[i_min] for linha in linhas] if i_min is not None else None,
        mean_dbm=[linha[i_med] for linha in linhas] if i_med is not None else None,
        sweep_count=int(meta.get("sweep_count", 1) or 1),
        duration_sec=float(meta.get("duration_sec", 0.0) or 0.0),
        acquisition_time_s=float(meta.get("acquisition_time_s", 0.0) or 0.0),
        label=item.label,
    )


def load_vswr_trace(item: MeasurementFile) -> VSWRTraceResult | None:
    """Reconstroi um `VSWRTraceResult` a partir do CSV + JSON gravados."""
    cabecalho, linhas = _ler_csv(item.csv_path)
    if not linhas:
        return None
    colunas = {nome.strip().lower(): indice for indice, nome in enumerate(cabecalho)}
    i_freq = colunas.get("frequency (hz)", 0)
    i_vswr = colunas.get("vswr", 1)
    i_rl = colunas.get("return loss (db)", 2)

    frequencias = [linha[i_freq] for linha in linhas]
    vswr = [linha[i_vswr] for linha in linhas]
    retorno = [
        linha[i_rl]
        if len(linha) > i_rl
        else -20.0 * math.log10(max((v - 1.0) / (v + 1.0), 1e-6))
        for linha, v in zip(linhas, vswr)
    ]
    meta = item.meta
    indice_pico = max(range(len(vswr)), key=lambda i: vswr[i])
    return VSWRTraceResult(
        frequencies=frequencias,
        vswr=vswr,
        return_loss_db=retorno,
        timestamp=item.criado.timestamp(),
        max_vswr=float(meta.get("max_vswr", vswr[indice_pico])),
        freq_at_max_vswr_hz=float(
            meta.get("freq_at_max_vswr_hz", frequencias[indice_pico])
        ),
        mean_vswr=sum(vswr) / len(vswr),
        min_return_loss_db=min(retorno),
        sweep_count=int(meta.get("sweep_count", 1) or 1),
        duration_sec=float(meta.get("duration_sec", 0.0) or 0.0),
        acquisition_time_s=float(meta.get("acquisition_time_s", 0.0) or 0.0),
        label=item.label,
        instrument_mode=str(meta.get("instrument_mode", "")),
    )


def load_yfactor(item: MeasurementFile) -> YFactorResult | None:
    """Reconstroi um `YFactorResult` a partir do CSV + JSON gravados."""
    cabecalho, linhas = _ler_csv(item.csv_path)
    if not linhas:
        return None
    colunas = {nome.strip().lower(): indice for indice, nome in enumerate(cabecalho)}

    def coluna(*nomes: str, padrao: int | None = None) -> int:
        for nome in nomes:
            if nome in colunas:
                return colunas[nome]
        if padrao is None:
            raise KeyError(f"coluna ausente no CSV de ruido: {nomes}")
        return padrao

    i_freq = coluna("frequency (hz)", "freq", padrao=0)
    i_hot = coluna("hot (dbm)", padrao=1)
    i_cold = coluna("cold (dbm)", padrao=2)
    i_ydb = coluna("y (db)", padrao=3)
    i_exc = coluna("excess temp (k)", padrao=4)
    i_sys = coluna("system temp (k)", padrao=5)
    i_nf = coluna("noise figure (db)", padrao=6)

    meta = item.meta
    y_db = [linha[i_ydb] for linha in linhas]
    return YFactorResult(
        frequencies=[linha[i_freq] for linha in linhas],
        hot_dbm=[linha[i_hot] for linha in linhas],
        cold_dbm=[linha[i_cold] for linha in linhas],
        # o CSV guarda Y em dB; a forma linear e' 10**(Y_db/10)
        y_factor=[10.0 ** (valor / 10.0) for valor in y_db],
        y_db=y_db,
        excess_temp_k=[linha[i_exc] for linha in linhas],
        system_temp_k=[linha[i_sys] for linha in linhas],
        noise_figure_db=[linha[i_nf] for linha in linhas],
        rbw_hz=float(meta.get("rbw_hz", 0.0) or 0.0),
        t_cold_k=float(meta.get("t_cold_k", 290.0) or 290.0),
        path_gain_db=(
            float(meta["path_gain_db"])
            if meta.get("path_gain_db") is not None
            else None
        ),
        t_hot_k=float(meta["t_hot_k"]) if meta.get("t_hot_k") is not None else None,
        detector_mode=str(meta.get("detector", "POS")),
        timestamp=item.criado.timestamp(),
        sweep_count_hot=int(meta.get("sweep_count_hot", 0) or 0),
        sweep_count_cold=int(meta.get("sweep_count_cold", 0) or 0),
        duration_sec=float(meta.get("duration_sec", 0.0) or 0.0),
        acquisition_time_s=float(meta.get("acquisition_time_s", 0.0) or 0.0),
        label=item.label,
    )


def load_result(item: MeasurementFile) -> Any:
    """Carrega a medida conforme o tipo registrado no JSON."""
    if item.tipo == "SA":
        return load_spectrum(item)
    if item.tipo == "YFACTOR":
        return load_yfactor(item)
    return load_vswr_trace(item)


# ---------------------------------------------------------------------------
# juncao relatorio + medidas
# ---------------------------------------------------------------------------
def load_campaign(
    report_path: str | Path | None = None,
    data_dir: str | Path = DATA_DIR,
) -> tuple[dict[str, Any], list[StepResult]]:
    """Devolve ``(relatorio, resultados)`` prontos para `figures` / `report`.

    A ligacao e' feita pelo **label** e pela **ordem**: para cada etapa do
    relatorio usa-se o primeiro arquivo daquele label gravado depois do inicio
    da campanha (e que ainda nao tenha sido usado). Etapas puladas/abortadas
    aparecem como `StepResult(skipped=True)`.
    """
    if report_path is None:
        report_path = latest_report(data_dir)
    if report_path is None:
        raise FileNotFoundError(
            f"nenhum relatorio de campanha em {Path(data_dir) / 'CAT'}"
        )

    relatorio = load_report(report_path)
    inicio = _data_do_relatorio(relatorio, Path(report_path))

    medidos = discover(data_dir)
    por_label: dict[str, list[MeasurementFile]] = {}
    for item in medidos:
        if item.criado >= inicio - _TOLERANCIA:
            por_label.setdefault(item.label.lower(), []).append(item)

    resultados: list[StepResult] = []
    cursor = inicio.timestamp()  # StepResult usa timestamps (float)
    for medida in relatorio.get("medidas", []):
        label = str(medida.get("label", "?"))
        tipo = str(medida.get("tipo", "SA")).upper()
        step = CampaignStep(
            label=label, tipo=tipo, descricao=str(medida.get("descricao", ""))
        )
        candidatos = por_label.get(label.lower(), [])
        arquivo = candidatos.pop(0) if candidatos else None

        resultado = None
        if arquivo is not None and not medida.get("pulado"):
            resultado = load_result(arquivo)

        # o relatorio guarda o tempo de aquisicao de cada etapa; a soma da'
        # um eixo de tempo coerente (as etapas rodam em sequencia)
        tempo = float(medida.get("tempo_aquisicao_s") or 0.0)
        started = cursor
        finished = cursor + tempo
        cursor = finished
        resultados.append(
            StepResult(
                step=step,
                result=resultado,
                passed=medida.get("aprovado"),
                error=medida.get("erro"),
                started=started,
                finished=finished,
                skipped=bool(medida.get("pulado")) and resultado is None,
                interrupted=bool(medida.get("interrompido")),
            )
        )

    return relatorio, resultados


def load_day_results(
    campaign,
    data_dir: str | Path = DATA_DIR,
    day: date | None = None,
) -> tuple[list[StepResult], list[MeasurementFile]]:
    """``StepResult`` das medidas gravadas em um dia, na ordem da campanha.

    Serve para quando **nao** ha relatorio de campanha salvo em ``data/CAT``
    (ex.: campanha conduzida pelo painel, que grava cada medida mas so' escreve
    o relatorio na celula final). Cada arquivo do dia vira um ``StepResult``,
    com o veredito calculado pelos ``pass_criteria`` da etapa correspondente.

    ``campaign`` aceita **uma ou varias** campanhas (lista/tupla): assim se
    monta um relatorio unico juntando, por exemplo, ``uirapuru.json`` (SA/VSWR)
    e ``uirapuru_with_noise.json`` (Y-factor). As etapas entram na ordem das
    campanhas recebidas.

    Medidas cujo *label* nao existe em nenhuma campanha entram no fim, sem
    criterio (``passed=None``). Devolve ``(resultados, arquivos)``.
    """
    campanhas = [campaign] if hasattr(campaign, "steps") else list(campaign)

    arquivos = discover(data_dir)
    if day is not None:
        arquivos = [item for item in arquivos if item.criado.date() == day]

    por_label: dict[str, list[MeasurementFile]] = {}
    for item in arquivos:
        por_label.setdefault(item.label.lower(), []).append(item)

    resultados: list[StepResult] = []
    usados: set[Path] = set()

    def _montar(step: CampaignStep, item: MeasurementFile) -> StepResult:
        resultado = load_result(item)
        inicio = item.criado.timestamp()
        return StepResult(
            step=step,
            result=resultado,
            passed=(
                None
                if resultado is None
                else CampaignRunner.check_criteria(step, resultado)
            ),
            error=None if resultado is not None else "medida sem dados",
            started=inicio,
            finished=inicio + float(item.meta.get("acquisition_time_s") or 0.0),
        )

    for campanha in campanhas:
        for step in campanha.steps:
            for item in por_label.pop(step.label.lower(), []):
                resultados.append(_montar(step, item))
                usados.add(item.path)

    for extras in por_label.values():
        for item in extras:
            step = CampaignStep(label=item.label, tipo=item.tipo, descricao=item.label)
            resultados.append(_montar(step, item))
            usados.add(item.path)

    return resultados, [item for item in arquivos if item.path in usados]


#: folga ao comparar o inicio da campanha com o horario do arquivo (s)
_TOLERANCIA = timedelta(seconds=2)


def _data_do_relatorio(relatorio: dict[str, Any], path: Path) -> datetime:
    texto = str(relatorio.get("data", ""))
    try:
        return datetime.fromisoformat(texto)
    except ValueError:
        return datetime.fromtimestamp(path.stat().st_mtime)


def describe(relatorio: dict[str, Any], resultados: list[StepResult]) -> str:
    """Bloco de texto com a identificacao da campanha (para o notebook)."""
    linhas = [
        f"Campanha ....: {relatorio.get('campanha', '?')} - "
        f"{relatorio.get('descricao', '')}",
        f"Data ........: {relatorio.get('data', '?')}",
        f"Instrumento .: {relatorio.get('instrumento', '?')}",
        f"Modo ........: {relatorio.get('modo', '?')}",
    ]
    defaults = relatorio.get("defaults", {}) or {}
    if defaults:
        linhas.append(
            f"Faixa .......: {defaults.get('start_freq_hz', 0) / 1e6:.0f}-"
            f"{defaults.get('stop_freq_hz', 0) / 1e6:.0f} MHz | "
            f"RBW {defaults.get('rbw_hz', 0) / 1e3:.0f} kHz | "
            f"{defaults.get('num_points', '?')} pontos | "
            f"{defaults.get('duration_sec', 0):.0f} s por etapa"
        )
        linhas.append(
            f"Modo cabo ...: {defaults.get('vswr_mode', 'CAT')} | "
            f"criterios: VSWR <= {defaults.get('max_vswr', 2.0)} e "
            f"RL >= {defaults.get('min_return_loss_db', 9.5)} dB"
        )
    linhas.append(f"Etapas ......: {len(resultados)}")
    return "\n".join(linhas)
