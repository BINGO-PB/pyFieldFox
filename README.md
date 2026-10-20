# RF Receiver Test Automation System

Aplicação para automatizar testes de receptor RF com analisador de espectro **Keysight FieldFox N9912A** via SCPI (LAN).

## 📋 Funcionalidades

### Medições Suportadas
- **VSWR** - Medição de reflexão e perda de retorno
- **S21** - Medição de parâmetros de transmissão (magnitude e fase)
- **Spectrum Analysis (SA)** - Análise de espectro com sweep configurável

### Configurações Parametrizáveis
- Faixa de frequência (Start/Stop)
- RBW (Resolution Bandwidth)
- VBW (Video Bandwidth)  
- Número de pontos de medição
- Modo de detecção (Peak, Log, Sample, Average)
- Tempo de residência
- **Duração da medida em segundos** (`duration_sec`): o instrumento é varrido
  repetidamente durante esse intervalo e o host acumula `max-hold`, `min-hold`
  e média (SA) ou o pior caso por ponto (VSWR).

### Recursos
- ✅ Cliente SCPI com comunicação via socket LAN
- ✅ **FieldFox simulado** (`src/fieldfox_sim.py`) para rodar sem hardware
- ✅ **Verificação dos comandos SCPI** (leitura de volta + `SYST:ERR?`)
- ✅ Medições com duração configurável em segundos
- ✅ Medições automatizadas
- ✅ Armazenamento de resultados (CSV + metadados JSON)
- ✅ Suite de testes com critérios de passa/falha
- ✅ Relatórios automáticos
- ✅ Testes unitários

## 📁 Estrutura do Projeto

```
receiver/
├── src/
│   ├── __init__.py
│   ├── scpi_client.py          # Cliente SCPI + construtor de comandos
│   ├── fieldfox_sim.py         # FieldFox simulado (sem hardware)
│   ├── scpi_check.py           # Verificação do plano de comandos SCPI
│   ├── measurements.py         # Medições (com duration_sec)
│   ├── data_storage.py         # Armazenamento e relatórios
│   ├── test_suite.py           # Suite de testes automatizados
│   ├── main.py                 # Aplicação principal
│   └── test_measurements.py    # Testes unitários
├── data/                       # Diretório para resultados
├── notebooks/
│   └── uirapuru_receiver_tests.ipynb   # Roteiro UIRAPURU + visualização
├── plan.md                     # Plano do projeto
└── README.md                   # Este arquivo
```

## 🚀 Como Usar

### Instalação

```bash
cd /share/public/receiver
pip install -r requirements.txt  # se houver
```

### Uso Básico

```python
from src.scpi_client import SCPIConfig, SCPIClient
from src.measurements import Measurements, MeasurementConfig, DetectorMode

# Configurar conexão
config = SCPIConfig(
    host="192.168.1.150",  # IP do FieldFox (config.ini)
    port=5025,
    timeout=10.0,
    # simulate=True,       # use o FieldFox simulado, sem hardware
)

client = SCPIClient(config)
client.connect()
print(client.get_idn())

measurements = Measurements(client)

sweep = MeasurementConfig(
    start_freq_hz=960e6,
    stop_freq_hz=1360e6,
    rbw_hz=20e3,
    vbw_hz=100e3,
    num_points=1001,
    detector_mode=DetectorMode.POSITIVE_PEAK,
)

# Medida de espectro com duração de 300 s (acumula max-hold/min-hold/média)
result = measurements.measure_spectrum(sweep, duration_sec=300, label="SA_filtro01_load", save=True)
print(result.peak(), result.sweep_count, result.acquisition_time_s)

# VSWR ao longo da faixa durante 60 s (pior caso)
vswr = measurements.measure_vswr_trace(sweep, duration_sec=60, label="VSWR_cabo_teste", save=True)
print(vswr.max_vswr, vswr.min_return_loss_db)

client.disconnect()
```

### Executar uma Campanha (CLI genérica)

O programa é **genérico**: o que será medido vem de um arquivo de campanha
(JSON) ou de parâmetros — não do código. A partir da raiz do projeto:

```bash
python -m src.main                                   # campanha campaigns/uirapuru.json
python -m src.main --list                            # lista as etapas e sai
python -m src.main --simulate                        # FieldFox simulado
python -m src.main --duration 60                     # 60 s de aquisição por etapa
python -m src.main --only VSWR_cabo_teste,SA_filtro01_load
python -m src.main --campaign campaigns/outra.json
python -m src.main --start 2.4e9 --stop 2.5e9 --rbw 1e6 --points 1001
python -m src.main --vswr-mode NA                   # medidas de cabo em NA
python -m src.main --no-pause                       # sem pausa entre etapas
python -m src.main --no-figures --no-save --no-check
python -m src.main --host 192.168.10.150 --port 5025 --timeout 20 -v
python -m src.main --on-error abort                 # sem perguntar (continue|skip|abort)
```

**A campanha nunca avança sozinha.** As etapas envolvem troca física de cabos,
então entre uma etapa e a seguinte a CLI mostra qual é o próximo teste e espera
no terminal:

```
ETAPA 3/13 pronta: SA_filtro02_load  (SA)
  faixa 960-1360 MHz | RBW 20 kHz | 401 pontos | 120 s de aquisicao
  >> Faca a troca fisica de cabos/conectores e confirme.
  [Enter] iniciar aquisicao    [s] pular etapa    [a] abortar
```

`--no-pause` desativa a espera (só use em ensaio/automação). Dentro de cada
etapa a aquisição roda a **janela inteira** de `duration_sec` (varrendo em
repetição).

As medidas de cabo (etapa `tipo: "VSWR"`) usam o modo **CAT** — o adequado para
cabos no FieldFox. `--vswr-mode NA` força o modo de rede e `--vswr-mode AUTO`
tenta CAT e cai para NA.

Se uma etapa falhar (erro de comunicação, critério não atendido ou aquisição
interrompida), a CLI pergunta:

```
  [1] Stop this test and Continue   (mantém o resultado parcial e segue)
  [2] Skip                          (descarta esta etapa e segue)
  [3] Abort                         (encerra a campanha)
```

Durante a janela de aquisição, `Ctrl+C` para **apenas a etapa** (o que já foi
acumulado é mantido) e em seguida aparece a mesma pergunta. Com
`--on-error continue|skip|abort` a decisão é automática (útil em scripts/CI).

A CLI executa todas as etapas em sequência, mostra `PASS/FAIL` por etapa e
gera:

- `data/SA/`, `data/VSWR/` — CSV + JSON de cada medida;
- `data/CAT/<campanha>_<timestamp>.json` — relatório (resumo, parâmetros,
  comandos aceitos, verificação SCPI);
- `data/CAT/figuras_<timestamp>/01..04 *.png` — as quatro figuras.

Códigos de saída: `0` sem falhas · `1` etapa reprovada/erro · `2` campanha inválida.

Se o instrumento não responder, cai automaticamente no simulador
(`--no-fallback` desativa).

### Definir a campanha (JSON)

`campaigns/uirapuru.json`:

```json
{
  "name": "UIRAPURU",
  "description": "Campanha de testes do receptor",
  "defaults": {
    "start_freq_hz": 960e6, "stop_freq_hz": 1360e6,
    "rbw_hz": 20000, "vbw_hz": 100000, "num_points": 1001,
    "duration_sec": 300, "averages": 1, "detector_mode": "POS",
    "vswr_mode": "CAT"
  },
  "steps": [
    {
      "label": "VSWR_cabo_teste",
      "tipo": "VSWR",
      "descricao": "VSWR cabo de teste",
      "pass_criteria": {"max_vswr": 2.0, "min_return_loss_db": 9.5}
    },
    {
      "label": "SA_filtro01_load",
      "tipo": "SA",
      "descricao": "SA: filtro01 + load",
      "duration_sec": 600
    }
  ]
}
```

- `tipo`: `"SA"` (espectro) ou `"VSWR"` (pior caso na faixa);
- qualquer chave de `defaults` pode ser sobrescrita dentro da etapa;
- `pass_criteria` é opcional (SA aceita `min_peak_dbm`, `max_peak_dbm`,
  `min_avg_dbm`, `max_avg_dbm`);
- `dev` (opcional) descreve o DUT **apenas para o simulador**.

### Executar Testes Unitários

```bash
cd /share/public/receiver
.venv/bin/python -m pytest src/test_measurements.py -v
# ou
python -m unittest src.test_measurements
```

> Os testes rodam contra o **FieldFox simulado** — não precisam de hardware.

### Notebook (execução etapa a etapa)

`notebooks/uirapuru_receiver_tests.ipynb` usa o **mesmo motor** da CLI:

1. conecta e **verifica os comandos SCPI**;
2. carrega a campanha e lista as etapas;
3. a célula da seção 2 executa **uma** etapa: varre o instrumento durante
   `duration_sec` e **para**, mostrando o próximo teste — rode a célula
   novamente para avançar;
4. a célula "automático" (`CONFIG["auto_run_remaining"] = True`) roda o restante;
5. resumo, quatro figuras e gravação do relatório.

```python
CONFIG["simulate"] = False          # True força o simulador
CONFIG["duracao"] = 60              # None = duração de cada etapa
CONFIG["duracao_sim"] = 5.0         # janela usada no simulador
CONFIG["auto_run_remaining"] = False  # etapa a etapa (padrão)
```

Para a bancada:

```python
CONFIG["duration_sec_hw"] = 300.0             # segundos por medida no hardware
```

### Notebook (relatório de uma campanha já gravada)

`notebooks/uirapuru_campaign_report.ipynb` **não fala com o instrumento**: lê o
que foi gravado em `data/` e monta o relatório.

1. lista os relatórios de campanha (`data/CAT/*.json`) e escolhe o mais recente
   **com etapas executadas**;
2. `load_campaign()` junta cada etapa do relatório ao CSV da medida (casando
   pelo label e pela ordem de execução);
3. tabela por etapa (pico no SA / VSWR máximo no cabo, varreduras, veredito);
4. as mesmas quatro figuras da CLI;
5. comparação de execuções repetidas do mesmo label (ex.: cabo antes/depois);
6. exporta `RELATORIO.md` + as figuras em `data/CAT/relatorio_<data>/`.

A leitura é feita por `src/data_loader.py`, que devolve os mesmos objetos da
CLI (`StepResult` + `SpectrumResult`/`VSWRTraceResult`) — por isso resumo e
figuras saem idênticos aos da execução ao vivo:

```python
from src.data_loader import latest_report, load_campaign, discover

relatorio, resultados = load_campaign(latest_report())   # mais recente com dados
for item in discover():                                  # medidas em data/
    print(item.criado, item.tipo, item.label, item.path.name)
```

### Verificar os comandos SCPI antes de medir

```python
from src.scpi_check import run_scpi_check

report = run_scpi_check(client, measurements=measurements, config=sweep)
print(report.format_table())   # OK / ALTERNATIVA / NAO SUPORTADO por função
```

## 🔧 Módulos

### `scpi_client.py`
- `SCPIConfig`: Configuração da conexão (`simulate=True` usa o simulador)
- `SCPIClient`: Cliente SCPI (`query`, `query_float_list`, `wait_opc`,
  `errors`, `command_headers`, `supports`, `resolve`)
- `SCPICommandBuilder`: Construtor de comandos SCPI

**Exemplo:**
```python
config = SCPIConfig(host="192.168.1.100")
client = SCPIClient(config)
client.connect()
idn = client.query("*IDN?")
client.disconnect()
```

### `measurements.py`
- `Measurements`: Classe principal para medições
- `MeasurementConfig`: Configuração de sweep
- `DetectorMode`: Enum com modos de detecção
- `VSWRResult`, `S21Result`, `SpectrumResult`: Tipos de resultado

**Exemplo:**
```python
from src.measurements import Measurements, MeasurementConfig, DetectorMode

config = MeasurementConfig(
    start_freq_hz=960e6,
    stop_freq_hz=1360e6,
    rbw_hz=20e3,
    vbw_hz=100e3,
    num_points=1001,
    detector_mode=DetectorMode.POSITIVE_PEAK
)

result = measurements.measure_spectrum(config, duration_sec=30)
print(f"Pico: {result.peak()[1]:.2f} dBm")
print(f"Varreduras: {result.sweep_count} em {result.acquisition_time_s:.1f} s")
```

### `data_storage.py`
- `MeasurementDatabase`: Salva resultados em CSV/JSON
- `MeasurementReporter`: Gera sumários e relatórios

**Exemplo:**
```python
from data_storage import MeasurementDatabase

db = MeasurementDatabase("data")
db.save_vswr_results(results, "vswr_test.csv")
db.save_test_report("test_name", measurements)
```

### `test_suite.py`
- `TestCase`: Definição de caso de teste
- `RFReceiverTestSuite`: Suite completa com conectividade e execução

**Exemplo:**
```python
from test_suite import TestCase, RFReceiverTestSuite

test = TestCase(
    name="VSWR_2.4GHz",
    description="VSWR at 2.4 GHz",
    measurement_type="VSWR",
    config=config,
    pass_criteria={"max_vswr": 2.0}
)
```

## 📊 Comandos SCPI Implementados

### Configuração de Frequência
- `SENS:FREQ:STAR <freq>` - Frequência inicial
- `SENS:FREQ:STOP <freq>` - Frequência final
- `SENS:FREQ:CENT <freq>` - Frequência central
- `SENS:FREQ:SPAN <freq>` - Span de frequência

### Configuração de Bandwidth
- `SENS:BAND:RES <bw>` - Resolution Bandwidth (RBW)
- `SENS:BAND:VID <bw>` - Video Bandwidth (VBW)

### Configuração de Sweep
- `SENS:SWE:POIN <num>` - Número de pontos
- `SENS:SWE:TIME <s>` / `SENS:SWE:MTIM?` - Tempo de varredura (ajuste / duração real)
- `SENS:BAND:RES <hz>` / `SENS:BAND:VID <hz>` - RBW / VBW
- `SENS:DET:FUNC <mode>` - Modo de detecção (POS, NEG, SAMP, AVER, NORM)
- `INST:SEL "SA"|"CAT"|"NA"` - Modo de medição (`INST:CAT?` lista os modos)
- `CALC:PAR<n>:DEF <medida>` - Medida em NA/CAT (ex.: `R1`, `S21`)
- `CALC:FORMat <SWR|MLOG|PHAS>` - Formato de exibição (SWR = VSWR, MLOG = dB)

### Execução e Leitura
- `INIT:CONT OFF;*OPC?` - HOLD sincronizado (padrão dos exemplos Keysight)
- `INIT:IMM;*OPC?` - Disparo único sincronizado
- `INIT:CONT ON` - volta ao modo contínuo ao final
- `TRAC:DATA?` / `TRACE:DATA?` - Lê o traço em **SA**
- `CALC:PAR1:DEF R1` + `CALC:PAR1:SEL` + `CALC:FORM SWR` - medida VSWR em **NA**
- `BWID <hz>` - IFBW no modo NA; `AVER:COUN <n>` - média de varreduras
- `CALC:DATA:FDATA?` - Lê o traço em **NA**
- `SENS:FREQ:DATA?` - Eixo de frequência em **NA**
- `CALC:MARK1:X|Y?` - Marcador (medida pontual)
- `SYST:ERR?` - Fila de erros; `SYST:PRES;*OPC?` - preset
- `SYST:HELP:HEADers?` - Comandos declarados pelo instrumento

> Conjunto **verificado no FieldFox do laboratório** (N9912A, firmware A.08.19) —
> veja a tabela completa, com o que existe e o que não existe, em
> [`docs/SCPI_COMMANDS.md`](docs/SCPI_COMMANDS.md).

> A referência completa, com a lista de comandos alternativos aceitos por
> firmwares diferentes, está em [`docs/SCPI_COMMANDS.md`](docs/SCPI_COMMANDS.md).

## 🧪 Testes Unitários

Executar todos os testes:
```bash
python -m unittest discover -s src -p "test_*.py"
```

Executar testes específicos:
```bash
python -m unittest src.test_measurements.TestSCPICommandBuilder
```

## 📈 Fluxo de Medição

```
Conectar → Configurar Sweep → Selecionar Modo → Triggerar Medição 
→ Aguardar Conclusão → Ler Dados → Validar Critérios → Salvar Resultados
```

## 🔌 Conexão com FieldFox

O FieldFox deve estar:
1. Conectado à rede LAN
2. Com SCPI habilitado (porta 5025)
3. Com IP/porta em `config.ini` (`HOST = "192.168.10.150"`)

Para descobrir o IP do equipamento:
- Menu → System → Network → IP Address

## 📝 Resultados

Os resultados são salvos em `/share/public/receiver/data/`:

### Formato CSV (Medições)
```
Frequency (Hz),VSWR,Return Loss (dB),Timestamp
2400000000,1.50,16.50,2024-10-20T08:54:37
```

### Formato JSON (Relatório)
```json
{
  "test_name": "RF_Receiver_AutoTest",
  "timestamp": "2024-10-20T08:54:37",
  "measurements": {
    "VSWR_2.4GHz": {
      "type": "VSWR",
      "result": {
        "frequency_hz": 2400000000,
        "vswr": 1.5,
        "return_loss_db": 16.5
      }
    }
  }
}
```

## 🎯 Exemplos de Casos de Teste Padrão

A suite padrão inclui:

1. **VSWR_2.4GHz**: VSWR em 2.4 GHz (max VSWR: 2.0)
2. **VSWR_5.8GHz**: VSWR em 5.8 GHz (max VSWR: 2.0)
3. **S21_2.4GHz**: S21 em 2.4 GHz (-20 a 0 dB)
4. **Spectrum_2.4GHz_Band**: Análise espectral da banda ISM 2.4 GHz

## 🔄 Próximas Melhorias

- [ ] Suporte para múltiplos canais
- [ ] Plotagem gráfica de resultados (matplotlib)
- [ ] Interface web (Flask/FastAPI)
- [ ] Histórico de medições
- [ ] Alertas e notificações
- [ ] Compensação de calibração
- [ ] Exportação para Excel

## 📞 Suporte

Para dúvidas sobre:
- **SCPI**: Consulte manual do FieldFox
- **Código**: Veja docstrings nas classes
- **Testes**: Execute `python -m unittest -v`

---

**Desenvolvido para automação de testes RF com Keysight FieldFox N9912A**
