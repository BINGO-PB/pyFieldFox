"""
Sessao de medicao: configuracao, conexao e encerramento.

Concentra o que antes estava duplicado em ``src/main.py`` (CLI) e em
``notebooks/uirapuru_panel.ipynb``: ler o ``config.ini``, conectar no FieldFox
e, quando o hardware nao responde, cair no simulador informando o motivo.

Uso no notebook::

    from src.session import Settings, open_session

    ajustes = Settings.from_config(root_dir / "config.ini")
    sessao = open_session(ajustes, simulate=False, fallback=True, data_dir=CONFIG["data_dir"])

    sessao.measurements   # camada de medidas pronta
    sessao.save(painel.campanha, painel.runner.results, data_dir=CONFIG["data_dir"])
    sessao.close()
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from . import figures as figures_mod
    from . import report
    from .campaign import Campaign, StepResult
    from .config import load_config
    from .measurements import Measurements
    from .scpi_client import SCPIClient, SCPIConfig
except ImportError:  # execucao como script dentro de src/
    import figures as figures_mod
    import report
    from campaign import Campaign, StepResult
    from config import load_config
    from measurements import Measurements
    from scpi_client import SCPIClient, SCPIConfig

logger = logging.getLogger(__name__)

#: timeout usado so' na sondagem inicial (nao trava o notebook se o IP mudou)
CONNECT_TIMEOUT = 3.0


@dataclass
class Settings:
    """Parametros de conexao lidos do ``config.ini``."""

    host: str = "192.168.10.150"
    port: int = 5025
    timeout: float = 10.0

    @classmethod
    def from_config(cls, path: str | Path | None = None) -> Settings:
        """Le o config.ini (aspas removidas, numeros convertidos)."""
        values = load_config(path)
        return cls(
            host=str(values.get("HOST", cls.host)),
            port=int(values.get("PORT", cls.port)),
            timeout=float(values.get("TIMEOUT", cls.timeout)),
        )

    def __str__(self) -> str:
        return f"{self.host}:{self.port} (timeout {self.timeout:g} s)"


@dataclass
class Session:
    """Cliente conectado + camada de medidas + identificacao do instrumento."""

    client: SCPIClient
    measurements: Measurements
    settings: Settings
    idn: str | None = None
    simulated: bool = False
    #: motivo do fallback para o simulador (None quando o hardware respondeu)
    fallback_reason: str | None = None

    @property
    def mode(self) -> str:
        """``"hardware"`` ou ``"simulado"``."""
        return "simulado" if self.simulated else "hardware"

    def describe(self) -> str:
        return f"{self.mode}: {self.idn}"

    # -- verificacao SCPI --------------------------------------------------
    def check_scpi(self, campaign: Campaign | str | Path | None = None):
        """Roda a bateria de verificacao SCPI (ver ``src.scpi_check``)."""
        try:
            from .scpi_check import run_scpi_check
        except ImportError:  # execucao como script dentro de src/
            from scpi_check import run_scpi_check

        config = None
        if campaign is not None:
            campanha = (
                campaign
                if isinstance(campaign, Campaign)
                else Campaign.from_file(campaign)
            )
            config = campanha.steps[0].to_config(campanha.defaults)
        return run_scpi_check(
            self.client, measurements=self.measurements, config=config
        )

    # -- encerramento ------------------------------------------------------
    def save(
        self,
        campaign: Campaign,
        results: Sequence[StepResult],
        data_dir: str | Path,
        extra: dict[str, Any] | None = None,
        figures: bool = True,
    ) -> dict[str, Any]:
        """Grava relatorio JSON e figuras; devolve os caminhos e o resumo.

        Devolve ``{"relatorio": Path | None, "figuras": list[Path],
        "figuras_dir": Path | None, "info": dict, "resumo_ruido": list[str]}``.
        """
        medidas = list(results)
        info = figure_info(campaign, medidas)
        if not medidas:
            return {
                "relatorio": None,
                "figuras": [],
                "figuras_dir": None,
                "info": info,
                "resumo_ruido": [],
            }

        detalhes: dict[str, Any] = {
            "comandos_aceitos": dict(self.measurements.accepted_commands),
            "nao_aplicaveis": list(self.measurements.unsupported),
            "layout": campaign.layout,
        }
        if extra:
            detalhes.update(extra)

        relatorio = report.build_report(
            campaign,
            medidas,
            instrument=self.idn,
            modo=self.mode,
            extra=detalhes,
        )
        caminho = report.save_report(relatorio, data_dir)

        caminhos: list[Path] = []
        destino: Path | None = None
        if figures:
            destino = (
                Path(data_dir)
                / "CAT"
                / datetime.now().strftime("figuras_%Y%m%d_%H%M%S")
            )
            caminhos = figures_mod.save_all(medidas, destino, info)

        return {
            "relatorio": caminho,
            "figuras": caminhos,
            "figuras_dir": destino,
            "info": info,
            "resumo_ruido": report.noise_lines(medidas),
        }

    def close(self, reset_continuous: bool = True) -> None:
        """Devolve o instrumento ao modo continuo e fecha o socket."""
        if reset_continuous:
            try:
                self.measurements.continuous_mode(True)
            except Exception:
                logger.debug("nao foi possivel devolver INIT:CONT ON", exc_info=True)
        self.client.disconnect()


def open_session(
    settings: Settings | None = None,
    simulate: bool = False,
    fallback: bool = True,
    data_dir: str | Path | None = None,
    connect_timeout: float = CONNECT_TIMEOUT,
) -> Session:
    """Conecta no FieldFox; com ``fallback`` usa o simulado quando falhar.

    Levanta ``ConnectionError`` se o hardware nao responder e o fallback
    estiver desligado (assim o notebook nao mede no simulado sem avisar).
    """
    settings = settings or Settings.from_config()
    reason: str | None = None

    if not simulate:
        client = SCPIClient(
            SCPIConfig(
                host=settings.host,
                port=settings.port,
                timeout=settings.timeout,
            )
        )
        client.set_timeout(min(settings.timeout, connect_timeout))
        if client.connect():
            idn = client.get_idn()
            if idn:
                client.set_timeout(settings.timeout)
                return Session(
                    client=client,
                    measurements=Measurements(client, data_dir=data_dir),
                    settings=settings,
                    idn=idn,
                    simulated=False,
                )
            reason = f"{settings.host}:{settings.port} aceitou o socket mas nao respondeu *IDN?"
        else:
            reason = f"sem conexao TCP com {settings.host}:{settings.port}"
        client.disconnect()
        if not fallback:
            raise ConnectionError(
                f"FieldFox indisponivel ({reason}) e o fallback esta desligado"
            )

    simulado = SCPIClient(
        SCPIConfig(
            host="simulado",
            port=settings.port,
            timeout=settings.timeout,
            simulate=True,
        )
    )
    simulado.connect()
    return Session(
        client=simulado,
        measurements=Measurements(simulado, data_dir=data_dir),
        settings=settings,
        idn=simulado.get_idn(),
        simulated=True,
        fallback_reason=reason,
    )


def figure_info(campaign: Campaign, results: Sequence[StepResult]) -> dict[str, Any]:
    """Criterios usados nas figuras (VSWR/return loss e T_sys medio)."""
    info: dict[str, Any] = {
        "campanha": campaign.name,
        "max_vswr": float(campaign.defaults.get("max_vswr", 2.0)),
        "min_return_loss_db": float(campaign.defaults.get("min_return_loss_db", 9.5)),
    }
    ruido = [r for r in results if r.step.tipo == "YFACTOR" and r.result]
    if ruido:
        # Uma unica fonte de verdade para T_sys/NF: so' entram medidas com
        # diagnostico 'ok' (Y coerente e ganho/ENR plausiveis). Sem nenhuma
        # medida utilizavel o resumo diz isso, em vez de mostrar 10^5 K.
        info["t_sys"] = report.noise_summary(ruido)["texto"]
    return info
