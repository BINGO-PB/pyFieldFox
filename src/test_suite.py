"""
Compatibilidade: suite de testes montada em codigo sobre o motor de campanhas.

A forma recomendada e' descrever a campanha em JSON (``campaigns/*.json``) e
usar ``src.main`` ou ``src.campaign.CampaignRunner``. Esta classe existe para
quem preferir montar os casos em Python e para os scripts antigos.

Exemplo:
    from src.test_suite import TestCase, RFReceiverTestSuite
    from src.measurements import MeasurementConfig

    caso = TestCase("VSWR_cabo", "cabo de teste", "VSWR",
                    MeasurementConfig(960e6, 1360e6), duration_sec=60)
    suite = RFReceiverTestSuite(scpi_config)
    suite.connect()
    suite.run_test_suite([caso])
    print(suite.generate_summary())
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.campaign import (
    DEFAULT_CAMPAIGN,
    Campaign,
    CampaignRunner,
    CampaignStep,
    StepResult,
)
from src.data_storage import MeasurementDatabase, MeasurementReporter
from src.measurements import MeasurementConfig, Measurements
from src.report import format_summary
from src.scpi_client import SCPIClient, SCPIConfig

logger = logging.getLogger(__name__)


@dataclass
class TestCase:
    """Um caso de teste descrito em codigo (equivalente a uma etapa)."""

    name: str
    description: str
    measurement_type: str  # "VSWR" | "SA"
    config: MeasurementConfig
    pass_criteria: dict[str, Any] | None = None
    label: str | None = None
    duration_sec: float | None = None

    def to_step(self) -> CampaignStep:
        return CampaignStep(
            label=self.label or self.name,
            tipo=self.measurement_type,
            descricao=self.description,
            start_freq_hz=self.config.start_freq_hz,
            stop_freq_hz=self.config.stop_freq_hz,
            rbw_hz=self.config.rbw_hz,
            vbw_hz=self.config.vbw_hz,
            num_points=self.config.num_points,
            duration_sec=(
                self.duration_sec
                if self.duration_sec is not None
                else self.config.duration_sec
            ),
            averages=self.config.averages,
            pass_criteria=self.pass_criteria,
        )


class RFReceiverTestSuite:
    """Roda uma lista de ``TestCase`` usando o motor de campanha."""

    def __init__(
        self,
        scpi_config: SCPIConfig,
        client: SCPIClient | None = None,
        data_dir: str | None = None,
    ):
        self.scpi_config = scpi_config
        self.scpi_client = client or SCPIClient(scpi_config)
        self.data_dir = str(data_dir or "data")
        self.measurements = Measurements(self.scpi_client, data_dir=self.data_dir)
        self.database = MeasurementDatabase(self.data_dir)
        self.reporter = MeasurementReporter()
        self.results: list[StepResult] = []
        self.save_measurements = True

    # -- conexao -----------------------------------------------------------
    def connect(self) -> bool:
        if not getattr(self.scpi_client, "connected", False):
            if not self.scpi_client.connect():
                logger.error("Failed to connect to instrument")
                return False
        idn = self.scpi_client.get_idn()
        if idn:
            logger.info("Instrument: %s", idn)
        return True

    def disconnect(self) -> None:
        self.scpi_client.disconnect()

    # -- execucao ----------------------------------------------------------
    def run_test_suite(
        self,
        test_cases: Sequence[TestCase],
        stop_on_error: bool = False,
    ) -> dict[str, bool]:
        passos = [caso.to_step() for caso in test_cases]
        campanha = Campaign(
            name="suite",
            description="casos definidos em codigo",
            defaults={},
            steps=passos,
        )
        runner = CampaignRunner(
            self.measurements, campanha, save=self.save_measurements
        )
        self.results = runner.run_all(stop_on_error=stop_on_error)
        return {
            outcome.step.label: (outcome.error is None and outcome.passed is not False)
            for outcome in self.results
        }

    def run_test_case(self, test_case: TestCase) -> bool:
        resultados = self.run_test_suite([test_case])
        return all(resultados.values())

    # -- relatorios --------------------------------------------------------
    @property
    def test_results(self) -> dict[str, dict[str, Any]]:
        return {outcome.step.label: outcome.to_dict() for outcome in self.results}

    def generate_summary(self) -> str:
        return format_summary(self.results)

    def save_results(self, suite_name: str = "RF_Test") -> bool:
        payload = {outcome.step.label: outcome.to_dict() for outcome in self.results}
        return self.database.save_test_report(suite_name, payload)


def create_default_test_suite(
    campaign_path: str | Path | None = None,
) -> list[TestCase]:
    """Casos a partir do arquivo de campanha (padrao: campaigns/uirapuru.json)."""
    campanha = Campaign.from_file(campaign_path or DEFAULT_CAMPAIGN)
    casos: list[TestCase] = []
    for step in campanha.steps:
        config = step.to_config(campanha.defaults)
        casos.append(
            TestCase(
                name=step.label,
                description=step.descricao or step.label,
                measurement_type=step.tipo,
                config=config,
                pass_criteria=step.pass_criteria,
                label=step.label,
                duration_sec=config.duration_sec,
            )
        )
    return casos
