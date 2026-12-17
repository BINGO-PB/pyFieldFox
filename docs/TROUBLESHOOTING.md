# 🔧 Troubleshooting - Guia de Problemas e Soluções

## Conexão SCPI

### ❌ Erro: "Connection refused" ou "Timeout"

**Sintomas**:
```
Connection failed: timed out
Failed to connect to 192.168.1.150:5025
```

**Causas Comuns**:
1. FieldFox desligado ou não acessível
2. IP incorreto
3. Cabo de rede desconectado
4. Firewall bloqueando porta 5025

**Soluções**:
```bash
# 1. Verificar se o FieldFox responde
ping 192.168.1.150

# 2. Tentar telnet na porta SCPI
telnet 192.168.1.150 5025

# 3. Verificar o IP do FieldFox
# No FieldFox: Menu → System → System Info → Network

# 4. Usar modo simulado para testes
python -c "from src.notebook_helpers import *; client = connect_to_instrument(simulate=True)"

# 5. Reiniciar o serviço SCPI do FieldFox
# No FieldFox: Menu → System → Service → Restart Network Services
```

**Solução no notebook**:
```python
from src.notebook_helpers import connect_to_instrument

# Modo simulado para testes
client = connect_to_instrument(simulate=True)
print(client.query("*IDN?"))
```

---

### ❌ Erro: "Socket Read Timeout"

**Sintomas**:
```
Timeout reading response
SCPI command took too long
```

**Causa**: Comando SCPI demorou mais que o timeout configurado

**Solução**:
```python
from src.scpi_client import SCPIConfig, SCPIClient

# Aumentar timeout para 30 segundos
config = SCPIConfig(
    host="192.168.1.150",
    port=5025,
    timeout=30.0  # ← aumentado
)
client = SCPIClient(config)
```

---

## Medidas e Campanha

### ❌ Erro: "Campanha não carregada"

**Sintomas**:
```
FileNotFoundError: campaign.json not found
```

**Solução**:
```python
from src.notebook_helpers import setup_environment, load_campaign

paths = setup_environment("receiver_tests")

# Verificar se arquivo existe
import os
camp_file = paths['campaigns'] / "uirapuru_with_noise.json"
print(f"Arquivo existe: {camp_file.exists()}")

# Listar campanhas disponíveis
print(f"Campanhas: {os.listdir(paths['campaigns'])}")

# Carregar
campaign = load_campaign("uirapuru_with_noise.json", paths)
```

---

### ❌ Erro: "Componente não encontrado"

**Sintomas**:
```
Component 'NoiseSource' not found in parts.json
```

**Solução**: Adicionar componente em `data/parts.json`

```json
{
  "NoiseSource": {
    "name": "Noise Source",
    "type": "RF_Source",
    "model": "Model_XYZ",
    "reference": "https://..."
  }
}
```

---

## Y-factor / Ruído

### ❌ A medida ficou parada em "aguardando: desligue a fonte de ruido"

**Causa**: o Y-factor tem **duas fases** (fonte ligada = quente, desligada = fria).

**Solução**: desligue a fonte de ruido fisicamente e clique em
`Fonte OFF / continuar` (painel) ou pressione ENTER no terminal (CLI).
Se `T_HOT_K`/`ENR_DB` estiver definido, o ganho do trajeto
(`SA_PATH_GAIN_DB`) deixa de ser necessario.

### ❌ Temperatura de Ruído Negativa

**Sintomas**:
```
System temperature: -150 K (invalid!)
```

**Causa**: Ganho do caminho SA muito alto

**Solução**: Ajustar `SA_PATH_GAIN_DB` em `campaigns/uirapuru_with_noise.json`

```json
{
  "noise_config": {
    "T_COLD_K": 290.0,
    "SA_PATH_GAIN_DB": 30.0,  // ← reduzir de 31.5
    "max_path_gain_db": 31.5
  }
}
```

**Como medir ganho correto**:
1. Desligar NoiseSource
2. Conectar atenuador calibrado de -5 dB
3. Executar SA com RBW = 1 MHz
4. Ganho = leitura_sa + atenuação

---

### ❌ Variação grande no Y-factor

**Sintomas**:
```
Y-factor: 0.5 (quente), 45.2 (frio) - muito variável
```

**Causa**: Número insuficiente de pontos de média

**Solução**: Aumentar `YF_AVERAGE_POINTS`

```json
{
  "noise_config": {
    "YF_AVERAGE_POINTS": 10  // ← aumentar de 5
  }
}
```

Ou aumentar `duration_sec`:
```json
{
  "label": "YFactor_test",
  "tipo": "YFactor",
  "duration_sec": 240  // ← de 120 para 240 segundos
}
```

---

## Notebooks

### ❌ Erro: "ImportError: No module named 'src'"

**Sintomas**:
```
ImportError: No module named 'src.notebook_helpers'
```

**Solução**: Chamar `setup_environment()` na primeira célula

```python
from src.notebook_helpers import setup_environment
paths = setup_environment("receiver_tests")
```

---

### ❌ Widgets não aparecem

**Sintomas**:
```
No output from ipywidgets
```

**Solução**: Instalar extensão Jupyter

```bash
jupyter nbextension enable --py --sys-prefix ipywidgets
jupyter labextension install @jupyter-widgets/jupyterlab-manager
```

---

## Salvamento de Dados

### ❌ Erro: "Permission denied" ao salvar

**Sintomas**:
```
PermissionError: [Errno 13] Permission denied: '/data/SA/...'
```

**Solução**: Verificar permissões

```bash
chmod -R 777 /share/public/pyFieldFox/data/
```

---

### ❌ Arquivo já existe

**Sintomas**:
```
File exists: example_measurement.json
```

**Solução**: Usar timestamp automático

```python
from datetime import datetime

filename = f"test_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
save_results(data, filename, paths, "SA")
```

---

## Simulador (FieldFox)

### ❌ Simulador retorna dados inválidos

**Sintomas**:
```
VSWR: 9.9e33 (valor absurdo)
```

**Solução**: Usar mock com dados realistas

```python
from src.fieldfox_sim import FieldFoxSimulator

sim = FieldFoxSimulator()
# Usar simulador para testes de integração
```

---

## Performance

### ⚠️ Comando lento

**Sintomas**:
```
SA sweep took 15 seconds (expected ~7)
```

**Solução**: Verificar configuração RBW/VBW

```python
# Aumentar RBW = varredura mais rápida
config = MeasurementConfig(
    rbw_hz=100e3,  # ← aumentar de 20e3
    vbw_hz=100e3,  # ← aumentar de 100e3
)
```

---

## Relatório e Análise

### ❌ Erro: "Datasets incompatíveis"

**Sintomas**:
```
Cannot merge: different components
```

**Solução**: Usar `same_component()` para verificar

```python
from src.parts import same_component

if same_component("CABLE_01", "CABLE_01"):
    # OK para fusão
    pass
else:
    # Diferentes componentes
    pass
```

---

## Limpeza

### 🧹 Como arquivar medidas antigas

```bash
# Arquivar manualmente
mv data/SA/old_file.csv data/ARCHIVED/2026-10-01/

# Ou usar script (quando disponível)
python scripts/archive_old_measurements.py --days 30
```

---

## Suporte Adicional

Para problemas não listados:

1. **Verificar logs**:
   ```bash
   tail -f receiver_tests.log
   ```

2. **Ativar debug**:
   ```python
   import logging
   logging.basicConfig(level=logging.DEBUG)
   ```

3. **Consultar documentação**:
   - Campanha: `docs/CAMPAIGN_GUIDE.md`
   - Instalação: `docs/INSTALLATION.md`
   - Y-factor: `docs/Y_FACTOR_GUIDE.md`

---

**Versão**: 1.0
**Data**: 2026-10-23
**Mantido por**: Equipe UIRAPURU

