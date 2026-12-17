"""
Cliente SCPI e construtor de comandos para o Keysight FieldFox N9912A.

Referencia dos comandos usados (FieldFox SCPI Command Reference):

  Modo de medida ...... :INSTrument:SELect "SA" | "CAT" | "NA"
  Tipo de medida ...... :CALCulate:MEASure:FORMat <fmt>   (CAT: VSWR, RL, DTF | NA: S11, S21)
  Frequencia .......... :SENSe:FREQuency:STARt|STOP|CENTer|SPAN <Hz>
  Bandas .............. :SENSe:BANDwidth:RESolution|VIDeo <Hz>
  Pontos .............. :SENSe:SWEep:POINts <n>
  Tempo de varredura .. :SENSe:SWEep:TIME <s>  |  :SENSe:SWEep:TIME:AUTO ON|OFF
  Detector ............ :SENSe:DETector[:FUNCtion] POSitive|NEGative|SAMPle|AVERage|NORMal
  Aquisicao ........... :INITiate:CONTinuous ON|OFF  |  :INITiate[:IMMediate]  |  :ABORt
  Formato de dados .... :FORMat:DATA ASCii  |  :FORMat:BORDer NORMal
  Dados do traco ...... :TRACe:DATA? TRACE1
  Marcadores .......... :CALCulate:MARKer<n>:X <Hz> | :Y? | :FUNCtion:MAX

Correcoes em relacao a versao anterior:
  * "CONF:SA" / "CONF:VSWR" / "CONF:SPT" nao existem no FieldFox. O modo e
    escolhido com :INSTrument:SELect e o tipo de medida (VSWR, RL, S21) com
    :CALCulate:MEASure:FORMat.
  * O detector e :SENSe:DETector[:FUNCtion]; ":DET:MODE" nao e aceito. Como
    existem variacoes entre firmwares, o codigo tenta uma lista de formas
    equivalentes e memoriza a que o instrumento aceitou.
  * As leituras usavam client.write() (que devolve bool) no lugar de query().
  * O socket era lido com recv() puro (resposta truncada em traces grandes).
    Agora a leitura acumula ate o terminador '\\n'.
"""

import logging
import re
import socket
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

logger = logging.getLogger(__name__)

try:
    from .config import clean_host
except ImportError:  # execucao como script dentro de src/

    def clean_host(host: object) -> str:
        """Remove espacos e aspas residuais do host (ver ``src.config``)."""
        return str(host).strip().strip("\"'").strip()


DEFAULT_HOST = "192.168.10.150"
DEFAULT_PORT = 5025
TERMINATOR = "\n"


# ---------------------------------------------------------------------------
# Configuracao e transporte
# ---------------------------------------------------------------------------


@dataclass
class SCPIConfig:
    """Configuracao da conexao SCPI."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    timeout: float = 10.0
    buffer_size: int = 65536
    simulate: bool = False


class Transport(Protocol):
    """Interface minima de transporte (socket real ou instrumento simulado)."""

    def connect(self) -> None: ...
    def close(self) -> None: ...
    def send(self, data: str) -> None: ...
    def receive(self) -> str: ...
    def set_timeout(self, timeout: float) -> None: ...


class SocketTransport:
    """Transporte TCP/IP cru (porta 5025 do FieldFox)."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        timeout: float = 10.0,
        buffer_size: int = 65536,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.buffer_size = buffer_size
        self._socket: socket.socket | None = None
        self._buffer = ""

    def connect(self) -> None:
        # O host pode chegar com aspas do config.ini ('"192.168.10.150"'):
        # nesse caso o getaddrinfo falha com "Name or service not known".
        host = clean_host(self.host)
        if not host:
            raise ConnectionError("host SCPI vazio (verifique HOST no config.ini)")
        if host != self.host:
            logger.debug("Host normalizado: %r -> %r", self.host, host)
            self.host = host

        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.settimeout(self.timeout)
        try:
            self._socket.connect((self.host, self.port))
        except socket.gaierror as exc:
            self.close()
            raise ConnectionError(
                f"host invalido {self.host!r}: {exc} "
                "(confira HOST no config.ini: sem aspas e sem espacos)"
            ) from exc
        except OSError:
            self.close()
            raise
        self._buffer = ""

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None
        self._buffer = ""

    def set_timeout(self, timeout: float) -> None:
        self.timeout = timeout
        if self._socket is not None:
            self._socket.settimeout(timeout)

    def send(self, data: str) -> None:
        if self._socket is None:
            raise ConnectionError("socket nao conectado")
        self._socket.sendall(data.encode())

    def receive(self) -> str:
        """Le uma resposta completa: linha terminada em '\\n' ou bloco IEEE 488.2.

        O FieldFox devolve :SYSTem:HELP:HEADers? como bloco de tamanho
        definido ('#4' + 4 digitos de tamanho + dados). Sem consumir o bloco
        inteiro, as respostas seguintes saem dessincronizadas.
        """
        if self._socket is None:
            raise ConnectionError("socket nao conectado")
        self._fill_buffer()
        if self._buffer.startswith("#"):
            return self._read_block()
        while TERMINATOR not in self._buffer:
            self._fill_buffer()
        line, self._buffer = self._buffer.split(TERMINATOR, 1)
        return line.strip()

    def _fill_buffer(self) -> None:
        if self._socket is None:
            raise ConnectionError("socket nao conectado")
        chunk = self._socket.recv(self.buffer_size)
        if not chunk:
            raise ConnectionError("conexao encerrada pelo instrumento")
        self._buffer += chunk.decode(errors="replace")

    def _read_block(self) -> str:
        """Consome um bloco de dados IEEE 488.2: '#<n><bytes><dados>'."""
        while len(self._buffer) < 2:
            self._fill_buffer()
        digits = int(self._buffer[1]) if self._buffer[1].isdigit() else 0

        if digits == 0:  # bloco indefinido (#0): termina no terminador
            while TERMINATOR not in self._buffer[2:]:
                self._fill_buffer()
            data, _, rest = self._buffer[2:].partition(TERMINATOR)
            self._buffer = rest
            return data.strip()

        header_len = 2 + digits
        while len(self._buffer) < header_len:
            self._fill_buffer()
        size = int(self._buffer[2:header_len])
        total = header_len + size
        while len(self._buffer) < total:
            self._fill_buffer()

        data = self._buffer[header_len:total]
        rest = self._buffer[total:]
        if rest.startswith(TERMINATOR):
            rest = rest[1:]
        self._buffer = rest
        return data.strip()

    def discard_input(self) -> None:
        """Descarta bytes pendentes (usado apos uma consulta sem resposta).

        A janela de 0,2 s cobre respostas que chegam logo depois do timeout
        (ex.: o "1" de um *OPC? respondido ao fim de uma varredura).
        """
        self._buffer = ""
        if self._socket is None:
            return
        previous = self._socket.gettimeout()
        try:
            self._socket.settimeout(0.2)
            while True:
                if not self._socket.recv(self.buffer_size):
                    break
        except OSError:
            pass
        finally:
            self._socket.settimeout(previous)
        self._buffer = ""


def _simulated_transport() -> Transport:
    """Cria o transporte do FieldFox simulado (import tardio evita ciclo)."""
    try:
        from .fieldfox_sim import SimulatedTransport
    except ImportError:  # execucao como script dentro de src/
        from fieldfox_sim import SimulatedTransport
    return SimulatedTransport()


# ---------------------------------------------------------------------------
# Utilitarios SCPI
# ---------------------------------------------------------------------------


def parse_scpi_error(response: str | None) -> tuple[int, str]:
    """Converte '+0,"No error"' em (0, 'No error')."""
    if response is None:
        return (-1, "sem resposta do instrumento")
    parts = response.split(",", 1)
    try:
        code = int(float(parts[0].strip().replace("+", "")))
    except (TypeError, ValueError):
        return (-1, response.strip())
    message = parts[1].strip().strip('"') if len(parts) > 1 else ""
    return (code, message)


_ERROR_PATTERN = re.compile(r"^[+-]?\d+\s*,")


def looks_like_error(response: str) -> bool:
    """Resposta no formato SCPI de erro: '+<codigo>,"texto"'."""
    return bool(_ERROR_PATTERN.match(response.strip()))


def looks_like_number(response: str) -> bool:
    try:
        float(response.strip().split(",")[0])
        return True
    except (ValueError, IndexError):
        return False


def looks_like_number_list(response: str) -> bool:
    tokens = [t for t in response.replace("\n", ",").split(",") if t.strip()]
    if not tokens:
        return False
    try:
        for token in tokens:
            float(token)
        return True
    except ValueError:
        return False


def normalize_header(header: str) -> str:
    """Normaliza um cabecalho SCPI para a forma curta usada nas comparacoes.

    No SCPI a forma curta de cada mnemonico sao as LETRAS MAIUSCULAS da forma
    longa -- e' assim que o instrumento devolve :SYST:HELP:HEADers?:

      'SENSe:FREQuency:STARt'        -> 'SENS:FREQ:STAR'
      'CALCulate<ch>:MARKer<n>:Y?'   -> 'CALC:MARK:Y'
      'SENS:FREQ:STAR 2400000000.0'  -> 'SENS:FREQ:STAR'
      '[:SENSe{1:1}]:FREQuency:STOP' -> 'SENS:FREQ:STOP'
    """
    h = header.strip()
    is_ieee = h.startswith("*")
    h = re.sub(r"\{[^}]*\}", "", h)  # indices {1:1}, {1:6}
    h = re.sub(r"<[^>]*>", "", h)  # canais <ch>, <n>
    h = h.split(" ")[0]
    h = re.sub(r"/(qonly|nquery)/?$", "", h, flags=re.IGNORECASE)
    h = h.rstrip("?").lstrip(":")

    nodes = []
    for node in h.split(":"):
        if not node:
            continue
        short = "".join(ch for ch in node if ch.isupper())
        nodes.append(short or node.upper())
    result = ":".join(nodes)
    return f"*{result}" if is_ieee else result


_OPTIONAL_NODE = re.compile(r"\[[^\[\]]*\]")


def header_variants(header: str) -> list[str]:
    """Expande os nos opcionais '[...]' de um cabecalho SCPI.

    ':CALCulate{1:1}[:SELected]:DATA:FDATa' ->
        [':CALCulate:SELected:DATA:FDATa', ':CALCulate:DATA:FDATa']
    '[:SENSe]:FREQuency:STARt' ->
        [':SENSe:FREQuency:STARt', ':FREQuency:STARt']
    """
    text = re.sub(r"\{[^}]*\}", "", header.strip())
    variants = [text]
    while True:
        expanded: list[str] = []
        grew = False
        for variant in variants:
            match = _OPTIONAL_NODE.search(variant)
            if match is None:
                expanded.append(variant)
                continue
            grew = True
            inner = match.group(0)[1:-1]
            expanded.append(variant[: match.start()] + inner + variant[match.end() :])
            expanded.append(variant[: match.start()] + variant[match.end() :])
        variants = expanded
        if not grew:
            return variants


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------


class SCPIClient:
    """Comunicacao com o FieldFox (socket LAN ou instrumento simulado)."""

    def __init__(self, config: SCPIConfig, transport: Transport | None = None):
        self.config = config
        self.connected = False

        if transport is not None:
            self.transport: Transport = transport
        elif config.simulate:
            self.transport = _simulated_transport()
        else:
            self.transport = SocketTransport(
                config.host, config.port, config.timeout, config.buffer_size
            )

        self._headers: set[str] | None = None
        self.history: list[tuple[str, str | None]] = []

    # -- ciclo de vida -----------------------------------------------------
    def connect(self) -> bool:
        try:
            self.transport.connect()
            self.connected = True
            logger.info("Conectado a %s:%s", self.config.host, self.config.port)
            return True
        except OSError as exc:
            logger.error(
                "Falha na conexao com %s:%s -> %s",
                self.config.host,
                self.config.port,
                exc,
            )
            self.connected = False
            return False

    def disconnect(self) -> None:
        try:
            self.transport.close()
        finally:
            self.connected = False
            logger.info("Desconectado")

    close = disconnect

    def __enter__(self) -> "SCPIClient":
        self.connect()
        return self

    def __exit__(self, *exc_info) -> None:
        self.disconnect()

    # -- instrumento simulado ---------------------------------------------
    @property
    def simulator(self) -> Any:
        """Instrumento simulado (None quando conectado a hardware real)."""
        return getattr(self.transport, "instrument", None)

    @property
    def is_simulated(self) -> bool:
        return self.simulator is not None

    # -- entrada/saida -----------------------------------------------------
    def set_timeout(self, timeout: float) -> None:
        self.config.timeout = timeout
        try:
            self.transport.set_timeout(timeout)
        except AttributeError:
            pass

    def write(self, command: str) -> bool:
        """Envia um comando (sem resposta esperada)."""
        if not self.connected:
            logger.error("Nao conectado ao instrumento")
            return False

        payload = command.strip()
        try:
            self.transport.send(payload + TERMINATOR)
            logger.debug("-> %s", payload)
            self.history.append((payload, None))
            return True
        except OSError as exc:
            logger.error("Falha no envio de %r: %s", payload, exc)
            self.connected = False
            return False

    def read(self) -> str | None:
        """Le uma resposta do instrumento."""
        if not self.connected:
            logger.error("Nao conectado ao instrumento")
            return None
        try:
            response = self.transport.receive()
            logger.debug("<- %s", response)
            if self.history:
                cmd, _ = self.history[-1]
                self.history[-1] = (cmd, response)
            return response
        except OSError as exc:
            # timeout em uma sondagem e' normal (comando nao implementado no
            # modo atual): o chamador decide o que fazer com o None
            logger.debug("Falha na leitura: %s", exc)
            return None

    def query(
        self,
        command: str,
        timeout: float | None = None,
        delay: float = 0.0,
        resync: bool = True,
    ) -> str | None:
        """Envia uma consulta e devolve a resposta (ou None).

        Uma consulta invalida nao gera resposta: sem ressincronizar, todas as
        leituras seguintes ficariam defasadas em uma resposta.
        """
        previous = self.config.timeout
        if timeout is not None:
            self.set_timeout(timeout)
        try:
            if not self.write(command):
                return None
            if delay:
                time.sleep(delay)
            response = self.read()
            if response is None and resync:
                self.resync()
            return response
        finally:
            if timeout is not None:
                self.set_timeout(previous)

    def resync(self) -> None:
        """Descarta dados pendentes no transporte (auto-cura apos timeout)."""
        discard = getattr(self.transport, "discard_input", None)
        if callable(discard):
            try:
                discard()
            except OSError:  # pragma: no cover
                pass

    def query_validated(
        self,
        command: str,
        validator: "Callable[[str], bool]",
        attempts: int = 3,
        timeout: float | None = None,
    ) -> str | None:
        """Consulta que confere o formato da resposta e se ressincroniza.

        Uma consulta invalida (ou uma resposta atrasada de um comando
        anterior) faria todas as leituras seguintes sairem defasadas; por
        isso a resposta e' validada e, se nao servir, o socket e' drenado e a
        consulta e' repetida.
        """
        for attempt in range(1, attempts + 1):
            response = self.query(command, timeout=timeout)
            if response is not None and validator(response):
                return response
            logger.warning(
                "Resposta inesperada para %r (tentativa %d/%d): %r",
                command,
                attempt,
                attempts,
                response,
            )
            self.resync()
        return None

    def query_float(self, command: str, timeout: float | None = None) -> float | None:
        response = self.query_validated(command, looks_like_number, timeout=timeout)
        if response is None:
            return None
        return float(response.split(",")[0])

    def query_float_list(
        self, command: str, timeout: float | None = None, attempts: int = 3
    ) -> list[float] | None:
        response = self.query_validated(
            command, looks_like_number_list, attempts=attempts, timeout=timeout
        )
        if response is None:
            return None
        return [
            float(token)
            for token in response.replace("\n", ",").split(",")
            if token.strip()
        ]

    # -- sincronismo e erros ----------------------------------------------
    def wait_opc(self, timeout: float | None = None) -> bool:
        """Aguarda a conclusao da operacao pendente (*OPC?)."""
        response = self.query_validated(
            "*OPC?", lambda r: r.strip()[:1] in "01", timeout=timeout
        )
        return response is not None and response.strip().startswith("1")

    def query_error(self) -> tuple[int, str]:
        """Le (e remove) o primeiro erro da fila (:SYST:ERR?)."""
        return parse_scpi_error(self.query_validated("SYST:ERR?", looks_like_error))

    def errors(self, max_errors: int = 32) -> list[tuple[int, str]]:
        """Drena a fila de erros do instrumento.

        Atencao: os codigos de erro SCPI sao NEGATIVOS (-113, -222, ...), por
        isso "codigo < 0" nao significa falha de leitura. So' a ausencia de
        resposta (None) interrompe a drenagem.
        """
        found: list[tuple[int, str]] = []
        for _ in range(max_errors):
            response = self.query_validated("SYST:ERR?", looks_like_error)
            if response is None:
                logger.error("Fila de erros ilegivel (sem resposta)")
                break
            code, message = parse_scpi_error(response)
            if code == 0:
                break
            found.append((code, message))
        return found

    def raise_on_error(self, context: str = "") -> None:
        errors = self.errors()
        if errors:
            detail = "; ".join(f"{code}: {msg}" for code, msg in errors)
            raise RuntimeError(
                f"Erro SCPI{' (' + context + ')' if context else ''}: {detail}"
            )

    # -- identificacao e capacidades --------------------------------------
    def get_idn(self) -> str | None:
        return self.query("*IDN?")

    def reset(self) -> bool:
        return self.write("*RST")

    def clear_status(self) -> bool:
        return self.write("*CLS")

    def command_headers(self) -> set[str] | None:
        """Lista de comandos suportados (:SYST:HELP:HEADers?).

        O FieldFox responde com um bloco IEEE 488.2 de varias linhas; cada
        linha pode trazer nos opcionais ('[:SELected]'), indices ('{1:6}') e
        marcadores '/qonly/' (somente consulta) ou '/nquery/' (sem consulta).
        Todas as variantes de um cabecalho entram no conjunto.

        Retorna None quando o instrumento nao implementa a consulta.
        """
        if self._headers is not None:
            return self._headers
        response = self.query("SYST:HELP:HEAD?", timeout=max(self.config.timeout, 15.0))
        if not response:
            return None
        headers: set[str] = set()
        for token in response.replace(";", "\n").split("\n"):
            token = token.strip()
            if not token or token.startswith("#"):
                continue
            for variant in header_variants(token):
                normalized = normalize_header(variant)
                if normalized:
                    headers.add(normalized)
        if not headers:
            return None
        self._headers = headers
        return headers

    def supports(self, command: str) -> bool | None:
        """True/False se o comando esta na lista suportada (None = desconhecido)."""
        headers = self.command_headers()
        if headers is None:
            return None
        return normalize_header(command) in headers

    def resolve(self, candidates: Sequence[str]) -> str:
        """Escolhe a primeira forma suportada pelo instrumento."""
        headers = self.command_headers()
        if headers is None:
            return candidates[0]
        for candidate in candidates:
            if normalize_header(candidate) in headers:
                return candidate
        return candidates[0]


# ---------------------------------------------------------------------------
# Construtor de comandos
# ---------------------------------------------------------------------------


class FieldFoxMode:
    """Modos de medida do FieldFox."""

    SA = "SA"  # Spectrum Analyzer
    CAT = "CAT"  # Cable & Antenna Test -> VSWR, Return Loss, DTF
    NA = "NA"  # Network Analyzer  -> S11, S21
    RTSA = "RTSA"  # Real-Time Spectrum Analyzer
    VVM = "VVM"  # Vector Voltmeter


#: Apelidos usados pela API antiga -> modo real do instrumento.
MODE_ALIASES: dict[str, str] = {
    "SA": FieldFoxMode.SA,
    "SPECTRUM": FieldFoxMode.SA,
    "VSWR": FieldFoxMode.CAT,
    "RL": FieldFoxMode.CAT,
    "CAT": FieldFoxMode.CAT,
    "S21": FieldFoxMode.NA,
    "S11": FieldFoxMode.NA,
    "SPT": FieldFoxMode.NA,
    "NA": FieldFoxMode.NA,
}

_ON_OFF = {True: "ON", False: "OFF"}


class SCPICommandBuilder:
    """Constroi os comandos SCPI do FieldFox."""

    # compatibilidade com a API anterior
    SA = FieldFoxMode.SA
    VSWR = "VSWR"
    S_PARAMS = "S21"

    # -- modo / tipo de medida -------------------------------------------
    @staticmethod
    def set_measurement_mode(mode: str) -> str:
        """Seleciona o modo (SA|CAT|NA). Aceita apelidos como VSWR/S21."""
        resolved = MODE_ALIASES.get(mode.strip().upper(), mode.strip().upper())
        return f'INST:SEL "{resolved}"'

    @staticmethod
    def get_measurement_mode() -> str:
        return "INST:SEL?"

    @staticmethod
    def set_measurement_format(fmt: str) -> str:
        """Formato de exibicao da medida (NA/CAT): CALCulate:FORMat.

        Valores usuais: SWR (VSWR), MLOG (dB), MLIN, PHAS, GDEL, RLC.
        """
        return f"CALC:FORM {fmt.strip().upper()}"

    @staticmethod
    def measurement_format_query() -> str:
        return "CALC:FORM?"

    # -- tipo de medida no modo CAT ---------------------------------------
    # Firmwares que implementam :CALCulate:MEASure:TYPE (lista do fabricante):
    #   RL   return loss (padrao)      VSWR  relacao de onda estacionaria
    #   LOSS 1-port cable loss         ILOS  2-port insertion loss
    #   DTFL DTF (return loss)         DTFV  DTF (VSWR)
    #   TDR  time domain reflectometry
    # No N9912A A.08.19 o cabecalho CALC:MEAS nao existe (SYST:HELP:HEADers?
    # devolve 0 ocorrencias): a selecao e' feita por CALC:PAR:DEF VSWR|CLOS.
    CAT_MEASUREMENT_TYPES = ("RL", "VSWR", "LOSS", "ILOS", "DTFL", "DTFV", "TDR")

    @staticmethod
    def measurement_type(name: str) -> str:
        """:CALCulate:MEASure:TYPE <RL|VSWR|LOSS|ILOS|DTFL|DTFV|TDR>."""
        return f"CALC:MEAS:TYPE {name.strip().upper()}"

    @staticmethod
    def measurement_type_query() -> str:
        return "CALC:MEAS:TYPE?"

    # -- parametro de medida (modo NA, conforme guia do FieldFox) ---------
    # Sequencia documentada:
    #   INST:SEL "NA";*OPC?
    #   CALC:PAR4:DEF R1        definir medida (R1 = reflexao 1 porta)
    #   CALC:PAR4:SEL           selecionar a janela/parametro
    #   CALC:FORMat SWR         formato SWR (VSWR)
    @staticmethod
    def define_parameter(index: int, name: str) -> str:
        """:CALCulate<n>:PARameter<m>:DEFine <medida> (ex.: R1, S11, S21)."""
        return f"CALC:PAR{int(index)}:DEF {name.strip().upper()}"

    @staticmethod
    def select_parameter(index: int) -> str:
        """:CALCulate<n>:PARameter<m>:SELect (seleciona a janela)."""
        return f"CALC:PAR{int(index)}:SEL"

    @staticmethod
    def parameter_query(index: int = 1) -> str:
        return f"CALC:PAR{int(index)}:DEF?"

    # -- frequencia -------------------------------------------------------
    @staticmethod
    def set_frequency_start(freq_hz: float) -> str:
        return f"SENS:FREQ:STAR {freq_hz}"

    @staticmethod
    def set_frequency_stop(freq_hz: float) -> str:
        return f"SENS:FREQ:STOP {freq_hz}"

    @staticmethod
    def set_frequency_center(freq_hz: float) -> str:
        return f"SENS:FREQ:CENT {freq_hz}"

    @staticmethod
    def set_frequency_span(freq_hz: float) -> str:
        return f"SENS:FREQ:SPAN {freq_hz}"

    # -- bandas -----------------------------------------------------------
    @staticmethod
    def set_rbw(rbw_hz: float) -> str:
        return f"SENS:BAND:RES {rbw_hz}"

    @staticmethod
    def rbw_candidates(rbw_hz: float) -> list[str]:
        """RBW do modo SA: **so'** :SENSe:BANDwidth:RESolution existe.

        Medido no A.08.19: em SA, ``BWID`` e ``SENS:BWID`` dao
        ``-113 Undefined header`` (mesmo com ``SENS:BWID`` na lista de
        ``SYST:HELP:HEADers?``); ``SENS:BAND:RES`` funciona.
        """
        return [f"SENS:BAND:RES {rbw_hz}"]

    @staticmethod
    def rbw_queries() -> list[str]:
        """Leitura do RBW em SA (``SENS:BWID?`` -> -113 nesse modo)."""
        return ["SENS:BAND:RES?"]

    @staticmethod
    def set_ifbw(hz: float) -> str:
        """IFBW (largura de banda do filtro IF) no modo NA: BWID <hz>."""
        return f"BWID {hz}"

    @staticmethod
    def ifbw_candidates(hz: float) -> list[str]:
        """IFBW de CAT/NA: ``BWID`` (ou ``SENS:BWID``); ``SENS:BAND:RES`` -> -113."""
        return [f"BWID {hz}", f"SENS:BWID {hz}"]

    @staticmethod
    def ifbw_queries() -> list[str]:
        """Leitura do IFBW em CAT/NA (``SENS:BAND:RES?`` -> -113 nesses modos)."""
        return ["BWID?", "SENS:BWID?"]

    @staticmethod
    def set_vbw(vbw_hz: float) -> str:
        return f"SENS:BAND:VID {vbw_hz}"

    @staticmethod
    def vbw_candidates(vbw_hz: float) -> list[str]:
        """VBW: nao existe comando SCPI no N9912A A.08.19 (opcional)."""
        return [f"SENS:BAND:VID {vbw_hz}"]

    @staticmethod
    def vbw_queries() -> list[str]:
        return ["SENS:BAND:VID?"]

    @staticmethod
    def set_rbw_auto(state: bool) -> str:
        return f"SENS:BAND:RES:AUTO {_ON_OFF[bool(state)]}"

    @staticmethod
    def set_vbw_auto(state: bool) -> str:
        return f"SENS:BAND:VID:AUTO {_ON_OFF[bool(state)]}"

    # -- varredura --------------------------------------------------------
    @staticmethod
    def set_number_of_points(num_points: int) -> str:
        return f"SENS:SWE:POIN {int(num_points)}"

    @staticmethod
    def set_sweep_time(seconds: float) -> str:
        return f"SENS:SWE:TIME {float(seconds)}"

    @staticmethod
    def set_sweep_time_auto(state: bool) -> str:
        return f"SENS:SWE:TIME:AUTO {_ON_OFF[bool(state)]}"

    # -- media de varreduras (modo NA) -----------------------------------
    @staticmethod
    def set_average_count(count: int) -> str:
        """AVERage:COUNt (numero de varreduras na media)."""
        return f"AVER:COUN {int(count)}"

    @staticmethod
    def average_count_query() -> str:
        return "AVER:COUN?"

    @staticmethod
    def clear_average() -> str:
        return "AVER:CLE"

    # -- display ----------------------------------------------------------
    @staticmethod
    def autoscale(window: int = 1) -> str:
        """:DISPlay:WINDow<n>:TRACe<m>:Y[:SCALe]:AUTO."""
        return f"DISP:WIND:TRAC{int(window)}:Y:AUTO"

    @staticmethod
    def sweep_time_queries() -> list[str]:
        return ["SENS:SWE:TIME?"]

    @staticmethod
    def measurement_time_queries() -> list[str]:
        """Tempo real de uma varredura (:SENSe:SWEep:MTIMe?)."""
        return ["SENS:SWE:MTIM?"]

    @staticmethod
    def points_queries() -> list[str]:
        return ["SENS:SWE:POIN?"]

    # -- eixo de frequencia -----------------------------------------------
    @staticmethod
    def frequency_data_query() -> str:
        """Eixo de frequencia da varredura (:SENSe:FREQuency:DATA?, CAT/NA)."""
        return "SENS:FREQ:DATA?"

    # -- detector ---------------------------------------------------------
    @staticmethod
    def set_detector_mode(mode: str) -> str:
        """Forma canonica do detector no FieldFox."""
        return f"SENS:DET:FUNC {mode}"

    @staticmethod
    def detector_candidates(mode: str) -> list[str]:
        """Formas equivalentes testadas em ordem (variam entre firmwares)."""
        return [
            f"SENS:DET:FUNC {mode}",
            f"SENS:DET:MODE {mode}",
            f"DET:TRAC {mode}",
        ]

    # -- dados ------------------------------------------------------------
    @staticmethod
    def set_data_format_ascii() -> str:
        return "FORM:DATA ASC"

    @staticmethod
    def set_byte_order_normal() -> str:
        return "FORM:BORD NORM"

    @staticmethod
    def trace_data_candidates(mode: str | None = None) -> list[str]:
        """Formas de leitura do traco, na ordem que cada modo aceita.

        Verificado no N9912A (A.08.19):

          SA       -> ``TRACe:DATA?``                              (ok)
          NA / CAT -> ``CALCulate:DATA:FDATa?``                    (ok)

        Formas que NAO podem ser tentadas em NA/CAT (geram erro na fila):
          ``TRAC:DATA?``            -> -109 Missing parameter
          ``TRACE:DATA?``           -> -109 Missing parameter
          ``TRAC:DATA? TRACE1``     -> -224 TRACE1 is not a valid choice
          ``CALC:DATA? FDATA``      -> -113 Undefined header
        """
        if mode and mode.upper() in ("CAT", "NA"):
            return ["CALC:DATA:FDATA?", "CALC:DATA:FDAT?"]
        return ["TRAC:DATA?", "TRACE:DATA?", "CALC:DATA:FDATA?"]

    @staticmethod
    def measurement_parameter(name: str) -> str:
        """Tipo de medida em CAT/NA (:CALCulate:PARameter:DEFine)."""
        return f"CALC:PAR:DEF {name}"

    @staticmethod
    def measurement_parameter_query() -> str:
        return "CALC:PAR:DEF?"

    @staticmethod
    def get_trace_data() -> str:
        return "TRAC:DATA? TRACE1"

    # -- aquisicao --------------------------------------------------------
    @staticmethod
    def set_continuous(state: bool) -> str:
        return f"INIT:CONT {_ON_OFF[bool(state)]}"

    @staticmethod
    def hold_opc() -> str:
        """HOLD sincronizado, como no exemplo do fabricante:
        ``INIT:CONT OFF;*OPC?`` (resposta '1' quando concluido)."""
        return "INIT:CONT OFF;*OPC?"

    @staticmethod
    def single_sweep_opc() -> str:
        """Disparo unico sincronizado: ``INIT:IMM;*OPC?`` (resposta '1')."""
        return "INIT:IMM;*OPC?"

    @staticmethod
    def preset() -> str:
        """Preset do instrumento (exemplo do fabricante: SYST:PRES;*OPC?)."""
        return "SYST:PRES;*OPC?"

    @staticmethod
    def trigger_single_sweep() -> str:
        return "INIT:IMM"

    @staticmethod
    def abort_sweep() -> str:
        return "ABOR"

    @staticmethod
    def wait_for_sweep() -> str:
        return "*OPC?"

    # -- marcadores -------------------------------------------------------
    @staticmethod
    def set_marker_x(index: int, freq_hz: float) -> str:
        return f"CALC:MARK{int(index)}:X {freq_hz}"

    @staticmethod
    def marker_on(index: int = 1) -> str:
        """Liga o marcador (nem todo firmware aceita; Y? funciona sem isso)."""
        return f"CALC:MARK{int(index)}:STAT ON"

    @staticmethod
    def get_marker_y(index: int) -> str:
        return f"CALC:MARK{int(index)}:Y?"

    @staticmethod
    def marker_peak_search(index: int) -> str:
        return f"CALC:MARK{int(index)}:FUNC:MAX"

    @staticmethod
    def get_marker_x(index: int) -> str:
        return f"CALC:MARK{int(index)}:X?"

    # -- compatibilidade com a API anterior -------------------------------
    @staticmethod
    def get_vswr() -> str:
        """VSWR no marcador 1 (modo CAT)."""
        return "CALC:MARK1:Y?"

    @staticmethod
    def get_s21_real_imag() -> str:
        """Dados complexos da medida S21 (modo NA): real,imag por ponto."""
        return "CALC:DATA? SDATA"


#: Nome novo (mais explicito) para o mesmo construtor.
FieldFoxCommands = SCPICommandBuilder
