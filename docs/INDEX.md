# Documentação — RF Receiver Test Suite (UIRAPURU)

Ponto de entrada do projeto: [`../README.md`](../README.md).

## Comece por aqui

| Documento | Conteúdo |
|-----------|----------|
| [`../README.md`](../README.md) | visão geral, instalação, CLI, campanha JSON, notebooks |
| [`INSTALLATION.md`](INSTALLATION.md) | instalação detalhada (venv, kernel, dependências) |
| [`SCPI_COMMANDS.md`](SCPI_COMMANDS.md) | comandos verificados no N9912A (A.08.19), por modo |
| [`REFERENCE.md`](REFERENCE.md) | referência rápida da API Python |
| [`QUICKSTART.md`](QUICKSTART.md) | roteiro de 5 minutos |
| [`PROJECT_SUMMARY.md`](PROJECT_SUMMARY.md) | histórico da arquitetura |

## Uso diário

```bash
# 1) etapas da campanha
python -m src.main --list

# 2) componentes (data/parts.json) e diagrama do setup
python -m src.main --parts
python -m src.main --layout

# 3) campanha no hardware (pausa entre etapas para trocar cabos)
python -m src.main

# 4) sem bancada
python -m src.main --simulate --no-pause

# 5) testes
.venv/bin/python -m pytest src/test_measurements.py -q
```

## Notebooks

| Notebook | Para quê |
|----------|----------|
| `notebooks/uirapuru_receiver_tests.ipynb` | executa a campanha **etapa a etapa** (uma célula por etapa) |
| `notebooks/uirapuru_panel.ipynb` | **painel gráfico** (ipywidgets): executar/parar/pular/abortar em thread |
| `notebooks/uirapuru_campaign_report.ipynb` | **relatório** dos dados já gravados: resumo, fusão por componente, layout, figuras |

## Estrutura

```
src/
  scpi_client.py     transporte TCP, comandos e validadores SCPI
  measurements.py    motor de medidas (SA, VSWR/CAT, S21) e janelas de aquisição
  campaign.py        campanha JSON + CampaignRunner (etapa a etapa)
  main.py            CLI (click + typer)
  parts.py           catálogo de componentes (data/parts.json)
  layout.py          layout da observação -> diagrama Mermaid
  analysis.py        fusão de datasets por componente
  data_loader.py     leitura das medidas gravadas (CSV + JSON)
  figures.py         as quatro figuras da campanha
  report.py          resumo em texto + relatório JSON
  scpi_check.py      verificação dos comandos no instrumento
  fieldfox_sim.py    FieldFox simulado (sem bancada)
  test_measurements.py  testes (pytest/unittest)
campaigns/           definição das campanhas (JSON)
data/parts.json      catálogo de componentes (versionado)
data/SA, data/VSWR, data/CAT   medidas, traços e relatórios (não versionados)
docs/history/        documentação antiga (START_HERE, UPDATES)
examples/            scripts legados (demo.py, standard_sa_test.py)
```
