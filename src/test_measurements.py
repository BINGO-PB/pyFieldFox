"""
Testes unitarios do cliente SCPI, do motor de medidas e da verificacao SCPI.

Os testes de medicao usam o FieldFox simulado (src/fieldfox_sim.py) e nao
precisam de hardware.
"""

import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src import figures, report
from src.campaign import (
    DEFAULT_CAMPAIGN,
    Campaign,
    CampaignRunner,
    CampaignStep,
    StepResult,
)
from src.data_loader import discover, load_result
from src.data_storage import MeasurementDatabase
from src.fieldfox_sim import SimulatedInstrument, SimulatedTransport
from src.measurements import (
    DetectorMode,
    MeasurementConfig,
    Measurements,
    NoiseConfig,
    S21Result,
    SpectrumResult,
    VSWRResult,
    VSWRTraceResult,
    return_loss_to_vswr,
    vswr_to_return_loss,
    watt_to_dbm,
    yfactor_temperatures,
)
from src.parts import load_parts
from src.report import format_summary
from src.scpi_check import run_scpi_check
from src.scpi_client import SCPIClient, SCPICommandBuilder, SCPIConfig, normalize_header

ROOT = Path(__file__).resolve().parent.parent


def make_simulated_client(sweep_latency: float = 0.0):
    """Cliente conectado ao FieldFox simulado."""
    instrument = SimulatedInstrument(seed=11, sweep_latency=sweep_latency)
    client = SCPIClient(
        SCPIConfig(host="simulado", simulate=True),
        transport=SimulatedTransport(instrument),
    )
    client.connect()
    return client, instrument


class TestSCPICommandBuilder(unittest.TestCase):
    """Comandos gerados devem ser os do FieldFox."""

    def test_frequency_commands(self):
        self.assertEqual(
            SCPICommandBuilder.set_frequency_start(2.4e9), "SENS:FREQ:STAR 2400000000.0"
        )
        self.assertEqual(
            SCPICommandBuilder.set_frequency_stop(2.5e9), "SENS:FREQ:STOP 2500000000.0"
        )

    def test_bandwidth_commands(self):
        self.assertEqual(SCPICommandBuilder.set_rbw(100e3), "SENS:BAND:RES 100000.0")
        self.assertEqual(SCPICommandBuilder.set_vbw(100e3), "SENS:BAND:VID 100000.0")

    def test_mode_uses_instrument_select(self):
        self.assertEqual(SCPICommandBuilder.set_measurement_mode("SA"), 'INST:SEL "SA"')
        self.assertEqual(
            SCPICommandBuilder.set_measurement_mode("CAT"), 'INST:SEL "CAT"'
        )

    def test_mode_aliases(self):
        # VSWR e' uma medida do modo CAT; S21 do modo NA
        self.assertEqual(
            SCPICommandBuilder.set_measurement_mode("VSWR"), 'INST:SEL "CAT"'
        )
        self.assertEqual(
            SCPICommandBuilder.set_measurement_mode("S21"), 'INST:SEL "NA"'
        )

    def test_measurement_format(self):
        # formato de exibicao (guia do FieldFox: CALC:FORMat SWR)
        self.assertEqual(
            SCPICommandBuilder.set_measurement_format("swr"), "CALC:FORM SWR"
        )

    def test_na_parameter_commands(self):
        self.assertEqual(
            SCPICommandBuilder.define_parameter(1, "r1"), "CALC:PAR1:DEF R1"
        )
        self.assertEqual(SCPICommandBuilder.select_parameter(4), "CALC:PAR4:SEL")
        self.assertEqual(SCPICommandBuilder.parameter_query(1), "CALC:PAR1:DEF?")
        self.assertEqual(SCPICommandBuilder.set_ifbw(10e3), "BWID 10000.0")
        self.assertEqual(SCPICommandBuilder.set_average_count(5), "AVER:COUN 5")
        self.assertEqual(SCPICommandBuilder.autoscale(1), "DISP:WIND:TRAC1:Y:AUTO")

    def test_detector_commands(self):
        self.assertEqual(
            SCPICommandBuilder.set_detector_mode("POS"), "SENS:DET:FUNC POS"
        )
        self.assertIn(
            "SENS:DET:FUNC POS", SCPICommandBuilder.detector_candidates("POS")
        )

    def test_banda_por_modo_nao_envia_forma_invalida(self):
        """SA: só SENS:BAND:RES; CAT/NA: só BWID/SENS:BWID (a outra dá -113)."""
        rbw = SCPICommandBuilder.rbw_candidates(20e3)
        self.assertTrue(all("BAND:RES" in cmd for cmd in rbw), rbw)
        self.assertFalse(any("BWID" in cmd for cmd in rbw), rbw)

        ifbw = SCPICommandBuilder.ifbw_candidates(20e3)
        self.assertTrue(all("BWID" in cmd for cmd in ifbw), ifbw)
        self.assertFalse(any("BAND:RES" in cmd for cmd in ifbw), ifbw)

        self.assertNotIn("SENS:BWID?", SCPICommandBuilder.rbw_queries())
        self.assertNotIn("SENS:BAND:RES?", SCPICommandBuilder.ifbw_queries())

    def test_points_and_sweep_time(self):
        self.assertEqual(
            SCPICommandBuilder.set_number_of_points(1001), "SENS:SWE:POIN 1001"
        )
        self.assertEqual(SCPICommandBuilder.set_sweep_time(0.5), "SENS:SWE:TIME 0.5")
        self.assertEqual(SCPICommandBuilder.set_continuous(True), "INIT:CONT ON")

    def test_normalize_header(self):
        self.assertEqual(normalize_header(":CALCulate<ch>:MARKer<n>:Y?"), "CALC:MARK:Y")
        self.assertEqual(
            normalize_header("SENS:FREQ:STAR 2400000000.0"), "SENS:FREQ:STAR"
        )
        self.assertEqual(
            normalize_header("SENSe:BANDwidth:RESolution"), "SENS:BAND:RES"
        )


class TestDetectorMode(unittest.TestCase):
    def test_values(self):
        self.assertEqual(str(DetectorMode.POSITIVE_PEAK), "POS")
        self.assertEqual(DetectorMode.LOGARITHMIC.value, "LOG")
        self.assertEqual(DetectorMode.SAMPLE, "SAMP")


class TestMeasurementConfig(unittest.TestCase):
    def test_defaults(self):
        config = MeasurementConfig(start_freq_hz=1e9, stop_freq_hz=2e9)
        self.assertEqual(config.rbw_hz, 100e3)
        self.assertEqual(config.num_points, 101)
        self.assertEqual(config.duration_sec, 0.0)

    def test_frequency_axis(self):
        config = MeasurementConfig(
            start_freq_hz=100e6, stop_freq_hz=200e6, num_points=101
        )
        axis = config.frequency_axis()
        self.assertEqual(len(axis), 101)
        self.assertAlmostEqual(axis[0], 100e6)
        self.assertAlmostEqual(axis[-1], 200e6)
        self.assertAlmostEqual(axis[50], 150e6)

    def test_reversed_range_is_fixed(self):
        config = MeasurementConfig(start_freq_hz=2e9, stop_freq_hz=1e9)
        self.assertLess(config.start_freq_hz, config.stop_freq_hz)


class TestConversions(unittest.TestCase):
    def test_vswr_roundtrip(self):
        for vswr in (1.05, 1.2, 1.5, 2.0, 3.5):
            return_loss = vswr_to_return_loss(vswr)
            self.assertAlmostEqual(return_loss_to_vswr(return_loss), vswr, places=6)

    def test_reference_values(self):
        self.assertAlmostEqual(vswr_to_return_loss(2.0), 9.5424, places=3)
        self.assertAlmostEqual(return_loss_to_vswr(9.5424), 2.0, places=3)


class TestSCPIClientSocket(unittest.TestCase):
    """Comportamento do transporte TCP (sem hardware)."""

    def setUp(self):
        self.config = SCPIConfig(host="localhost", port=5025, timeout=1.0)

    @patch("socket.socket")
    def test_connect(self, mock_socket_class):
        client = SCPIClient(self.config)
        self.assertFalse(client.connected)
        self.assertTrue(client.connect())
        mock_socket_class.return_value.connect.assert_called_once_with(
            ("localhost", 5025)
        )

    @patch("socket.socket")
    def test_write_sends_terminator(self, mock_socket_class):
        client = SCPIClient(self.config)
        client.connect()
        self.assertTrue(client.write("*IDN?"))
        mock_socket_class.return_value.sendall.assert_called_once_with(b"*IDN?\n")

    @patch("socket.socket")
    def test_read_accumulates_until_terminator(self, mock_socket_class):
        mock_socket = MagicMock()
        mock_socket.recv.side_effect = [b"Keysight Field", b"Fox N9912A\n"]
        mock_socket_class.return_value = mock_socket

        client = SCPIClient(self.config)
        client.connect()
        self.assertEqual(client.read(), "Keysight FieldFox N9912A")


class TestSimulator(unittest.TestCase):
    def setUp(self):
        self.client, self.instrument = make_simulated_client()

    def tearDown(self):
        self.client.disconnect()

    def test_idn(self):
        self.assertIn("N9912A", self.client.get_idn())

    def test_headers_available(self):
        headers = self.client.command_headers()
        self.assertIsNotNone(headers)
        self.assertIn("SENS:FREQ:STAR", headers)

    def test_banda_por_modo_como_no_hardware(self):
        """Simulador repete o A.08.19: BWID só em CAT/NA, BAND:RES só em SA."""
        self.client.write('INST:SEL "SA"')
        self.client.errors()
        self.client.write("SENS:BWID 20000")
        self.assertEqual([e[0] for e in self.client.errors()], [-113])
        self.client.write("SENS:BAND:RES 20000")
        self.assertEqual(self.client.errors(), [])

        self.client.write('INST:SEL "NA"')
        self.client.errors()
        self.client.write("SENS:BAND:RES 20000")
        self.assertEqual([e[0] for e in self.client.errors()], [-113])
        self.client.write("BWID 20000")
        self.assertEqual(self.client.errors(), [])

    def test_unknown_command_goes_to_error_queue(self):
        self.client.write("CONF:SA")
        self.assertEqual(self.client.query_error()[0], -113)

    def test_resolve_prefers_supported_form(self):
        chosen = self.client.resolve(
            ["SENS:DET:FUNC POS", "SENS:DET:MODE POS", "DET:TRAC POS"]
        )
        self.assertEqual(chosen, "SENS:DET:FUNC POS")

    def test_query_error_format(self):
        self.assertEqual(self.client.query_error(), (0, "No error"))


class TestMeasurements(unittest.TestCase):
    def setUp(self):
        self.client, self.instrument = make_simulated_client()
        self.measurements = Measurements(self.client)

    def tearDown(self):
        self.client.disconnect()

    def _config(self, duration=0.0, points=101):
        return MeasurementConfig(
            start_freq_hz=960e6,
            stop_freq_hz=1360e6,
            rbw_hz=20e3,
            vbw_hz=100e3,
            num_points=points,
            detector_mode=DetectorMode.POSITIVE_PEAK,
            duration_sec=duration,
        )

    def test_configure_sweep_and_read_back(self):
        config = self._config()
        self.assertTrue(self.measurements.configure_sweep(config, verify=True))
        settings = self.measurements.read_back_settings()
        self.assertAlmostEqual(settings["start_freq_hz"], 960e6)
        self.assertAlmostEqual(settings["stop_freq_hz"], 1360e6)
        self.assertEqual(settings["num_points"], 101)
        self.assertEqual(settings["detector"].strip('"'), "POS")

    def _posicao(self, prefixo: str) -> int:
        enviados = [comando.strip() for comando, _ in self.client.history]
        for indice, comando in enumerate(enviados):
            if comando.upper().startswith(prefixo.upper()):
                return indice
        self.fail(f"comando {prefixo!r} nao foi enviado: {enviados}")

    def test_auto_off_antes_dos_valores_de_banda(self):
        """RBW/VBW so' valem se o AUTO for desligado ANTES da escrita.

        Com o AUTO ligado (estado de fabrica) o N9912A reacopla a banda ao
        span/pontos e o valor da config era descartado -- por isso o pedido
        de RBW/VBW saia ("nao honrava a configuracao no SA").
        """
        config = self._config(points=101)
        self.assertTrue(self.measurements.configure_sweep(config))
        self.assertLess(
            self._posicao("SENS:BAND:RES:AUTO OFF"), self._posicao("SENS:BAND:RES 2")
        )
        self.assertLess(
            self._posicao("SENS:BAND:VID:AUTO OFF"), self._posicao("SENS:BAND:VID 1")
        )
        # e depois do span e do numero de pontos (que reacoplam a banda)
        self.assertLess(
            self._posicao("SENS:SWE:POIN"), self._posicao("SENS:BAND:RES 2")
        )

    def test_banda_pedida_e_lida_de_volta(self):
        """O resultado carrega o RBW real; se o instrumento trocar, o log avisa."""
        config = self._config(points=101)
        config.rbw_hz = 200e3
        config.vbw_hz = 10e3
        self.assertTrue(self.measurements.configure_sweep(config))
        self.assertAlmostEqual(self.measurements.actual_rbw_hz, 200e3)
        self.assertAlmostEqual(self.measurements.actual_vbw_hz, 10e3)
        resultado = self.measurements.measure_spectrum(config)
        self.assertIsNotNone(resultado)
        self.assertAlmostEqual(resultado.rbw_hz, 200e3)

    def test_single_sweep_spectrum(self):
        result = self.measurements.measure_spectrum(self._config(points=201))
        self.assertIsNotNone(result)
        self.assertEqual(len(result.frequencies), 201)
        self.assertEqual(len(result.power_dbm), 201)
        self.assertEqual(result.sweep_count, 1)
        self.assertEqual(result.max_hold_dbm, result.power_dbm)

    def test_duration_runs_several_sweeps(self):
        result = self.measurements.measure_spectrum(
            self._config(duration=0.3, points=51)
        )
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result.sweep_count, 2)
        self.assertGreaterEqual(result.acquisition_time_s, 0.25)
        self.assertAlmostEqual(result.duration_sec, 0.3)

    def test_duration_accumulates_max_and_min_hold(self):
        result = self.measurements.measure_spectrum(
            self._config(duration=0.3, points=51)
        )
        for peak, last, floor, mean in zip(
            result.max_hold_dbm, result.power_dbm, result.min_hold_dbm, result.mean_dbm
        ):
            self.assertGreaterEqual(peak + 1e-9, last)
            self.assertLessEqual(floor - 1e-9, last)
            self.assertGreaterEqual(mean + 1e-9, floor)
            self.assertLessEqual(mean - 1e-9, peak)

    def test_progress_callback(self):
        seen = []
        self.measurements.measure_spectrum(
            self._config(duration=0.2, points=51),
            progress=lambda index, elapsed, remaining: seen.append((index, elapsed)),
        )
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(seen[0][0], 1)

    def test_vswr_trace(self):
        result = self.measurements.measure_vswr_trace(self._config(points=201))
        self.assertIsNotNone(result)
        self.assertEqual(len(result.vswr), 201)
        self.assertGreater(result.max_vswr, 1.0)
        self.assertAlmostEqual(
            return_loss_to_vswr(result.return_loss_db[0]), result.vswr[0], places=4
        )

    def test_vswr_usa_cat_por_padrao(self):
        """Medidas de cabo (VSWR) usam o modo CAT, nao o NA."""
        config = self._config(points=51)
        self.assertEqual(config.vswr_mode, "CAT")
        result = self.measurements.measure_vswr_trace(config)
        self.assertIsNotNone(result)
        self.assertEqual(result.instrument_mode, "CAT")
        self.assertEqual(self.measurements.current_mode, "CAT")
        self.assertEqual(self.instrument.mode, "CAT")
        self.assertEqual(self.instrument.meas_format, "VSWR")

    def test_vswr_modo_na_quando_configurado(self):
        config = self._config(points=51)
        config.vswr_mode = "NA"
        result = self.measurements.measure_vswr_trace(config)
        self.assertIsNotNone(result)
        self.assertEqual(result.instrument_mode, "NA")
        self.assertEqual(self.instrument.mode, "NA")
        self.assertEqual(self.instrument.meas_format, "R1")

    def test_vswr_mode_invalido(self):
        with self.assertRaises(ValueError):
            MeasurementConfig(start_freq_hz=960e6, stop_freq_hz=1360e6, vswr_mode="XYZ")

    def test_cat_nao_envia_calc_form(self):
        """No modo CAT o `CALC:FORMat` e' ilegal (-113): nao pode ser enviado."""
        config = self._config(points=51)
        config.vswr_mode = "CAT"
        self.assertIsNotNone(self.measurements.measure_vswr_trace(config))
        enviados = [comando for comando, _ in self.client.history]
        self.assertFalse(
            [c for c in enviados if c.upper().startswith("CALC:FORM")], enviados
        )

    def test_na_envia_calc_form_swr(self):
        config = self._config(points=51)
        config.vswr_mode = "NA"
        self.assertIsNotNone(self.measurements.measure_vswr_trace(config))
        enviados = [comando for comando, _ in self.client.history]
        self.assertTrue(
            [c for c in enviados if c.upper().startswith("CALC:FORM SWR")], enviados
        )

    def test_medida_por_numero_de_varreduras(self):
        """``sweeps`` fixa a janela: N varreduras, sem duracao."""
        config = self._config(points=51)
        config.sweeps = 3
        resultado = self.measurements.measure_spectrum(config)
        self.assertIsNotNone(resultado)
        self.assertEqual(resultado.sweep_count, 3)
        self.assertEqual(resultado.duration_sec, 0.0)

    def test_vswr_por_numero_de_varreduras(self):
        config = self._config(points=51)
        config.sweeps = 2
        config.vswr_mode = "CAT"
        resultado = self.measurements.measure_vswr_trace(config)
        self.assertIsNotNone(resultado)
        self.assertEqual(resultado.sweep_count, 2)
        self.assertEqual(resultado.duration_sec, 0.0)

    def test_init_ignorado_nao_invalida_a_varredura(self):
        """-213 Init ignored (varredura anterior em curso) nao e' falha."""
        from src.measurements import Measurements as M

        original = M._trigger_and_wait

        def trigger(self_, timeout):
            original(self_, timeout)
            if not getattr(self_, "_injetou_213", False):
                self_._injetou_213 = True
                self.instrument._push_error(-213, "Init ignored")

        with patch.object(M, "_trigger_and_wait", trigger):
            resultado = self.measurements.measure_spectrum(self._config(points=51))
        self.assertIsNotNone(resultado)
        self.assertEqual(len(resultado.power_dbm), 51)

    def test_traco_corrompido_e_rejeitado(self):
        """Desync do socket produz valores absurdos: nao podem virar medida."""
        self.measurements.current_mode = "CAT"
        self.assertFalse(
            self.measurements._trace_ok([9.9e33] * 401, 401),
            "valor absurdo deveria ser rejeitado",
        )
        self.assertFalse(self.measurements._trace_ok([1.5] * 400, 401), "nº de pontos")
        self.assertTrue(self.measurements._trace_ok([1.5] * 401, 401))

    def test_vswr_single_frequency(self):
        config = MeasurementConfig(
            start_freq_hz=1160e6, stop_freq_hz=1160e6, rbw_hz=20e3, num_points=1
        )
        result = self.measurements.measure_vswr(1160e6, config)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.frequency_hz, 1160e6, delta=2e6)
        self.assertGreater(result.vswr, 1.0)
        self.assertGreater(result.return_loss_db, 0.0)

    def test_s21(self):
        config = MeasurementConfig(
            start_freq_hz=960e6, stop_freq_hz=1360e6, rbw_hz=20e3, num_points=201
        )
        result = self.measurements.measure_s21(config)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.frequency_hz, 1160e6)
        self.assertLess(result.magnitude_db, 0.0)


class TestScpiCheck(unittest.TestCase):
    def setUp(self):
        self.client, self.instrument = make_simulated_client()

    def tearDown(self):
        self.client.disconnect()

    def test_report_is_ok(self):
        config = MeasurementConfig(
            start_freq_hz=960e6,
            stop_freq_hz=1360e6,
            rbw_hz=20e3,
            vbw_hz=100e3,
            num_points=201,
        )
        report = run_scpi_check(self.client, config=config)
        self.assertTrue(report.headers_available)
        self.assertEqual(report.trace_points, 201)
        self.assertEqual(report.errors, [])
        self.assertTrue(report.ok, report.format_table())

    def test_trace_command_is_mode_specific(self):
        config = MeasurementConfig(
            start_freq_hz=960e6, stop_freq_hz=1360e6, rbw_hz=20e3, num_points=51
        )
        report = run_scpi_check(self.client, config=config)
        # no SA o traco vem de TRACe:DATA?; no NA, de CALCulate:DATA:FDATa?
        self.assertIn("TRAC:DATA?", report.trace_by_mode["SA"])
        self.assertIn("CALC:DATA:FDAT", report.trace_by_mode["NA"])
        self.assertIn("R1", report.trace_by_mode["NA"])
        self.assertIn("SWR", report.trace_by_mode["NA"])
        self.assertIn("51 pontos", report.trace_by_mode["NA"])

    def test_candidatos_de_traco_nao_geram_erro_no_na(self):
        # formas que o instrumento rejeita no NA nao devem ser tentadas
        for comando in SCPICommandBuilder.trace_data_candidates("NA"):
            self.assertTrue(comando.startswith("CALC:DATA:"), comando)
        for comando in SCPICommandBuilder.trace_data_candidates("SA"):
            self.assertNotIn("FDATA? FDATA", comando)

    def test_table_contains_sections(self):
        config = MeasurementConfig(
            start_freq_hz=960e6, stop_freq_hz=1360e6, rbw_hz=20e3, num_points=51
        )
        table = run_scpi_check(self.client, config=config).format_table()
        for text in (
            "Instrumento",
            "FORMA TESTADA",
            "Leitura de traco",
            "por modo",
            "RESULTADO",
        ):
            self.assertIn(text, table)


class TestDataStorage(unittest.TestCase):
    def test_save_and_reload_spectrum(self):
        with TemporaryDirectory() as tmp:
            database = MeasurementDatabase(tmp)
            result = SpectrumResult(
                frequencies=[1e9, 1.1e9, 1.2e9],
                power_dbm=[-90.0, -80.0, -85.0],
                rbw_hz=20e3,
                detector_mode="POS",
                timestamp=0.0,
                max_hold_dbm=[-89.0, -79.0, -84.0],
                min_hold_dbm=[-95.0, -85.0, -90.0],
                mean_dbm=[-92.0, -82.0, -87.0],
                duration_sec=10.0,
                sweep_count=5,
            )
            self.assertTrue(
                database.save_spectrum_results(
                    result, label="teste", metadata={"duration_sec": 10.0}
                )
            )

            files = sorted(Path(tmp, "SA").glob("teste_*.csv"))
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].with_suffix(".json").exists())

            data = database.load_spectrum(str(files[0]))
            self.assertEqual(data["Frequency (Hz)"], [1e9, 1.1e9, 1.2e9])
            self.assertEqual(data["Max Hold (dBm)"], [-89.0, -79.0, -84.0])

    def test_no_overwrite_same_second(self):
        with TemporaryDirectory() as tmp:
            database = MeasurementDatabase(tmp)
            result = SpectrumResult(
                frequencies=[1e9, 1.1e9],
                power_dbm=[-90.0, -80.0],
                rbw_hz=20e3,
                detector_mode="POS",
                timestamp=0.0,
            )
            self.assertTrue(database.save_spectrum_results(result, label="dup"))
            self.assertTrue(database.save_spectrum_results(result, label="dup"))
            self.assertEqual(len(list(Path(tmp, "SA").glob("dup_*.csv"))), 2)


class TestDataclasses(unittest.TestCase):
    def test_spectrum_peak(self):
        result = SpectrumResult(
            frequencies=[1e9, 1.1e9, 1.2e9],
            power_dbm=[-90.0, -70.0, -80.0],
            rbw_hz=20e3,
            detector_mode="POS",
            timestamp=0.0,
        )
        self.assertEqual(result.peak(), (1.1e9, -70.0))

    def test_legacy_result_classes(self):
        self.assertEqual(VSWRResult(1e9, 1.5, 16.5, 0.0).vswr, 1.5)
        self.assertEqual(S21Result(1e9, -3.0, 45.0, 0.0).magnitude_db, -3.0)


def _campanha_teste(duration=0.0, criterio_vswr=2.0, sweeps=5) -> Campaign:
    return Campaign.from_dict(
        {
            "name": "teste",
            "layout": "SA --> CABLE; CABLE --> FILTER_01",
            "defaults": {
                "start_freq_hz": 960e6,
                "stop_freq_hz": 1360e6,
                "rbw_hz": 20e3,
                "vbw_hz": 100e3,
                "num_points": 51,
                "duration_sec": duration,
                "sweeps": sweeps,
            },
            "steps": [
                {
                    "label": "vswr_teste",
                    "tipo": "VSWR",
                    "pass_criteria": {"max_vswr": criterio_vswr},
                },
                {"label": "sa_teste", "tipo": "SA"},
            ],
        }
    )


class TestCampaign(unittest.TestCase):
    def test_campanha_padrao_tem_etapas(self):
        campanha = Campaign.from_file(DEFAULT_CAMPAIGN)
        self.assertGreaterEqual(len(campanha.steps), 10)
        self.assertTrue(all(step.tipo in ("SA", "VSWR") for step in campanha.steps))

    def test_subset_por_label(self):
        campanha = _campanha_teste().subset(["sa_teste"])
        self.assertEqual([step.label for step in campanha.steps], ["sa_teste"])
        with self.assertRaises(ValueError):
            _campanha_teste().subset(["nao_existe"])

    def test_overrides_mudam_o_config(self):
        campanha = _campanha_teste()
        campanha.apply_overrides(
            duration_sec=42.0, start_freq_hz=1e9, num_points=11, sweeps=3
        )
        sa = campanha.steps[1].to_config(campanha.defaults)  # SA usa duracao
        self.assertEqual(sa.duration_sec, 42.0)
        self.assertIsNone(sa.sweeps)
        self.assertEqual(sa.start_freq_hz, 1e9)
        self.assertEqual(sa.num_points, 11)
        self.assertEqual(sa.stop_freq_hz, 1360e6)  # nao sobrescrito

        cabo = campanha.steps[0].to_config(campanha.defaults)  # cabo usa sweeps
        self.assertEqual(cabo.sweeps, 3)
        self.assertEqual(cabo.duration_sec, 0.0)

    def test_etapa_sobrepoe_defaults(self):
        campanha = _campanha_teste(duration=10.0, sweeps=5)
        campanha.steps[1].duration_sec = 2.0  # SA
        campanha.steps[0].sweeps = 7  # cabo
        self.assertEqual(
            campanha.steps[1].to_config(campanha.defaults).duration_sec, 2.0
        )
        self.assertEqual(campanha.steps[0].to_config(campanha.defaults).sweeps, 7)
        self.assertEqual(
            campanha.steps[1].to_config(campanha.defaults).duration_sec, 2.0
        )

    def test_janela_por_tipo_de_etapa(self):
        """SA so' aceita duration_sec; cabo so' aceita sweeps."""
        campanha = _campanha_teste(duration=10.0, sweeps=4)
        sa = campanha.steps[1].to_config(campanha.defaults)
        cabo = campanha.steps[0].to_config(campanha.defaults)
        self.assertEqual(sa.duration_sec, 10.0)
        self.assertIsNone(sa.sweeps)
        self.assertEqual(cabo.sweeps, 4)
        self.assertEqual(cabo.duration_sec, 0.0)

        campanha.steps[1].sweeps = 5  # SA com sweeps
        with self.assertRaises(ValueError):
            campanha.steps[1].to_config(campanha.defaults)

        campanha.steps[1].sweeps = None
        campanha.steps[0].duration_sec = 30.0  # cabo com duracao
        with self.assertRaises(ValueError):
            campanha.steps[0].to_config(campanha.defaults)

    def test_tipo_invalido(self):
        with self.assertRaises(ValueError):
            Campaign.from_dict({"name": "x", "steps": [{"label": "a", "tipo": "XYZ"}]})

    def test_campanha_sem_etapas(self):
        with self.assertRaises(ValueError):
            Campaign.from_dict({"name": "x", "steps": []})


class TestCampaignRunner(unittest.TestCase):
    def setUp(self):
        self.client, self.instrument = make_simulated_client()
        self.measurements = Measurements(self.client)

    def tearDown(self):
        self.client.disconnect()

    def test_etapa_a_etapa_exige_nova_chamada(self):
        runner = CampaignRunner(self.measurements, _campanha_teste(), save=False)
        self.assertFalse(runner.done)
        self.assertEqual(runner.next_step.label, "vswr_teste")

        primeiro = runner.run_next_step()
        self.assertEqual(primeiro.step.label, "vswr_teste")
        self.assertEqual(len(runner.results), 1)
        self.assertEqual(runner.index, 1)  # parou apos uma etapa
        self.assertEqual(len(runner.remaining), 1)  # falta uma
        self.assertEqual(runner.next_step.label, "sa_teste")

        segundo = runner.run_next_step()
        self.assertEqual(segundo.step.label, "sa_teste")
        self.assertTrue(runner.done)
        self.assertIsNone(runner.run_next_step())

    def test_criterio_reprovado(self):
        runner = CampaignRunner(
            self.measurements, _campanha_teste(criterio_vswr=1.0), save=False
        )
        outcome = runner.run_next_step()
        self.assertIsNotNone(outcome.result)
        self.assertIs(outcome.passed, False)
        self.assertFalse(outcome.ok)

    def test_run_all_executa_o_restante(self):
        runner = CampaignRunner(self.measurements, _campanha_teste(), save=False)
        runner.run_next_step()
        restantes = runner.run_all()
        self.assertEqual(len(restantes), 1)
        self.assertTrue(runner.done)
        self.assertEqual(len(runner.results), 2)

    def test_run_queued_step_fora_da_ordem(self):
        """A fila do painel pode rodar a 2a etapa antes da 1a."""
        runner = CampaignRunner(self.measurements, _campanha_teste(), save=False)
        primeiro = runner.run_queued_step("sa_teste")
        self.assertEqual(primeiro.step.label, "sa_teste")
        self.assertEqual([s.label for s in runner.remaining], ["vswr_teste"])
        self.assertFalse(runner.done)

        segundo = runner.run_queued_step("vswr_teste")
        self.assertEqual(segundo.step.label, "vswr_teste")
        self.assertTrue(runner.done)
        self.assertEqual(
            [r.step.label for r in runner.results], ["sa_teste", "vswr_teste"]
        )

    def test_skip_step_fora_da_ordem(self):
        runner = CampaignRunner(self.measurements, _campanha_teste(), save=False)
        outcome = runner.skip_step("sa_teste", "sem cabo do filtro02")
        self.assertTrue(outcome.skipped)
        self.assertEqual([s.label for s in runner.remaining], ["vswr_teste"])
        self.assertEqual(runner.next_step.label, "vswr_teste")

    def test_resumo_serializavel(self):
        runner = CampaignRunner(self.measurements, _campanha_teste(), save=False)
        runner.run_all()
        for outcome in runner.results:
            dados = outcome.to_dict()
            self.assertEqual(dados["label"], outcome.step.label)
            self.assertIn("tempo_aquisicao_s", dados)
        texto = format_summary(runner.results, runner.campaign)
        self.assertIn("vswr_teste", texto)


class TestCampaignPanelFila(unittest.TestCase):
    """Caixa de selecao do painel: a ordem dos cliques e' a ordem de execucao."""

    CAMPANHA = {
        "name": "fila",
        "defaults": {
            "start_freq_hz": 960e6,
            "stop_freq_hz": 1360e6,
            "rbw_hz": 20e3,
            "vbw_hz": 100e3,
            "num_points": 51,
            "duration_sec": 0.0,
            "sweeps": 2,
        },
        "steps": [
            {"label": "cabo_a", "tipo": "VSWR"},
            {"label": "sa_b", "tipo": "SA"},
            {"label": "cabo_c", "tipo": "VSWR"},
        ],
    }

    def setUp(self):
        from src.panel import CampaignPanel

        self._tmp = TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        caminho = self.dir / "fila.json"
        caminho.write_text(json.dumps(self.CAMPANHA), encoding="utf-8")

        self.client, self.instrument = make_simulated_client()
        self.measurements = Measurements(self.client)
        self.panel = CampaignPanel(
            self.measurements,
            {"campanha": caminho, "salvar": False},
            campanhas_dir=self.dir,
        )

    def tearDown(self):
        self.client.disconnect()
        self._tmp.cleanup()

    def test_ordem_dos_cliques_vira_fila(self):
        self.panel.seletor.value = ("cabo_c",)
        self.panel.seletor.value = ("cabo_c", "sa_b")  # clicou 2o no sa_b
        self.assertEqual(self.panel.ordem_selecao, ["cabo_c", "sa_b"])
        self.assertEqual(
            [valor for _, valor in self.panel.fila.options], ["cabo_c", "sa_b"]
        )

    def test_desmarcar_remove_da_fila(self):
        self.panel.seletor.value = ("cabo_a", "sa_b", "cabo_c")
        self.panel.seletor.value = ("sa_b", "cabo_c")
        self.assertEqual(self.panel.ordem_selecao, ["sa_b", "cabo_c"])

    def test_subir_e_descer_reordenam(self):
        self.panel.selecionar("cabo_a", "sa_b")
        self.panel.fila.value = "sa_b"
        self.panel.subir()
        self.assertEqual(self.panel.ordem_selecao, ["sa_b", "cabo_a"])
        self.panel.descer()
        self.assertEqual(self.panel.ordem_selecao, ["cabo_a", "sa_b"])

    def test_limpar_zera_a_fila(self):
        self.panel.selecionar("cabo_a", "sa_b")
        self.panel.limpar()
        self.assertEqual(self.panel.ordem_selecao, [])
        self.assertEqual(self.panel.fila_pendente(), [])

    def test_fila_executa_na_ordem_escolhida(self):
        self.panel.selecionar("cabo_c", "cabo_a")
        self.panel._rodar(self.panel.fila_pendente())
        self.assertEqual(
            [resultado.step.label for resultado in self.panel.results],
            ["cabo_c", "cabo_a"],
        )
        self.assertFalse(self.panel.done)  # sa_b segue pendente
        self.assertEqual([s.label for s in self.panel.runner.remaining], ["sa_b"])
        # etapa executada sai da fila
        self.assertEqual(self.panel.ordem_selecao, [])

    def test_pular_descarta_a_primeira_da_fila(self):
        self.panel.selecionar("sa_b", "cabo_a")
        self.panel.pular()
        self.assertEqual(self.panel.fila_pendente(), ["cabo_a"])
        self.assertEqual(self.panel.results[0].status, "PULADO")

    def test_reset_devolve_etapas_pendentes(self):
        self.panel.selecionar("cabo_c", "cabo_a")
        self.panel._rodar(self.panel.fila_pendente())
        self.assertFalse(self.panel.runner.is_pending("cabo_c"))

        self.panel.reset()
        self.assertTrue(self.panel.runner.is_pending("cabo_c"))
        self.assertEqual(len(self.panel.runner.remaining), 3)


class TestFigures(unittest.TestCase):
    def test_save_all_gera_quatro_figuras(self):
        import matplotlib

        matplotlib.use("Agg")
        client, _ = make_simulated_client()
        try:
            measurements = Measurements(client)
            runner = CampaignRunner(measurements, _campanha_teste(), save=False)
            runner.run_all()
            with TemporaryDirectory() as tmp:
                caminhos = figures.save_all(
                    runner.results, tmp, {"campanha": "teste", "max_vswr": 2.0}
                )
                self.assertEqual(len(caminhos), 4)
                for caminho in caminhos:
                    self.assertTrue(caminho.exists())
                    self.assertGreater(caminho.stat().st_size, 1000)
        finally:
            client.disconnect()


class TestDataLoader(unittest.TestCase):
    """Leitura das medidas gravadas em data/ (CSV + JSON) para relatorios."""

    def _gravar(self, tmp):
        import time

        db = MeasurementDatabase(tmp)
        espectro = SpectrumResult(
            frequencies=[960e6, 1360e6],
            power_dbm=[-86.0, -82.0],
            rbw_hz=20e3,
            detector_mode="POS",
            timestamp=time.time(),
            max_hold_dbm=[-84.0, -80.0],
            min_hold_dbm=[-88.0, -84.0],
            mean_dbm=[-86.0, -82.0],
            sweep_count=3,
            duration_sec=10.0,
            acquisition_time_s=11.0,
            label="SA_teste",
        )
        db.save_spectrum_results(
            espectro,
            label="SA_teste",
            metadata={
                "start_freq_hz": 960e6,
                "stop_freq_hz": 1360e6,
                "rbw_hz": 20e3,
                "num_points": 2,
                "duration_sec": 10.0,
                "sweep_count": 3,
                "acquisition_time_s": 11.0,
            },
        )
        traco = VSWRTraceResult(
            frequencies=[960e6, 1360e6],
            vswr=[1.6, 1.4],
            return_loss_db=[12.7, 15.6],
            timestamp=time.time(),
            max_vswr=1.6,
            freq_at_max_vswr_hz=960e6,
            mean_vswr=1.5,
            min_return_loss_db=12.7,
            sweep_count=2,
            duration_sec=5.0,
            acquisition_time_s=6.0,
            label="VSWR_teste",
            instrument_mode="CAT",
        )
        db.save_vswr_trace_results(
            traco,
            label="VSWR_teste",
            metadata={
                "max_vswr": 1.6,
                "freq_at_max_vswr_hz": 960e6,
                "num_points": 2,
                "duration_sec": 5.0,
                "sweep_count": 2,
                "instrument_mode": "CAT",
            },
        )
        return espectro, traco

    def test_descoberta_e_leitura_round_trip(self):
        from src.data_loader import discover, load_result

        with TemporaryDirectory() as tmp:
            espectro, traco = self._gravar(tmp)
            itens = discover(tmp)
            self.assertEqual(sorted(item.tipo for item in itens), ["SA", "VSWR"])

            por_tipo = {item.tipo: load_result(item) for item in itens}
            lido = por_tipo["SA"]
            self.assertIsInstance(lido, SpectrumResult)
            self.assertEqual(lido.frequencies, espectro.frequencies)
            self.assertEqual(lido.power_dbm, espectro.power_dbm)
            self.assertEqual(lido.max_hold_dbm, espectro.max_hold_dbm)
            self.assertEqual(lido.sweep_count, 3)

            vswr = por_tipo["VSWR"]
            self.assertIsInstance(vswr, VSWRTraceResult)
            self.assertAlmostEqual(vswr.max_vswr, traco.max_vswr, places=6)
            self.assertEqual(vswr.instrument_mode, "CAT")
            self.assertEqual(len(vswr.return_loss_db), 2)

    def test_relatorios_e_juncao_por_label(self):
        import json
        import time
        from datetime import datetime

        from src.data_loader import latest_report, list_reports, load_campaign

        with TemporaryDirectory() as tmp:
            self._gravar(tmp)
            relatorio = {
                "campanha": "TESTE",
                "descricao": "campanha de teste",
                "instrumento": "simulado",
                "modo": "simulado",
                "data": datetime.fromtimestamp(time.time()).isoformat(
                    timespec="seconds"
                ),
                "defaults": {"start_freq_hz": 960e6, "stop_freq_hz": 1360e6},
                "medidas": [
                    {
                        "label": "SA_teste",
                        "tipo": "SA",
                        "descricao": "espectro",
                        "tempo_aquisicao_s": 11.0,
                        "aprovado": None,
                        "pulado": False,
                    },
                    {
                        "label": "VSWR_teste",
                        "tipo": "VSWR",
                        "descricao": "cabo",
                        "tempo_aquisicao_s": 6.0,
                        "aprovado": True,
                        "pulado": False,
                    },
                    {
                        "label": "SA_inexistente",
                        "tipo": "SA",
                        "descricao": "sem arquivo",
                        "aprovado": None,
                        "pulado": True,
                    },
                ],
                "comandos_aceitos": {},
            }
            destino = Path(tmp) / "CAT"
            destino.mkdir(parents=True, exist_ok=True)
            caminho = destino / "TESTE_20260101_000000.json"
            caminho.write_text(json.dumps(relatorio), encoding="utf-8")

            self.assertEqual(list_reports(tmp, "TESTE"), [caminho])
            self.assertEqual(latest_report(tmp, "OUTRA"), None)
            self.assertEqual(latest_report(tmp), caminho)
            self.assertEqual(latest_report(tmp, com_dados=False), caminho)

            _, resultados = load_campaign(caminho, tmp)
            self.assertEqual(len(resultados), 3)
            self.assertIsInstance(resultados[0].result, SpectrumResult)
            self.assertIsInstance(resultados[1].result, VSWRTraceResult)
            self.assertTrue(resultados[1].passed)
            self.assertTrue(resultados[2].skipped)
            self.assertIsNone(resultados[2].result)
            # tempos em sequencia (11 s + 6 s)
            self.assertAlmostEqual(resultados[0].elapsed_s, 11.0, places=3)
            self.assertAlmostEqual(
                resultados[1].started, resultados[0].finished, places=6
            )


class TestPromptDecisao(unittest.TestCase):
    """Opcoes apresentadas quando uma etapa falha: continuar, pular ou abortar."""

    def _falha(self, erro=None, passed=False):
        from src.campaign import CampaignStep, StepResult

        step = CampaignStep(label="x", tipo="VSWR")
        return StepResult(step=step, error=erro, passed=passed)

    def test_politica_configurada(self):
        from src.main import perguntar_acao

        self.assertEqual(perguntar_acao(self._falha(), "continue"), "continue")
        self.assertEqual(perguntar_acao(self._falha(), "skip"), "skip")
        self.assertEqual(perguntar_acao(self._falha(), "abort"), "abort")

    def test_sem_terminal_continua(self):
        from unittest.mock import patch

        from src.main import perguntar_acao

        with patch("sys.stdin") as stdin:
            stdin.isatty.return_value = False
            self.assertEqual(perguntar_acao(self._falha(), "ask"), "continue")

    def test_escolha_do_usuario(self):
        from unittest.mock import patch

        from src.main import perguntar_acao

        for resposta, esperado in (
            ("1", "continue"),
            ("2", "skip"),
            ("3", "abort"),
            ("c", "continue"),
            ("s", "skip"),
            ("a", "abort"),
        ):
            with (
                patch("sys.stdin") as stdin,
                patch("builtins.input", return_value=resposta),
            ):
                stdin.isatty.return_value = True
                self.assertEqual(perguntar_acao(self._falha("falhou"), "ask"), esperado)

    def test_etapa_pulada_nao_conta_como_falha(self):
        from src.campaign import CampaignStep, StepResult

        outcome = StepResult(step=CampaignStep(label="y", tipo="SA"), skipped=True)
        self.assertTrue(outcome.ok)
        self.assertIn("PULADO", outcome.describe())
        self.assertEqual(outcome.to_dict()["pulado"], True)


class TestEsperaOperador(unittest.TestCase):
    """A campanha nunca avanca sozinha: espera o operador entre as etapas."""

    def _runner(self):
        from src.campaign import Campaign, CampaignRunner

        campanha = Campaign.from_dict(
            {
                "name": "teste",
                "defaults": {"start_freq_hz": 960e6, "stop_freq_hz": 1360e6},
                "steps": [
                    {"label": "a", "tipo": "VSWR", "descricao": "etapa a"},
                    {"label": "b", "tipo": "SA", "descricao": "etapa b"},
                ],
            }
        )
        return CampaignRunner(SimpleNamespace(), campanha, save=False)

    def test_aguardar_operador_enter_inicia(self):
        from unittest.mock import patch

        from src.main import aguardar_operador

        runner = self._runner()
        with patch("builtins.input", return_value=""):
            self.assertEqual(aguardar_operador(runner), "run")
        self.assertEqual(runner.index, 0)  # nao consome a etapa

    def test_aguardar_operador_pular_e_abortar(self):
        from unittest.mock import patch

        from src.main import aguardar_operador

        runner = self._runner()
        with patch("builtins.input", return_value="s"):
            self.assertEqual(aguardar_operador(runner), "skip")
        with patch("builtins.input", return_value="a"):
            self.assertEqual(aguardar_operador(runner), "abort")
        with patch("builtins.input", side_effect=EOFError):
            self.assertEqual(aguardar_operador(runner), "abort")

    def test_skip_next_step_nao_aciona_o_instrumento(self):
        runner = self._runner()
        outcome = runner.skip_next_step("troca de cabos nao feita")
        self.assertIsNotNone(outcome)
        self.assertTrue(outcome.skipped)
        self.assertEqual(runner.index, 1)
        self.assertEqual([r.step.label for r in runner.results], ["a"])

    def test_aguardar_operador_sem_terminal_aborta(self):
        """Ctrl+D/Ctrl+C na espera encerram a campanha (nao avanca sozinha)."""
        from unittest.mock import patch

        from src.main import aguardar_operador

        runner = self._runner()
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            self.assertEqual(aguardar_operador(runner), "abort")
        self.assertEqual(runner.index, 0)


class TestParts(unittest.TestCase):
    """Catalogo de componentes (data/parts.json)."""

    def setUp(self):
        from src.parts import load_parts

        self.book = load_parts()

    def test_catalogo_tem_os_componentes_do_plano(self):
        esperados = {
            "SA",
            "CABLE",
            "FILTER_01",
            "FILTER_02",
            "CHAIN_01",
            "CHAIN_02",
            "LNA_01_01",
            "LNA_01_02",
            "LNA_02_01",
            "LNA_02_02",
            "ISO_01",
            "ISO_02",
            "CABLE_01",
            "CABLE_02",
            "CABLE_03",
            "CABLE_04",
            "HORN_CABLE_01",
            "HORN_CABLE_02",
            "LOAD50",
            "NOISE",
        }
        self.assertEqual(set(self.book.labels), esperados)

    def test_campos_do_datasheet_e_medidos(self):
        lna = self.book.get("lna_01_01")
        self.assertIsNotNone(lna)
        self.assertEqual(lna.type, "lna")
        self.assertEqual(lna.rf, "active")
        self.assertAlmostEqual(lna.nominal_gain_db, 38.0)
        self.assertAlmostEqual(lna.nominal_nf_db, 0.35)
        self.assertIsNone(lna.measured_gain_db)
        self.assertTrue(lna.is_active)

        filtro = self.book.get("FILTER_01")
        self.assertFalse(filtro.is_active)
        self.assertAlmostEqual(filtro.measured_gain_db, -0.165)

    def test_identidade_para_comparacao(self):
        # labels diferentes sao componentes diferentes
        self.assertFalse(self.book.same_component("LNA_01_01", "LNA_01_02"))
        self.assertTrue(self.book.same_component("LNA_01_01", "lna_01_01"))
        # sem parts, a mesma descricao e' o mesmo componente
        self.assertTrue(
            self.book.same_component("SA: filtro01 + load", "sa:  FILTRO01 + load")
        )
        self.assertFalse(self.book.same_component("SA: filtro01", "SA: filtro02"))
        self.assertEqual(self.book.component_key("FILTER_01"), "label:filter_01")
        self.assertEqual(self.book.component_key("Cabo X"), "desc:cabo x")

    def test_catalogo_ausente_nao_quebra(self):
        from src.parts import load_parts

        vazio = load_parts("/caminho/que/nao/existe/parts.json")
        self.assertEqual(len(vazio), 0)
        self.assertTrue(vazio.same_component("A", "a"))


class TestAnalysis(unittest.TestCase):
    """Fusao de datasets: so' componentes identicos sao comparados."""

    def _gravar(self, tmp, label, vswr_max, componente=None):
        import time

        db = MeasurementDatabase(tmp)
        traco = VSWRTraceResult(
            frequencies=[960e6, 1360e6],
            vswr=[vswr_max, vswr_max - 0.1],
            return_loss_db=[12.0, 13.0],
            timestamp=time.time(),
            max_vswr=vswr_max,
            freq_at_max_vswr_hz=960e6,
            mean_vswr=vswr_max - 0.05,
            min_return_loss_db=12.0,
            sweep_count=2,
            label=label,
            instrument_mode="CAT",
        )
        db.save_vswr_trace_results(
            traco,
            label=label,
            metadata={"max_vswr": vswr_max, "num_points": 2, "sweep_count": 2},
        )

    def test_agrupa_por_componente_e_nao_por_medida(self):
        import time

        from src.analysis import compare_table, group_runs, load_runs

        with TemporaryDirectory() as tmp:
            self._gravar(tmp, "VSWR_cabo_teste", 1.2)
            time.sleep(1.1)
            self._gravar(tmp, "VSWR_cabo_teste", 1.5)
            time.sleep(1.1)
            self._gravar(tmp, "VSWR_cabo_longo_01", 3.0)

            grupos = group_runs(load_runs(tmp), load_parts())
            por_componente = {g.component: g for g in grupos}
            # o label VSWR_cabo_teste esta' mapeado para o componente CABLE
            self.assertIn("CABLE", por_componente)
            self.assertEqual(len(por_componente["CABLE"].runs), 2)
            self.assertIn("CABLE_01", por_componente)
            self.assertEqual(len(por_componente["CABLE_01"].runs), 1)
            self.assertNotIn("VSWR_cabo_longo_01", por_componente)

            cabo = por_componente["CABLE"]
            self.assertAlmostEqual(cabo.best, 1.2, places=3)
            self.assertAlmostEqual(cabo.worst, 1.5, places=3)
            self.assertAlmostEqual(cabo.spread, 0.3, places=3)
            self.assertIn("CABLE", compare_table(grupos, load_parts()))

    def test_sem_parts_mesma_descricao_e_mesmo_componente(self):
        from src.analysis import Run, group_runs

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            agora = __import__("datetime").datetime.now()
            runs = [
                Run(
                    label="x",
                    component="Sa: filtro01 + load",
                    kind="SA",
                    when=agora,
                    path=base / "a.csv",
                    result=None,
                ),
                Run(
                    label="y",
                    component="sa: FILTRO01 + load",
                    kind="SA",
                    when=agora,
                    path=base / "b.csv",
                    result=None,
                ),
                Run(
                    label="z",
                    component="SA: filtro02 + load",
                    kind="SA",
                    when=agora,
                    path=base / "c.csv",
                    result=None,
                ),
            ]
            grupos = group_runs(runs, load_parts())
            self.assertEqual(len(grupos), 2)
            self.assertEqual(len(grupos[0].runs) + len(grupos[1].runs), 3)
            self.assertEqual(max(len(g.runs) for g in grupos), 2)


class TestLayout(unittest.TestCase):
    """Layout da observacao -> diagrama Mermaid."""

    """Layout da observacao -> diagrama Mermaid."""

    def test_parse_aceita_varios_separadores(self):
        from src.layout import parse_layout

        texto = (
            "SA --> CABLE   # instrumento\n"
            "CABLE -> FILTER_01; FILTER_01 → CHAIN_01\n"
            "\n"
            "CHAIN_01 ==> LOAD50"
        )
        edges = parse_layout(texto)
        self.assertEqual(
            [(e.source, e.target) for e in edges],
            [
                ("SA", "CABLE"),
                ("CABLE", "FILTER_01"),
                ("FILTER_01", "CHAIN_01"),
                ("CHAIN_01", "LOAD50"),
            ],
        )
        self.assertEqual(parse_layout(None), [])
        self.assertEqual(parse_layout("linha sem seta"), [])

    def test_mermaid_usa_flowchart_e_labels_do_catalogo(self):
        from src.layout import parse_layout, to_mermaid
        from src.parts import load_parts

        edges = parse_layout("SA --> CABLE; CABLE --> FILTER_01")
        texto = to_mermaid(edges, load_parts(), title="UIRAPURU")
        self.assertIn("flowchart LR", texto)
        self.assertIn('SA["SA · FieldFox Spectrum Analyser"]', texto)
        self.assertIn("SA --> CABLE", texto)
        self.assertIn("CABLE --> FILTER_01", texto)
        self.assertIn("title: UIRAPURU", texto)

    def test_layout_da_campanha_e_valido(self):
        from src.layout import chain_text, parse_layout, unknown_labels
        from src.parts import load_parts

        campanha = Campaign.from_file(DEFAULT_CAMPAIGN)
        self.assertIsNotNone(campanha.layout, "campanha sem 'layout'")
        edges = parse_layout(campanha.layout)
        self.assertGreaterEqual(len(edges), 3)
        self.assertEqual(unknown_labels(edges, load_parts()), [])
        self.assertTrue(chain_text(edges).startswith("SA ->"))


# ---------------------------------------------------------------------------
# Y-factor (medidas de ruido)
# ---------------------------------------------------------------------------
NOISE_CAMPAIGN = ROOT / "campaigns" / "uirapuru_with_noise.json"


class TestYFactorTemperature(unittest.TestCase):
    """Conversao potencia quente/fria -> T_sys / NF (funcao pura)."""

    def test_recupera_a_temperatura_do_dut(self):
        # DUT com 3 dB de perda: T_dut = T0*(10**(3/10) - 1) ~= 289 K
        ganho_db = 30.0
        rbw = 1e6
        ganho = 10.0 ** (ganho_db / 10.0)
        t_dut = 290.0 * (10.0 ** (3.0 / 10.0) - 1.0)
        k = 1.380649e-23
        frio = watt_to_dbm(k * rbw * ganho * (290.0 + t_dut))
        quente = watt_to_dbm(k * rbw * ganho * (290.0 + t_dut + 9000.0))
        curvas = yfactor_temperatures(
            [quente], [frio], rbw, NoiseConfig(t_cold_k=290.0, path_gain_db=ganho_db)
        )
        self.assertAlmostEqual(curvas["system_temp_k"][0], t_dut, delta=2.0)
        self.assertAlmostEqual(curvas["noise_figure_db"][0], 3.0, delta=0.05)
        self.assertAlmostEqual(curvas["excess_temp_k"][0], 9000.0, delta=5.0)

    def test_temperatura_quente_dispensa_ganho(self):
        rbw = 1e6
        k = 1.380649e-23
        frio = watt_to_dbm(k * rbw * 290.0)
        quente = watt_to_dbm(k * rbw * (290.0 + 9000.0))
        curvas = yfactor_temperatures(
            [quente], [frio], rbw, NoiseConfig(t_cold_k=290.0, t_hot_k=9290.0)
        )
        self.assertAlmostEqual(curvas["system_temp_k"][0], 0.0, delta=1.0)
        self.assertAlmostEqual(curvas["noise_figure_db"][0], 0.0, delta=0.05)

    def test_exige_referencia_quente(self):
        with self.assertRaises(ValueError):
            yfactor_temperatures([-70.0], [-90.0], 1e6, NoiseConfig())

    def test_y_menor_que_um_vira_nan(self):
        curvas = yfactor_temperatures(
            [-90.0], [-70.0], 1e6, NoiseConfig(t_hot_k=9290.0)
        )
        self.assertFalse(math.isfinite(curvas["system_temp_k"][0]))
        self.assertFalse(math.isfinite(curvas["noise_figure_db"][0]))


class TestYFactorMeasurement(unittest.TestCase):
    """Medida completa no FieldFox simulado."""

    def setUp(self):
        self.client, self.instrument = make_simulated_client()
        self.tmp = TemporaryDirectory()
        self.measurements = Measurements(self.client, data_dir=self.tmp.name)

    def tearDown(self):
        self.client.disconnect()
        self.tmp.cleanup()

    def _config(self, ganho_db=30.0, points=51, duration=0.25):
        return MeasurementConfig(
            start_freq_hz=1000e6,
            stop_freq_hz=1300e6,
            rbw_hz=1e6,
            vbw_hz=100e3,
            num_points=points,
            duration_sec=duration,
            noise=NoiseConfig(t_cold_k=290.0, path_gain_db=ganho_db, average_points=5),
        )

    def test_mede_duas_fases_e_recupera_a_perda(self):
        self.instrument.set_device(
            {"kind": "flat", "il_db": 3.0, "floor_dbm": -96.0, "tones": []}
        )
        fases = []
        resultado = self.measurements.measure_yfactor(
            self._config(), on_phase=fases.append
        )
        self.assertIsNotNone(resultado)
        self.assertEqual(len(resultado.frequencies), 51)
        self.assertEqual(len(fases), 2)
        self.assertIn("FONTE ON", fases[0])
        self.assertIn("FONTE OFF", fases[1])
        self.assertGreaterEqual(resultado.sweep_count_hot, 1)
        self.assertGreaterEqual(resultado.sweep_count_cold, 1)
        # 3 dB de perda -> ~288 K de temperatura de ruido do DUT
        self.assertAlmostEqual(resultado.median_system_temp_k, 288.0, delta=15.0)
        self.assertAlmostEqual(resultado.median_noise_figure_db, 3.0, delta=0.2)

    def test_salva_csv_e_json_recarregaveis(self):
        resultado = self.measurements.measure_yfactor(
            self._config(), label="yf_teste", save=True
        )
        self.assertIsNotNone(resultado)
        itens = [item for item in discover(self.tmp.name) if item.tipo == "YFACTOR"]
        self.assertEqual(len(itens), 1)
        carregado = load_result(itens[0])
        self.assertEqual(carregado.label, "yf_teste")
        self.assertEqual(len(carregado.frequencies), 51)
        self.assertAlmostEqual(
            carregado.median_system_temp_k, resultado.median_system_temp_k, delta=1e-6
        )
        self.assertAlmostEqual(
            carregado.median_noise_figure_db,
            resultado.median_noise_figure_db,
            delta=1e-6,
        )


class TestYFactorCampaign(unittest.TestCase):
    """Etapa YFACTOR dentro da campanha."""

    def _step(self, **extra):
        dados = {
            "label": "yf_teste",
            "tipo": "YFactor",
            "start_freq_hz": 1000e6,
            "stop_freq_hz": 1300e6,
            "rbw_hz": 1e6,
            "num_points": 51,
            "duration_sec": 0.0,
            "pass_criteria": {"max_system_temp_k": 500},
        }
        dados.update(extra)
        return CampaignStep.from_dict(dados)

    def test_tipo_normalizado(self):
        self.assertEqual(self._step().tipo, "YFACTOR")
        with self.assertRaises(ValueError):
            CampaignStep.from_dict({"label": "x", "tipo": "S21"})

    def test_noise_config_vem_do_bloco_da_campanha(self):
        defaults = {
            "noise_config": {
                "T_COLD_K": 300.0,
                "SA_PATH_GAIN_DB": 31.5,
                "YF_AVERAGE_POINTS": 7,
            }
        }
        noise = self._step().noise_config(defaults)
        self.assertEqual(noise.t_cold_k, 300.0)
        self.assertEqual(noise.path_gain_db, 31.5)
        self.assertEqual(noise.average_points, 7)

    def test_campos_da_etapa_sobrepoem_o_bloco(self):
        defaults = {"noise_config": {"SA_PATH_GAIN_DB": 31.5}}
        noise = self._step(sa_path_gain_db=0.0).noise_config(defaults)
        self.assertEqual(noise.path_gain_db, 0.0)

    def test_janela_e_por_tempo_e_nao_por_varreduras(self):
        config = self._step(duration_sec=None).to_config({"duration_sec": 10.0})
        self.assertEqual(config.duration_sec, 10.0)
        self.assertIsNone(config.sweeps)
        self.assertIsNotNone(config.noise)
        with self.assertRaises(ValueError):
            self._step(sweeps=5).to_config({})

    def test_criterios_de_ruido(self):
        step = self._step(pass_criteria={"max_system_temp_k": 500})
        resultado = SimpleNamespace(
            median_system_temp_k=400.0,
            median_noise_figure_db=2.0,
            path_gain_db=31.5,
        )
        self.assertTrue(CampaignRunner.check_criteria(step, resultado))
        resultado.median_system_temp_k = 800.0
        self.assertFalse(CampaignRunner.check_criteria(step, resultado))

    def test_criterio_de_ganho_de_trajeto(self):
        step = self._step(
            pass_criteria={"max_system_temp_k": 500, "max_path_gain_db": 2.0}
        )
        resultado = SimpleNamespace(
            median_system_temp_k=100.0,
            median_noise_figure_db=1.0,
            path_gain_db=31.5,
        )
        self.assertFalse(CampaignRunner.check_criteria(step, resultado))
        resultado.path_gain_db = 0.0
        self.assertTrue(CampaignRunner.check_criteria(step, resultado))

    def test_campaign_runner_executa_e_resume(self):
        client, instrument = make_simulated_client()
        tmp = TemporaryDirectory()
        try:
            instrument.set_device(
                {"kind": "flat", "il_db": 2.0, "floor_dbm": -96.0, "tones": []}
            )
            measurements = Measurements(client, data_dir=tmp.name)
            campanha = Campaign.from_dict(
                {
                    "name": "ruido",
                    "defaults": {"num_points": 31, "duration_sec": 0.25},
                    "noise_config": {
                        "T_COLD_K": 290.0,
                        "SA_PATH_GAIN_DB": 30.0,
                        "YF_AVERAGE_POINTS": 5,
                    },
                    "steps": [
                        {
                            "label": "yf_teste",
                            "tipo": "YFactor",
                            "start_freq_hz": 1000e6,
                            "stop_freq_hz": 1300e6,
                            "rbw_hz": 1e6,
                            "pass_criteria": {"max_system_temp_k": 500},
                        }
                    ],
                }
            )
            runner = CampaignRunner(measurements, campanha, save=True)
            resultado = runner.run_next_step()
            self.assertIsNotNone(resultado)
            self.assertIsNone(resultado.error)
            self.assertTrue(resultado.passed)
            self.assertAlmostEqual(
                resultado.result.median_noise_figure_db, 2.0, delta=0.2
            )
            linha = resultado.describe()
            self.assertIn("T_sys", linha)
            self.assertIn("NF", linha)
            dicionario = resultado.to_dict()
            self.assertIn("t_sys_mediana_k", dicionario)
            self.assertEqual(dicionario["tipo"], "YFACTOR")
            self.assertEqual(len(discover(tmp.name)), 1)
        finally:
            client.disconnect()
            tmp.cleanup()

    def test_campanha_de_ruido_do_repositorio_carrega(self):
        campanha = Campaign.from_file(NOISE_CAMPAIGN)
        ruido = [step for step in campanha.steps if step.tipo == "YFACTOR"]
        self.assertEqual(len(ruido), 3)
        self.assertIn("noise_config", campanha.defaults)
        self.assertEqual(ruido[0].to_config(campanha.defaults).noise.path_gain_db, 31.5)
        baseline = campanha.steps[-1]
        self.assertEqual(baseline.to_config(campanha.defaults).noise.path_gain_db, 0.0)


class TestYFactorReportAndFigures(unittest.TestCase):
    def test_figura_de_ruido_tem_dois_paineis(self):
        import matplotlib

        matplotlib.use("Agg")
        from src.measurements import YFactorResult

        frequencias = [1.0e9 + i * 1e6 for i in range(10)]
        resultado = YFactorResult(
            frequencies=frequencias,
            hot_dbm=[-80.0] * 10,
            cold_dbm=[-95.0] * 10,
            y_factor=[31.6] * 10,
            y_db=[15.0] * 10,
            excess_temp_k=[9000.0] * 10,
            system_temp_k=[290.0] * 10,
            noise_figure_db=[3.0] * 10,
            rbw_hz=1e6,
            t_cold_k=290.0,
            path_gain_db=30.0,
        )
        step = CampaignStep.from_dict({"label": "yf", "tipo": "YFactor"})
        medidas = [StepResult(step=step, result=resultado, passed=True)]
        figura = figures.yfactor_plot(medidas)
        self.assertEqual(len(figura.axes), 2)
        with TemporaryDirectory() as tmp:
            caminhos = figures.save_all(medidas, tmp, {})
            nomes = [caminho.name for caminho in caminhos]
            self.assertIn("05_ruido_yfactor.png", nomes)
            self.assertEqual(len(nomes), 5)

    def test_figura_sem_ruido_nao_e_gerada(self):
        import matplotlib

        matplotlib.use("Agg")
        figura = figures.yfactor_plot([])
        self.assertEqual(len(figura.axes), 2)
        with TemporaryDirectory() as tmp:
            nomes = [c.name for c in figures.save_all([], tmp, {})]
            self.assertNotIn("05_ruido_yfactor.png", nomes)

    def test_relatorio_guarda_configuracao_de_ruido(self):
        campanha = Campaign.from_file(NOISE_CAMPAIGN)
        relatorio = report.build_report(campanha, [], instrument="SIM", modo="simulado")
        self.assertEqual(relatorio["configuracao_ruido"]["T_COLD_K"], 290.0)
        self.assertEqual(relatorio["configuracao_ruido"]["SA_PATH_GAIN_DB"], 31.5)


class TestQualidadeDasMedidas(unittest.TestCase):
    """Medida invalida nao e' reprovacao do DUT; T_sys tem uma so' fonte."""

    @staticmethod
    def _yfactor(y_db, t_sys, nf, excesso=None, path_gain=None):
        from src.measurements import YFactorResult

        frequencias = [1.0e9 + i * 1e6 for i in range(5)]
        return YFactorResult(
            frequencies=frequencias,
            hot_dbm=[-50.0] * 5,
            cold_dbm=[-70.0] * 5,
            y_factor=[10.0 ** (y_db / 10.0)] * 5,
            y_db=[y_db] * 5,
            excess_temp_k=[excesso if excesso is not None else 5000.0] * 5,
            system_temp_k=[t_sys] * 5,
            noise_figure_db=[nf] * 5,
            rbw_hz=1e6,
            t_cold_k=290.0,
            path_gain_db=path_gain,
        )

    def _etapa(self, resultado, criterios=None, label="yf"):
        step = CampaignStep.from_dict(
            {"label": label, "tipo": "YFactor", "pass_criteria": criterios or {}}
        )
        return StepResult(step=step, result=resultado, passed=False)

    def test_fases_invertidas_e_invalida(self):
        diagnostico = report.diagnose_noise(
            self._yfactor(-5.0, float("nan"), float("nan"))
        )
        self.assertEqual(diagnostico.status, "fases_invertidas")
        self.assertFalse(diagnostico.valid)

    def test_fonte_off_e_invalida(self):
        diagnostico = report.diagnose_noise(self._yfactor(0.0, 1.8e6, 38.0))
        self.assertEqual(diagnostico.status, "fonte_off")
        self.assertFalse(diagnostico.valid)

    def test_ganho_inconsistente_detecta_enr_absurdo(self):
        resultado = self._yfactor(9.6, 141724.0, 26.9, path_gain=31.5)
        diagnostico = report.diagnose_noise(resultado, max_system_temp_k=500.0)
        self.assertEqual(diagnostico.status, "ganho_inconsistente")
        self.assertFalse(diagnostico.valid)
        # a mensagem precisa dizer o que corrigir
        self.assertIn("SA_PATH_GAIN_DB", diagnostico.detail)

    def test_medida_boa_e_valida(self):
        resultado = self._yfactor(15.0, 290.0, 3.0, excesso=9000.0)
        diagnostico = report.diagnose_noise(resultado, max_system_temp_k=500.0)
        self.assertTrue(diagnostico.valid)

    def test_resumo_ignora_medidas_invalidas(self):
        boas = [self._etapa(self._yfactor(15.0, 290.0, 3.0, excesso=9000.0))]
        ruins = [
            self._etapa(self._yfactor(-5.0, float("nan"), float("nan"))),
            self._etapa(self._yfactor(9.6, 141724.0, 26.9, path_gain=31.5)),
        ]
        resumo = report.noise_summary(boas + ruins)
        self.assertEqual(resumo["medidas"], 3)
        self.assertEqual(resumo["validas"], 1)
        self.assertAlmostEqual(resumo["t_sys_k"], 290.0, delta=1.0)
        self.assertIn("290 K", resumo["texto"])

    def test_resumo_sem_medida_valida_nao_inventa_t_sys(self):
        ruins = [
            self._etapa(self._yfactor(-5.0, float("nan"), float("nan"))),
            self._etapa(self._yfactor(9.6, 141724.0, 26.9, path_gain=31.5)),
        ]
        resumo = report.noise_summary(ruins)
        self.assertEqual(resumo["validas"], 0)
        self.assertIsNone(resumo["t_sys_k"])
        self.assertIn("nao determinado", resumo["texto"])

    def test_vswr_saturado_e_medida_invalida(self):
        traco = VSWRTraceResult(
            frequencies=[960e6, 1000e6],
            vswr=[33.0, 33.0],
            return_loss_db=[0.52, 0.53],
            timestamp=0.0,
            max_vswr=33.0,
            min_return_loss_db=0.52,
        )
        self.assertTrue(report.vswr_is_open(traco))
        step = CampaignStep.from_dict({"label": "cabo", "tipo": "VSWR"})
        outcome = StepResult(step=step, result=traco, passed=False)
        self.assertIsNotNone(report.invalid_reason(outcome))

    def test_cabo_bom_nao_e_medida_invalida(self):
        traco = VSWRTraceResult(
            frequencies=[960e6, 1000e6],
            vswr=[1.05, 1.10],
            return_loss_db=[26.0, 20.0],
            timestamp=0.0,
            max_vswr=1.10,
            min_return_loss_db=20.0,
        )
        self.assertFalse(report.vswr_is_open(traco))

    def test_cenario_de_ganho_escala_t_sys(self):
        resultado = self._yfactor(9.62, 141724.0, 26.9, excesso=1.154e6, path_gain=31.5)
        linhas = report.noise_gain_scenarios(resultado, [31.5, 41.5])
        self.assertEqual([round(item["ganho_db"], 1) for item in linhas], [31.5, 41.5])
        atual, mais_dez = linhas
        self.assertIsNotNone(atual["t_sys_k"])
        self.assertAlmostEqual(atual["t_sys_k"] / mais_dez["t_sys_k"], 10.0, delta=1.0)
        self.assertAlmostEqual(atual["enr_db"] - mais_dez["enr_db"], 10.0, delta=0.05)

    def test_diagnostico_indica_ganho_sugerido_e_teto(self):
        resultado = self._yfactor(9.62, 141724.0, 26.9, excesso=1.154e6, path_gain=31.5)
        diagnostico = report.diagnose_noise(resultado, max_system_temp_k=500.0)
        self.assertEqual(diagnostico.status, "ganho_inconsistente")
        self.assertAlmostEqual(diagnostico.gain_suggested_db, 54.0, delta=1.0)
        self.assertAlmostEqual(diagnostico.gain_max_db, 58.4, delta=1.0)
        self.assertIn("LNAs", diagnostico.detail)

    def test_nf_da_fase_fria_usa_o_nivel_absoluto(self):
        import math

        resultado = self._yfactor(9.62, 141724.0, 26.9, excesso=1.154e6, path_gain=31.5)
        # _yfactor grava cold = -70 dBm com RBW de 1 MHz
        nf = report.cold_level_nf_db(resultado, 76.9)
        esperado = -70.0 + 174.0 - 10.0 * math.log10(1e6) - 76.9
        self.assertAlmostEqual(nf, esperado, delta=0.01)
        self.assertLess(nf, 0.0)  # NF negativo = ganho impossivel para esse nivel

    def test_diagnostico_compara_ganho_da_cadeia(self):
        resultado = self._yfactor(9.62, 141724.0, 26.9, excesso=1.154e6, path_gain=31.5)
        diagnostico = report.diagnose_noise(
            resultado, max_system_temp_k=500.0, chain_gain_db=76.9
        )
        self.assertEqual(diagnostico.chain_gain_db, 76.9)
        self.assertLess(diagnostico.cold_nf_implied_db, 0.0)
        self.assertIn("impossivel", diagnostico.detail)
        self.assertIn("76.9", diagnostico.detail)
        dados = diagnostico.as_dict()
        self.assertEqual(dados["ganho_cadeia_db"], 76.9)
        self.assertLess(dados["nf_fase_fria_db"], 0.0)

    def test_cadeia_compativel_nao_gera_aviso_de_nf_negativo(self):
        resultado = self._yfactor(9.62, 141724.0, 26.9, excesso=1.154e6, path_gain=31.5)
        diagnostico = report.diagnose_noise(
            resultado, max_system_temp_k=500.0, chain_gain_db=20.0
        )
        self.assertGreater(diagnostico.cold_nf_implied_db, 0.0)
        self.assertNotIn("impossivel", diagnostico.detail)

    def test_figura_de_ruido_omite_curva_invalida(self):
        import matplotlib

        matplotlib.use("Agg")
        boa = self._etapa(self._yfactor(15.0, 290.0, 3.0, excesso=9000.0), label="boa")
        ruim = self._etapa(
            self._yfactor(-5.0, float("nan"), float("nan")), label="ruim"
        )
        figura = figures.yfactor_plot([boa, ruim], com_y=True)
        self.assertEqual(len(figura.axes), 3)
        # painel de T_sys tem so' a medida valida + limite/titulo
        rotulos_t = figura.axes[1].get_legend_handles_labels()[1]
        self.assertEqual(len(rotulos_t), 1)


if __name__ == "__main__":
    unittest.main()
