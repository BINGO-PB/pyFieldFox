"""
Painel ipywidgets da campanha (usado por ``notebooks/uirapuru_panel.ipynb``).

Todo o estado dos widgets e os callbacks vivem aqui; o notebook so' cria o
painel, exibe e, no final, chama ``sessao.save(...)``. Uso::

    from src.panel import CampaignPanel

    painel = CampaignPanel(measurements, CONFIG, campanhas_dir=CAMPANHAS_DIR)
    painel.display()

    painel.selecionar("VSWR_cabo01", "SA_filtro01")   # fila, nesta ordem
    painel.executar()                                 # ou ``executar_uma()``

    painel.display_summary()          # celula "Resumo"
    painel.campaign, painel.runner    # campanha e runner atuais

A caixa de seleção aceita várias etapas e a **ordem dos cliques** define a ordem
de execução (a fila roda mesmo fora da ordem do arquivo da campanha).
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import ipywidgets as widgets
from IPython.display import display as ipy_display

try:
    from . import report
    from .campaign import Campaign, CampaignRunner, CampaignStep, StepResult
    from .measurements import Measurements
except ImportError:  # execucao como script dentro de src/
    import report
    from campaign import Campaign, CampaignRunner, CampaignStep, StepResult
    from measurements import Measurements


def step_options(campaign: Campaign) -> list[tuple[str, str]]:
    """Rotulos do seletor de etapas: ``"1. nome (TIPO)"`` -> ``"nome"``."""
    return [
        (f"{i}. {s.label} ({s.tipo})", s.label) for i, s in enumerate(campaign.steps, 1)
    ]


def available_campaigns(directory: str | Path) -> list[str]:
    """Nomes dos arquivos ``.json`` de campanha disponiveis."""
    return sorted(p.name for p in Path(directory).glob("*.json"))


#: cor da barra de progresso por desfecho
#: (FAIL = criterio; ERRO = aquisicao — cores diferentes de proposito)
ESTILO_POR_STATUS = {
    "PASS": "success",
    "FAIL": "danger",
    "ERRO": "warning",
    "PULADO": "info",
    "-": "info",
}


class CampaignPanel:
    """Widgets, log e callbacks para executar a campanha na ordem escolhida.

    A caixa "Etapas" aceita **varias** etapas (Ctrl+clique); a ordem em que
    elas foram marcadas vai para a caixa "Fila", que e' a ordem de execucao.
    """

    def __init__(
        self,
        measurements: Measurements,
        config: dict[str, Any],
        campanhas_dir: str | Path | None = None,
        save: bool | None = None,
    ):
        self.measurements = measurements
        self.config = config
        self.campanhas_dir = Path(campanhas_dir or "campaigns")
        self.save = bool(config.get("salvar", True)) if save is None else bool(save)

        self.campanha: Campaign | None = None
        self.runner: CampaignRunner | None = None
        self.resumo: widgets.Textarea | None = None
        #: labels na ordem em que foram marcados na caixa de selecao
        self.ordem_selecao: list[str] = []
        #: etapa sendo adquirida agora (a barra/log usam este rotulo)
        self.passo_atual: CampaignStep | None = None
        self.estado: dict[str, Any] = {
            "thread": None,
            "parar": threading.Event(),
            "abortar": False,
            "continuar": threading.Event(),
        }

        self._build_widgets()
        self.load(self.config["campanha"])

    # -- construcao --------------------------------------------------------
    def _build_widgets(self) -> None:
        campanhas = available_campaigns(self.campanhas_dir)
        inicial = Path(self.config["campanha"]).name
        if inicial not in campanhas:
            inicial = campanhas[0] if campanhas else None

        self.seletor_campanha = widgets.Dropdown(
            options=campanhas,
            value=inicial,
            description="Campanha:",
            layout=widgets.Layout(width="420px"),
        )
        #: caixa de selecao: aceita varias etapas (Ctrl+clique / Shift+clique)
        self.seletor = widgets.SelectMultiple(
            options=[],
            description="Etapas:",
            rows=9,
            layout=widgets.Layout(width="420px"),
            style={"description_width": "initial"},
        )
        #: fila de execucao, na ordem em que as etapas foram marcadas
        self.fila = widgets.Select(
            options=[],
            description="Fila:",
            rows=9,
            layout=widgets.Layout(width="420px"),
            style={"description_width": "initial"},
        )
        self.btn_exec = widgets.Button(
            description="Executar fila", button_style="success", icon="play"
        )
        self.btn_uma = widgets.Button(
            description="Executar 1",
            button_style="success",
            icon="step-forward",
            tooltip="Roda so' a primeira etapa da fila (troca de cabos entre etapas)",
        )
        self.btn_parar = widgets.Button(
            description="Parar", button_style="warning", icon="stop"
        )
        self.btn_pular = widgets.Button(
            description="Pular", button_style="", icon="forward"
        )
        self.btn_abortar = widgets.Button(
            description="Abortar", button_style="danger", icon="times"
        )
        self.btn_continuar = widgets.Button(
            description="Fonte OFF / continuar",
            button_style="info",
            icon="arrow-right",
            disabled=True,
            tooltip="No Y-factor: desligue a fonte de ruido e clique aqui",
        )
        self.btn_subir = widgets.Button(
            description="Subir", icon="arrow-up", layout=widgets.Layout(width="95px")
        )
        self.btn_descer = widgets.Button(
            description="Descer", icon="arrow-down", layout=widgets.Layout(width="95px")
        )
        self.btn_remover = widgets.Button(
            description="Remover", icon="minus", layout=widgets.Layout(width="110px")
        )
        self.btn_limpar = widgets.Button(
            description="Limpar", icon="trash", layout=widgets.Layout(width="100px")
        )
        self.barra = widgets.FloatProgress(
            value=0.0, min=0.0, max=100.0, description="Aquisicao:", bar_style="info"
        )
        self.rotulo = widgets.HTML(value="<b>pronto</b>")
        self.log = widgets.Textarea(
            value="painel iniciado",
            layout=widgets.Layout(width="100%", height="220px"),
            disabled=True,
        )

        self.btn_exec.on_click(self.executar)
        self.btn_uma.on_click(self.executar_uma)
        self.btn_parar.on_click(self.parar)
        self.btn_pular.on_click(self.pular)
        self.btn_abortar.on_click(self.abortar)
        self.btn_continuar.on_click(self.continuar)
        self.btn_subir.on_click(self.subir)
        self.btn_descer.on_click(self.descer)
        self.btn_remover.on_click(self.remover)
        self.btn_limpar.on_click(self.limpar)
        self.seletor_campanha.observe(self.trocar_campanha, names="value")
        self.seletor.observe(self.ao_selecionar, names="value")

    def display(self) -> None:
        """Mostra o painel no notebook (sem ecoar o objeto no output)."""
        ipy_display(
            widgets.VBox(
                [
                    widgets.HBox([self.seletor_campanha]),
                    widgets.HBox(
                        [
                            widgets.VBox(
                                [
                                    self.seletor,
                                    widgets.HBox(
                                        [
                                            self.btn_subir,
                                            self.btn_descer,
                                            self.btn_remover,
                                            self.btn_limpar,
                                        ]
                                    ),
                                ]
                            ),
                            widgets.VBox([self.fila, self.rotulo]),
                        ]
                    ),
                    widgets.HBox(
                        [
                            self.btn_exec,
                            self.btn_uma,
                            self.btn_parar,
                            self.btn_pular,
                            self.btn_abortar,
                            self.btn_continuar,
                        ]
                    ),
                    self.barra,
                    self.log,
                ]
            )
        )

    def display_summary(self) -> None:
        """Cria (ou reexibe) a caixa de resumo da campanha."""
        valor = ""
        if self.runner is not None and self.runner.results:
            valor = report.format_summary(self.runner.results, self.campanha)
        self.resumo = widgets.Textarea(
            value=valor,
            layout=widgets.Layout(width="100%", height="180px"),
            disabled=True,
        )
        ipy_display(self.resumo)

    # -- campanha ----------------------------------------------------------
    def load(self, caminho: str | Path) -> tuple[Campaign, CampaignRunner]:
        """Carrega a campanha do disco e monta um runner novo."""
        campanha = Campaign.from_file(Path(caminho))
        runner = CampaignRunner(self.measurements, campanha, save=self.save)
        runner.wait_for_cold = self.esperar_fonte_fria
        runner.on_phase = self.escrever

        self.campanha, self.runner = campanha, runner
        self.passo_atual = None
        self.seletor.options = step_options(campanha)
        self.ordem_selecao = []
        self.seletor.value = ()
        self.atualizar_fila()
        return campanha, runner

    def trocar_campanha(self, mudanca=None) -> None:
        """Recarrega a campanha escolhida (zera o progresso do runner)."""
        if self.estado["thread"] is not None:
            self.escrever("aguarde a aquisicao em andamento para trocar de campanha")
            self.seletor_campanha.value = Path(self.config["campanha"]).name
            return
        alvo = self.campanhas_dir / str(self.seletor_campanha.value)
        try:
            campanha, runner = self.load(alvo)
        except Exception as exc:  # noqa: BLE001 - mostra no painel
            self.escrever(f"ERRO ao carregar {self.seletor_campanha.value}: {exc}")
            self.seletor_campanha.value = Path(self.config["campanha"]).name
            return
        self.config["campanha"] = alvo
        self.barra.value = 0.0
        self.rotulo.value = "<b>pronto</b>"
        self.escrever(f">> campanha '{campanha.name}': {len(campanha.steps)} etapas")
        self.atualizar_resumo()

    # -- log / progresso ---------------------------------------------------
    def escrever(self, texto: str) -> None:
        """Acrescenta uma linha ao log do painel."""
        self.log.value = (self.log.value + "\n" + texto).strip()

    def esperar_fonte_fria(self) -> None:
        """Y-factor: entre as fases quente e fria, espera o operador desligar."""
        self.estado["continuar"].clear()
        self.btn_continuar.disabled = False
        self.escrever(
            ">> DESLIGUE a fonte de ruido e clique em 'Fonte OFF / continuar'"
        )
        self.rotulo.value = "<b>aguardando: desligue a fonte de ruido</b>"
        self.estado["continuar"].wait()
        self.btn_continuar.disabled = True
        self.escrever(">> fonte fria: retomando a aquisicao")

    def ao_progredir(self, indice: int, decorrido: float, restante: float) -> None:
        """Callback de progresso do runner (barra + rotulo)."""
        # ``passo_atual`` (e nao ``runner.next_step``): a fila pode rodar as
        # etapas fora da ordem do arquivo da campanha
        passo = self.passo_atual
        if passo is not None and passo.sweeps:
            self.barra.value = min(100.0, 100.0 * indice / float(passo.sweeps))
            self.rotulo.value = (
                f"<b>{passo.label}</b>: varredura {indice}/{passo.sweeps} - "
                f"{decorrido:.1f} s"
            )
            return

        duracao = ((passo.duration_sec if passo else 0.0) or 0.0) or 1.0
        if passo is not None and passo.tipo == "YFACTOR":
            duracao *= 2.0  # duas fases: fonte quente + fria
        nome = passo.label if passo else ""
        self.barra.value = min(100.0, 100.0 * decorrido / duracao)
        self.rotulo.value = (
            f"<b>{nome}</b>: {decorrido:.1f} s (faltam {restante:.1f} s)"
        )

    def atualizar_resumo(self) -> None:
        if self.resumo is not None and self.runner is not None:
            self.resumo.value = report.format_summary(
                self.runner.results, self.campanha
            )

    # -- fila de execucao --------------------------------------------------
    def ao_selecionar(self, mudanca=None) -> None:
        """Guarda a **ordem dos cliques** na caixa de selecao.

        ``SelectMultiple.value`` vem na ordem das opcoes (a ordem da campanha),
        nao na ordem em que o operador marcou. Comparando com a selecao
        anterior descobrimos o que acabou de ser marcado e anexamos ao fim da
        fila; o que foi desmarcado sai da fila.
        """
        anteriores = set(self.ordem_selecao)
        marcadas = list(self.seletor.value or ())
        self.ordem_selecao = [
            label for label in self.ordem_selecao if label in marcadas
        ]
        for label in marcadas:
            if label not in anteriores and label not in self.ordem_selecao:
                self.ordem_selecao.append(label)
        self.atualizar_fila()

    def atualizar_fila(self, selecionar: str | None = None) -> None:
        """Redesenha a caixa da fila (ordem de execucao escolhida)."""
        tipos = {
            step.label: step.tipo
            for step in (self.campanha.steps if self.campanha else [])
        }
        pendentes = (
            {step.label for step in self.runner.remaining}
            if self.runner is not None
            else set()
        )
        opcoes = []
        for posicao, label in enumerate(self.ordem_selecao, 1):
            marca = "" if label in pendentes else "  [feita]"
            opcoes.append(
                (f"{posicao}. {label} ({tipos.get(label, '?')}){marca}", label)
            )
        alvo = selecionar or self.fila.value
        self.fila.options = opcoes
        if alvo in self.ordem_selecao:
            self.fila.value = alvo
        else:
            self.fila.value = self.ordem_selecao[0] if self.ordem_selecao else None

    def fila_pendente(self) -> list[str]:
        """Etapas da fila que ainda nao foram executadas, na ordem escolhida."""
        if self.runner is None:
            return []
        pendentes = {step.label for step in self.runner.remaining}
        return [label for label in self.ordem_selecao if label in pendentes]

    def selecionar(self, *labels: str) -> None:
        """Marca etapas (na ordem dada), util para chamar de codigo.

        Ex.: ``painel.selecionar("SA_pico", "VSWR_cabo01")`` executa o SA antes
        do VSWR, mesmo que no arquivo da campanha a ordem seja outra.
        """
        if self.runner is not None:
            alvos = [self.runner.step_by_label(label).label for label in labels]
        else:
            alvos = list(labels)
        self.seletor.value = tuple(alvos)
        self.ordem_selecao = alvos
        self.atualizar_fila()

    def mover(self, delta: int, _botao=None) -> None:
        """Move a etapa marcada na fila uma posicao (``-1`` sobe, ``+1`` desce)."""
        label = self.fila.value
        if not label or label not in self.ordem_selecao:
            return
        atual = self.ordem_selecao.index(label)
        destino = max(0, min(len(self.ordem_selecao) - 1, atual + delta))
        if destino == atual:
            return
        self.ordem_selecao.insert(destino, self.ordem_selecao.pop(atual))
        self.atualizar_fila(selecionar=label)

    def subir(self, _botao=None) -> None:
        self.mover(-1)

    def descer(self, _botao=None) -> None:
        self.mover(+1)

    def remover(self, _botao=None) -> None:
        """Tira da fila a etapa marcada (desmarca na caixa de selecao)."""
        label = self.fila.value
        if not label:
            return
        self.seletor.value = tuple(
            item for item in (self.seletor.value or ()) if item != label
        )

    def limpar(self, _botao=None) -> None:
        """Esvazia a selecao e a fila."""
        self.seletor.value = ()

    def _desmarcar(self, label: str) -> None:
        """Tira a etapa da caixa de selecao (o ``observe`` atualiza a fila)."""
        atuais = tuple(self.seletor.value or ())
        restantes = tuple(item for item in atuais if item != label)
        if restantes != atuais:
            self.seletor.value = restantes

    def reset(self) -> None:
        """Zera o progresso: todas as etapas voltam a ficar pendentes.

        Os resultados ja' obtidos continuam em ``results`` (e no resumo); serve
        para repetir uma medida depois de mexer no hardware sem recarregar a
        campanha.
        """
        if self.estado["thread"] is not None:
            self.escrever("aguarde a aquisicao em andamento para zerar o progresso")
            return
        if self.runner is None:
            return
        self.runner.reset()
        self.atualizar_fila()
        self.atualizar_resumo()
        self.escrever(">> progresso zerado: todas as etapas estao pendentes de novo")

    # -- execucao ----------------------------------------------------------
    def explicar_desfecho(self, desfecho: StepResult) -> None:
        """Deixa claro no log se o desfecho veio dos criterios ou da aquisicao.

        ``FAIL`` significa que a medicao foi feita e o DUT reprovou na
        especificacao; falha do instrumento/codigo aparece como ``ERRO``.
        """
        tipo = desfecho.failure_kind
        if tipo == "aquisicao":
            self.escrever(
                "    ^ ERRO DE AQUISICAO: o instrumento/codigo nao entregou a "
                "medida - o DUT nao foi avaliado"
            )
        elif tipo == "criterio":
            criterios = desfecho.step.pass_criteria or {}
            detalhe = ", ".join(
                f"{k} {'>=' if k.startswith('min_') else '<='} {v}"
                for k, v in criterios.items()
            )
            self.escrever(
                "    ^ REPROVADO NOS CRITERIOS (a medicao foi concluida "
                f"normalmente): {detalhe}"
            )

    def _rodar_uma(self, label: str) -> StepResult | None:
        """Executa **uma** etapa da fila (chamada de dentro da thread)."""
        try:
            passo = self.runner.step_by_label(label)
        except KeyError as exc:
            self.escrever(f"ERRO: {exc}")
            self.barra.bar_style = "danger"
            return None

        self.passo_atual = passo
        self.barra.bar_style = "info"
        self.barra.value = 0.0
        self.rotulo.value = f"<b>{passo.label}</b>: iniciando"
        self.escrever(f"--- {passo.label}: iniciando ({passo.tipo})")
        if passo.comment:
            self.escrever(f"    nota: {passo.comment}")
        try:
            desfecho = self.runner.run_queued_step(
                passo, should_stop=self.estado["parar"].is_set
            )
        except Exception as exc:  # noqa: BLE001 - o erro aparece no painel
            self.escrever(f"ERRO: {exc}")
            self.barra.bar_style = "danger"
            self._desmarcar(passo.label)
            return None

        self._desmarcar(passo.label)  # etapa executada sai da fila
        self.escrever(f"[{desfecho.status}] {desfecho.describe()}")
        self.explicar_desfecho(desfecho)
        self.barra.bar_style = ESTILO_POR_STATUS.get(desfecho.status, "info")
        self.rotulo.value = f"<b>concluido: {desfecho.step.label}</b>"
        return desfecho

    def _rodar(self, fila: list[str]) -> None:
        """Roda a fila inteira, **na ordem** recebida (uma thread por fila)."""
        try:
            for label in fila:
                if self.estado["abortar"]:
                    self.escrever(">> campanha encerrada pelo operador")
                    break
                if self.estado["parar"].is_set():
                    self.escrever(f">> fila interrompida antes de {label}")
                    break
                self._rodar_uma(label)
        finally:
            self.passo_atual = None
            self.estado["thread"] = None
            self.btn_exec.disabled = False
            self.btn_uma.disabled = False
            self.btn_continuar.disabled = True
            self.atualizar_resumo()
            self.atualizar_fila()
            if self.runner is not None:
                faltam = len(self.runner.remaining)
                if self.runner.done:
                    self.escrever("campanha concluida - veja o resumo abaixo")
                else:
                    self.escrever(f">> {faltam} etapa(s) ainda pendente(s) na campanha")

    def _disparar(self, apenas_uma: bool = False) -> None:
        """Prepara a fila e dispara a execucao em uma thread."""
        if self.estado["thread"] is not None:
            self.escrever("ja existe uma aquisicao em andamento")
            return
        if self.runner is None:
            self.escrever("nenhuma campanha carregada")
            return

        fila = self.fila_pendente()
        if not fila:
            if self.runner.done:
                self.escrever("campanha ja concluida")
                return
            proxima = self.runner.next_step
            if self.ordem_selecao:
                self.escrever(
                    "as etapas selecionadas ja' foram executadas - seguindo a "
                    f"ordem da campanha ({proxima.label})"
                )
            else:
                self.escrever(
                    "nenhuma etapa selecionada - seguindo a ordem da campanha "
                    f"({proxima.label})"
                )
            fila = [proxima.label]
        if apenas_uma:
            fila = fila[:1]

        self.estado["parar"].clear()
        self.estado["abortar"] = False
        self.btn_exec.disabled = True
        self.btn_uma.disabled = True
        self.runner.progress = self.ao_progredir
        self.escrever(f">> fila ({len(fila)} etapa(s)): " + " -> ".join(fila))
        self.estado["thread"] = threading.Thread(
            target=self._rodar, args=(fila,), daemon=True
        )
        self.estado["thread"].start()

    def executar(self, _botao=None) -> None:
        """Roda **todas** as etapas da fila, na ordem em que foram marcadas."""
        self._disparar(apenas_uma=False)

    def executar_uma(self, _botao=None) -> None:
        """Roda apenas a primeira etapa pendente da fila (troca de cabos)."""
        self._disparar(apenas_uma=True)

    def parar(self, _botao=None) -> None:
        self.estado["parar"].set()
        self.escrever(">> parada solicitada (mantem o parcial desta etapa)")

    def pular(self, _botao=None) -> None:
        """Pula a proxima etapa **da fila** (ou a proxima da campanha)."""
        if self.runner is None:
            self.escrever("nada para pular")
            return
        fila = self.fila_pendente()
        alvo = fila[0] if fila else self.runner.next_step
        if alvo is None:
            self.escrever("nada para pular")
            return
        desfecho = self.runner.skip_step(alvo, "pulada pelo painel")
        self._desmarcar(desfecho.step.label)
        self.escrever(f"[PULADO] {desfecho.step.label} marcada como pulada")
        self.atualizar_resumo()
        self.atualizar_fila()

    def abortar(self, _botao=None) -> None:
        self.estado["parar"].set()
        self.estado["abortar"] = True
        self.escrever(">> campanha sera' encerrada apos esta etapa")

    def continuar(self, _botao=None) -> None:
        self.estado["continuar"].set()
        self.escrever(">> continuando com a fase fria")

    # -- consulta ----------------------------------------------------------
    @property
    def done(self) -> bool:
        return self.runner is None or self.runner.done

    @property
    def results(self) -> list[StepResult]:
        return [] if self.runner is None else self.runner.results
