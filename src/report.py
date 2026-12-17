"""
Relatorios da campanha: resumo em texto e JSON em ``data/CAT``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from .campaign import Campaign, StepResult
except ImportError:  # execucao como script
    from src.campaign import Campaign, StepResult


def format_summary(
    results: Sequence[StepResult], campaign: Campaign | None = None
) -> str:
    """Tabela de resumo, uma linha por etapa."""
    linhas = ["=" * 100]
    if campaign is not None:
        linhas.append(
            f"CAMPANHA: {campaign.name} - {campaign.description}".rstrip(" -")
        )
    else:
        linhas.append("RESUMO DA CAMPANHA")
    linhas.append("=" * 100)

    aprovadas = [r for r in results if r.passed is not None and not r.skipped]
    puladas = [r for r in results if r.skipped]
    ok = sum(1 for r in aprovadas if r.passed)
    erros = [r for r in results if r.status == "ERRO"]
    reprovadas = [r for r in aprovadas if not r.passed]
    invalidas = [r for r in results if invalid_reason(r)]
    linhas.append(
        f"Etapas executadas: {len(results)} | com criterio: {len(aprovadas)} | "
        f"aprovadas: {ok} | reprovadas: {len(reprovadas)} | "
        f"erros de aquisicao: {len(erros)} | puladas: {len(puladas)} | "
        f"medidas invalidas: {len(invalidas)}"
    )
    linhas.append(
        "PASS = criterios atendidos | FAIL = medido e reprovado pelos criterios | "
        "ERRO = falha de aquisicao (DUT nao avaliado) | "
        "MEDIDA INVALIDA = dado nao representa o DUT (nao conta como reprovacao)"
    )
    linhas.append("-" * 100)

    for outcome in results:
        motivo = invalid_reason(outcome)
        marca = f"  <- MEDIDA INVALIDA: {motivo}" if motivo else ""
        linhas.append(f"[{outcome.status:<6}] {outcome.describe()}{marca}")

    linhas.append("=" * 100)
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# qualidade das medidas (aquisicao x criterio)
# ---------------------------------------------------------------------------
#: T_sys acima disso nao e' plausivel para um receptor (K).
T_SYS_PLAUSIBLE_MAX_K = 10_000.0
#: ENR maximo plausivel de uma fonte de ruido de laboratorio (dB).
ENR_PLAUSIBLE_MAX_DB = 20.0
#: perda de retorno mediana abaixo disso indica porta aberta / sem calibracao (dB).
RETURN_LOSS_OPEN_MAX_DB = 2.0
#: temperatura de referencia padrao da figura de ruido (K).
T0_NOISE_K = 290.0


@dataclass(frozen=True)
class NoiseDiagnosis:
    """Qualidade de uma medida Y-factor (independente do criterio de aprovacao).

    O criterio ``max_system_temp_k`` responde "atende a especificacao?". Este
    diagnostico responde antes disso: **o numero faz sentido?** Um T_sys de
    10^5 K nao e' uma reprovacao do receptor, e' sintoma de ganho de caminho
    (``SA_PATH_GAIN_DB``) ou de fase (fonte desligada / quente-fria trocadas)
    inconsistente com a aquisicao.
    """

    label: str
    y_median_db: float
    t_sys_k: float
    nf_db: float
    enr_implied_db: float
    path_gain_db: float | None
    status: str
    detail: str
    #: ganho que levaria a medida ao limite do criterio (``max_system_temp_k``)
    gain_suggested_db: float | None = None
    #: ganho maximo que ainda mantem ``T_sys > 0`` e ``ENR > 0``
    gain_max_db: float | None = None
    #: ganho MEDIDO da cadeia (BOX + filtro + cabos), quando declarado na etapa
    chain_gain_db: float | None = None
    #: NF implicado pelo nivel absoluto da fase fria com esse ganho (< 0 = impossivel)
    cold_nf_implied_db: float | None = None

    @property
    def valid(self) -> bool:
        return self.status == "ok"

    @property
    def short(self) -> str:
        """Rotulo curto, com T_sys/NF apenas quando a medida e' utilizavel."""
        if not self.valid:
            return self.status.replace("_", " ")
        return f"T_sys {self.t_sys_k:.0f} K | NF {self.nf_db:.2f} dB"

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "status": self.status,
            "valida": self.valid,
            "detalhe": self.detail,
            "y_mediana_db": _finito(self.y_median_db),
            "t_sys_k": _finito(self.t_sys_k),
            "nf_db": _finito(self.nf_db),
            "enr_implicito_db": _finito(self.enr_implied_db),
            "path_gain_db": self.path_gain_db,
            "ganho_sugerido_db": (
                _finito(self.gain_suggested_db)
                if self.gain_suggested_db is not None
                else None
            ),
            "ganho_maximo_db": (
                _finito(self.gain_max_db) if self.gain_max_db is not None else None
            ),
            "ganho_cadeia_db": (
                _finito(self.chain_gain_db) if self.chain_gain_db is not None else None
            ),
            "nf_fase_fria_db": (
                _finito(self.cold_nf_implied_db)
                if self.cold_nf_implied_db is not None
                else None
            ),
        }


def _finito(valor: float) -> float | None:
    return float(valor) if math.isfinite(float(valor)) else None


def _mediana(valores: Iterable[float]) -> float:
    validos = sorted(float(v) for v in valores if math.isfinite(float(v)))
    if not validos:
        return float("nan")
    meio = len(validos) // 2
    if len(validos) % 2:
        return validos[meio]
    return 0.5 * (validos[meio - 1] + validos[meio])


def _ganho_maximo_db(t_sys_k: float, t_cold_k: float, enr_db: float) -> float:
    """Aumento maximo do ganho (dB) que mantem a medida fisicamente possivel.

    ``T_NS`` e' inversamente proporcional ao ganho do caminho, logo subir o
    ganho configurado em *d* dB divide ``T_NS`` por ``10**(d/10)``. Dois
    limites:

    * ``T_sys > 0``  ->  ``(T_sys + T_cold) / 10**(d/10) > T_cold``;
    * ``ENR > 0``    ->  ``ENR - d > 0``.
    """
    limites: list[float] = []
    if math.isfinite(t_sys_k) and t_sys_k > 0 and t_cold_k > 0:
        limites.append(10.0 * math.log10((t_sys_k + t_cold_k) / t_cold_k))
    if math.isfinite(enr_db):
        limites.append(enr_db)
    return min(limites) if limites else float("inf")


def cold_level_nf_db(result: Any, path_gain_db: float) -> float:
    """NF implicado pelo nivel absoluto da fase fria, para um ganho dado.

    Com a fonte desligada a potencia vista pelo analisador e' apenas ruido
    termico amplificado::

        P_cold(dBm) = -174 + 10*log10(RBW) + NF + G

    logo ``NF = P_cold + 174 - 10*log10(RBW) - G``. Como ``NF >= 0`` sempre,
    um resultado negativo prova que o ganho usado no calculo e' **maior** que o
    ganho real do caminho (ou que a fase fria nao estava fria).
    """
    rbw = float(getattr(result, "rbw_hz", 0.0) or 0.0)
    frios = [
        float(v)
        for v in getattr(result, "cold_dbm", []) or []
        if math.isfinite(float(v))
    ]
    if not frios or rbw <= 0:
        return float("nan")
    return _mediana(frios) + 174.0 - 10.0 * math.log10(rbw) - float(path_gain_db)


def diagnose_noise(
    result: Any,
    label: str = "",
    max_system_temp_k: float | None = None,
    chain_gain_db: float | None = None,
) -> NoiseDiagnosis:
    """Classifica uma medida Y-factor pela coerencia dos numeros medidos.

    ``chain_gain_db`` e' o ganho medido da cadeia (BOX + filtro + cabos),
    tipicamente obtido dos .s2p dos componentes. Quando informado, o
    diagnostico compara com o ganho usado no ``T_sys`` e checa se o nivel
    absoluto da fase fria e' compativel com esse ganho.
    """
    y_db = _mediana(getattr(result, "y_db", []) or [])
    t_sys = float(getattr(result, "median_system_temp_k", float("nan")))
    nf = float(getattr(result, "median_noise_figure_db", float("nan")))
    excesso = float(getattr(result, "median_excess_temp_k", float("nan")))
    gain = getattr(result, "path_gain_db", None)
    t_cold = float(getattr(result, "t_cold_k", 290.0) or 290.0)
    enr = (
        10.0 * math.log10(excesso / t_cold)
        if math.isfinite(excesso) and excesso > 0
        else float("nan")
    )

    def montar(
        status: str,
        detail: str,
        sugerido: float | None = None,
        teto: float | None = None,
    ) -> NoiseDiagnosis:
        return NoiseDiagnosis(
            label=label,
            y_median_db=y_db,
            t_sys_k=t_sys,
            nf_db=nf,
            enr_implied_db=enr,
            path_gain_db=float(gain) if gain is not None else None,
            status=status,
            detail=detail,
            gain_suggested_db=sugerido,
            gain_max_db=teto,
            chain_gain_db=(float(chain_gain_db) if chain_gain_db is not None else None),
            cold_nf_implied_db=(
                cold_level_nf_db(result, chain_gain_db)
                if chain_gain_db is not None
                else float("nan")
            ),
        )

    if not math.isfinite(y_db):
        return montar("sem_dados", "curva Y vazia ou toda NaN")
    if y_db < -0.5:
        return montar(
            "fases_invertidas",
            "Y < 0 dB: a fase 'quente' ficou mais fria que a 'fria' "
            "(ordem das fases trocada)",
        )
    if abs(y_db) <= 0.5:
        return montar(
            "fonte_off",
            "Y ~ 0 dB: P_hot == P_cold (fonte desligada na fase quente)",
        )
    if not math.isfinite(t_sys):
        return montar("sem_dados", "T_sys nao calculavel a partir de Y/ENR")

    alvo = (
        float(max_system_temp_k)
        if max_system_temp_k is not None and max_system_temp_k > 0
        else T_SYS_PLAUSIBLE_MAX_K
    )
    suspeito = (
        t_sys > T_SYS_PLAUSIBLE_MAX_K
        or (math.isfinite(enr) and enr > ENR_PLAUSIBLE_MAX_DB)
        or (t_sys > 20.0 * alvo)
    )
    if suspeito:
        ajuste = (
            10.0 * math.log10((t_sys + t_cold) / (alvo + t_cold))
            if t_sys + t_cold > 0
            else float("nan")
        )
        sugerido = None
        teto = None
        detalhe = (
            f"T_sys {t_sys:.0f} K implica T_NS {excesso:.0f} K "
            f"(ENR ~{enr:.0f} dB), incompativel com a fonte"
        )
        if gain is not None and math.isfinite(ajuste):
            ganho = float(gain)
            sugerido = ganho + ajuste
            teto = ganho + _ganho_maximo_db(t_sys, t_cold, enr)
            detalhe += (
                f"; com SA_PATH_GAIN_DB={ganho:.1f} dB o ganho do caminho "
                f"parece {ajuste:.1f} dB baixo (use ~{sugerido:.1f} dB "
                f"para T_sys ~{alvo:.0f} K; T_sys > 0 exige ganho < {teto:.1f} dB)"
            )
        detalhe += (
            "; confira o ganho LIQUIDO da cadeia inteira (fonte -> filtro -> "
            "cabo -> BOX com LNAs -> SA): SA_PATH_GAIN_DB precisa incluir os LNAs"
        )
        if chain_gain_db is not None:
            nf_frio = cold_level_nf_db(result, chain_gain_db)
            detalhe += (
                f"; a cadeia medida tem {float(chain_gain_db):.1f} dB "
                f"(SA_PATH_GAIN_DB={float(gain) if gain is not None else float('nan'):.1f} dB) "
                f"e com esse ganho a fase fria ({_mediana(list(getattr(result, 'cold_dbm', [])) or [float('nan')]):.1f} dBm) "
                f"implicaria NF {nf_frio:.1f} dB"
            )
            if math.isfinite(nf_frio) and nf_frio < 0:
                detalhe += (
                    " (impossivel, NF >= 0): nem todo esse ganho estava no "
                    "caminho - revise a montagem (BOXA com 2 LNAs?) ou o "
                    "nivel de frio"
                )
        return montar("ganho_inconsistente", detalhe, sugerido, teto)

    return montar("ok", f"T_sys {t_sys:.0f} K | NF {nf:.2f} dB")


def diagnose_outcome(outcome: StepResult) -> NoiseDiagnosis:
    """Diagnostico de uma etapa Y-factor ja executada (usa os criterios da etapa)."""
    step = outcome.step
    limite = (step.pass_criteria or {}).get("max_system_temp_k")
    return diagnose_noise(
        outcome.result,
        step.label,
        float(limite) if limite is not None else None,
        chain_gain_db=getattr(step, "chain_gain_db", None),
    )


def noise_diagnoses(results: Iterable[StepResult]) -> list[NoiseDiagnosis]:
    """Diagnostico de cada etapa Y-factor (na ordem recebida)."""
    return [
        diagnose_outcome(outcome)
        for outcome in results
        if outcome.step.tipo == "YFACTOR" and outcome.result is not None
    ]


def noise_summary(results: Iterable[StepResult]) -> dict[str, Any]:
    """Resumo de ruido com **uma unica** fonte de verdade para T_sys/NF.

    Somente medidas com diagnostico ``ok`` entram na mediana; com nenhuma
    medida utilizavel o T_sys fica explicitamente indefinido (``None``), em vez
    de expor um numero absurdo (10^5 - 10^6 K) como se fosse resultado.
    """
    diagnosticos = noise_diagnoses(results)
    validas = [d for d in diagnosticos if d.valid]
    t_sys = _mediana([d.t_sys_k for d in validas]) if validas else float("nan")
    nf = _mediana([d.nf_db for d in validas]) if validas else float("nan")

    if not diagnosticos:
        texto = "sem medidas de ruido"
    elif validas:
        texto = f"{t_sys:.0f} K ({len(validas)}/{len(diagnosticos)} medidas)"
    else:
        texto = f"nao determinado ({len(diagnosticos)} medida(s) invalida(s))"

    return {
        "medidas": len(diagnosticos),
        "validas": len(validas),
        "t_sys_k": _finito(t_sys),
        "nf_db": _finito(nf),
        "texto": texto,
        "diagnosticos": [d.as_dict() for d in diagnosticos],
    }


def noise_gain_scenarios(
    result: Any,
    gains_db: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """T_sys/NF/ENR da **mesma** medida para outros ganhos de caminho.

    O ganho do caminho e' o unico parametro que escala a temperatura de excesso
    inteira: ``T_NS(G) = T_NS(G0) * 10**((G0 - G)/10)`` e
    ``T_sys = T_NS/(Y-1) - T_cold``. Serve para ver o efeito de incluir os
    LNAs do BOX (ou um atenuador) no orcamento de ganho, sem remedir.

    Por padrao avalia ``G0`` e ``G0 + 10/20/30 dB``. Devolve uma lista de
    dicionarios (``ganho_db``, ``delta_db``, ``t_sys_k``, ``nf_db``,
    ``enr_db``).
    """
    ganho_configurado = getattr(result, "path_gain_db", None)
    if ganho_configurado is None:
        return []
    g0 = float(ganho_configurado)
    t_cold = float(getattr(result, "t_cold_k", 290.0) or 290.0)
    y_db = list(getattr(result, "y_db", []) or [])
    t_ns = list(getattr(result, "excess_temp_k", []) or [])
    if gains_db is None:
        gains_db = [g0, g0 + 10.0, g0 + 20.0, g0 + 30.0]

    linhas: list[dict[str, Any]] = []
    for ganho in gains_db:
        escala = 10.0 ** ((g0 - float(ganho)) / 10.0)
        t_sys_curva: list[float] = []
        nf_curva: list[float] = []
        enr_curva: list[float] = []
        for y_db_ponto, t_ns_ponto in zip(y_db, t_ns):
            if not (math.isfinite(y_db_ponto) and math.isfinite(t_ns_ponto)):
                continue
            razao = 10.0 ** (y_db_ponto / 10.0)
            if razao <= 1.0 + 1e-9:
                continue
            t_ns_ponto *= escala
            t_sys_ponto = t_ns_ponto / (razao - 1.0) - t_cold
            base = 1.0 + t_sys_ponto / T0_NOISE_K
            t_sys_curva.append(t_sys_ponto)
            nf_curva.append(10.0 * math.log10(base) if base > 0 else float("nan"))
            if t_cold > 0 and t_ns_ponto > 0:
                enr_curva.append(10.0 * math.log10(t_ns_ponto / t_cold))
        linhas.append(
            {
                "ganho_db": float(ganho),
                "delta_db": float(ganho) - g0,
                "t_sys_k": _finito(_mediana(t_sys_curva)),
                "nf_db": _finito(_mediana(nf_curva)),
                "enr_db": _finito(_mediana(enr_curva)),
            }
        )
    return linhas


def vswr_is_open(result: Any) -> bool:
    """True quando a perda de retorno fica ~0 dB na faixa toda.

    Padrao de porta aberta / cabo nao conectado / modo CAT sem calibracao: a
    medida nao descreve o DUT, entao nao deve ser lida como reprovacao dele.
    """
    rl = [abs(float(v)) for v in getattr(result, "return_loss_db", []) or []]
    if not rl:
        return False
    return _mediana(rl) <= RETURN_LOSS_OPEN_MAX_DB


def invalid_reason(outcome: StepResult) -> str | None:
    """Motivo de a medida nao representar o DUT (``None`` = medida valida)."""
    result = outcome.result
    if result is None:
        return "sem dados de aquisicao"
    if outcome.step.tipo == "VSWR" and vswr_is_open(result):
        return (
            "VSWR saturado (RL ~0,5 dB na faixa toda): porta aberta / cabo nao "
            "conectado / modo CAT sem calibracao"
        )
    if outcome.step.tipo == "YFACTOR":
        diagnostico = diagnose_outcome(outcome)
        if not diagnostico.valid:
            return diagnostico.detail
    return None


def noise_lines(results: Iterable[StepResult]) -> list[str]:
    """Uma linha por etapa de ruido, com T_sys/NF so' quando utilizavel."""
    linhas = []
    for diagnostico in noise_diagnoses(results):
        linhas.append(f"  {diagnostico.label}: {diagnostico.short}")
    return linhas


def build_report(
    campaign: Campaign,
    results: Iterable[StepResult],
    instrument: str | None = None,
    modo: str = "hardware",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Monta o relatorio (serializavel) da campanha."""
    resultados = list(results)
    aprovadas = [r for r in resultados if r.passed is not None and not r.skipped]
    puladas = [r for r in resultados if r.skipped]
    relatorio: dict[str, Any] = {
        "campanha": campaign.name,
        "descricao": campaign.description,
        "arquivo_campanha": campaign.source,
        "instrumento": instrument,
        "modo": modo,
        "data": datetime.now().isoformat(timespec="seconds"),
        "defaults": campaign.defaults,
        "resumo": {
            "etapas": len(resultados),
            "com_criterio": len(aprovadas),
            "aprovadas": sum(1 for r in aprovadas if r.passed),
            "reprovadas": sum(1 for r in aprovadas if not r.passed),
            "puladas": len(puladas),
            "com_erro": sum(1 for r in resultados if r.error),
        },
        "medidas": [r.to_dict() for r in resultados],
    }
    ruido = campaign.defaults.get("noise_config")
    if ruido:
        relatorio["configuracao_ruido"] = ruido
    if extra:
        relatorio.update(extra)
    return relatorio


def _serializavel(valor: Any) -> Any:
    """Troca ``nan``/``inf`` por ``None`` antes de ir para o JSON.

    Y-factor com as fases invertidas resulta em ``T_sys``/``NF`` = ``nan``.
    ``json.dump`` grava isso como o literal ``NaN``, que **nao** e' JSON valido
    e quebra qualquer leitor estrito (``jq``, JavaScript, etc.).
    """
    if isinstance(valor, float) and not math.isfinite(valor):
        return None
    if isinstance(valor, dict):
        return {chave: _serializavel(item) for chave, item in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_serializavel(item) for item in valor]
    return valor


def save_report(
    report: dict[str, Any], data_dir: str | Path, name: str | None = None
) -> Path:
    """Grava o relatorio em ``data/CAT/<nome>_<timestamp>.json``."""
    destino = Path(data_dir) / "CAT"
    destino.mkdir(parents=True, exist_ok=True)
    rotulo = (name or report.get("campanha") or "campanha").replace(" ", "_")
    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    caminho = destino / f"{rotulo}_{carimbo}.json"
    with open(caminho, "w", encoding="utf-8") as handle:
        json.dump(
            _serializavel(report), handle, indent=2, ensure_ascii=False, allow_nan=False
        )
    return caminho
