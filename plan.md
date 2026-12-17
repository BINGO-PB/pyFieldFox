Vamos construir uma aplicação para automatizar testes de um receptor de RF com um analisador de espectro fieldfox keysight N9912A conectado via LAN e controlado por SCPI.

Vamos medir VSWR, Parametros S e sweeps no modo SA, configurando faixa de frequencia, RWB, VBW, numero de pontos, modo de detecção.

TODO
- Configurar requirements.txt
- criar .venv local incluindo ipython e ipykernel
- Configurar nomes de arquivos com chave de label + timestamp
- incorporar teste padrão SA com tempo de aquisição e fechamento automático.
- Salvamento padrão em data/SA ou data/CAT conforme o tipo de medida realizado.
- Medida pode ser realizada com keyword label e save=True|False

CONCLUÍDO (2026-10-20)
- Revisão dos comandos SCPI do FieldFox:
  * `CONF:SA` / `CONF:VSWR` / `CONF:SPT` -> `INST:SEL "SA"|"CAT"|"NA"` + `CALC:PAR:DEF VSWR`
  * detector `SENS:DET:MODE` -> `SENS:DET:FUNC` (com fallback automático e cache da forma aceita)
  * leituras usavam `write()` (bool) -> agora `query()`/`query_float_list()`
  * socket lê até o terminador ('\n') -> traces de 1001 pontos não truncam
- Verificação automática dos comandos: `src/scpi_check.py`
  (`SYST:HELP:HEADers?` + fila de erros + leitura de volta + nº de pontos).
- Duração em segundos nas medidas (`duration_sec`): varredura repetida com
  acumulação de max-hold/min-hold/média (SA) e pior caso (VSWR); timeout do
  `*OPC?` calculado a partir de `SENS:SWE:MTIM?`.
- FieldFox simulado (`src/fieldfox_sim.py`) para rodar sem bancada.
- Notebook `notebooks/uirapuru_receiver_tests.ipynb`: roteiro completo (13 medidas),
  resumo, 4 figuras e relatório JSON.

VERIFICADO NO HARDWARE (2026-10-20 — 192.168.10.150, N9912A MY51464286, A.08.19)
- `SYST:HELP:HEADers?` responde um BLOCO IEEE 488.2 (#4<bytes>, ~9 kB): precisa
  ser consumido inteiro; senão todas as leituras seguintes ficam defasadas.
  Transporte corrigido + `resync()` após consulta sem resposta.
- A lista de cabeçalhos do instrumento é INCOMPLETA: omite `TRAC:DATA?` e
  `SENS:BAND:RES`, que funcionam. Portanto ela só ordena as tentativas; a
  decisão vem de `SYST:ERR?`.
- Comando de traço muda com o modo: SA = `TRAC:DATA?`; CAT/NA = `CALC:DATA:FDATA?`.
  Memorizado por modo.
- `SENS:FREQ:DATA?` funciona em CAT/NA e é rejeitado em SA (eixo calculado).
- `CALC:PAR:DEF?` informa o tipo ativo ("VSWR") -> define as unidades do traço.
- Não existem: `CONF:*`, `FETC:*`, `CALC:MEAS:FORM`, `ABOR`, `CALC:MARK:STAT`.
- Tempos medidos (1001 pontos, RBW 20 kHz, 960–1360 MHz): ~7 s por varredura SA.
- Verificação completa: RESULTADO OK, fila de erros vazia; medidas SA e VSWR
  com `duration_sec` executadas com sucesso.

ARQUITETURA (2026-10-20) — campanha genérica
- `campaigns/*.json` descreve o que medir (etapas: tipo, faixa, RBW/VBW, pontos,
  duração, critérios). Nada específico no código.
- `src/campaign.py` = motor único (`Campaign`, `CampaignStep`, `CampaignRunner`)
  usado pela CLI e pelo notebook; `run_next_step()` executa **uma** etapa e
  devolve o controle.
- `src/figures.py` = 4 figuras reutilizáveis; `src/report.py` = resumo + JSON.
- `src/main.py` = CLI genérica (`--campaign`, `--only`, `--duration`, `--start`,
  `--stop`, `--rbw`, `--points`, `--simulate`, `--no-save/--no-figures/--no-check`)
  que roda tudo e gera figuras/relatório.
- Notebook: execução etapa a etapa (cada célula roda a janela de aquisição de
  uma etapa e devolve o controle) + célula "automático" opcional.
- `src/test_suite.py` virou adaptador (`TestCase` → `CampaignStep`).

ALINHADO AOS EXEMPLOS DO FABRICANTE (2026-10-20)
- SA: disparo e HOLD sincronizados em um único comando
  (`INIT:IMM;*OPC?`, `INIT:CONT OFF;*OPC?`), como no exemplo Keysight;
  `Measurements.preset()` = `SYST:PRES;*OPC?`; `continuous_mode(True)` =
  `INIT:CONT ON` no fim. Aceita `TRAC:DATA?` e `TRACE:DATA?`.
  Medido: 2 varreduras SA em 3 s (antes 1, com OPC em dois passos).
- VSWR migrado de CAT para o modo NA, seguindo o guia:
  `INST:SEL "NA"` -> `CALC:PAR1:DEF R1` -> `CALC:PAR1:SEL` -> `CALC:FORM SWR`,
  IFBW por `BWID`, média por `AVER:COUN`.
  Medido: ~2,5 s por varredura (contra ~34 s no CAT) e zero erros.
  `BWID?` devolve o valor discreto mais próximo (20 kHz -> 30 kHz).
- A verificação (`run_scpi_check`) agora executa SA e NA e mostra
  "medida: R1, formato: SWR" no relatório por modo.

CABOS EM CAT + ESPERA PELO OPERADOR (2026-10-20)
- Medidas de cabo (`tipo: "VSWR"`) passaram a usar o modo **CAT** por padrão
  (`MeasurementConfig.vswr_mode`, campanha `"vswr_mode": "CAT"`, CLI
  `--vswr-mode CAT|NA|AUTO`). Sequência: `INST:SEL "CAT"` ->
  `CALC:MEAS:TYPE VSWR` (só se o cabeçalho existir) -> `CALC:PAR:DEF VSWR` ->
  `CALC:PAR:SEL`.
- `CALC:MEAS:TYPE` (RL/VSWR/LOSS/ILOS/DTFL/DTFV/TDR) **não existe no A.08.19**:
  `SYST:HELP:HEADers?` lista 402 cabeçalhos e nenhum `CALC:MEAS` (`-113`).
  O driver checa `client.supports()` antes de enviar, sem poluir a fila de erros.
- A campanha **nunca avança sozinha**: entre etapas a CLI mostra o próximo teste
  e espera `[Enter] iniciar / s pular / a abortar` (`--no-pause` desativa).
  No notebook cada execução da célula = uma etapa, com aviso "PARE: troque os
  cabos".
- Corrigido traço obsoleto na troca de modo: logo após `INST:SEL` o instrumento
  podia devolver o traço do modo anterior (observado CAT lendo o traço do NA).
  Agora a primeira leitura após a troca faz uma varredura descartada.
- Pendência de bancada: com a mesma ligação, CAT mede VSWR ≈ 21,5 e NA ≈ 1,59;
  `CORR:STAT OFF` leva o CAT a ≈ 3,2 (NA não muda). Marcador e traço concordam,
  então é estado de calibração do CAT — refazer o QuickCal no modo CAT antes de
  aprovar a campanha; enquanto isso usar `--vswr-mode NA`.
- Medido (401 pontos, IFBW 30 kHz): ~1,3 s por varredura em CAT.
- Erro do notebook (`-213 Init ignored` após um `*OPC?` expirado) corrigido:
  (a) timeout do `*OPC?` cresce com a varredura mais lenta já observada;
  (b) resync do socket quando o `*OPC?` expira (o "1" atrasado ia para o
  `SYST:ERR?` seguinte); (c) `-213` passa a ser tolerado (usa a varredura em
  curso); (d) traço com nº de pontos errado ou valor absurdo (desync) é
  descartado e relido, em vez de virar medida (`VSWR 9.9e33`).
  Reproduzido em 60 s de CAT no hardware: 92 varreduras, nenhum aviso.
- Erro SCPI `SENS:BWID` corrigido: a banda depende do modo (SA -> só
  `SENS:BAND:RES`; CAT/NA -> só `BWID`/`SENS:BWID`; a outra forma dá `-113`).
  Como a lista de `SYST:HELP:HEADers?` só ordena as tentativas e contém
  `SENS:BWID` (mas não `SENS:BAND:RES`), o SA enviava `SENS:BWID` primeiro e
  gerava `-113` a cada varredura. Simulador alinhado ao hardware.
- `CALC:FORMat` ilegal no CAT: o comando só existe no NA (lá o formato é o tipo
  de medida, via `CALC:MEAS:TYPE`/`CALC:PAR:DEF`). O driver não envia mais
  `CALC:FORM` em CAT (`select_measurement` sem formato + `set_display_format`
  ignorado; `measurement_format()` não consulta em CAT, evitando o timeout).
  Simulador devolve `-113` como o instrumento; testes garantem que o CAT não
  emite `CALC:FORM` e que o NA emite `CALC:FORM SWR`.


# Atualizações

Estamos quase lá, mas ainda temos uns parafusos soltos para apertar.

1. Limpar raiz do projeto
2. Preparar para git repository na organização BINGOPB ReceiverTestSuite
3. Incluir um parts.json em data/ com as especificações dos componentes
label, type, model, RF (passive|active), NominalGain, NominalNF, NominalTemperature, MeasuredGain, MeasuredNF, MeasuredTemp, reference (URL to datasheet)
4. Medidas no modo CAT não estão sendo geradas, parece problema com timeout.
5. Vamos permitir definir uma medida com duration (s) OU sweeps (int). As medidas em modo CAT usam apenas sweeps, as medidas em modo SA usam apenas duration
6. O manifesto da observação pode incluir uma string com layout usando labels de parts.json
SA --> CABLE
CABLE --> FILTER_01
que pode ser utilizado para a visualização dos diagramas em mermais.
7. CLI deve usar clik+typer, e vamos corrigir o comportamento da primeira medida que começa independerntemente do usuário, apenas se o usuário interrompe esta que aparecem as opções.
8. No modo notebook, o comportamento não está legal. Acho que um painel em que você efetua as interações em modo gráfico seria mais interessante, rodando concorrente.
9. Vamos mehorar um pouco a usabilidade e design do notebook de relatórios, mas a capacidade de fundir datasets com as meses medidas, garantindo que apenas componentes identicos sejam comparados é importante. Se não há informação de parts, assume-se que a mesma descrição é componente identico.
10. O notebook de relatórios pode exibir os diagramas mermais de cada etapa


Os componentes são:
FieldFox Spectrum Analyser
Test Cable
Phase2 Filter_01
Phase2 Filter_02
ReceiverChain_01
ReceiverChain_02
LNA_01_01
LNA_01_02
LNA_02_01
LNA_02_02
Isolator_01
Isolator_02
CABLE_01
CABLE_02
CABLE_03
CABLE_04
HORN_CABLE_01
HORN_CABLE_02
LOAD50Ohm
NoiseSource

[RECEIVER]
# -- Notebook 01 (Receiver) --------------------------------------------------
# -- Componentes do receptor UIRAPURU (medicoes de parametros S) -------------
# A medicao do LNA (LNA25/26+2x att 20dB.s2p) inclui 2 atenuadores de 20 dB na
# saida; o ganho do LNA e obtido somando esta atenuacao ao S21 medido.
LNA_MEASUREMENT_ATTENUATION_DB = 40.0
# Valores nominais (datasheet) dos LNAs para comparacao. Enquanto estiverem
# ausentes, o notebook exibe "n/d" na coluna nominal.
LNA_NOMINAL_GAIN_DB = 38.0
LNA_NOMINAL_NF_DB = 0.35
DC_BLOCK_INSERTION_DB = 0.6
DC_BLOCK_VSWR = 1.4
# Temperaturas fisicas das cargas usadas nas medicoes de cadeia (Y-factor),
# em kelvin.
# Carga fria: atenuador/terminacao de 50 Ohm a temperatura ambiente.
T_COLD_K = 290.0
# A fonte de ruido nao tem catalogo de ENR. A temperatura de excesso T_NS e'
# obtida da medida do analisador de espectro (ancillary/SA/noise_source) atraves
# de  T_NS = P_medido / (kB * RBW * G_path),  com P_medido em W.
# G_path (dB) e' o ganho liquido do caminho entre o conector da fonte e a
# entrada do analisador. Medido atraves da cadeia de LNAs (RBW = 1 MHz,
# atenuacao de RF = 5 dB), o ganho nao pode passar de ~32 dB, senao
# T_NS < T_cold*(Y-1) e a temperatura de sistema sai negativa
# (`system_temperature.max_path_gain_db`). Adota-se aqui +31,5 dB, coerente com
# um LNA (+38,8 dB medido no .s2p) menos ~7 dB de cabos/divisor ate o ponto de
# medicao. Confirmar o setup e ajustar se necessario.
SA_PATH_GAIN_DB = 31.5
# T_HOT_K nao precisa ser definido: T_hot = T_COLD_K + T_NS.
# Fontes de ruido com ENR de catalogo (se aparecerem) podem ser informadas em
# kelvin, sobrepondo a estimativa pelo analisador.
# T_HOT_K = 0.0

DC_BLOCK_MEASURED_GAIN_DB = -0.181
DC_BLOCK_MEASURED_NF_DB = 0.181

FILTER_MEASURED_GAIN_DB = -0.165
FILTER_MEASURED_NF_DB = 0.165

---

## CONCLUÍDO — itens 1 a 9 (2026-10-20)

| # | Item | Como ficou |
|---|------|------------|
| 1 | Limpar raiz | raiz com `README.md`, `plan.md`, `requirements.txt`, `config.ini`, `setup.sh`, `pyproject.toml`, `.gitignore`, `src/`, `campaigns/`, `data/`, `docs/`, `examples/`, `notebooks/`. Docs antigos em `docs/history/`; scripts legados em `examples/` (com o `sys.path` corrigido). |
| 2 | Repositório git | `git init` + primeiro commit (41 arquivos), `.gitignore` (venv, caches, medidas geradas) e `pyproject.toml` (pacote `receiver-test-suite`, entrada `uirapuru-tests = src.main:app`). Remote `origin` = `git@github.com:BINGOPB/ReceiverTestSuite.git`. |
| 3 | `data/parts.json` | 20 componentes com `label, name, type, model, RF, NominalGain, NominalNF, NominalTemperature, MeasuredGain, MeasuredNF, MeasuredTemp, reference`. Leitor em `src/parts.py` (`load_parts`, `describe`, `same_component`, `component_key`). CLI: `--parts`. |
| 4 | CAT sem gravar / timeout | resolvido: o problema era o `*OPC?` expirando e o `-213 Init ignored` abortando a etapa. Correções: timeout adaptativo, `resync()` após expirar, `-213` tolerado e traço inválido relido. Validado em 60 s de CAT (92 varreduras, sem avisos) e gravação de CSV+JSON confirmada. |
| 5 | duração OU varreduras | `MeasurementConfig.sweeps`; etapa **SA** usa `duration_sec` e etapa **cabo** usa `sweeps` (validação em `CampaignStep.to_config`, erro se misturar). CLI `--sweeps`. Campanha padrão: 120 s (SA) / 20 varreduras (cabo). |
| 6 | layout no manifesto | campo `layout` na campanha (`SA --> CABLE; CABLE --> FILTER_01`); `src/layout.py` gera `flowchart` Mermaid com os labels do `parts.json` e avisa labels fora do catálogo. CLI: `--layout`; notebook de relatório renderiza o diagrama. |
| 7 | CLI com click+typer | `src/main.py` reescrito com `typer` (todos os parâmetros anteriores + `--sweeps`, `--layout`, `--parts`, `--pause/--no-pause`). A **primeira etapa começa** após a verificação SCPI; `Stop this test and Continue / Skip / Abort` aparecem quando o operador interrompe (Ctrl+C) ou a etapa falha. Entre etapas o terminal espera a troca de cabos. |
| 8 | notebook com painel | `notebooks/uirapuru_panel.ipynb`: `ipywidgets` com seletor de etapa, `Executar` (thread), `Parar`, `Pular`, `Abortar`, barra de progresso e log. Execução concorrente: o notebook continua respondendo durante a aquisição. |
| 9 | relatório + fusão | `src/analysis.py` funde as medidas de `data/` agrupando pelo **componente** (`component` da etapa; sem parts, a descrição é a identidade). Notebook de relatório ganhou as seções "Fusão de execuções" (`compare_table`, `runs_table`) e "Layout da observação". Etapas da campanha já declaram `component`. |

Validação: `81 testes passando`, CLI simulada ponta a ponta (`--sweeps 3` + `--duration 2`),
notebooks de testes/painel/relatório executados sem erro, verificação SCPI `OK` no
hardware com fila de erros vazia.




Plano de campanha completa
SA: SA --> LOAD50
CAT: SA --> CABLE --> LOAD50
SA: SA --> CABLE --> FILTER_01 --> LOAD50
SA: SA --> CABLE --> FILTER_02 --> LOAD50
CAT: SA --> CABLE_01 --> LOAD50
CAT: SA --> CABLE_02 --> LOAD50
CAT: SA --> CABLE_03 --> LOAD50
CAT: SA --> CABLE_04 --> LOAD50
SA: SA --> CABLE --> FILTER_01 --> CABLE_01 --> LOAD50
SA: SA --> CABLE --> FILTER_02 --> CABLE_02 --> LOAD50
SA: SA --> CABLE --> FILTER_01 --> CABLE_01 --> REC_01 --> LOAD50
SA: SA --> CABLE --> FILTER_02 --> CABLE_02 --> REC_02 --> LOAD50
CAT: SA --> CABLE --> NoiseSource
SA: SA --> CABLE --> FILTER_01 --> NoiseSource
SA: SA --> CABLE --> FILTER_02 --> NoiseSource