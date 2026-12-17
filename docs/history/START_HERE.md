# 🚀 START HERE - RF Receiver Test Automation

## Bem-vindo! 👋

Este projeto fornece uma **solução completa e pronta para usar** para automação de testes RF com o **Keysight FieldFox N9912A**.

---

## ⚡ Quickstart (5 minutos)

```bash
# 1. Instalar
cd /share/public/pyFieldFox
pip install -r requirements.txt

# 2. Testar
python demo.py

# 3. Executar testes
cd src && python -m unittest discover
```

**Resultado esperado:** Demo + 15 testes ✅ passando

---

## 📚 Documentação

### Para Começar
1. **[QUICKSTART.md](QUICKSTART.md)** - 5 minutos para começar
2. **[README.md](README.md)** - Documentação completa

### Para Entender Melhor
3. **[docs/SCPI_COMMANDS.md](docs/SCPI_COMMANDS.md)** - Referência de comandos
4. **[docs/INSTALLATION.md](docs/INSTALLATION.md)** - Instalação detalhada

### Para Aprender com Exemplos
5. **[demo.py](demo.py)** - Demonstração executável
6. **[notebooks/example_usage.ipynb](notebooks/example_usage.ipynb)** - Jupyter notebook

### Visão Geral
7. **[PROJECT_SUMMARY.md](PROJECT_SUMMARY.md)** - Sumário executivo

---

## 🎯 Seus Próximos Passos

### Opção A: Testar Primeiro (Recomendado)
```bash
python demo.py  # Executa com dados simulados
```
👉 **Próximo:** Leia [README.md](README.md)

### Opção B: Usar com Seu FieldFox
```bash
# 1. Descobrir IP do FieldFox
# No FieldFox: Menu → System → Network

# 2. Editar config.ini
HOST = 192.168.1.100  # Seu IP aqui
PORT = 5025

# 3. Executar
python src/main.py
```
👉 **Próximo:** Leia [docs/INSTALLATION.md](docs/INSTALLATION.md)

### Opção C: Aprender com Jupyter
```bash
jupyter notebook notebooks/example_usage.ipynb
```
👉 **Próximo:** Execute célula por célula e explore

---

## 📂 Estrutura do Projeto

```
pyFieldFox/
├── src/                      # Código-fonte
│   ├── scpi_client.py       # 🔌 Comunicação com FieldFox
│   ├── measurements.py      # 📊 Medições (VSWR, S21, SA)
│   ├── data_storage.py      # 💾 Armazenamento
│   ├── test_suite.py        # ✅ Testes Automatizados
│   ├── main.py              # 🚀 Aplicação Principal
│   └── test_measurements.py # 🧪 Testes Unitários (15)
│
├── docs/                     # Documentação
│   ├── SCPI_COMMANDS.md     # Referência técnica
│   └── INSTALLATION.md      # Guia de instalação
│
├── notebooks/                # Jupyter
│   └── example_usage.ipynb  # Exemplos interativos
│
├── README.md                 # Documentação principal
├── QUICKSTART.md             # Guia 5 minutos
├── START_HERE.md             # Este arquivo
├── PROJECT_SUMMARY.md        # Sumário executivo
├── demo.py                   # 🎬 Demonstração
└── config.ini                # ⚙️ Configuração
```

---

## 🎓 O Que Você Pode Fazer

### 1. Medições Individuais
```python
from scpi_client import SCPIConfig
from measurements import Measurements, MeasurementConfig

config = MeasurementConfig(start_freq_hz=2.4e9, stop_freq_hz=2.4e9)
result = measurements.measure_vswr(2.4e9, config)
print(f"VSWR: {result.vswr:.3f}")
```

### 2. Testes Automatizados
```python
from test_suite import RFReceiverTestSuite, create_default_test_suite

suite = RFReceiverTestSuite(scpi_config)
suite.connect()
results = suite.run_test_suite(create_default_test_suite())
print(suite.generate_summary())
```

### 3. Análise de Espectro
```python
from measurements import Measurements, MeasurementConfig

config = MeasurementConfig(
    start_freq_hz=2.4e9,
    stop_freq_hz=2.5e9,
    rbw_hz=1e6,
    num_points=101
)
result = measurements.measure_spectrum(config)
```

---

## ✅ Verificação de Setup

```bash
# 1. Python correto?
python --version  # Deve ser 3.8+

# 2. Dependências instaladas?
pip install -r requirements.txt

# 3. Demo funciona?
python demo.py  # Deve exibir "✓ Demonstração concluída"

# 4. Testes passam?
cd src && python -m unittest discover  # Deve exibir "OK"
```

---

## 🆘 Precisa de Ajuda?

| Problema | Solução |
|----------|---------|
| Demo não funciona | Reinstale: `pip install -r requirements.txt` |
| Testes falhando | Verifique PYTHONPATH: `export PYTHONPATH=src` |
| Python 3.7 ou menor | Upgrade: `python -m pip install --upgrade python` |
| FieldFox não conecta | Verifique IP em Menu → System → Network |
| Porta 5025 bloqueada | Verifique firewall e cabo Ethernet |

👉 **Mais detalhes:** Leia [docs/INSTALLATION.md](docs/INSTALLATION.md)

---

## 🔗 Referência Rápida

### Comandos Mais Usados

```bash
# Setup
pip install -r requirements.txt

# Demonstração
python demo.py

# Testes
python -m unittest discover -s src

# Jupyter
jupyter notebook notebooks/example_usage.ipynb

# Seu código
python src/main.py
```

### Módulos Principais

```python
from src.scpi_client import SCPIConfig, SCPIClient, SCPICommandBuilder
from src.measurements import Measurements, MeasurementConfig
from src.test_suite import RFReceiverTestSuite, create_default_test_suite
from src.data_storage import MeasurementDatabase, MeasurementReporter
```

---

## 📊 O Que Vem Pronto

✅ **6 módulos Python** funcionais e testados
✅ **15 testes unitários** (100% passando)
✅ **6 guias de documentação** completos
✅ **1 demonstração** com mock 100% funcional
✅ **1 notebook Jupyter** com exemplos interativos
✅ **Suporte a 3 tipos de medição:** VSWR, S21, Spectrum

---

## 🎯 Seus Objetivos

- [ ] ✅ Instalar e verificar: `pip install` + `python demo.py`
- [ ] ✅ Entender a arquitetura: Ler [README.md](README.md)
- [ ] ✅ Executar os testes: `python -m unittest discover`
- [ ] ✅ Conectar ao FieldFox: Editar `config.ini`
- [ ] ✅ Criar primeiro teste: Copiar exemplo de `demo.py`
- [ ] ✅ Salvar resultados: Dados aparecem em `data/`

---

## 🚀 Pronto para Começar?

### Opção 1: Rápido (5 min)
```bash
python demo.py
```
Depois leia [QUICKSTART.md](QUICKSTART.md)

### Opção 2: Completo (15 min)
1. `python demo.py`
2. Leia [README.md](README.md)
3. Explore [docs/SCPI_COMMANDS.md](docs/SCPI_COMMANDS.md)

### Opção 3: Interativo (30 min)
```bash
jupyter notebook notebooks/example_usage.ipynb
```

---

## 💡 Dica Profissional

Comece com a demonstração:
```bash
python demo.py
```

Depois explore o código de `demo.py` para ver como usar a API.

Finalmente, adapte para seu caso de uso.

---

## 📞 Próximos Passos

1. **Agora:** Execute `python demo.py` ← Você está aqui
2. **Depois:** Leia [QUICKSTART.md](QUICKSTART.md)
3. **Então:** Edite [config.ini](config.ini) com seu FieldFox
4. **Por fim:** Crie seu próprio teste baseado em `demo.py`

---

## ✨ Bem-vindo ao Projeto!

Você tem tudo que precisa para automatizar testes RF profissionalmente.

**Divirta-se! 🎉**

---

**Próximo arquivo:** [QUICKSTART.md](QUICKSTART.md)
