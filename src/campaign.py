"""
Campanhas de medicao: definicao em arquivo (JSON) + motor de execucao.

Uma campanha e' uma lista de etapas; cada etapa descreve **uma** medida:

    {
      "label": "SA_filtro01_load",
      "tipo": "SA",                      // "SA" ou "VSWR"
      "descricao": "SA: filtro01 + load",
      "duration_sec": 300,               // janela de aquisicao (s)
      "start_freq_hz": 960e6,            // opcional (senao usa defaults)
      "stop_freq_hz": 1360e6,
      "rbw_hz": 20000, "vbw_hz": 100000, "num_points": 1001,
      "averages": 1,
      "pass_criteria": {"max_vswr": 2.0, "min_return_loss_db": 9.5},
      "dev": {...}                       // perfil do DUT (apenas no simulador)
    }

O mesmo motor (`CampaignRunner`) e' usado pela CLI (`src/main.py`) e pelo
notebook: na CLI as etapas rodam em sequencia; no notebook cada chamada de
`run_next_step()` executa **uma** etapa e devolve o controle ao usuario.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from .measurements import MeasurementConfig, Measurements
except ImportError:  # execucao como script
    from src.measurements import MeasurementConfig, Measurements

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CAMPAIGN = ROOT / "campaigns" / "uirapuru.json"

_MISSING = object()


@dataclass
class CampaignStep:
    """Uma etapa (medida) da campanha."""

    label: str
    tipo: str  # "SA" ou "VSWR"
    descricao: str = ""
    start_freq_hz: float | None = None
    stop_freq_hz: float | None = None
    rbw_hz: float | None = None
    vbw_hz: float | None = None
    num_points: int | None = None
    duration_sec: float | None = None
    #: numero de varreduras (etapas de cabo/CAT); mutuamente exclusivo com
    #: ``duration_sec`` (etapas SA)
    sweeps: int | None = None
    averages: int | None = None
    #: modo do instrumento para medidas de cabo (VSWR): CAT (padrao), NA ou AUTO
    vswr_mode: str | None = None
    #: componente medido (label de ``data/parts.json``); usado para comparar
    #: apenas medidas do mesmo componente entre execucoes
    component: str | None = None
    pass_criteria: dict[str, Any] | None = None
    dev: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        self.tipo = self.tipo.strip().upper()
        if self.tipo not in ("SA", "VSWR"):
            raise ValueError(
                f"tipo de etapa invalido: {self.tipo!r} (use 'SA' ou 'VSWR')"
            )

    def pick(self, key: str, defaults: dict[str, Any]) -> Any:
        value = getattr(self, key, None)
        if value is not None:
            return value
        return defaults.get(key)

    def to_config(self, defaults: dict[str, Any]) -> MeasurementConfig:
        """Converte a etapa + defaults da campanha em MeasurementConfig.

        Regra de janela de aquisicao:

        * etapa **SA** -> ``duration_sec`` (segundos); ``sweeps`` e' recusado;
        * etapa **VSWR** (cabo, modo CAT) -> ``sweeps`` (numero de varreduras);
          ``duration_sec`` na propria etapa e' recusado.
        """
        inicio = self.pick("start_freq_hz", defaults)
        fim = self.pick("stop_freq_hz", defaults)
        if inicio is None or fim is None:
            raise ValueError(
                f"etapa '{self.label}': defina start_freq_hz e stop_freq_hz "
                "(na etapa ou em defaults)"
            )

        if self.tipo == "SA":
            if self.sweeps is not None:
                raise ValueError(
                    f"etapa '{self.label}' e' SA: use duration_sec (segundos), "
                    "nao sweeps"
                )
            duracao = float(self.pick("duration_sec", defaults) or 0.0)
            sweeps = None
        else:  # VSWR / cabo
            if self.duration_sec is not None:
                raise ValueError(
                    f"etapa '{self.label}' e' de cabo: use sweeps (numero de "
                    "varreduras), nao duration_sec"
                )
            valor = self.sweeps if self.sweeps is not None else defaults.get("sweeps")
            sweeps = int(valor) if valor else 1
            duracao = 0.0

        return MeasurementConfig(
            start_freq_hz=float(inicio),
            stop_freq_hz=float(fim),
            rbw_hz=float(self.pick("rbw_hz", defaults) or 20e3),
            vbw_hz=float(self.pick("vbw_hz", defaults) or 100e3),
            num_points=int(self.pick("num_points", defaults) or 1001),
            detector_mode=str(defaults.get("detector_mode", "POS")),
            duration_sec=duracao,
            averages=int(self.pick("averages", defaults) or 1),
            sweeps=sweeps,
            vswr_mode=str(self.pick("vswr_mode", defaults) or "CAT"),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CampaignStep:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass
class Campaign:
    """Campanha carregada de um arquivo."""

    name: str
    description: str = ""
    defaults: dict[str, Any] = field(default_factory=dict)
    steps: list[CampaignStep] = field(default_factory=list)
    source: str | None = None
    #: layout da observacao ("SA --> CABLE; CABLE --> FILTER_01") com labels
    #: de ``data/parts.json``; usado para gerar o diagrama Mermaid
    layout: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], source: str | None = None) -> Campaign:
        steps = [CampaignStep.from_dict(item) for item in data.get("steps", [])]
        if not steps:
            raise ValueError("campanha sem etapas ('steps')")
        return cls(
            name=data.get("name", "campanha"),
            description=data.get("description", ""),
            defaults=dict(data.get("defaults", {})),
            steps=steps,
            source=source,
            layout=data.get("layout"),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> Campaign:
        path = Path(path)
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls.from_dict(data, source=str(path))

    def apply_overrides(
        self,
        duration_sec: float | None = None,
        start_freq_hz: float | None = None,
        stop_freq_hz: float | None = None,
        rbw_hz: float | None = None,
        num_points: int | None = None,
        vswr_mode: str | None = None,
        sweeps: int | None = None,
    ) -> None:
        """Sobrescreve os defaults da campanha (parametros de linha de comando)."""
        overrides = {
            "duration_sec": duration_sec,
            "start_freq_hz": start_freq_hz,
            "stop_freq_hz": stop_freq_hz,
            "rbw_hz": rbw_hz,
            "num_points": num_points,
            "vswr_mode": vswr_mode,
            "sweeps": sweeps,
        }
        for key, value in overrides.items():
            if value is not None:
                self.defaults[key] = value

    def subset(self, labels: Sequence[str] | None = None) -> Campaign:
        """Nova campanha apenas com as etapas indicadas (por label)."""
        if not labels:
            return self
        wanted = {label.strip().lower() for label in labels}
        chosen = [step for step in self.steps if step.label.lower() in wanted]
        faltando = wanted - {step.label.lower() for step in chosen}
        if faltando:
            raise ValueError(f"etapas nao encontradas na campanha: {sorted(faltando)}")
        return Campaign(
            self.name,
            self.description,
            dict(self.defaults),
            chosen,
            self.source,
            self.layout,
        )


@dataclass
class StepResult:
    """Resultado de uma etapa executada."""

    step: CampaignStep
    result: Any = None
    passed: bool | None = None
    error: str | None = None
    started: float = 0.0
    finished: float = 0.0
    skipped: bool = False
    interrupted: bool = False

    @property
    def ok(self) -> bool:
        if self.skipped:
            return True
        return (
            self.error is None and self.result is not None and self.passed is not False
        )

    @property
    def elapsed_s(self) -> float:
        return max(0.0, self.finished - self.started)

    def describe(self) -> str:
        """Linha de resumo em texto."""
        if self.skipped:
            return f"{self.step.label:<32} PULADO"
        if self.error:
            return f"{self.step.label:<32} FALHOU  {self.error}"
        result = self.result
        if result is None:
            return f"{self.step.label:<32} sem resultado"
        parcial = " (interrompido)" if self.interrupted else ""
        if self.step.tipo == "VSWR":
            status = "-" if self.passed is None else ("PASS" if self.passed else "FAIL")
            return (
                f"{self.step.label:<32} VSWR max {result.max_vswr:5.3f} @ "
                f"{result.freq_at_max_vswr_hz / 1e6:7.1f} MHz | RL min "
                f"{result.min_return_loss_db:5.2f} dB | {result.sweep_count} varreduras "
                f"| {self.elapsed_s:5.1f} s | {status}{parcial}"
            )
        peak_f, peak_p = result.peak()
        return (
            f"{self.step.label:<32} pico {peak_p:7.2f} dBm @ {peak_f / 1e6:7.1f} MHz | "
            f"{result.sweep_count} varreduras | {self.elapsed_s:5.1f} s{parcial}"
        )

    def to_dict(self) -> dict[str, Any]:
        """Resumo serializavel (relatorio JSON)."""
        base: dict[str, Any] = {
            "label": self.step.label,
            "tipo": self.step.tipo,
            "descricao": self.step.descricao,
            "componente": self.step.component or self.step.descricao,
            "duracao_s": self.step.duration_sec,
            "sweeps": self.step.sweeps,
            "tempo_aquisicao_s": round(self.elapsed_s, 2),
            "aprovado": self.passed,
            "pulado": self.skipped,
            "interrompido": self.interrupted,
        }
        if self.error:
            base["erro"] = self.error
            return base
        result = self.result
        if result is None:
            return base
        if self.step.tipo == "VSWR":
            base.update(
                {
                    "max_vswr": result.max_vswr,
                    "freq_max_vswr_hz": result.freq_at_max_vswr_hz,
                    "min_return_loss_db": result.min_return_loss_db,
                    "mean_vswr": result.mean_vswr,
                    "varreduras": result.sweep_count,
                }
            )
        else:
            peak_f, peak_p = result.peak()
            base.update(
                {
                    "pico_dbm": peak_p,
                    "pico_freq_hz": peak_f,
                    "nivel_medio_dbm": _mean(result.mean_dbm or result.power_dbm),
                    "varreduras": result.sweep_count,
                    "pontos": len(result.frequencies),
                }
            )
        return base


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class CampaignRunner:
    """Executa etapas da campanha, uma por vez ou todas em sequencia."""

    def __init__(
        self,
        measurements: Measurements,
        campaign: Campaign,
        save: bool = True,
        progress: Callable[[int, float, float], None] | None = None,
        on_step: Callable[[StepResult], None] | None = None,
    ):
        self.measurements = measurements
        self.campaign = campaign
        self.save = save
        self.progress = progress
        self.on_step = on_step
        self.results: list[StepResult] = []
        self._index = 0

    # -- estado ------------------------------------------------------------
    @property
    def index(self) -> int:
        return self._index

    @property
    def total(self) -> int:
        return len(self.campaign.steps)

    @property
    def done(self) -> bool:
        return self._index >= self.total

    @property
    def remaining(self) -> list[CampaignStep]:
        return self.campaign.steps[self._index :]

    @property
    def next_step(self) -> CampaignStep | None:
        return None if self.done else self.campaign.steps[self._index]

    def reset(self) -> None:
        """Zera o progresso (mantem os resultados ja' obtidos)."""
        self._index = 0

    def step_by_label(self, label: str) -> CampaignStep:
        for step in self.campaign.steps:
            if step.label.lower() == label.strip().lower():
                return step
        raise KeyError(f"etapa desconhecida: {label}")

    # -- execucao ----------------------------------------------------------
    def _apply_simulated_device(self, step: CampaignStep) -> None:
        """No simulador, troca o DUT conforme a etapa (no hardware e' no-op)."""
        simulator = getattr(self.measurements.client, "simulator", None)
        if simulator is None:
            return
        device = step.dev or self.campaign.defaults.get("dev")
        if device:
            simulator.set_device(device)

    def run_step(
        self, step: CampaignStep, should_stop: Callable[[], bool] | None = None
    ) -> StepResult:
        """Executa uma etapa: janela de aquisicao de ``duration_sec`` segundos."""
        import time

        config = step.to_config(self.campaign.defaults)
        self._apply_simulated_device(step)

        outcome = StepResult(step=step, started=time.time())
        try:
            if step.tipo == "SA":
                outcome.result = self.measurements.measure_spectrum(
                    config,
                    duration_sec=config.duration_sec,
                    label=step.label if self.save else None,
                    save=self.save,
                    progress=self.progress,
                    should_stop=should_stop,
                )
            else:
                outcome.result = self.measurements.measure_vswr_trace(
                    config,
                    duration_sec=config.duration_sec,
                    label=step.label if self.save else None,
                    save=self.save,
                    progress=self.progress,
                    should_stop=should_stop,
                )
            if outcome.result is None:
                outcome.error = "medida sem resultado (verifique o instrumento)"
            else:
                outcome.passed = self.check_criteria(step, outcome.result)
        except Exception as exc:  # noqa: BLE001 - registra e segue para a proxima
            outcome.error = str(exc)
        finally:
            outcome.finished = time.time()
            duracao = config.duration_sec or 0.0
            if outcome.result is not None:
                if config.sweeps:
                    # janela por varreduras: interrompida se faltou alguma
                    obtidas = int(getattr(outcome.result, "sweep_count", 0) or 0)
                    outcome.interrupted = obtidas < int(config.sweeps)
                elif duracao > 0:
                    outcome.interrupted = outcome.elapsed_s + 1.0 < duracao
            self.results.append(outcome)
            if self.on_step:
                self.on_step(outcome)
        return outcome

    def run_next_step(
        self, should_stop: Callable[[], bool] | None = None
    ) -> StepResult | None:
        """Executa a proxima etapa pendente (None quando a campanha terminou)."""
        step = self.next_step
        if step is None:
            return None
        self._index += 1
        return self.run_step(step, should_stop=should_stop)

    def skip_next_step(self, reason: str = "pulada pelo operador") -> StepResult | None:
        """Marca a proxima etapa como pulada, sem tocar no instrumento."""
        import logging
        import time

        step = self.next_step
        if step is None:
            return None
        self._index += 1
        agora = time.time()
        outcome = StepResult(step=step, started=agora, finished=agora, skipped=True)
        outcome.error = None
        outcome.passed = None
        logging.getLogger("campanha").info("etapa '%s' pulada (%s)", step.label, reason)
        self.results.append(outcome)
        if self.on_step:
            self.on_step(outcome)
        return outcome

    def run_all(self, stop_on_error: bool = False) -> list[StepResult]:
        """Executa todas as etapas restantes, em sequencia."""
        outcomes: list[StepResult] = []
        while not self.done:
            outcome = self.run_next_step()
            if outcome is None:
                break
            outcomes.append(outcome)
            if stop_on_error and outcome.error:
                break
        return outcomes

    # -- criterios ---------------------------------------------------------
    @staticmethod
    def check_criteria(step: CampaignStep, result: Any) -> bool | None:
        """Avalia ``pass_criteria`` (None = etapa sem criterio)."""
        criteria = step.pass_criteria or {}
        if not criteria:
            return None

        if step.tipo == "VSWR":
            vswr = getattr(result, "max_vswr", getattr(result, "vswr", None))
            ret_loss = getattr(
                result, "min_return_loss_db", getattr(result, "return_loss_db", None)
            )
            if "max_vswr" in criteria and vswr > criteria["max_vswr"]:
                return False
            if (
                "min_return_loss_db" in criteria
                and ret_loss < criteria["min_return_loss_db"]
            ):
                return False
            return True

        peak_freq, peak_level = result.peak()
        avg = _mean(result.mean_dbm or result.power_dbm)
        limits = {
            "min_peak_dbm": peak_level,
            "max_peak_dbm": peak_level,
            "min_avg_dbm": avg,
            "max_avg_dbm": avg,
        }
        for key, value in limits.items():
            if key not in criteria:
                continue
            if key.startswith("min") and value < criteria[key]:
                return False
            if key.startswith("max") and value > criteria[key]:
                return False
        return True
