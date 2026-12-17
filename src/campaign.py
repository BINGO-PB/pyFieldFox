"""
Campanhas de medicao: definicao em arquivo (JSON) + motor de execucao.

Uma campanha e' uma lista de etapas; cada etapa descreve **uma** medida:

    {
      "label": "SA_filtro01_load",
      "tipo": "SA",                      // "SA", "VSWR" ou "YFACTOR"
      "descricao": "SA: filtro01 + load",
      "duration_sec": 300,               // janela de aquisicao (s)
      "start_freq_hz": 960e6,            // opcional (senao usa defaults)
      "stop_freq_hz": 1360e6,
      "rbw_hz": 20000, "vbw_hz": 100000, "num_points": 1001,
      "averages": 1,
      "pass_criteria": {"max_vswr": 2.0, "min_return_loss_db": 9.5},
      "dev": {...}                       // perfil do DUT (apenas no simulador)
    }

Etapas ``YFACTOR`` (ruido) fazem **duas** aquisicoes SA: fonte de ruido ligada
(quente) e desligada (fria). Os parametros de ruido vem do bloco
``noise_config`` da campanha (ou de campos na propria etapa):
``T_COLD_K``, ``SA_PATH_GAIN_DB``, ``YF_AVERAGE_POINTS``, ``T_HOT_K``/``ENR_DB``.

O mesmo motor (`CampaignRunner`) e' usado pela CLI (`src/main.py`) e pelo
notebook: na CLI as etapas rodam em sequencia; no notebook cada chamada de
`run_next_step()` executa **uma** etapa e devolve o controle ao usuario.
`run_queued_step(step)` faz o mesmo para uma etapa **qualquer** ainda pendente,
o que permite ao painel rodar a fila na ordem escolhida pelo operador.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from .measurements import MeasurementConfig, Measurements, NoiseConfig
except ImportError:  # execucao como script
    from src.measurements import MeasurementConfig, Measurements, NoiseConfig

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CAMPAIGN = ROOT / "campaigns" / "uirapuru.json"

_MISSING = object()

#: tipos de etapa aceitos
STEP_TYPES = ("SA", "VSWR", "YFACTOR")


def normalize_step_type(tipo: str) -> str:
    """Normaliza o tipo de etapa ("y-factor", "YFactor" -> "YFACTOR")."""
    texto = str(tipo).strip().upper().replace("-", "").replace("_", "")
    aliases = {"YFACTOR": "YFACTOR", "NOISE": "YFACTOR", "NF": "YFACTOR"}
    texto = aliases.get(texto, texto)
    if texto not in STEP_TYPES:
        raise ValueError(
            f"tipo de etapa invalido: {tipo!r} (use 'SA', 'VSWR' ou 'YFACTOR')"
        )
    return texto


@dataclass
class CampaignStep:
    """Uma etapa (medida) da campanha."""

    label: str
    tipo: str  # "SA", "VSWR" ou "YFACTOR"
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
    #: instrucao operacional (ex.: "ligue a fonte de ruido durante a varredura")
    comment: str | None = None
    #: cadeia da etapa ("NOISE --> FILTER_01; FILTER_01 --> CABLE_01; ..."),
    #: com labels de ``data/parts.json``. No Y-factor documenta o que entra no
    #: ganho do caminho (ex.: o BOX com os LNAs).
    layout: str | None = None
    #: ganho medido (dB) da cadeia declarada em ``layout``, tipicamente obtido
    #: dos .s2p dos componentes (BOX = LNAs + isolador + filtro). Serve de
    #: conferencia contra ``SA_PATH_GAIN_DB``: se os dois divergirem, o T_sys
    #: sai errado pelos mesmos dB.
    chain_gain_db: float | None = None
    # -- parametros do Y-factor (sobrepoem ``noise_config`` da campanha) -----
    t_cold_k: float | None = None
    sa_path_gain_db: float | None = None
    yf_average_points: int | None = None
    t_hot_k: float | None = None
    enr_db: float | None = None

    def __post_init__(self) -> None:
        self.tipo = normalize_step_type(self.tipo)

    def pick(self, key: str, defaults: dict[str, Any]) -> Any:
        value = getattr(self, key, None)
        if value is not None:
            return value
        return defaults.get(key)

    def noise_config(self, defaults: dict[str, Any]) -> NoiseConfig:
        """Parametros de ruido da etapa, caindo em ``noise_config``/defaults.

        Chaves aceitas no JSON (case-insensitive): ``T_COLD_K``,
        ``SA_PATH_GAIN_DB``, ``YF_AVERAGE_POINTS``/``YF_AVG_POINTS``,
        ``T_HOT_K``, ``ENR_DB``.
        """
        bruto: dict[str, Any] = {}
        for fonte in (defaults.get("noise_config") or {}, defaults):
            if isinstance(fonte, dict):
                bruto.update({str(k).lower(): v for k, v in fonte.items()})

        def escolher(atributo: str, *chaves: str) -> Any:
            valor = getattr(self, atributo, None)
            if valor is not None:
                return valor
            for chave in chaves:
                if bruto.get(chave) is not None:
                    return bruto[chave]
            return None

        t_cold = escolher("t_cold_k", "t_cold_k")
        ganho = escolher("sa_path_gain_db", "sa_path_gain_db", "path_gain_db")
        pontos = escolher("yf_average_points", "yf_average_points", "yf_avg_points")
        t_hot = escolher("t_hot_k", "t_hot_k")
        enr = escolher("enr_db", "enr_db", "noise_source_enr_db")
        return NoiseConfig(
            t_cold_k=float(t_cold) if t_cold is not None else 290.0,
            path_gain_db=float(ganho) if ganho is not None else None,
            average_points=int(pontos) if pontos else 1,
            t_hot_k=float(t_hot) if t_hot else None,
            enr_db=float(enr) if enr is not None else None,
        )

    def to_config(self, defaults: dict[str, Any]) -> MeasurementConfig:
        """Converte a etapa + defaults da campanha em MeasurementConfig.

        Regra de janela de aquisicao:

        * etapa **SA** -> ``duration_sec`` (segundos); ``sweeps`` e' recusado;
        * etapa **VSWR** (cabo, modo CAT) -> ``sweeps`` (numero de varreduras);
          ``duration_sec`` na propria etapa e' recusado;
        * etapa **YFACTOR** (ruido) -> ``duration_sec`` **por fase** (quente e
          fria), logo o tempo total e' o dobro.
        """
        inicio = self.pick("start_freq_hz", defaults)
        fim = self.pick("stop_freq_hz", defaults)
        if inicio is None or fim is None:
            raise ValueError(
                f"etapa '{self.label}': defina start_freq_hz e stop_freq_hz "
                "(na etapa ou em defaults)"
            )

        if self.tipo in ("SA", "YFACTOR"):
            if self.sweeps is not None:
                raise ValueError(
                    f"etapa '{self.label}' e' {self.tipo}: use duration_sec "
                    "(segundos), nao sweeps"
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

        ruido = self.noise_config(defaults) if self.tipo == "YFACTOR" else None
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
            noise=ruido,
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
        defaults = dict(data.get("defaults", {}))
        # o bloco "noise_config" (topo do arquivo) e' guardado junto dos
        # defaults para que ``CampaignStep.noise_config`` o encontre
        if data.get("noise_config"):
            defaults["noise_config"] = dict(data["noise_config"])
        return cls(
            name=data.get("name", "campanha"),
            description=data.get("description", ""),
            defaults=defaults,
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
        """Sobrescreve os parametros de linha de comando (defaults **e** etapas).

        Os valores passados valem para toda a campanha: como o campo da etapa
        tem precedencia sobre ``defaults``, o override tambem e' aplicado em
        cada etapa (senao ``--duration`` seria ignorado em campanhas que
        declaram ``duration_sec`` na propria etapa).
        """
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

        # ``duration_sec`` so' vale para etapas por tempo; ``sweeps`` e
        # ``vswr_mode`` so' para as etapas de cabo
        por_tipo = {
            "duration_sec": ("SA", "YFACTOR"),
            "sweeps": ("VSWR",),
            "vswr_mode": ("VSWR",),
        }
        for step in self.steps:
            for key, value in overrides.items():
                if value is None:
                    continue
                aceita = por_tipo.get(key)
                if aceita is not None and step.tipo not in aceita:
                    continue
                setattr(step, key, value)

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

    @classmethod
    def combine(
        cls,
        campaigns: Sequence[Campaign],
        name: str | None = None,
        description: str | None = None,
    ) -> Campaign:
        """Campanha unica com as etapas de varias campanhas, na ordem recebida.

        Serve para relatar tudo de um dia em um documento so' (ex.:
        ``uirapuru.json`` com SA/VSWR + ``uirapuru_with_noise.json`` com
        Y-factor). Os ``defaults`` sao mesclados (o ultimo vence) e o bloco
        ``noise_config`` e' preservado.
        """
        campanhas = [campanha for campanha in campaigns if campanha is not None]
        if not campanhas:
            raise ValueError("nenhuma campanha para combinar")

        defaults: dict[str, Any] = {}
        ruido: dict[str, Any] = {}
        for campanha in campanhas:
            defaults.update(
                {
                    chave: valor
                    for chave, valor in campanha.defaults.items()
                    if chave != "noise_config"
                }
            )
            ruido.update(campanha.defaults.get("noise_config") or {})
        if ruido:
            defaults["noise_config"] = ruido

        return cls(
            name=name or " + ".join(campanha.name for campanha in campanhas),
            description=description
            or " | ".join(c.description for c in campanhas if c.description),
            defaults=defaults,
            steps=[step for campanha in campanhas for step in campanha.steps],
            source=", ".join(c.source for c in campanhas if c.source) or None,
            layout=campanhas[0].layout,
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

    @property
    def status(self) -> str:
        """Rotulo curto do desfecho: ``PASS``, ``FAIL``, ``ERRO``, ``PULADO`` ou ``-``.

        ``PASS``/``FAIL`` sao veredito dos **criterios** (a medicao foi feita e
        comparada com a especificacao). ``ERRO`` e' falha de **aquisicao**
        (instrumento nao respondeu, excecao, medida sem resultado) e nao deve
        ser lido como reprovacao do DUT.
        """
        if self.skipped:
            return "PULADO"
        if self.error is not None or self.result is None:
            return "ERRO"
        if self.passed is None:
            return "-"
        return "PASS" if self.passed else "FAIL"

    @property
    def failure_kind(self) -> str | None:
        """Origem do desfecho negativo: ``"aquisicao"``, ``"criterio"`` ou None."""
        if self.skipped:
            return None
        if self.error is not None or self.result is None:
            return "aquisicao"
        if self.passed is False:
            return "criterio"
        return None

    def describe(self) -> str:
        """Linha de resumo em texto."""
        if self.skipped:
            return f"{self.step.label:<32} PULADO"
        if self.error:
            return f"{self.step.label:<32} {self.error}"
        result = self.result
        if result is None:
            return f"{self.step.label:<32} medida sem resultado de aquisicao"
        parcial = " (interrompido)" if self.interrupted else ""
        if self.step.tipo == "VSWR":
            status = self.status
            return (
                f"{self.step.label:<32} VSWR max {result.max_vswr:5.3f} @ "
                f"{result.freq_at_max_vswr_hz / 1e6:7.1f} MHz | RL min "
                f"{result.min_return_loss_db:5.2f} dB | {result.sweep_count} varreduras "
                f"| {self.elapsed_s:5.1f} s | {status}{parcial}"
            )
        if self.step.tipo == "YFACTOR":
            status = self.status
            return (
                f"{self.step.label:<32} T_sys mediana {result.median_system_temp_k:7.1f} K | "
                f"NF {result.median_noise_figure_db:5.2f} dB | Y "
                f"{result.median_y_db:5.2f} dB | {result.sweep_count} varreduras | "
                f"{self.elapsed_s:5.1f} s | {status}{parcial}"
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
        if self.step.layout:
            base["layout"] = self.step.layout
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
        elif self.step.tipo == "YFACTOR":
            base.update(self.noise_dict())
            base["pontos"] = len(result.frequencies)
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

    def noise_dict(self) -> dict[str, Any]:
        """Resumo serializavel da medida de ruido (vazio se nao for Y-factor)."""
        result = self.result
        if self.step.tipo != "YFACTOR" or result is None:
            return {}
        return {
            "t_sys_mediana_k": result.median_system_temp_k,
            "t_sys_media_k": result.mean_system_temp_k,
            "t_sys_max_k": result.max_system_temp_k,
            "freq_t_sys_max_hz": result.freq_at_max_system_temp_hz,
            "nf_mediana_db": result.median_noise_figure_db,
            "nf_media_db": result.mean_noise_figure_db,
            "y_mediano_db": result.median_y_db,
            "t_excesso_mediana_k": result.median_excess_temp_k,
            "t_cold_k": result.t_cold_k,
            "t_hot_k": result.t_hot_k,
            "ganho_trajeto_db": result.path_gain_db,
            "rbw_hz": result.rbw_hz,
            "varreduras_quente": result.sweep_count_hot,
            "varreduras_fria": result.sweep_count_cold,
        }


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
        wait_for_cold: Callable[[], None] | None = None,
        on_phase: Callable[[str], None] | None = None,
    ):
        self.measurements = measurements
        self.campaign = campaign
        self.save = save
        self.progress = progress
        self.on_step = on_step
        #: chamado entre as duas fases do Y-factor (operador desliga a fonte)
        self.wait_for_cold = wait_for_cold
        #: aviso de fase ("FONTE ON" / "FONTE OFF") para o painel/log
        self.on_phase = on_phase
        self.results: list[StepResult] = []
        self._index = 0
        #: posicoes ja' consumidas (executadas ou puladas). Existe para que o
        #: painel possa rodar as etapas na **ordem escolhida** pelo operador,
        #: fora da sequencia do arquivo, sem repetir nem perder nenhuma.
        self._consumed: set[int] = set()

    # -- estado ------------------------------------------------------------
    @property
    def index(self) -> int:
        """Posicao da proxima etapa pendente na ordem da campanha."""
        self._avancar()
        return self._index

    @property
    def total(self) -> int:
        return len(self.campaign.steps)

    @property
    def done(self) -> bool:
        return self.next_step is None

    @property
    def remaining(self) -> list[CampaignStep]:
        """Etapas ainda nao executadas, na ordem da campanha."""
        return [
            step
            for pos, step in enumerate(self.campaign.steps)
            if pos not in self._consumed
        ]

    @property
    def next_step(self) -> CampaignStep | None:
        """Proxima etapa pendente na ordem da campanha."""
        self._avancar()
        if self._index >= self.total:
            return None
        return self.campaign.steps[self._index]

    def reset(self) -> None:
        """Zera o progresso (mantem os resultados ja' obtidos)."""
        self._index = 0
        self._consumed.clear()

    def _avancar(self) -> None:
        """Pula as posicoes ja' consumidas fora de ordem."""
        while self._index < self.total and self._index in self._consumed:
            self._index += 1

    def position_of(self, step: CampaignStep | str) -> int:
        """Posicao da etapa na campanha (aceita tambem o label)."""
        alvo = step if isinstance(step, CampaignStep) else self.step_by_label(step)
        for pos, candidata in enumerate(self.campaign.steps):
            if candidata is alvo or candidata.label == alvo.label:
                return pos
        raise KeyError(f"etapa fora da campanha: {alvo.label}")

    def is_pending(self, step: CampaignStep | str) -> bool:
        """True se a etapa ainda nao foi executada nem pulada."""
        return self.position_of(step) not in self._consumed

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
            elif step.tipo == "YFACTOR":
                outcome.result = self.measurements.measure_yfactor(
                    config,
                    duration_sec=config.duration_sec,
                    label=step.label if self.save else None,
                    save=self.save,
                    progress=self.progress,
                    should_stop=should_stop,
                    wait_for_cold=self.wait_for_cold,
                    on_phase=self.on_phase,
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
            if step.tipo == "YFACTOR":
                # duas fases (fonte quente + fria), cada uma com duration_sec
                duracao = 2.0 * duracao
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
        return self.run_queued_step(step, should_stop=should_stop)

    def run_queued_step(
        self,
        step: CampaignStep | str,
        should_stop: Callable[[], bool] | None = None,
    ) -> StepResult:
        """Executa a etapa indicada, **na ordem em que ela foi pedida**.

        Diferente de ``run_next_step`` (que segue o arquivo da campanha),
        aqui a etapa pode ser qualquer uma das ainda pendentes — e' o que o
        painel usa para rodar a fila escolhida pelo operador. A posicao e'
        marcada como consumida, entao ``remaining``/``done`` continuam certos.
        """
        alvo = step if isinstance(step, CampaignStep) else self.step_by_label(step)
        self._consumed.add(self.position_of(alvo))
        self._avancar()
        return self.run_step(alvo, should_stop=should_stop)

    def skip_next_step(self, reason: str = "pulada pelo operador") -> StepResult | None:
        """Marca a proxima etapa como pulada, sem tocar no instrumento."""
        step = self.next_step
        if step is None:
            return None
        return self.skip_step(step, reason=reason)

    def skip_step(
        self, step: CampaignStep | str, reason: str = "pulada pelo operador"
    ) -> StepResult:
        """Marca a etapa indicada como pulada (nao aciona o instrumento)."""
        import logging
        import time

        alvo = step if isinstance(step, CampaignStep) else self.step_by_label(step)
        self._consumed.add(self.position_of(alvo))
        self._avancar()
        agora = time.time()
        outcome = StepResult(step=alvo, started=agora, finished=agora, skipped=True)
        outcome.error = None
        outcome.passed = None
        logging.getLogger("campanha").info("etapa '%s' pulada (%s)", alvo.label, reason)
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
            # valor ausente/NaN nao comprova conformidade: reprova. Sem isso o
            # ``nan > limite`` (sempre False) faria a etapa passar.
            if "max_vswr" in criteria:
                if vswr is None or not math.isfinite(float(vswr)):
                    return False
                if float(vswr) > criteria["max_vswr"]:
                    return False
            if "min_return_loss_db" in criteria:
                if ret_loss is None or not math.isfinite(float(ret_loss)):
                    return False
                if float(ret_loss) < criteria["min_return_loss_db"]:
                    return False
            return True

        if step.tipo == "YFACTOR":
            # os criterios de ruido usam a MEDIANA da curva (robusta a bins com
            # tom/espurio), nao o maximo
            medicoes = {
                "system_temp_k": getattr(result, "median_system_temp_k", None),
                "noise_figure_db": getattr(result, "median_noise_figure_db", None),
                "path_gain_db": getattr(result, "path_gain_db", None),
            }
            for chave, valor in criteria.items():
                limite = valor
                if chave.startswith("max_"):
                    nome = chave[4:]
                    medido = medicoes.get(nome)
                    if medido is None or not math.isfinite(float(medido)):
                        # NaN (ex.: Y <= 0, fases invertidas) nao comprova
                        # conformidade: reprova em vez de passar por omissao
                        return False
                    if float(medido) > float(limite):
                        return False
                elif chave.startswith("min_"):
                    nome = chave[4:]
                    medido = medicoes.get(nome)
                    if medido is None or not math.isfinite(float(medido)):
                        return False
                    if float(medido) < float(limite):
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
