"""
FieldFox N9912A simulado (sem hardware).

Objetivo: permitir executar e validar todo o fluxo de medidas (notebook,
testes unitarios, verificacao de comandos SCPI) sem o instrumento na LAN.

O simulador:
  * mantem o estado dos comandos (modo, faixa, bandas, pontos, detector);
  * responde as consultas de leitura como o equipamento;
  * publica em :SYST:HELP:HEAD? apenas os comandos canonicos (por isso as
    formas alternativas testadas pelo driver sao descartadas por resolve());
  * enfileira erros em :SYST:ERR? para comandos desconhecidos ou valores fora
    de faixa -- exatamente o que se usa para verificar o plano SCPI;
  * gera traces sinteticos (piso de ruido + resposta do DUT) e permite trocar
    o "dispositivo sob teste" entre medidas via set_device().
"""

import math
import random
import time
from collections import deque
from typing import Any

#: Faixa do N9912A (SA/CAT). Usada para validar as frequencias.
MIN_FREQ_HZ = 100e3
MAX_FREQ_HZ = 4e9

#: Comandos que o instrumento simulado "implementa", na forma longa e com os
#: marcadores usados pelo N9912A (A.08.19) em :SYSTem:HELP:HEADers?.
#: Nota: a lista do equipamento real e' incompleta -- nao cita, por exemplo,
#: :TRACe:DATA? (que funciona em SA) nem :SENSe:BANDwidth (que funciona em
#: todos os modos). O simulador reproduz essa lacuna de proposito.
SUPPORTED_HEADERS: list[str] = [
    "*IDN?/qonly/",
    "*RST/nquery/",
    "*CLS/nquery/",
    "*OPC",
    "*ESR?/qonly/",
    "SYSTem:ERRor[:NEXT]?/qonly/",
    "SYSTem:HELP:HEADers?/qonly/",
    "INSTrument[:SELect]",
    "INSTrument:CATalog?/qonly/",
    "CALCulate{1:1}:PARameter{1:2}:DEFine",
    "CALCulate{1:1}:PARameter{1:2}:SELect/nquery/",
    "CALCulate{1:1}:MEASure:TYPE",
    "CALCulate{1:1}:FORMat",
    "CALCulate{1:1}[:SELected]:DATA:FDATa",
    "CALCulate{1:1}[:SELected]:DATA:FMEMory?/qonly/",
    "CALCulate{1:1}[:SELected]:MARKer{1:6}:X",
    "CALCulate{1:1}[:SELected]:MARKer{1:6}:Y?/qonly/",
    "CALCulate{1:1}[:SELected]:MARKer{1:6}:FUNCtion:MAXimum/nquery/",
    "FORMat:BORDer",
    "FORMat[:DATA]",
    "[:SENSe]:AVERage:COUNt",
    "[:SENSe]:FREQuency:CENTer",
    "[:SENSe]:FREQuency:DATA?/qonly/",
    "[:SENSe]:FREQuency:SPAN",
    "[:SENSe]:FREQuency:STARt",
    "[:SENSe]:FREQuency:STOP",
    "[:SENSe]:SWEep:MTIMe?/qonly/",
    "[:SENSe]:SWEep:POINts",
    "[:SENSe]:SWEep:TIME",
    "INITiate:CONTinuous",
    "INITiate[:IMMediate]/nquery/",
]


#: Dispositivo padrao: filtro passa-banda 960-1360 MHz com 3 dB de perda.
DEFAULT_DEVICE: dict[str, Any] = {
    "kind": "bandpass",
    "f0": 1160e6,
    "bw": 400e6,
    "il_db": 3.0,
    "ripple_db": 0.6,
    "reject_db": 45.0,
    "floor_dbm": -96.0,
    "tones": [
        (1.0e9, 22.0, 6e6),
        (1.21e9, 12.0, 4e6),
        (1.33e9, 8.0, 3e6),
    ],
    "vswr_nom": 1.18,
    "ripple": 0.08,
    "faults": [(1.05e9, 0.45, 8e6)],
}


class SimulatedInstrument:
    """Modelo simplificado do FieldFox N9912A."""

    def __init__(self, seed: int = 7, sweep_latency: float = 0.05):
        usec = int(time.time() * 1e6) % 1_000_000
        self.random = random.Random(seed + usec)

        self.mode = "SA"
        self.meas_format = "VSWR"
        self.display_format = "SWR"
        self.average_count = 1
        self.start_hz = 960e6
        self.stop_hz = 1360e6
        self.rbw_hz = 20e3
        self.vbw_hz = 100e3
        self.points = 1001
        self.detector = "POS"
        self.sweep_time_s: float | None = None
        self.continuous = False
        self.data_format = "ASC"
        self.data_byte_order = "NORM"

        self.marker_x: dict[int, float] = {}
        self.errors: deque[tuple[int, str]] = deque(maxlen=32)

        self.device: dict[str, Any] = dict(DEFAULT_DEVICE)
        self.sweep_latency = sweep_latency
        self.sweep_count = 0
        #: fonte de ruido do laboratorio (medidas de Y-factor)
        self.noise_source_on = False
        self.noise_temp_k = 9000.0
        self.noise_path_gain_db: float | None = 31.5
        self.noise_rbw_hz: float | None = None
        #: temperatura fisica das cargas/ambiente (K)
        self.ambient_temp_k = 290.0
        #: True depois do primeiro ``set_noise_source``: liga o modelo termico
        #: coerente (frio = ambiente + ruido do DUT); ``set_device`` desliga
        self.noise_model_active = False
        self._trace: list[float] = []
        self._trace_dirty = True

    # -- fonte de ruido ----------------------------------------------------
    def set_noise_source(
        self,
        state: bool,
        path_gain_db: float | None = None,
        rbw_hz: float | None = None,
    ) -> None:
        """Liga/desliga a fonte de ruido do modelo (fase quente/fria)."""
        self.noise_source_on = bool(state)
        self.noise_model_active = True
        if path_gain_db is not None:
            self.noise_path_gain_db = float(path_gain_db)
        if rbw_hz is not None:
            self.noise_rbw_hz = float(rbw_hz)
        self._trace_dirty = True

    def _noise_power_w(self) -> float:
        """Potencia de ruido entregue ao analisador (W), quando ligada."""
        if not self.noise_source_on or self.noise_path_gain_db is None:
            return 0.0
        ganho = 10.0 ** (float(self.noise_path_gain_db) / 10.0)
        rbw = float(self.noise_rbw_hz or self.rbw_hz or 1e6)
        return 1.380649e-23 * rbw * ganho * float(self.noise_temp_k)

    def _thermal_noise_power_w(self, freq_hz: float) -> float:
        """Ruido termico no analisador, coerente com o Y-factor.

        Temperatura total na entrada do analisador::

            T = T_ambiente + T_dut + (T_fonte se ligada)
            T_dut = T_ambiente * (F_dut - 1),  F_dut = 10**(IL(f)/10)

        Isso torna a fase fria **fisicamente** igual a ``k*B*G*(T_amb+T_dut)``
        e a quente acrescenta ``k*B*G*T_fonte``; assim ``T_sys`` recuperado
        pelo Y-factor bate com a perda de insercao do DUT.
        """
        if not self.noise_model_active or self.noise_path_gain_db is None:
            return 0.0
        ganho = 10.0 ** (float(self.noise_path_gain_db) / 10.0)
        rbw = float(self.noise_rbw_hz or self.rbw_hz or 1e6)
        f_dut = 10.0 ** (self._shape_db(freq_hz) / 10.0)
        t_dut = self.ambient_temp_k * max(f_dut - 1.0, 0.0)
        temperatura = self.ambient_temp_k + t_dut
        if self.noise_source_on:
            temperatura += float(self.noise_temp_k)
        return 1.380649e-23 * rbw * ganho * temperatura

    # -- DUT ---------------------------------------------------------------
    def set_device(self, device: dict[str, Any] | None) -> None:
        """Troca o perfil do dispositivo sob teste (filtro, cabo, BOX...)."""
        if device is None:
            device = DEFAULT_DEVICE
        merged = dict(DEFAULT_DEVICE)
        merged.update(device)
        self.device = merged
        # nova etapa da campanha: volta ao ruido de fundo nominal
        self.noise_model_active = False
        self.noise_source_on = False
        self._trace_dirty = True

    # -- estado ------------------------------------------------------------
    def reset(self) -> None:
        self.mode = "SA"
        self.meas_format = "VSWR"
        self.display_format = "SWR"
        self.average_count = 1
        self.start_hz = 960e6
        self.stop_hz = 1360e6
        self.rbw_hz = 20e3
        self.vbw_hz = 100e3
        self.points = 1001
        self.detector = "POS"
        self.sweep_time_s = None
        self.continuous = False
        self.marker_x = {}
        self.errors.clear()
        self.noise_source_on = False
        self.noise_model_active = False
        self._trace_dirty = True

    def frequencies(self) -> list[float]:
        n = max(int(self.points), 2)
        step = (self.stop_hz - self.start_hz) / (n - 1)
        return [self.start_hz + i * step for i in range(n)]

    # -- geracao de dados --------------------------------------------------
    def _shape_db(self, freq_hz: float) -> float:
        """Atenuacao (dB, positiva) imposta pelo DUT na frequencia dada."""
        dev = self.device
        kind = dev.get("kind", "flat")
        il_db = float(dev.get("il_db", 0.0))

        if kind == "flat":
            return il_db

        f0 = float(dev.get("f0", 0.5 * (self.start_hz + self.stop_hz)))
        bw = float(dev.get("bw", abs(self.stop_hz - self.start_hz)))
        lo, hi = f0 - bw / 2.0, f0 + bw / 2.0

        if lo <= freq_hz <= hi:
            ripple = float(dev.get("ripple_db", 0.0))
            return il_db + ripple * math.cos(4.0 * math.pi * (freq_hz - lo) / bw)

        distance = (lo - freq_hz) if freq_hz < lo else (freq_hz - hi)
        reject = float(dev.get("reject_db", 45.0))
        return il_db + reject * min(1.0, distance / (0.15 * bw))

    def _sa_level(self, freq_hz: float) -> float:
        piso = float(self.device.get("floor_dbm", -96.0)) - self._shape_db(freq_hz)
        tons_db = 0.0
        for tone_freq, tone_db, tone_bw in self.device.get("tones", []):
            sigma = max(tone_bw, 1.0) / 2.355
            tons_db += tone_db * math.exp(-0.5 * ((freq_hz - tone_freq) / sigma) ** 2)
        ruido = self.random.gauss(0.0, 0.6)

        if self.noise_model_active:
            # durante o Y-factor o piso fixo e' substituido pelo ruido termico
            # (o piso fixo nao e' fisico: em RBW de 1 MHz o kTB domina)
            termica = self._thermal_noise_power_w(freq_hz)
            base = 10.0 ** ((piso - 30.0) / 10.0)
            acima = 10.0 ** ((piso + tons_db - 30.0) / 10.0) - base
            potencia = termica + max(acima, 0.0)
            return 10.0 * math.log10(max(potencia, 1e-30)) + 30.0 + ruido

        return piso + tons_db + ruido

    def _vswr_level(self, freq_hz: float) -> float:
        dev = self.device
        value = float(dev.get("vswr_nom", 1.15))
        ripple = float(dev.get("ripple", 0.05))
        span = max(self.stop_hz - self.start_hz, 1.0)
        value += ripple * math.cos(
            2.0 * math.pi * (freq_hz - self.start_hz) / (0.08 * span)
        )
        for fault_freq, fault_amp, fault_width in dev.get("faults", []):
            sigma = max(fault_width, 1.0)
            value += fault_amp * math.exp(-0.5 * ((freq_hz - fault_freq) / sigma) ** 2)
        return max(1.0, value + self.random.gauss(0.0, 0.005 * max(ripple, 0.01)))

    def _build_trace(self) -> list[float]:
        if self.mode == "SA":
            return [self._sa_level(f) for f in self.frequencies()]
        if self.mode == "NA":
            # no modo NA o formato define as unidades: SWR -> VSWR, MLOG -> dB
            if "SWR" in self.display_format.upper():
                return [self._vswr_level(f) for f in self.frequencies()]
            return [
                -self._shape_db(f) + self.random.gauss(0.0, 0.03)
                for f in self.frequencies()
            ]
        # CAT: VSWR ou perda de retorno (RL/LOSS) conforme CALC:MEAS:TYPE
        vswr = [self._vswr_level(f) for f in self.frequencies()]
        if self.meas_format in ("VSWR", "DTFV"):
            return vswr
        return [-20.0 * math.log10(max((v - 1.0) / (v + 1.0), 1e-6)) for v in vswr]

    def _ensure_trace(self) -> list[float]:
        if self._trace_dirty or not self._trace:
            self._trace = self._build_trace()
            self.sweep_count += 1
            self._trace_dirty = False
        return self._trace

    def _format_value(self, value: float) -> str:
        if self.mode in ("SA", "NA"):
            return f"{value:.3f}"
        return f"{value:.5f}"

    def trace_text(self) -> str:
        return ",".join(self._format_value(v) for v in self._ensure_trace())

    def value_at(self, freq_hz: float) -> float:
        freqs = self.frequencies()
        trace = self._ensure_trace()
        index = min(range(len(freqs)), key=lambda i: abs(freqs[i] - freq_hz))
        return trace[index]

    # -- fila de erros -----------------------------------------------------
    def _push_error(self, code: int, message: str) -> None:
        self.errors.append((code, message))

    def _pop_error(self) -> str:
        if self.errors:
            code, message = self.errors.popleft()
            sign = "+" if code >= 0 else ""
            return f'{sign}{code},"{message}"'
        return '+0,"No error"'

    # -- interpretacao -----------------------------------------------------
    def handle(self, line: str) -> str | None:
        """Processa uma linha SCPI e devolve a resposta (ou None)."""
        command = line.strip()
        if not command:
            return None

        head, _, args = command.partition(" ")
        is_query = head.endswith("?")
        key_raw = head.rstrip("?").upper()
        # remove indices de janela/parametro/marcador: CALC:PAR1:DEF -> CALC:PAR:DEF
        key = ":".join(
            "".join(ch for ch in node if not ch.isdigit())
            for node in key_raw.split(":")
        )
        args = args.strip()

        # --- comandos IEEE 488.2 ---
        if key == "*IDN":
            return "Keysight Technologies,N9912A,MY56010001,A.09.99"
        if key == "*RST":
            self.reset()
            return None
        if key == "*CLS":
            self.errors.clear()
            return None
        if key == "*OPC":
            return "1"
        if key == "*ESR":
            return "0"

        # --- sistema ---
        if key == "SYST:ERR":
            return self._pop_error()
        if key == "SYST:HELP:HEAD":
            return ";\n".join(SUPPORTED_HEADERS)
        if key == "SYST:PRES":
            self.reset()
            return None

        # --- modo de medida ---
        if key == "INST:SEL":
            if is_query:
                return f'"{self.mode}"'
            requested = args.strip('"').strip("'").upper()
            if requested not in ("SA", "CAT", "NA", "RTSA", "VVM"):
                self._push_error(-224, "Illegal parameter value")
                return None
            self.mode = requested
            self._trace_dirty = True
            return None
        if key == "INST:CAT":
            return '"SA","CAT","NA"'

        # --- tipo de medida (modo NA, conforme o guia do FieldFox) ---
        if key in ("CALC:MEAS:FORM", "CALC:PAR:DEF"):
            if is_query:
                return f'"{self.meas_format}"'
            self.meas_format = args.strip('"').upper()
            self._trace_dirty = True
            return None
        # --- tipo de medida do CAT (:CALC:MEAS:TYPE RL|VSWR|LOSS|ILOS|...) ---
        if key == "CALC:MEAS:TYPE":
            if is_query:
                return f'"{self.meas_format}"'
            tipo = args.strip('"').upper()
            if tipo not in ("RL", "VSWR", "LOSS", "ILOS", "DTFL", "DTFV", "TDR"):
                self._push_error(
                    -224, f"Illegal parameter value;{tipo} is not a valid choice"
                )
                return None
            if self.mode != "CAT":
                self._push_error(-221, "Settings conflict")
                return None
            self.meas_format = tipo
            self._trace_dirty = True
            return None
        if key == "CALC:PAR:SEL":
            return None
        if key == "CALC:FORM":
            # No CAT o formato E' o tipo de medida (CALC:MEAS:TYPE/PAR:DEF):
            # o A.08.19 devolve -113 para CALC:FORMat nesse modo.
            if self.mode == "CAT":
                self._push_error(-113, "Undefined header;CALC:FOR")
                return None
            if is_query:
                return f'"{self.display_format}"'
            self.display_format = args.strip('"').upper()
            self._trace_dirty = True
            return None

        # --- media de varreduras ---
        if key == "AVER:COUN":
            if is_query:
                return str(self.average_count)
            try:
                self.average_count = int(float(args))
            except ValueError:
                self._push_error(-104, "Data type error")
            return None
        if key == "AVER:CLE":
            return None

        # --- frequencia ---
        if key == "SENS:FREQ:DATA":
            if self.mode == "SA":  # o SA do N9912A nao implementa esta consulta
                self._push_error(-113, "Undefined header")
                return None
            return ",".join(f"{freq:.6f}" for freq in self.frequencies())
        if key in (
            "SENS:FREQ:STAR",
            "SENS:FREQ:STOP",
            "SENS:FREQ:CENT",
            "SENS:FREQ:SPAN",
        ):
            if is_query:
                return str(self._get_frequency(key))
            try:
                value = float(args)
            except ValueError:
                self._push_error(-104, "Data type error")
                return None
            if value < MIN_FREQ_HZ or value > MAX_FREQ_HZ:
                self._push_error(-222, "Data out of range")
                return None
            self._set_frequency(key, value)
            return None

        # --- bandas ---
        # Como no A.08.19: em SA so' SENS:BAND:RES existe; em CAT/NA so' BWID
        # (SENS:BWID) existe -- a outra forma devolve -113, apesar de
        # SENS:BWID constar na lista de SYST:HELP:HEADers?
        if key in ("SENS:BAND:RES", "SENS:BWID", "BWID"):
            if self.mode in ("CAT", "NA") and key == "SENS:BAND:RES":
                self._push_error(-113, "Undefined header;SENS:BAND")
                return None
            if self.mode == "SA" and key in ("BWID", "SENS:BWID"):
                self._push_error(-113, f"Undefined header;{key}")
                return None
            if is_query:
                return str(int(self.rbw_hz))
            try:
                self.rbw_hz = float(args)
            except ValueError:
                self._push_error(-104, "Data type error")
            return None
        if key == "SENS:BAND:VID":
            if is_query:
                return str(self.vbw_hz)
            try:
                self.vbw_hz = float(args)
            except ValueError:
                self._push_error(-104, "Data type error")
            return None
        if key in ("SENS:BAND:RES:AUTO", "SENS:BAND:VID:AUTO", "SENS:SWE:TIME:AUTO"):
            return None

        # --- varredura ---
        if key == "SENS:SWE:POIN":
            if is_query:
                return str(self.points)
            try:
                points = int(float(args))
            except ValueError:
                self._push_error(-104, "Data type error")
                return None
            if not 2 <= points <= 10001:
                self._push_error(-222, "Data out of range")
                return None
            self.points = points
            self._trace_dirty = True
            return None
        if key == "SENS:SWE:TIME":
            if is_query:
                return str(
                    self.sweep_time_s
                    if self.sweep_time_s is not None
                    else self.auto_sweep_time()
                )
            try:
                self.sweep_time_s = float(args)
            except ValueError:
                self._push_error(-104, "Data type error")
            return None
        if key == "SENS:SWE:MTIM":
            # tempo real de uma varredura (consulta)
            return f"{self.auto_sweep_time():.4f}" if is_query else None

        # --- detector ---
        if key == "SENS:DET:FUNC":
            if is_query:
                return f'"{self.detector}"'
            self.detector = args.strip('"').upper()
            return None

        # --- aquisicao ---
        if key == "INIT:CONT":
            if is_query:
                return "1" if self.continuous else "0"
            self.continuous = args.upper() in ("ON", "1")
            return None
        if key == "INIT:IMM":
            if self.sweep_latency:
                time.sleep(self.sweep_latency)
            self._trace_dirty = True
            self._ensure_trace()
            return None
        if key == "ABOR":
            return None

        # --- formato de dados ---
        if key == "FORM:DATA":
            if is_query:
                return f"{self.data_format},0"
            self.data_format = args.split(",")[0].strip().upper()
            return None
        if key == "FORM:BORD":
            if is_query:
                return self.data_byte_order
            self.data_byte_order = args.upper()
            return None

        # --- dados do traco (a forma varia com o modo, como no hardware) ---
        if key in (
            "TRAC:DATA",
            "CALC:DATA",
            "CALC:DATA:TRAC",
            "CALC:DATA:FDATA",
            "CALC:DATA:FDAT",
            "CALC:DATA:SDATA",
        ):
            if not is_query:
                return None
            if key == "CALC:DATA:SDATA" or args.upper().startswith("SDATA"):
                return ",".join(
                    f"{10.0 ** (db / 20.0):.6f},0.0" for db in self._ensure_trace()
                )
            if self.mode == "SA":
                if key not in ("TRAC:DATA", "CALC:DATA"):
                    self._push_error(-113, "Undefined header")
                    return None
                return self.trace_text()
            # CAT/NA: so' :CALCulate:DATA:FDATa (ou FDAT) responde
            if key == "TRAC:DATA":
                self._push_error(-113, "Undefined header")
                return None
            return self.trace_text()

        # --- marcadores ---
        if key.startswith("CALC:MARK"):
            return self._handle_marker(key_raw, args, is_query)

        # --- desconhecido ---
        self._push_error(-113, "Undefined header")
        return None

    def _handle_marker(self, key: str, args: str, is_query: bool) -> str | None:
        digits = ""
        rest = key[len("CALC:MARK") :]
        for char in rest:
            if char.isdigit():
                digits += char
            else:
                break
        index = int(digits) if digits else 1
        node = rest[len(digits) :]

        if node == ":X":
            if is_query:
                return str(
                    self.marker_x.get(index, 0.5 * (self.start_hz + self.stop_hz))
                )
            try:
                self.marker_x[index] = float(args)
            except ValueError:
                self._push_error(-104, "Data type error")
            return None
        if node == ":Y":
            freq = self.marker_x.get(index, 0.5 * (self.start_hz + self.stop_hz))
            return f"{self.value_at(freq):.6f}"
        if node == ":FUNC:MAX":
            trace = self._ensure_trace()
            freqs = self.frequencies()
            self.marker_x[index] = freqs[max(range(len(trace)), key=lambda i: trace[i])]
            return None

        self._push_error(-113, "Undefined header")
        return None

    def auto_sweep_time(self) -> float:
        span = max(self.stop_hz - self.start_hz, 1.0)
        return max(2.0 * span / max(self.rbw_hz, 1.0) * 1e-3, 0.02)

    # -- helpers de frequencia --------------------------------------------
    def _get_frequency(self, key: str) -> float:
        if key == "SENS:FREQ:STAR":
            return self.start_hz
        if key == "SENS:FREQ:STOP":
            return self.stop_hz
        if key == "SENS:FREQ:CENT":
            return 0.5 * (self.start_hz + self.stop_hz)
        return self.stop_hz - self.start_hz

    def _set_frequency(self, key: str, value: float) -> None:
        if key == "SENS:FREQ:STAR":
            self.start_hz = value
        elif key == "SENS:FREQ:STOP":
            self.stop_hz = value
        elif key == "SENS:FREQ:CENT":
            span = self.stop_hz - self.start_hz
            self.start_hz = value - span / 2.0
            self.stop_hz = value + span / 2.0
        else:
            center = 0.5 * (self.start_hz + self.stop_hz)
            self.start_hz = center - value / 2.0
            self.stop_hz = center + value / 2.0
        if self.stop_hz <= self.start_hz:
            self._push_error(-221, "Settings conflict")
        self._trace_dirty = True


class SimulatedTransport:
    """Transporte que conversa com o instrumento simulado."""

    def __init__(self, instrument: SimulatedInstrument | None = None):
        self.instrument = instrument or SimulatedInstrument()
        self.timeout = 10.0
        self.connected = False
        self._queue: deque[str] = deque()

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False
        self._queue.clear()

    def set_timeout(self, timeout: float) -> None:
        self.timeout = timeout

    def send(self, data: str) -> None:
        if not self.connected:
            raise ConnectionError("instrumento simulado desconectado")
        for line in data.split("\n"):
            for part in line.split(";"):
                part = part.strip()
                if not part:
                    continue
                response = self.instrument.handle(part)
                if response is not None:
                    self._queue.append(response)

    def receive(self) -> str:
        if not self._queue:
            raise TimeoutError("instrumento simulado nao enviou resposta")
        return self._queue.popleft()

    def discard_input(self) -> None:
        """Descarta respostas pendentes (ressincronizacao apos timeout)."""
        self._queue.clear()
