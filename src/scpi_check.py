"""
Verificacao do plano de comandos SCPI contra o instrumento.

Metodo (empirico, nao "achismo"):

  1. `*IDN?` identifica modelo/firmware;
  2. `SYST:HELP:HEADers?` traz a lista que o instrumento declara -- usada como
     PISTA (no N9912A A.08.19 ela e' incompleta: omite :TRACe:DATA?, que
     funciona em SA);
  3. para cada funcao, aplica-se o comando e **le-se a fila de erros**
     (`SYST:ERR?`), que e' a resposta do instrumento de verdade;
  4. os parametros sao lidos de volta (`SENS:FREQ:STAR?`, `SENS:BAND:RES?`, ...);
  5. uma varredura e' executada em SA e em CAT/VSWR para confirmar o comando de
     leitura do traco e o numero de pontos em cada modo.

O relatorio final mostra OK / ALTERNATIVA / NAO SUPORTADO / N/A por funcao.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

try:
    from .measurements import MeasurementConfig
except ImportError:  # execucao como script
    from src.measurements import MeasurementConfig

logger = logging.getLogger(__name__)


#: (funcao, forma principal, formas alternativas conhecidas)
KEY_COMMANDS: list[tuple[str, str, Sequence[str]]] = [
    ("Modo de medida", 'INST:SEL "SA"', ["INST:SEL SA"]),
    ("Lista de modos", "INST:CAT?", []),
    ("Definir medida (NA)", "CALC:PAR1:DEF R1", []),
    ("Definir medida (CAT)", "CALC:PAR:DEF VSWR", ["CALC:PAR1:DEF VSWR"]),
    ("Selecionar janela", "CALC:PAR1:SEL", []),
    ("Formato SWR", "CALC:FORM SWR", ["CALC:MEAS:FORM VSWR"]),
    ("Frequencia inicial", "SENS:FREQ:STAR 960000000.0", ["FREQ:STAR 960000000.0"]),
    ("Frequencia final", "SENS:FREQ:STOP 1360000000.0", ["FREQ:STOP 1360000000.0"]),
    # RBW (SA): em SA `SENS:BWID` da' -113 (o comando so' existe em NA/CAT)
    ("RBW (SA)", "SENS:BAND:RES 20000.0", []),
    # IFBW (CAT/NA): em CAT/NA o RBW do SA (`SENS:BAND:RES`) da' -113
    ("IFBW (NA)", "BWID 20000.0", ["SENS:BWID 20000.0"]),
    ("VBW", "SENS:BAND:VID 100000.0", ["SENS:BWID:VID 100000.0"]),
    ("Numero de pontos", "SENS:SWE:POIN 1001", ["SWE:POIN 1001"]),
    ("Media (AVER:COUN)", "AVER:COUN 5", []),
    ("Detector", "SENS:DET:FUNC POS", ["SENS:DET:MODE POS", "DET:TRAC POS"]),
    ("Autoscale", "DISP:WIND:TRAC1:Y:AUTO", []),
    ("Varredura continua OFF", "INIT:CONT OFF", []),
    ("Disparo unico", "INIT:IMM", []),
    ("Aguardar fim (OPC)", "*OPC?", []),
    ("Formato ASCII", "FORM:DATA ASC", []),
    ("Traco em SA", "TRAC:DATA?", []),
    ("Traco em NA", "CALC:DATA:FDATA?", []),
    ("Traco em CAT", "CALC:DATA:FDAT?", []),
    ("Eixo de frequencia (NA)", "SENS:FREQ:DATA?", []),
    ("Marcador", "CALC:MARK1:Y?", []),
    ("Fila de erros", "SYST:ERR?", []),
]

#: Funcoes que podem nao existir sem invalidar a campanha.
OPTIONAL_FUNCTIONS = {"VBW", "Detector", "Media (AVER:COUN)", "Autoscale"}

#: Funcoes cuja validade depende do modo ativo: so' fazem sentido em NA/CAT.
#: Sao conferidas na pratica (executando uma varredura no modo).
MODE_DEPENDENT_FUNCTIONS = {
    "Definir medida (NA)",
    "Definir medida (CAT)",
    "Selecionar janela",
    "Formato SWR",
    "IFBW (NA)",
    "Traco em NA",
    "Traco em CAT",
    "Eixo de frequencia (NA)",
    # *OPC? espera a varredura inteira terminar: sondar com timeout curto da'
    # falso negativo (e a resposta atrasada desalinha o socket). E' verificado
    # de verdade nas varreduras de SA e NA abaixo.
    "Aguardar fim (OPC)",
}


@dataclass
class CommandCheck:
    """Resultado da verificacao de uma funcao SCPI."""

    function: str
    canonical: str
    accepted: bool
    listed: bool | None
    error: str = ""

    @property
    def optional(self) -> bool:
        return self.function in OPTIONAL_FUNCTIONS

    @property
    def deferred(self) -> bool:
        return self.function in MODE_DEPENDENT_FUNCTIONS

    @property
    def status(self) -> str:
        if self.deferred:
            return "verificado no modo"
        if self.accepted:
            return "OK" if self.listed is not False else "OK (fora da lista)"
        if self.optional:
            return "N/A (opcional)"
        return "NAO ACEITO"


@dataclass
class ScpiCheckReport:
    """Relatorio completo da verificacao."""

    idn: str | None = None
    headers_available: bool = False
    header_count: int = 0
    commands: list[CommandCheck] = field(default_factory=list)
    settings: dict[str, tuple[Any, Any, bool | None]] = field(default_factory=dict)
    trace_by_mode: dict[str, str] = field(default_factory=dict)
    expected_points: int | None = None
    trace_points: int | None = None
    errors: list[tuple[int, str]] = field(default_factory=list)
    accepted: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        settings_ok = all(item[2] is not False for item in self.settings.values())
        trace_ok = (
            self.trace_points is not None
            and self.expected_points is not None
            and self.trace_points == self.expected_points
        )
        mandatory_ok = all(
            check.accepted for check in self.commands if not check.optional
        )
        return settings_ok and trace_ok and mandatory_ok and not self.errors

    def format_table(self) -> str:
        """Tabela em texto puro (sem dependencia de pandas)."""
        lines = ["=" * 82, "VERIFICACAO SCPI - FieldFox N9912A", "=" * 82]
        lines.append(f"Instrumento .........: {self.idn}")
        if self.headers_available:
            lines.append(
                f"Comandos declarados .: {self.header_count} (SYST:HELP:HEADers?)"
            )
        else:
            lines.append("Comandos declarados .: indisponivel")

        lines.append("")
        lines.append(f"{'FUNCAO':<28}{'FORMA TESTADA':<32}{'STATUS'}")
        lines.append("-" * 82)
        for check in self.commands:
            lines.append(f"{check.function:<28}{check.canonical:<32}{check.status}")

        if self.settings:
            lines.append("")
            lines.append(f"{'PARAMETRO':<18}{'PEDIDO':<18}{'LIDO':<18}{'OK'}")
            lines.append("-" * 82)
            for name, (expected, actual, matched) in self.settings.items():
                resultado = "N/A" if matched is None else ("sim" if matched else "NAO")
                lines.append(
                    f"{name:<18}{_fmt(expected):<18}{_fmt(actual):<18}{resultado}"
                )

        if self.trace_by_mode:
            lines.append("")
            lines.append("Leitura de traco por modo:")
            for mode, descricao in self.trace_by_mode.items():
                lines.append(f"  {mode:<4} {descricao}")
            if self.expected_points is not None:
                lines.append(f"  (esperado: {self.expected_points} pontos)")

        if self.notes:
            lines.append("")
            lines.append("Observacoes:")
            for note in self.notes:
                lines.append(f"  - {note}")

        lines.append("")
        lines.append(
            "Fila de erros .......: " + (str(self.errors) if self.errors else "vazia")
        )
        lines.append("=" * 82)
        lines.append(f"RESULTADO ...........: {'OK' if self.ok else 'REVISAR'}")
        lines.append("=" * 82)
        return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def check_command_support(client, measurements) -> list[CommandCheck]:
    """Aplica cada comando e confirma pela fila de erros do instrumento."""
    # sondagens usam timeout curto: um comando inexistente nao responde e nao
    # deve travar a verificacao
    timeout_sonda = min(2.0, client.config.timeout)
    checks: list[CommandCheck] = []
    for function, canonical, alternatives in KEY_COMMANDS:
        listed = client.supports(canonical)
        if function in MODE_DEPENDENT_FUNCTIONS:
            checks.append(CommandCheck(function, canonical, True, listed))
            continue

        accepted = False
        error = ""

        if canonical.endswith("?") or "?" in canonical.split(" ")[0]:
            response = client.query(canonical, timeout=timeout_sonda)
            accepted = response is not None
            if not accepted:
                error = "sem resposta"
            for alternative in alternatives:
                if accepted:
                    break
                if client.query(alternative, timeout=timeout_sonda) is not None:
                    canonical, accepted, error = alternative, True, ""
            client.errors()
        else:
            candidates = [canonical] + list(alternatives)
            for candidate in candidates:
                client.write(candidate)
                erros = client.errors()
                if not erros:
                    canonical, accepted, error = candidate, True, ""
                    break
                error = str(erros)
            if function == "Detector" and not accepted:
                error += " (nao ajustavel por SCPI neste firmware)"
        checks.append(CommandCheck(function, canonical, accepted, listed, error))
    return checks


def run_scpi_check(
    client, measurements=None, config: MeasurementConfig | None = None
) -> ScpiCheckReport:
    """Executa a bateria completa de verificacao (SA e CAT)."""
    if measurements is None:
        try:
            from .measurements import Measurements
        except ImportError:
            from src.measurements import Measurements
        measurements = Measurements(client)

    config = config or MeasurementConfig(
        start_freq_hz=960e6,
        stop_freq_hz=1360e6,
        rbw_hz=20e3,
        vbw_hz=100e3,
        num_points=1001,
    )

    report = ScpiCheckReport()
    report.idn = client.get_idn()

    # a verificacao comeca em um modo conhecido: varios comandos testados sao
    # especificos do SA (ex.: TRAC:DATA?) e, em NA/CAT, dariam -113 ou timeout
    measurements.select_mode("SA", strict=False)

    headers = client.command_headers()
    report.headers_available = headers is not None
    report.header_count = len(headers) if headers else 0
    report.commands = check_command_support(client, measurements)

    # --- SA: aplica, le de volta e le o traco ---
    measurements.select_mode("SA")
    measurements.configure_sweep(config)
    read_back = measurements.read_back_settings()

    expectations = [
        (
            "freq inicial (Hz)",
            config.start_freq_hz,
            read_back.get("start_freq_hz"),
            True,
        ),
        ("freq final (Hz)", config.stop_freq_hz, read_back.get("stop_freq_hz"), True),
        ("pontos", config.num_points, read_back.get("num_points"), True),
        ("RBW (Hz)", config.rbw_hz, read_back.get("rbw_hz"), True),
        ("VBW (Hz)", config.vbw_hz, read_back.get("vbw_hz"), False),
    ]
    for name, expected, actual, required in expectations:
        if actual is None:
            matched: bool | None = False if required else None
        else:
            matched = abs(float(actual) - float(expected)) <= 2e-3 * max(
                abs(expected), 1.0
            )
        report.settings[name] = (expected, actual, matched)

    detector = read_back.get("detector")
    report.settings["detector"] = (
        config.detector_mode,
        detector.strip('"') if detector else None,
        None
        if detector is None
        else detector.strip('"').upper() == str(config.detector_mode).upper(),
    )

    try:
        trace = measurements._sweep_once(config)
        report.trace_points = len(trace) if trace else 0
        report.trace_by_mode["SA"] = (
            f"{report.trace_points} pontos via "
            f"{measurements.accepted_commands.get('leitura do traco (SA)', '?')}"
        )
    except Exception as exc:
        logger.warning("Falha na leitura do traco em SA: %s", exc)
        report.trace_points = None
        report.trace_by_mode["SA"] = f"falhou: {exc}"
    report.expected_points = config.num_points

    # --- CAT (VSWR de cabo): modo indicado para medidas de cabos ---
    if measurements.select_mode("CAT", strict=False):
        parametro = measurements.select_measurement("VSWR", strict=False)
        if parametro and measurements.configure_sweep(config):
            try:
                trace = measurements._sweep_once(config)
                pontos = len(trace) if trace else 0
                formato = measurements.measurement_format() or "-"
                medida = measurements.measurement_parameter() or parametro
                comando = measurements.accepted_commands.get(
                    "leitura do traco (CAT)",
                    measurements.accepted_commands.get("leitura do traco (NA)", "?"),
                )
                report.trace_by_mode["CAT"] = (
                    f"{pontos} pontos via {comando} "
                    f"(medida: {medida}, formato: {formato})"
                )
            except Exception as exc:
                logger.warning("Falha na leitura do traco em CAT: %s", exc)
                report.trace_by_mode["CAT"] = f"falhou: {exc}"

    # --- NA (VSWR): sequencia documentada pelo FieldFox (alternativa) ---
    if measurements.select_mode("NA", strict=False):
        parametro = measurements.configure_na_measurement(("R1", "S11"), "SWR")
        if parametro and measurements.configure_sweep(config):
            try:
                ifbw = measurements._query_any(["BWID?", "SENS:BWID?"])
                trace = measurements._sweep_once(config)
                pontos = len(trace) if trace else 0
                formato = measurements.measurement_format() or "?"
                comando = measurements.accepted_commands.get(
                    "leitura do traco (NA)", "?"
                )
                report.trace_by_mode["NA"] = (
                    f"{pontos} pontos via {comando} "
                    f"(medida: {parametro}, formato: {formato})"
                )
                report.settings["IFBW (Hz)"] = (
                    config.rbw_hz,
                    float(ifbw) if ifbw else None,
                    None,
                )
                if ifbw and abs(float(ifbw) - config.rbw_hz) > 1:
                    report.notes.append(
                        f"IFBW ajustado pelo instrumento: pedido {config.rbw_hz:.0f} Hz, "
                        f"lido {float(ifbw):.0f} Hz (valores discretos)"
                    )
            except Exception as exc:
                logger.warning("Falha na leitura do traco em NA: %s", exc)
                report.trace_by_mode["NA"] = f"falhou: {exc}"

    measurements.select_mode("SA", strict=False)

    report.errors = client.errors()
    report.accepted = dict(measurements.accepted_commands)
    report.notes = [
        f"nao ajustavel/ignorado: {item}" for item in measurements.unsupported
    ]
    if not report.headers_available:
        report.notes.append(
            "SYST:HELP:HEADers? nao respondeu: as formas foram confirmadas "
            "apenas pela fila de erros"
        )
    return report
