"""
Modulo de medidas do receptor de RF (Keysight FieldFox N9912A).

Medidas suportadas
------------------
* SA  - analise de espectro (frequencia x potencia) com max-hold/min-hold/mean
* CAT - VSWR / return loss ao longo da faixa (traco completo)
* NA  - S21 (magnitude e fase)
* YFactor - temperatura de ruido do sistema a partir de duas aquisicoes SA
  (fonte de ruido ligada = quente; desligada = fria)

Duracao em segundos
-------------------
Todas as medidas aceitam ``duration_sec``: o instrumento e varrido repetidas
vezes (INIT:IMM + *OPC? + TRAC:DATA?) durante esse intervalo e os traces sao
acumulados no host (max-hold/min-hold/media). Com ``duration_sec <= 0`` ou
``None`` executa-se uma unica varredura.

O valor usado e' o argumento da chamada; se for None, vale
``MeasurementConfig.duration_sec``.
"""

import logging
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

try:
    from .scpi_client import SCPIClient, SCPICommandBuilder
except ImportError:  # execucao como script
    from src.scpi_client import SCPIClient, SCPICommandBuilder

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, float, float], None]


# ---------------------------------------------------------------------------
# Configuracao e resultados
# ---------------------------------------------------------------------------


class _DetectorValue(str):
    """Valor de detector: e' uma str ("POS"), mas aceita o antigo .value."""

    @property
    def value(self) -> str:
        return str(self)


class DetectorMode:
    """Modos de deteccao (valores exatamente como o instrumento espera)."""

    POSITIVE_PEAK = _DetectorValue("POS")
    NEGATIVE_PEAK = _DetectorValue("NEG")
    SAMPLE = _DetectorValue("SAMP")
    AVERAGE = _DetectorValue("AVER")
    LOGARITHMIC = _DetectorValue("LOG")
    NORMAL = _DetectorValue("NORM")


#: temperatura de referencia padrao (K) usada na figura de ruido
T0_K = 290.0
#: constante de Boltzmann (J/K)
K_BOLTZMANN = 1.380649e-23


@dataclass
class NoiseConfig:
    """Parametros da medida de ruido (Y-factor).

    A fonte de ruido do laboratorio nao tem ENR de catalogo: a temperatura de
    excesso ``T_NS`` e' obtida da propria medida de potencia
    (``P_quente - P_fria = k * RBW * G_path * T_NS``), usando o ganho liquido
    do caminho entre o conector da fonte e a entrada do analisador.
    """

    #: temperatura fisica da carga fria (terminacao 50 ohm a temperatura ambiente)
    t_cold_k: float = T0_K
    #: ganho liquido (dB) entre a fonte de ruido e a entrada do analisador
    path_gain_db: float | None = None
    #: media movel (em pontos) aplicada as curvas de temperatura/NF
    average_points: int = 1
    #: temperatura quente (K) conhecida; sobrepoe a estimativa por T_NS
    t_hot_k: float | None = None
    #: ENR da fonte (dB), usado quando ``t_hot_k`` nao e' informado
    enr_db: float | None = None

    def __post_init__(self) -> None:
        self.t_cold_k = float(self.t_cold_k or T0_K)
        self.average_points = max(1, int(self.average_points or 1))
        if self.path_gain_db is not None:
            self.path_gain_db = float(self.path_gain_db)
        if self.t_hot_k is not None:
            self.t_hot_k = float(self.t_hot_k)
        if self.enr_db is not None:
            self.enr_db = float(self.enr_db)

    @property
    def gain_linear(self) -> float | None:
        if self.path_gain_db is None:
            return None
        return 10.0 ** (self.path_gain_db / 10.0)

    @property
    def hot_temp_k(self) -> float | None:
        """Temperatura quente (K): ``t_hot_k`` explicita, ENR ou None."""
        if self.t_hot_k is not None:
            return self.t_hot_k
        if self.enr_db is not None:
            return enr_to_hot_temp(self.enr_db, self.t_cold_k)
        return None


@dataclass
class MeasurementConfig:
    """Configuracao de varredura de uma medida."""

    start_freq_hz: float
    stop_freq_hz: float
    rbw_hz: float = 100e3
    vbw_hz: float = 100e3
    num_points: int = 101
    detector_mode: str = "POS"
    duration_sec: float = 0.0
    sweep_time_s: float | None = None
    averages: int = 1
    #: numero fixo de varreduras (modo CAT / medidas de cabo). Quando definido,
    #: ``duration_sec`` e' ignorado.
    sweeps: int | None = None
    #: modo do instrumento usado nas medidas de cabo (VSWR)
    #: ``CAT`` (cable & antenna test, o mais adequado para cabos), ``NA`` ou
    #: ``AUTO`` (tenta CAT e cai para NA)
    vswr_mode: str = "CAT"
    #: parametros da medida de ruido (apenas etapas YFactor)
    noise: NoiseConfig | None = None

    def __post_init__(self) -> None:
        if self.stop_freq_hz < self.start_freq_hz:
            self.start_freq_hz, self.stop_freq_hz = (
                self.stop_freq_hz,
                self.start_freq_hz,
            )
        self.num_points = int(self.num_points)
        if self.sweeps is not None:
            self.sweeps = max(1, int(self.sweeps))
        self.vswr_mode = (self.vswr_mode or "CAT").strip().upper()
        if self.vswr_mode not in ("CAT", "NA", "AUTO"):
            raise ValueError(
                f"vswr_mode invalido: {self.vswr_mode!r} (use 'CAT', 'NA' ou 'AUTO')"
            )

    @property
    def span_hz(self) -> float:
        return self.stop_freq_hz - self.start_freq_hz

    @property
    def center_freq_hz(self) -> float:
        return 0.5 * (self.start_freq_hz + self.stop_freq_hz)

    def frequency_axis(self, num_points: int | None = None) -> list[float]:
        """Eixo de frequencias correspondente aos pontos medidos."""
        n = int(num_points if num_points else self.num_points)
        if n <= 1:
            return [self.start_freq_hz]
        step = self.span_hz / (n - 1)
        return [self.start_freq_hz + i * step for i in range(n)]


@dataclass
class SpectrumResult:
    """Resultado de uma medida de espectro (SA)."""

    frequencies: list[float]
    power_dbm: list[float]
    rbw_hz: float
    detector_mode: str
    timestamp: float
    max_hold_dbm: list[float] | None = None
    min_hold_dbm: list[float] | None = None
    mean_dbm: list[float] | None = None
    sweep_count: int = 1
    duration_sec: float = 0.0
    acquisition_time_s: float = 0.0
    label: str | None = None

    def peak(self) -> tuple[float, float]:
        """(frequencia_hz, potencia_dbm) do maximo."""
        trace = self.max_hold_dbm or self.power_dbm
        index = max(range(len(trace)), key=lambda i: trace[i])
        return self.frequencies[index], trace[index]


@dataclass
class VSWRTraceResult:
    """Resultado de VSWR / return loss ao longo da faixa."""

    frequencies: list[float]
    vswr: list[float]
    return_loss_db: list[float]
    timestamp: float
    max_vswr: float = 0.0
    freq_at_max_vswr_hz: float = 0.0
    mean_vswr: float = 0.0
    min_return_loss_db: float = 0.0
    sweep_count: int = 1
    duration_sec: float = 0.0
    acquisition_time_s: float = 0.0
    label: str | None = None
    #: modo do instrumento que gerou o traco (CAT ou NA)
    instrument_mode: str = ""


@dataclass
class VSWRResult:
    """VSWR em uma frequencia (ponto)."""

    frequency_hz: float
    vswr: float
    return_loss_db: float
    timestamp: float
    span_max_vswr: float | None = None


@dataclass
class S21Result:
    """S21 em uma frequencia."""

    frequency_hz: float
    magnitude_db: float
    phase_deg: float
    timestamp: float
    sweep_count: int = 1
    duration_sec: float = 0.0


@dataclass
class YFactorResult:
    """Resultado de uma medida de ruido pelo metodo Y-factor.

    Curvas por frequencia: potencia quente/fria, ``Y`` (linear e dB),
    temperatura de excesso da fonte (``T_NS``), temperatura do sistema
    (``T_sys``, referida a entrada do DUT) e figura de ruido.
    """

    frequencies: list[float]
    hot_dbm: list[float]
    cold_dbm: list[float]
    y_factor: list[float]
    y_db: list[float]
    excess_temp_k: list[float]
    system_temp_k: list[float]
    noise_figure_db: list[float]
    rbw_hz: float
    t_cold_k: float
    path_gain_db: float | None = None
    t_hot_k: float | None = None
    detector_mode: str = "POS"
    timestamp: float = 0.0
    sweep_count_hot: int = 0
    sweep_count_cold: int = 0
    duration_sec: float = 0.0
    acquisition_time_s: float = 0.0
    label: str | None = None

    # -- estatisticas ------------------------------------------------------
    @property
    def sweep_count(self) -> int:
        return int(self.sweep_count_hot) + int(self.sweep_count_cold)

    def _median(self, values: Sequence[float]) -> float:
        validos = sorted(v for v in values if math.isfinite(v))
        if not validos:
            return float("nan")
        meio = len(validos) // 2
        if len(validos) % 2:
            return validos[meio]
        return 0.5 * (validos[meio - 1] + validos[meio])

    @property
    def median_system_temp_k(self) -> float:
        """Temperatura do sistema (K), robusta a bin com tom/espurio."""
        return self._median(self.system_temp_k)

    @property
    def mean_system_temp_k(self) -> float:
        validos = [v for v in self.system_temp_k if math.isfinite(v)]
        return sum(validos) / len(validos) if validos else float("nan")

    @property
    def max_system_temp_k(self) -> float:
        validos = [v for v in self.system_temp_k if math.isfinite(v)]
        return max(validos) if validos else float("nan")

    @property
    def freq_at_max_system_temp_hz(self) -> float:
        melhor, achado = None, 0.0
        for freq, valor in zip(self.frequencies, self.system_temp_k):
            if not math.isfinite(valor):
                continue
            if melhor is None or valor > melhor:
                melhor, achado = valor, freq
        return achado

    @property
    def median_noise_figure_db(self) -> float:
        return self._median(self.noise_figure_db)

    @property
    def mean_noise_figure_db(self) -> float:
        validos = [v for v in self.noise_figure_db if math.isfinite(v)]
        return sum(validos) / len(validos) if validos else float("nan")

    @property
    def median_excess_temp_k(self) -> float:
        return self._median(self.excess_temp_k)

    @property
    def median_y_db(self) -> float:
        return self._median(self.y_db)


# ---------------------------------------------------------------------------
# Conversoes
# ---------------------------------------------------------------------------


def vswr_to_return_loss(vswr: float) -> float:
    """VSWR -> perda de retorno (dB)."""
    if vswr <= 1.0:
        return 99.9
    gamma = (vswr - 1.0) / (vswr + 1.0)
    return min(99.9, -20.0 * math.log10(gamma))


def return_loss_to_vswr(return_loss_db: float) -> float:
    """Perda de retorno (dB, positiva) -> VSWR."""
    gamma = 10.0 ** (-abs(return_loss_db) / 20.0)
    return (1.0 + gamma) / (1.0 - gamma) if gamma < 1.0 else 999.0


def dbm_to_watt(dbm: float) -> float:
    """Potencia em dBm -> watt."""
    return 10.0 ** ((dbm - 30.0) / 10.0)


def watt_to_dbm(watt: float) -> float:
    """Potencia em watt -> dBm."""
    return 10.0 * math.log10(max(float(watt), 1e-30)) + 30.0


def enr_to_hot_temp(enr_db: float, t0_k: float = T0_K) -> float:
    """ENR da fonte de ruido (dB) -> temperatura quente (K).

    ``ENR = (T_hot - T0) / T0`` -> ``T_hot = T0 * (1 + 10**(ENR/10))``
    """
    return t0_k * (1.0 + 10.0 ** (float(enr_db) / 10.0))


def _moving_average(values: Sequence[float], points: int) -> list[float]:
    """Media movel centrada, ignorando pontos nao finitos."""
    n = max(1, int(points))
    if n <= 1 or not values:
        return list(values)
    meia = n // 2
    saida: list[float] = []
    for index in range(len(values)):
        janela = [
            v
            for v in values[max(0, index - meia) : index + meia + 1]
            if math.isfinite(v)
        ]
        saida.append(sum(janela) / len(janela) if janela else float("nan"))
    return saida


def yfactor_temperatures(
    hot_dbm: Sequence[float],
    cold_dbm: Sequence[float],
    rbw_hz: float,
    noise: NoiseConfig | None = None,
) -> dict[str, list[float]]:
    """Converte as potencias quente/fria em Y, T_sys e figura de ruido.

    Relacoes usadas (potencias lineares, T em kelvin)::

        Y       = P_hot / P_cold
        T_NS    = (P_hot - P_cold) / (k * RBW * G_path)
        T_sys   = T_NS / (Y - 1) - T_cold
        NF(dB)  = 10*log10(1 + T_sys / T0)

    ``T_NS`` tambem pode vir de ``t_hot_k``/``enr_db`` (``T_NS = T_hot - T_cold``).
    """
    cfg = noise or NoiseConfig()
    t_cold = cfg.t_cold_k
    ganho = cfg.gain_linear
    t_hot = cfg.hot_temp_k
    if t_hot is None and ganho is None:
        raise ValueError(
            "Y-factor sem referencia de temperatura quente: informe "
            "path_gain_db (e RBW) ou t_hot_k/enr_db"
        )
    if t_hot is not None:
        t_ns_ref: float | None = float(t_hot) - t_cold
    else:
        t_ns_ref = None

    y_lin: list[float] = []
    y_db: list[float] = []
    t_ns: list[float] = []
    t_sys: list[float] = []
    nf: list[float] = []

    for quente, fria in zip(hot_dbm, cold_dbm):
        p_hot = dbm_to_watt(quente)
        p_cold = max(dbm_to_watt(fria), 1e-30)
        razao = p_hot / p_cold
        excesso = p_hot - dbm_to_watt(fria)
        if t_ns_ref is not None:
            temp_excesso = t_ns_ref
        else:
            temp_excesso = max(excesso, 0.0) / (K_BOLTZMANN * rbw_hz * ganho)
        y_lin.append(razao)
        y_db.append(10.0 * math.log10(razao) if razao > 0 else float("nan"))
        t_ns.append(temp_excesso)
        if not math.isfinite(razao) or razao <= 1.0 + 1e-9:
            t_sys.append(float("nan"))
            nf.append(float("nan"))
            continue
        temp_sistema = temp_excesso / (razao - 1.0) - t_cold
        t_sys.append(temp_sistema)
        base = 1.0 + temp_sistema / T0_K
        nf.append(10.0 * math.log10(base) if base > 0 else float("nan"))

    pontos = cfg.average_points
    return {
        "y_factor": y_lin,
        "y_db": _moving_average(y_db, pontos),
        "excess_temp_k": _moving_average(t_ns, pontos),
        "system_temp_k": _moving_average(t_sys, pontos),
        "noise_figure_db": _moving_average(nf, pontos),
    }


# ---------------------------------------------------------------------------
# Medidas
# ---------------------------------------------------------------------------


class Measurements:
    """Executa as medidas no instrumento (real ou simulado)."""

    #: timeout das consultas de sondagem (formas alternativas de um comando)
    PROBE_TIMEOUT = 2.0

    def __init__(self, client: SCPIClient | None = None, data_dir: str | None = None):
        self.client = client
        self.data_dir = str(data_dir) if data_dir else "data"
        self.logger = logging.getLogger(__name__)
        self.accepted_commands: dict[str, str] = {}
        self.unsupported: list[str] = []
        self._skipped: set[str] = set()
        self._trace_command: str | None = None
        self._trace_command_by_mode: dict[str, str] = {}
        self._detector_command: str | None = None
        self.expected_sweep_time_s: float | None = None
        #: RBW/VBW que o instrumento informa estar usando (lidos de volta em
        #: :meth:`_record_bandwidths`). ``None`` quando nao foi possivel ler.
        #: O resultado gravado usa estes valores, nao os pedidos na config.
        self.actual_rbw_hz: float | None = None
        self.actual_vbw_hz: float | None = None
        self.current_mode: str = ""
        #: True depois de trocar de modo: a proxima leitura precisa de uma
        #: varredura descartada, senao o instrumento pode devolver o traco do
        #: modo ANTERIOR (observado ao entrar em CAT vindo de NA)
        self._needs_warmup: bool = False
        #: duracao medida da ultima varredura (ajusta o timeout do *OPC?)
        self._last_sweep_s: float = 0.0

    # -- infraestrutura ----------------------------------------------------
    @property
    def available(self) -> bool:
        return self.client is not None and getattr(self.client, "connected", False)

    def _resolve(self, candidates: Sequence[str]) -> str:
        resolver = getattr(self.client, "resolve", None)
        if callable(resolver):
            try:
                return resolver(list(candidates))
            except Exception:  # pragma: no cover - instrumento sem HELP:HEAD
                return candidates[0]
        return candidates[0]

    def _supported(self, candidates: Sequence[str]) -> list[str] | None:
        """Filtra candidatos pela lista de comandos que o instrumento informa.

        Retorna None quando a lista nao esta disponivel (instrumento sem
        :SYSTem:HELP:HEADers?), caso em que se tenta todos os candidatos.
        """
        get_headers = getattr(self.client, "command_headers", None)
        if not callable(get_headers):
            return None
        try:
            headers = get_headers()
        except Exception:  # pragma: no cover - falha de comunicacao
            return None
        if headers is None:
            return None
        return [c for c in candidates if self.client.supports(c)]

    def _apply(
        self, candidates: Sequence[str], context: str, strict: bool = True
    ) -> str | None:
        """Envia o comando tentando as formas equivalentes, em ordem.

        A lista de :SYSTem:HELP:HEADers? do N9912A A.08.19 e' incompleta
        (faltam comandos que funcionam), por isso ela so' define a ORDEM das
        tentativas -- nunca descarta um candidato. Escritas nao geram
        resposta, entao a confirmacao e' feita pela fila de erros.
        """
        if not self.available:
            raise RuntimeError("cliente SCPI nao conectado")

        key = f"{self.current_mode}:{context}"
        if key in self._skipped:
            return None

        preferred = self._supported(candidates) or []
        ordered = list(preferred) + [c for c in candidates if c not in preferred]

        failures: list[str] = []
        for command in ordered:
            if not self.client.write(command):
                failures.append(f"{command} -> falha de escrita")
                continue
            errors = self.client.errors()
            if not errors:
                self.accepted_commands[context] = command
                return command
            failures.append(f"{command} -> {errors}")

        detail = "; ".join(failures)
        if strict:
            raise RuntimeError(f"Comando SCPI rejeitado ({context}): {detail}")

        # opcional nao aceito neste modo: nao repetir nas proximas medidas
        self._skipped.add(key)
        if context not in self.unsupported:
            self.unsupported.append(context)
        self.logger.info(
            "Opcional nao aplicavel em %s (%s): %s",
            self.current_mode or "?",
            context,
            detail,
        )
        return None

    def _query_any(self, candidates: Sequence[str], timeout: float = 2.0) -> str | None:
        """Primeira consulta que devolve resposta (sem dessincronizar o socket).

        Consultas invalidas nao respondem: usa-se timeout curto, o cliente
        drena os dados pendentes e a fila de erros e' limpa (o erro foi
        provocado pela sondagem, nao pela medida).
        """
        preferred = self._supported(candidates) or []
        ordered = list(preferred) + [c for c in candidates if c not in preferred]
        for command in ordered:
            response = self.client.query(
                command, timeout=min(timeout, self.client.config.timeout)
            )
            if response is not None:
                return response
            self.client.errors()  # descarta o -113 gerado pela sondagem
        return None

    def select_mode(self, mode: str, strict: bool = True) -> str | None:
        """Seleciona o modo de medida (SA, CAT, NA...)."""
        command = self._apply(
            [SCPICommandBuilder.set_measurement_mode(mode)],
            f"modo {mode}",
            strict=strict,
        )
        if command:
            self.current_mode = mode.strip().upper()
            self._trace_command = None
            self._needs_warmup = True
        return command

    def select_measurement(
        self,
        measurement_format: str,
        strict: bool = True,
        index: int = 1,
    ) -> str | None:
        """Seleciona a medida dentro do modo (NA: R1/S11/S21; CAT: VSWR).

        Usa a sequencia documentada pelo FieldFox:
        ``CALC:PAR<n>:DEF <medida>`` -> ``CALC:PAR<n>:SEL``.

        Em CAT **não** se envia ``CALC:FORMat`` (o comando é ilegal nesse modo:
        lá o formato é o próprio tipo de medida). No NA o formato de exibição
        é aplicado depois por :meth:`set_display_format`.
        """
        command = self._apply(
            [
                SCPICommandBuilder.define_parameter(index, measurement_format),
                SCPICommandBuilder.measurement_parameter(measurement_format),
            ],
            f"medida {measurement_format}",
            strict=strict,
        )
        if command:
            self._apply(
                [SCPICommandBuilder.select_parameter(index)],
                f"selecionar janela {index}",
                strict=False,
            )
        return command

    def set_display_format(
        self, display_format: str, strict: bool = False
    ) -> str | None:
        """Formato de exibição: SWR (VSWR), MLOG (dB), MLIN, PHAS...

        Só existe nos modos com ``CALC:FORMat`` (NA). Em CAT o comando é
        rejeitado (``-113``), por isso é ignorado nesse modo.
        """
        if self.current_mode == "CAT":
            self.logger.debug("CALC:FORMat não existe no modo CAT: ignorado")
            return None
        return self._apply(
            [SCPICommandBuilder.set_measurement_format(display_format)],
            f"formato {display_format}",
            strict=strict,
        )

    def measurement_parameter(self) -> str | None:
        """Medida ativa segundo o instrumento (ex.: 'R1', 'S21')."""
        response = self._query_any([SCPICommandBuilder.parameter_query()])
        return response.strip().strip('"') if response else None

    def measurement_format(self) -> str | None:
        """Formato de exibição ativo (ex.: 'SWR', 'MLOG').

        Em CAT o ``CALC:FORMat?`` não responde (o comando não existe nesse
        modo), então a consulta é evitada em vez de esperar o timeout.
        """
        if self.current_mode == "CAT":
            return None
        response = self._query_any([SCPICommandBuilder.measurement_format_query()])
        return response.strip().strip('"') if response else None

    def configure_na_measurement(
        self,
        parameter_candidates: Sequence[str] = ("R1", "S11"),
        display_format: str = "SWR",
        index: int = 1,
    ) -> str | None:
        """Configura a medida no modo NA conforme o guia do FieldFox.

        ``CALC:PAR1:DEF R1`` -> ``CALC:PAR1:SEL`` -> ``CALC:FORMat SWR``
        """
        for name in parameter_candidates:
            if self.select_measurement(name, strict=False, index=index):
                self.set_display_format(display_format, strict=False)
                return name
        return None

    def configure_vswr_measurement(
        self, preferred: str = "CAT", index: int = 1
    ) -> tuple[str | None, str | None]:
        """Prepara a medida de VSWR e devolve ``(modo, parametro)``.

        Para medidas de cabos o modo adequado e' o **CAT** (cable & antenna
        test), que mede VSWR/perda de retorno diretamente:

            ``INST:SEL "CAT"`` -> ``CALC:MEAS:TYPE VSWR`` (se existir)
            -> ``CALC:PAR:DEF VSWR`` -> ``CALC:PAR:SEL``

        ``preferred`` aceita:

        * ``CAT`` (padrao) - apenas CAT;
        * ``NA`` - ``INST:SEL "NA"`` -> ``CALC:PAR1:DEF R1`` ->
          ``CALC:PAR1:SEL`` -> ``CALC:FORMat SWR``;
        * ``AUTO`` - tenta CAT e, se nao conseguir, cai para NA.
        """
        pedido = (preferred or "CAT").strip().upper()
        if pedido == "CAT":
            ordem: tuple[str, ...] = ("CAT",)
        elif pedido == "NA":
            ordem = ("NA",)
        else:
            ordem = ("CAT", "NA")

        for modo in ordem:
            if not self.select_mode(modo, strict=False):
                continue
            if modo == "CAT":
                self.set_cat_measurement_type("VSWR")
                if self.select_measurement("VSWR", strict=False, index=index):
                    return "CAT", "VSWR"
            else:
                parametro = self.configure_na_measurement(
                    ("R1", "S11"), "SWR", index=index
                )
                if parametro:
                    return "NA", parametro
        return None, None

    def set_cat_measurement_type(self, name: str = "VSWR") -> str | None:
        """Seleciona o tipo de medida do modo CAT.

        ``CALC:MEAS:TYPE <RL|VSWR|LOSS|ILOS|DTFL|DTFV|TDR>`` existe nos
        firmwares que implementam o comando; no N9912A com A.08.19 o cabecalho
        ``CALC:MEAS`` nao existe e a selecao fica por conta de
        ``CALC:PAR:DEF VSWR`` (feito por :meth:`select_measurement`).
        """
        suportado = self.client.supports(SCPICommandBuilder.measurement_type_query())
        if suportado is False:
            self.logger.debug(
                "CALC:MEAS:TYPE nao existe neste firmware; usando CALC:PAR:DEF"
            )
            return None
        return self._apply(
            [SCPICommandBuilder.measurement_type(name)],
            f"tipo de medida CAT {name}",
            strict=False,
        )

    def cat_measurement_type(self) -> str | None:
        """Tipo de medida CAT ativo (ex.: 'VSWR', 'RL'), quando suportado."""
        if self.client.supports(SCPICommandBuilder.measurement_type_query()) is False:
            return None
        resposta = self._query_any([SCPICommandBuilder.measurement_type_query()])
        return resposta.strip().strip('"') if resposta else None

    def set_detector(self, mode: str, strict: bool = False) -> str | None:
        """Ajusta o detector tentando as formas aceitas pelos firmwares."""
        command = self._apply(
            SCPICommandBuilder.detector_candidates(mode),
            f"detector {mode}",
            strict=strict,
        )
        if command:
            self._detector_command = command
        return command

    # -- configuracao de varredura ----------------------------------------
    def configure_sweep(self, config: MeasurementConfig, verify: bool = False) -> bool:
        """Aplica frequencia, bandas, pontos e detector."""
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return False

        try:
            # a fila e' drenada uma vez por configuracao: erros pendentes nao
            # podem ser atribuidos ao primeiro comando enviado
            self.client.errors()
            self._apply(
                [SCPICommandBuilder.set_data_format_ascii()],
                "formato de dados",
                strict=False,
            )
            self._apply(
                [SCPICommandBuilder.set_byte_order_normal()],
                "ordem de bytes",
                strict=False,
            )

            inicio = SCPICommandBuilder.set_frequency_start(config.start_freq_hz)
            fim = SCPICommandBuilder.set_frequency_stop(config.stop_freq_hz)
            try:
                self._apply([inicio], "freq inicial")
                self._apply([fim], "freq final")
            except RuntimeError:
                # o novo START pode ficar acima do STOP atual (-221 Settings
                # conflict): nesse caso define o STOP primeiro
                self._apply([fim], "freq final")
                self._apply([inicio], "freq inicial")
            modo_cabo = self.current_mode in ("NA", "CAT")
            if modo_cabo:
                # no modo NA a banda do filtro IF e' ajustada por BWID (IFBW)
                self._apply(
                    SCPICommandBuilder.ifbw_candidates(config.rbw_hz),
                    "IFBW (BWID)",
                    strict=False,
                )
                if getattr(config, "averages", 1) and config.averages > 1:
                    self._apply(
                        [SCPICommandBuilder.set_average_count(config.averages)],
                        "media de varreduras (AVER:COUN)",
                        strict=False,
                    )
                    self._apply(
                        [SCPICommandBuilder.clear_average()],
                        "limpar media",
                        strict=False,
                    )
            else:
                # Em SA o RBW e' acoplado ao span (e o VBW ao RBW) enquanto o
                # AUTO estiver ligado -- que e' o estado de fabrica. Por isso
                # o AUTO OFF tem de sair ANTES de escrever os valores: com
                # AUTO ON o N9912A recalcula a banda ao mudar span/pontos e o
                # valor pedido na config acabava descartado (a leitura de
                # volta mostrava outra banda).
                self._apply(
                    [SCPICommandBuilder.set_rbw_auto(False)],
                    "RBW auto OFF",
                    strict=False,
                )
                self._apply(
                    [SCPICommandBuilder.set_vbw_auto(False)],
                    "VBW auto OFF",
                    strict=False,
                )

            self._apply(
                [SCPICommandBuilder.set_number_of_points(config.num_points)],
                "nº de pontos",
            )
            self.hold_mode()

            # os valores de banda sao escritos DEPOIS do span e dos pontos:
            # a mudanca de span/pontos reacopla o RBW enquanto o AUTO nao for
            # desligado, e mesmo com AUTO OFF o instrumento normaliza/limita
            # o valor pedido.
            if not modo_cabo:
                self._apply(SCPICommandBuilder.rbw_candidates(config.rbw_hz), "RBW")

            # VBW, detector e tempo de varredura automatico so' existem no
            # modo SA do N9912A (em CAT/NA o instrumento devolve -113).
            if self.current_mode in ("", "SA"):
                self._apply(
                    SCPICommandBuilder.vbw_candidates(config.vbw_hz),
                    "VBW",
                    strict=False,
                )
                self.set_detector(config.detector_mode, strict=False)
                if config.sweep_time_s:
                    self._apply(
                        [SCPICommandBuilder.set_sweep_time(config.sweep_time_s)],
                        "tempo de varredura",
                    )
            elif config.sweep_time_s:
                self._apply(
                    [SCPICommandBuilder.set_sweep_time(config.sweep_time_s)],
                    "tempo de varredura",
                    strict=False,
                )

            # unica forma de saber se o instrumento HONROU o pedido: ler de
            # volta. O resultado gravado passa a usar o valor real.
            self._record_bandwidths(config)

            if verify:
                self.verify_sweep(config)

            sweep_time = self._query_any(
                SCPICommandBuilder.measurement_time_queries()
            ) or self._query_any(SCPICommandBuilder.sweep_time_queries())
            try:
                sweep_time_value = (
                    float(str(sweep_time).split(",")[0]) if sweep_time else None
                )
            except ValueError:
                sweep_time_value = None
            self.expected_sweep_time_s = (
                sweep_time_value if sweep_time_value and sweep_time_value > 0 else None
            )

            self.logger.info(
                "Varredura configurada: %.3f-%.3f MHz | RBW %.3f kHz | VBW %.3f kHz | %d pontos",
                config.start_freq_hz / 1e6,
                config.stop_freq_hz / 1e6,
                (self.actual_rbw_hz or config.rbw_hz) / 1e3,
                (self.actual_vbw_hz or config.vbw_hz) / 1e3,
                config.num_points,
            )
            return True
        except Exception as exc:
            self.logger.error("Erro na configuracao da varredura: %s", exc)
            return False

    @staticmethod
    def _as_float(value: Any) -> float | None:
        """Primeiro numero de uma resposta SCPI (``"2.0E+05,0"`` -> 200000)."""
        try:
            return float(str(value).split(",")[0])
        except (TypeError, ValueError):
            return None

    def _record_bandwidths(self, config: MeasurementConfig) -> None:
        """Le de volta RBW/VBW e avisa quando o instrumento nao honrou.

        Sem esta conferencia o programa assumia que a varredura estava na
        banda pedida: o ``rbw_hz`` gravado no JSON/relatorio/figuras era o da
        config (nao o do instrumento) e o ``T_sys`` do Y-factor saia errado
        quando o SA trocava a banda por conta propria (RBW/VBW em AUTO).
        """
        self.actual_rbw_hz = None
        self.actual_vbw_hz = None
        if not self.available or self.current_mode in ("NA", "CAT"):
            # em CAT/NA a banda e' o IFBW, conferido por ``read_back_settings``
            return

        self.actual_rbw_hz = self._as_float(
            self._query_any(SCPICommandBuilder.rbw_queries())
        )
        self.actual_vbw_hz = self._as_float(
            self._query_any(SCPICommandBuilder.vbw_queries())
        )
        for nome, pedido, obtido in (
            ("RBW", config.rbw_hz, self.actual_rbw_hz),
            ("VBW", config.vbw_hz, self.actual_vbw_hz),
        ):
            if obtido is None:
                self.logger.warning(
                    "%s: pedido %.6g Hz, mas o instrumento nao informou a banda "
                    "em uso (leitura rejeitada neste modo)",
                    nome,
                    pedido,
                )
                continue
            if abs(obtido - float(pedido)) > 2e-3 * max(abs(float(pedido)), 1.0):
                self.logger.warning(
                    "%s NAO honrado: pedido %.6g Hz, em uso %.6g Hz "
                    "(o resultado sera' gravado com o valor REAL)",
                    nome,
                    pedido,
                    obtido,
                )

    def read_back_settings(self) -> dict[str, Any]:
        """Le de volta as configuracoes atuais (verificacao SCPI)."""
        if not self.available:
            return {}

        points = self._query_any(SCPICommandBuilder.points_queries())
        rbw = self._query_any(SCPICommandBuilder.rbw_queries())
        vbw = self._query_any(SCPICommandBuilder.vbw_queries())
        detector = self._query_any(["SENS:DET:FUNC?", "SENS:DET:MODE?", "DET:TRAC?"])

        as_float = self._as_float

        return {
            "start_freq_hz": self.client.query_float("SENS:FREQ:STAR?"),
            "stop_freq_hz": self.client.query_float("SENS:FREQ:STOP?"),
            "rbw_hz": as_float(rbw),
            "vbw_hz": as_float(vbw),
            "num_points": int(as_float(points)) if as_float(points) else None,
            "detector": detector,
        }

    def _frequency_axis(
        self, config: MeasurementConfig, num_points: int
    ) -> list[float]:
        """Eixo de frequencia: usa :SENSe:FREQuency:DATA? (CAT/NA) quando valido."""
        if self.current_mode in ("CAT", "NA"):
            response = self._query_any([SCPICommandBuilder.frequency_data_query()])
            if response:
                try:
                    values = [
                        float(token)
                        for token in response.replace("\n", ",").split(",")
                        if token.strip()
                    ]
                except ValueError:
                    values = []
                if len(values) == num_points:
                    return values
        return config.frequency_axis(num_points)

    def verify_sweep(
        self, config: MeasurementConfig, rel_tol: float = 2e-3
    ) -> dict[str, Any]:
        """Confere se o instrumento aceitou os parametros configurados."""
        settings = self.read_back_settings()
        mismatches: dict[str, tuple[Any, Any]] = {}

        def compare(name: str, expected: float) -> None:
            actual = settings.get(name)
            if actual is None:
                mismatches[name] = (expected, None)
            elif abs(float(actual) - float(expected)) > rel_tol * max(
                abs(expected), 1.0
            ):
                mismatches[name] = (expected, actual)

        compare("start_freq_hz", config.start_freq_hz)
        compare("stop_freq_hz", config.stop_freq_hz)
        compare("num_points", config.num_points)
        compare("rbw_hz", config.rbw_hz)
        if self.current_mode not in ("NA", "CAT"):
            # em CAT/NA o VBW NAO se aplica (a banda e' o IFBW)
            compare("vbw_hz", config.vbw_hz)

        settings["mismatches"] = mismatches
        if mismatches:
            self.logger.warning(
                "Parametros nao confirmados pelo instrumento: %s", mismatches
            )
        return settings

    # -- aquisicao ---------------------------------------------------------
    def hold_mode(self) -> bool:
        """Coloca o instrumento em HOLD com sincronismo.

        Segue o exemplo do fabricante: ``INIT:CONT OFF;*OPC?`` em um unico
        comando (resposta "1" quando o estado foi aplicado).
        """
        comando = SCPICommandBuilder.hold_opc()
        response = self.client.query(
            comando, timeout=max(10.0, self.client.config.timeout)
        )
        if response is not None:
            self.accepted_commands["HOLD"] = comando
            return True
        return bool(
            self._apply(
                [SCPICommandBuilder.set_continuous(False)],
                "varredura continua OFF",
                strict=False,
            )
        )

    def continuous_mode(self, state: bool = True) -> bool:
        """Liga/desliga a varredura continua (``INIT:CONT ON|OFF``)."""
        return bool(
            self._apply(
                [SCPICommandBuilder.set_continuous(state)],
                f"varredura continua {'ON' if state else 'OFF'}",
                strict=False,
            )
        )

    def preset(self) -> bool:
        """Preset do instrumento (``SYST:PRES;*OPC?``).

        Atencao: apaga a configuracao atual do FieldFox.
        """
        response = self.client.query(
            SCPICommandBuilder.preset(), timeout=max(30.0, self.client.config.timeout)
        )
        self._skipped.clear()
        self._trace_command_by_mode.clear()
        self._trace_command = None
        return response is not None

    def _sweep_once(self, config: MeasurementConfig) -> list[float] | None:
        """Uma varredura completa: INIT:IMM -> *OPC? -> TRAC:DATA?."""
        opc_timeout = self._opc_timeout(config)
        read_timeout = max(self.client.config.timeout, 2.0 + config.num_points / 500.0)
        inicio = time.time()

        if self._needs_warmup:
            # Depois de INST:SEL o equipamento pode responder com o traco do
            # modo anterior (o display ainda nao foi atualizado). Uma varredura
            # descartada garante que o traco lido pertence ao modo atual.
            self._trigger_and_wait(opc_timeout)
            self.client.errors()
            self._fetch_trace(config.num_points, read_timeout)
            self._needs_warmup = False

        self._trigger_and_wait(opc_timeout)

        errors = self.client.errors()
        # -213 "Init ignored": a varredura anterior ainda estava em curso, entao
        # o disparo foi descartado (acontece quando o *OPC? expira e o laço
        # dispara de novo). Nesse caso esperamos a varredura em curso e usamos
        # o traco dela; nao e' falha da medida.
        outros = [erro for erro in errors if erro[0] != -213]
        ignorados = [erro for erro in errors if erro[0] == -213]
        if outros:
            raise RuntimeError(f"erro SCPI durante a varredura: {outros}")
        if ignorados:
            self.logger.warning(
                "INIT:IMM ignorado (-213): aproveitando a varredura em curso"
            )
            self.client.wait_opc(timeout=opc_timeout)

        trace = self._fetch_trace(config.num_points, read_timeout)
        self._last_sweep_s = max(0.0, time.time() - inicio)
        return trace

    def _opc_timeout(self, config: MeasurementConfig) -> float:
        """Timeout do ``*OPC?``: tempo de varredura informado + folga.

        A folga cresce com a varredura mais lenta ja' observada, evitando que
        um ``*OPC?`` expire e deixe o socket defasado (o "1" atrasado seria
        lido pela consulta seguinte).
        """
        base = max(self.client.config.timeout or 0.0, 15.0)
        if self.expected_sweep_time_s:
            base = max(base, 10.0 + 4.0 * self.expected_sweep_time_s)
        else:
            base = max(base, 3.0 + 3.0 * config.num_points / 1000.0)
        if self._last_sweep_s:
            base = max(base, 10.0 + 4.0 * self._last_sweep_s)
        return base

    def _trigger_and_wait(self, opc_timeout: float) -> None:
        """Dispara uma varredura e espera o fim (INIT:IMM;*OPC?)."""
        # Padrao do exemplo do fabricante: disparo + sincronismo em um unico
        # comando ("INIT:IMM;*OPC?" -> resposta "1" no fim da varredura).
        disparo = self.client.query_validated(
            SCPICommandBuilder.single_sweep_opc(),
            lambda resposta: resposta.strip()[:1] in "01",
            attempts=1,
            timeout=opc_timeout,
        )
        if disparo is None:
            # a resposta pode ter chegado depois do timeout: limpa o socket
            # antes de tentar o caminho alternativo (senao o "1" atrasado
            # seria lido como resposta de SYST:ERR?)
            self.client.resync()
            if not self.client.write(SCPICommandBuilder.trigger_single_sweep()):
                raise RuntimeError("falha ao disparar a varredura (INIT:IMM)")
            if not self.client.wait_opc(timeout=opc_timeout):
                self.client.resync()
                raise RuntimeError("timeout aguardando o fim da varredura (*OPC?)")

    def _fetch_trace(self, num_points: int, timeout: float) -> list[float] | None:
        """Le o traco, memorizando a forma de consulta aceita em cada modo.

        O N9912A responde :TRACe:DATA? em SA e :CALCulate:DATA:FDATa? em
        CAT/NA; por isso a forma e' memorizada por modo.
        """
        mode = self.current_mode or "SA"
        candidates = SCPICommandBuilder.trace_data_candidates(mode)
        cached = self._trace_command_by_mode.get(mode)
        if cached:
            candidates = [cached] + [c for c in candidates if c != cached]
        elif self._trace_command:
            candidates = [self._trace_command] + [
                c for c in candidates if c != self._trace_command
            ]

        supported = self._supported(candidates)
        if supported:
            candidates = list(supported) + [c for c in candidates if c not in supported]

        ultimo: list[float] | None = None
        for tentativa in range(2):
            for command in candidates:
                # a forma principal usa o timeout normal; as alternativas sao
                # apenas sondagens e recebem timeout curto para nao travar o laco
                tentativa_timeout = (
                    timeout
                    if command == candidates[0]
                    else min(timeout, self.PROBE_TIMEOUT)
                )
                values = self.client.query_float_list(
                    command, timeout=tentativa_timeout, attempts=1
                )
                if not values:
                    self.client.errors()  # descarta o -113/-109 da sondagem
                    continue
                ultimo = values
                if not self._trace_ok(values, num_points):
                    break  # traco corrompido/defasado: relê depois de resync
                if self._trace_command_by_mode.get(mode) != command:
                    self._trace_command_by_mode[mode] = command
                    self._trace_command = command
                    self.accepted_commands[f"leitura do traco ({mode})"] = command
                return values
            if tentativa == 0:
                self.logger.warning(
                    "Traco invalido (possivel desync do socket): relendo"
                )
                self.client.errors()
                self.client.resync()
        return ultimo

    def _trace_ok(self, values: list[float], num_points: int) -> bool:
        """Confere tamanho e faixa fisica do traco.

        Um ``*OPC?`` que expira deixa o socket defasado; a leitura seguinte
        pode então devolver duas respostas coladas (valores como 9.9e33). Sem
        esta checagem o valor errado entraria no resultado como se fosse
        medida.
        """
        if len(values) != num_points:
            self.logger.warning(
                "Instrumento devolveu %d pontos (esperado %d)", len(values), num_points
            )
            return False
        if self.current_mode in ("CAT", "NA"):
            limite, minimo = 1e5, -300.0  # VSWR ou dB de perda de retorno
        else:
            limite, minimo = 200.0, -300.0  # dBm
        for valor in values:
            if valor != valor or valor < minimo or abs(valor) > limite:
                self.logger.warning(
                    "Traco fora da faixa esperada em %s (%.6g): sera' relido",
                    self.current_mode or "SA",
                    valor,
                )
                return False
        return True

    def _iter_sweeps(
        self,
        config: MeasurementConfig,
        duration_sec: float | None,
        progress: ProgressCallback | None,
        should_stop: Callable[[], bool] | None = None,
    ):
        """Gera traces ate completar a duracao solicitada.

        ``should_stop`` permite interromper a janela de aquisicao (Ctrl+C no
        terminal ou botao de interrupcao do notebook) mantendo o que ja' foi
        acumulado.
        """
        duration = float(
            duration_sec if duration_sec is not None else config.duration_sec or 0.0
        )
        alvo_sweeps = int(config.sweeps) if config.sweeps else None
        if alvo_sweeps:
            duration = 0.0  # janela por numero de varreduras
        start = time.time()
        deadline = start + duration if duration > 0 else None
        index = 0

        while True:
            if should_stop is not None and should_stop():
                self.logger.warning("aquisicao interrompida pelo usuario")
                break
            try:
                trace = self._sweep_once(config)
            except KeyboardInterrupt:
                self.logger.warning("aquisicao interrompida pelo usuario")
                break
            if trace is None:
                raise RuntimeError("o instrumento nao devolveu dados do traco")
            index += 1
            elapsed = time.time() - start
            remaining = max(0.0, (deadline - time.time()) if deadline else 0.0)
            if progress:
                progress(index, elapsed, remaining)
            yield index, trace, elapsed
            if alvo_sweeps is not None:
                if index >= alvo_sweeps:
                    break
            elif deadline is None or time.time() >= deadline:
                break

    # -- SA ---------------------------------------------------------------
    def measure_spectrum(
        self,
        config: MeasurementConfig,
        duration_sec: float | None = None,
        label: str | None = None,
        save: bool = False,
        progress: ProgressCallback | None = None,
        measurement_type: str = "SA",
        should_stop: Callable[[], bool] | None = None,
    ) -> SpectrumResult | None:
        """Analise de espectro com acumulacao (max-hold) por ``duration_sec``."""
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return None

        started = time.time()
        self.select_mode("SA")
        if not self.configure_sweep(config):
            return None

        max_hold: list[float] | None = None
        min_hold: list[float] | None = None
        sums: list[float] | None = None
        last: list[float] | None = None
        sweeps = 0

        for index, trace, _elapsed in self._iter_sweeps(
            config, duration_sec, progress, should_stop
        ):
            sweeps = index
            last = trace
            if max_hold is None:
                max_hold = list(trace)
                min_hold = list(trace)
                sums = list(trace)
            else:
                size = min(len(max_hold), len(trace))
                for i in range(size):
                    value = trace[i]
                    max_hold[i] = max(max_hold[i], value)
                    min_hold[i] = min(min_hold[i], value)
                    sums[i] += value

        if last is None:
            self.logger.error("Nenhuma varredura executada")
            return None

        num_points = len(last)
        mean = [value / sweeps for value in sums] if sums else list(last)
        requested = (
            0.0
            if config.sweeps
            else float(
                duration_sec if duration_sec is not None else config.duration_sec or 0.0
            )
        )

        result = SpectrumResult(
            frequencies=self._frequency_axis(config, num_points),
            power_dbm=list(last),
            rbw_hz=self.actual_rbw_hz or config.rbw_hz,
            detector_mode=str(config.detector_mode),
            timestamp=time.time(),
            max_hold_dbm=list(max_hold),
            min_hold_dbm=list(min_hold),
            mean_dbm=mean,
            sweep_count=sweeps,
            duration_sec=requested,
            acquisition_time_s=time.time() - started,
            label=label,
        )

        self.logger.info(
            "SA concluida: %d varredura(s) em %.2f s (duracao pedida %.1f s)",
            sweeps,
            result.acquisition_time_s,
            requested,
        )
        if save and label:
            self._save_spectrum(result, label, config, measurement_type)
        return result

    # -- Y-factor (ruido) --------------------------------------------------
    def _set_simulated_noise_source(
        self,
        state: bool,
        config: MeasurementConfig,
        noise: NoiseConfig,
    ) -> None:
        """No simulador, liga/desliga a fonte de ruido do modelo."""
        simulator = getattr(self.client, "simulator", None)
        setter = getattr(simulator, "set_noise_source", None)
        if not callable(setter):
            return
        try:
            setter(
                state,
                path_gain_db=noise.path_gain_db,
                rbw_hz=config.rbw_hz,
            )
        except TypeError:  # simulador antigo sem os argumentos novos
            setter(state)

    def _acquire_mean_trace(
        self,
        config: MeasurementConfig,
        duration_sec: float,
        progress: ProgressCallback | None,
        should_stop: Callable[[], bool] | None,
        elapsed_offset: float = 0.0,
    ) -> tuple[list[float], int]:
        """Media (em potencia linear) dos traces de uma fase do Y-factor."""

        def _report(index: int, elapsed: float, remaining: float) -> None:
            if progress:
                progress(index, elapsed + elapsed_offset, remaining)

        sums: list[float] | None = None
        sweeps = 0
        for index, trace, _elapsed in self._iter_sweeps(
            config, duration_sec, _report, should_stop
        ):
            sweeps = index
            if sums is None:
                sums = [dbm_to_watt(value) for value in trace]
            else:
                size = min(len(sums), len(trace))
                for i in range(size):
                    sums[i] += dbm_to_watt(trace[i])

        if sums is None:
            return [], 0
        return [watt_to_dbm(value / sweeps) for value in sums], sweeps

    def measure_yfactor(
        self,
        config: MeasurementConfig,
        duration_sec: float | None = None,
        label: str | None = None,
        save: bool = False,
        progress: ProgressCallback | None = None,
        should_stop: Callable[[], bool] | None = None,
        wait_for_cold: Callable[[], None] | None = None,
        on_phase: Callable[[str], None] | None = None,
    ) -> YFactorResult | None:
        """Medida de ruido por Y-factor (duas aquisicoes SA: quente e fria).

        1. fonte de ruido **ligada** -> potencia quente;
        2. ``wait_for_cold()`` (o operador desliga a fonte);
        3. fonte **desligada** -> potencia fria;
        4. ``Y = P_hot/P_cold`` e ``T_sys`` conforme :func:`yfactor_temperatures`.
        """
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return None

        janela = float(
            duration_sec if duration_sec is not None else config.duration_sec or 0.0
        )
        if config.sweeps:
            janela = 0.0  # Y-factor usa janela de tempo, nao varreduras
        noise = config.noise or NoiseConfig()

        started = time.time()
        self.select_mode("SA")
        if not self.configure_sweep(config):
            return None

        if on_phase:
            on_phase(f"{label or 'Y-factor'}: FONTE ON (quente)")
        self._set_simulated_noise_source(True, config, noise)
        hot, sweeps_hot = self._acquire_mean_trace(
            config, janela, progress, should_stop, 0.0
        )
        if not hot:
            self.logger.error("Y-factor: nenhuma varredura quente")
            return None

        decorrido = time.time() - started
        if wait_for_cold is not None:
            wait_for_cold()
        if on_phase:
            on_phase(f"{label or 'Y-factor'}: FONTE OFF (fria)")
        self._set_simulated_noise_source(False, config, noise)
        cold, sweeps_cold = self._acquire_mean_trace(
            config, janela, progress, should_stop, decorrido
        )
        if not cold:
            self.logger.error("Y-factor: nenhuma varredura fria")
            return None

        tamanho = min(len(hot), len(cold))
        hot, cold = hot[:tamanho], cold[:tamanho]
        # o T_sys depende de k*B: usa o RBW que o instrumento informa estar
        # usando (``configure_sweep`` le de volta), nao o pedido na config
        rbw = self.actual_rbw_hz or config.rbw_hz
        curvas = yfactor_temperatures(hot, cold, rbw, noise)

        result = YFactorResult(
            frequencies=self._frequency_axis(config, tamanho),
            hot_dbm=list(hot),
            cold_dbm=list(cold),
            y_factor=curvas["y_factor"],
            y_db=curvas["y_db"],
            excess_temp_k=curvas["excess_temp_k"],
            system_temp_k=curvas["system_temp_k"],
            noise_figure_db=curvas["noise_figure_db"],
            rbw_hz=rbw,
            t_cold_k=noise.t_cold_k,
            path_gain_db=noise.path_gain_db,
            t_hot_k=noise.hot_temp_k,
            detector_mode=str(config.detector_mode),
            timestamp=time.time(),
            sweep_count_hot=sweeps_hot,
            sweep_count_cold=sweeps_cold,
            duration_sec=2.0 * janela,
            acquisition_time_s=time.time() - started,
            label=label,
        )

        self.logger.info(
            "Y-factor concluido: T_sys mediana %.1f K | NF %.2f dB | "
            "%d+%d varreduras em %.1f s",
            result.median_system_temp_k,
            result.median_noise_figure_db,
            sweeps_hot,
            sweeps_cold,
            result.acquisition_time_s,
        )
        if save and label:
            self._save_yfactor(result, label, config)
        return result

    def _save_yfactor(
        self,
        result: YFactorResult,
        label: str,
        config: MeasurementConfig,
    ) -> None:
        try:
            try:
                from .data_storage import MeasurementDatabase
            except ImportError:
                from src.data_storage import MeasurementDatabase
            database = MeasurementDatabase(self.data_dir)
            database.save_yfactor_results(
                result,
                label=label,
                metadata={
                    "start_freq_hz": config.start_freq_hz,
                    "stop_freq_hz": config.stop_freq_hz,
                    "rbw_hz": config.rbw_hz,
                    "vbw_hz": config.vbw_hz,
                    "num_points": config.num_points,
                    "detector": str(config.detector_mode),
                    "t_cold_k": result.t_cold_k,
                    "t_hot_k": result.t_hot_k,
                    "path_gain_db": result.path_gain_db,
                    "median_system_temp_k": result.median_system_temp_k,
                    "median_noise_figure_db": result.median_noise_figure_db,
                    "sweep_count_hot": result.sweep_count_hot,
                    "sweep_count_cold": result.sweep_count_cold,
                    "duration_sec": result.duration_sec,
                    "acquisition_time_s": result.acquisition_time_s,
                },
            )
        except Exception as exc:  # pragma: no cover - I/O best effort
            self.logger.warning("Nao foi possivel salvar a medida '%s': %s", label, exc)

    def _save_spectrum(
        self,
        result: SpectrumResult,
        label: str,
        config: MeasurementConfig,
        measurement_type: str,
    ) -> None:
        try:
            try:
                from .data_storage import MeasurementDatabase
            except ImportError:
                from src.data_storage import MeasurementDatabase
            database = MeasurementDatabase(self.data_dir)
            database.save_spectrum_results(
                result,
                label=label,
                measurement_type=measurement_type,
                metadata={
                    "start_freq_hz": config.start_freq_hz,
                    "stop_freq_hz": config.stop_freq_hz,
                    "rbw_hz": config.rbw_hz,
                    "vbw_hz": config.vbw_hz,
                    "num_points": config.num_points,
                    "detector": str(config.detector_mode),
                    "duration_sec": result.duration_sec,
                    "sweep_count": result.sweep_count,
                    "acquisition_time_s": result.acquisition_time_s,
                },
            )
        except Exception as exc:  # pragma: no cover - I/O best effort
            self.logger.warning("Nao foi possivel salvar a medida '%s': %s", label, exc)

    # -- CAT (VSWR / return loss) -----------------------------------------
    @staticmethod
    def _trace_is_db(parameter: str | None, display_format: str | None = None) -> bool:
        """True quando o traco esta em dB (nao em VSWR).

        No modo NA o formato define as unidades: SWR -> VSWR, MLOG -> dB.
        """
        texto = f"{parameter or ''} {display_format or ''}".upper()
        if "SWR" in texto:  # cobre SWR e VSWR
            return False
        return any(chave in texto for chave in ("MLOG", "DB", "RL", "RETURN"))

    def measure_vswr_trace(
        self,
        config: MeasurementConfig,
        duration_sec: float | None = None,
        label: str | None = None,
        save: bool = False,
        progress: ProgressCallback | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> VSWRTraceResult | None:
        """VSWR ao longo da faixa; acumula o pior caso durante ``duration_sec``."""
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return None

        started = time.time()
        # Para cabos o modo adequado e' CAT (cable & antenna test):
        #   INST:SEL "CAT" -> CALC:PAR:DEF VSWR -> CALC:PAR:SEL
        # MeasurementConfig.vswr_mode permite pedir NA (ou AUTO) quando preciso.
        modo, parametro = self.configure_vswr_measurement(config.vswr_mode)
        if not parametro:
            self.logger.error(
                "Nao consegui configurar a medida de VSWR (modo pedido: %s)",
                config.vswr_mode,
            )
            return None
        if not self.configure_sweep(config):
            return None

        formato = self.measurement_format()
        em_db = self._trace_is_db(parametro, formato)
        self.logger.info(
            "VSWR: modo=%s (pedido %s) medida=%s formato=%s (%s)",
            modo,
            config.vswr_mode,
            self.measurement_parameter() or parametro,
            formato or "?",
            "dB" if em_db else "VSWR",
        )

        worst: list[float] | None = None
        last: list[float] | None = None
        sweeps = 0

        for index, trace, _elapsed in self._iter_sweeps(
            config, duration_sec, progress, should_stop
        ):
            sweeps = index
            last = trace
            if worst is None:
                worst = list(trace)
            else:
                size = min(len(worst), len(trace))
                for i in range(size):
                    # em dB (perda de retorno) o pior caso e' o menor valor;
                    # em VSWR e' o maior
                    if self._trace_is_db(parametro, formato):
                        worst[i] = min(worst[i], trace[i])
                    else:
                        worst[i] = max(worst[i], trace[i])

        if last is None:
            self.logger.error("Nenhuma varredura executada")
            return None

        frequencies = self._frequency_axis(config, len(worst))

        if em_db:
            return_loss = [-abs(value) for value in worst]
            vswr_values = [return_loss_to_vswr(value) for value in return_loss]
        else:
            vswr_values = list(worst)
            return_loss = [vswr_to_return_loss(value) for value in vswr_values]

        peak_index = max(range(len(vswr_values)), key=lambda i: vswr_values[i])
        requested = (
            0.0
            if config.sweeps
            else float(
                duration_sec if duration_sec is not None else config.duration_sec or 0.0
            )
        )

        result = VSWRTraceResult(
            frequencies=frequencies,
            vswr=vswr_values,
            return_loss_db=return_loss,
            timestamp=time.time(),
            max_vswr=vswr_values[peak_index],
            freq_at_max_vswr_hz=frequencies[peak_index],
            mean_vswr=sum(vswr_values) / len(vswr_values),
            min_return_loss_db=min(return_loss),
            sweep_count=sweeps,
            duration_sec=requested,
            acquisition_time_s=time.time() - started,
            label=label,
            instrument_mode=modo or "",
        )

        self.logger.info(
            "VSWR concluido (%s): pior %.3f em %.4f MHz (%d varredura(s), %.1f s)",
            result.instrument_mode or "?",
            result.max_vswr,
            result.freq_at_max_vswr_hz / 1e6,
            sweeps,
            result.acquisition_time_s,
        )
        if save and label:
            self._save_vswr_trace(result, label, config)
        return result

    def _save_vswr_trace(
        self, result: VSWRTraceResult, label: str, config: MeasurementConfig
    ) -> None:
        try:
            try:
                from .data_storage import MeasurementDatabase
            except ImportError:
                from src.data_storage import MeasurementDatabase
            database = MeasurementDatabase(self.data_dir)
            database.save_vswr_trace_results(
                result,
                label=label,
                metadata={
                    "start_freq_hz": config.start_freq_hz,
                    "stop_freq_hz": config.stop_freq_hz,
                    "rbw_hz": config.rbw_hz,
                    "num_points": config.num_points,
                    "duration_sec": result.duration_sec,
                    "sweep_count": result.sweep_count,
                    "max_vswr": result.max_vswr,
                    "freq_at_max_vswr_hz": result.freq_at_max_vswr_hz,
                    "instrument_mode": result.instrument_mode,
                },
            )
        except Exception as exc:  # pragma: no cover
            self.logger.warning("Nao foi possivel salvar VSWR '%s': %s", label, exc)

    def measure_vswr(
        self,
        freq_hz: float,
        config: MeasurementConfig | None = None,
        duration_sec: float | None = None,
    ) -> VSWRResult | None:
        """VSWR em uma frequencia (usa uma varredura estreita em volta dela)."""
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return None

        base = config or MeasurementConfig(start_freq_hz=freq_hz, stop_freq_hz=freq_hz)
        if base.span_hz <= 0:
            span = max(10.0 * base.rbw_hz, 1e6)
            points = max(base.num_points, 101)
            sweep = MeasurementConfig(
                start_freq_hz=freq_hz - span / 2.0,
                stop_freq_hz=freq_hz + span / 2.0,
                rbw_hz=base.rbw_hz,
                vbw_hz=base.vbw_hz,
                num_points=points,
                detector_mode=base.detector_mode,
                duration_sec=base.duration_sec,
                sweep_time_s=base.sweep_time_s,
            )
        else:
            sweep = base

        trace = self.measure_vswr_trace(sweep, duration_sec=duration_sec)
        if trace is None:
            return None

        index = min(
            range(len(trace.frequencies)),
            key=lambda i: abs(trace.frequencies[i] - freq_hz),
        )
        self.logger.info(
            "VSWR medido em %.4f MHz: %.3f", freq_hz / 1e6, trace.vswr[index]
        )
        return VSWRResult(
            frequency_hz=trace.frequencies[index],
            vswr=trace.vswr[index],
            return_loss_db=trace.return_loss_db[index],
            timestamp=trace.timestamp,
            span_max_vswr=trace.max_vswr,
        )

    # -- NA (S21) ----------------------------------------------------------
    def measure_s21(
        self, config: MeasurementConfig, duration_sec: float | None = None
    ) -> S21Result | None:
        """S21 (magnitude em dB) no centro da faixa configurada."""
        if not self.available:
            self.logger.error("Cliente SCPI nao conectado")
            return None

        self.select_mode("NA", strict=False)
        if not self.configure_na_measurement(("S21",), "MLOG"):
            self.logger.error("Nao consegui configurar a medida S21 no modo NA")
            return None
        if not self.configure_sweep(config):
            return None

        magnitudes: list[float] = []
        phases: list[float] = []
        sweeps = 0

        for index, trace, _elapsed in self._iter_sweeps(config, duration_sec, None):
            sweeps = index
            frequencies = self._frequency_axis(config, len(trace))
            center = min(
                range(len(trace)),
                key=lambda i: abs(frequencies[i] - config.center_freq_hz),
            )
            magnitudes.append(trace[center])

            # fase: so' existe com dados complexos (:CALC:DATA? SDATa)
            sdata = self._query_any([SCPICommandBuilder.get_s21_real_imag()])
            if sdata:
                valores = [float(v) for v in sdata.split(",") if v.strip()]
                if len(valores) >= 2 * len(trace):
                    real, imag = valores[2 * center], valores[2 * center + 1]
                    phases.append(math.degrees(math.atan2(imag, real)))

        return S21Result(
            frequency_hz=config.center_freq_hz,
            magnitude_db=sum(magnitudes) / len(magnitudes),
            phase_deg=(sum(phases) / len(phases)) if phases else 0.0,
            timestamp=time.time(),
            sweep_count=sweeps,
            duration_sec=float(
                duration_sec if duration_sec is not None else config.duration_sec or 0.0
            ),
        )
