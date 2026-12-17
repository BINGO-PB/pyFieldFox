# 📖 Referência Rápida

## Comandos Mais Usados

```bash
# Setup
pip install -r requirements.txt

# Demo (com mock)
python demo.py

# Testes
cd src && python -m unittest discover

# Jupyter
jupyter notebook notebooks/example_usage.ipynb

# Seu código
python src/main.py
```

## Importações Principais

```python
from src.scpi_client import SCPIConfig, SCPIClient
from src.measurements import Measurements, MeasurementConfig, DetectorMode
from src.test_suite import RFReceiverTestSuite, create_default_test_suite
from src.data_storage import MeasurementDatabase, MeasurementReporter
```

## Exemplo Mínimo

```python
from src.scpi_client import SCPIConfig
from src.test_suite import RFReceiverTestSuite, create_default_test_suite

config = SCPIConfig(host="192.168.1.100")
suite = RFReceiverTestSuite(config)
suite.connect()
results = suite.run_test_suite(create_default_test_suite())
print(suite.generate_summary())
suite.disconnect()
```

## Estrutura de Diretórios

```
pyFieldFox/
├── src/              # Módulos Python
├── docs/             # Documentação técnica
├── notebooks/        # Jupyter notebooks
├── data/             # Resultados (auto-criado)
└── [documentos md]   # Guias
```

## Links Importantes

| Arquivo | Propósito |
|---------|-----------|
| START_HERE.md | 👈 Comece aqui |
| QUICKSTART.md | 5 minutos |
| README.md | Documentação completa |
| demo.py | Exemplo executável |
| config.ini | Configuração |

## Troubleshooting Rápido

| Problema | Solução |
|----------|---------|
| ImportError | `export PYTHONPATH=src` |
| Connection refused | Verificar IP e porta do FieldFox |
| Testes falhando | Rodar de `pyFieldFox/` não de `receiver/src/` |
| Python 3.7 | Upgrade para 3.8+ |

## Classes Principais

### SCPIClient
- `connect()` - Conectar ao FieldFox
- `write(cmd)` - Enviar comando
- `query(cmd)` - Enviar e receber
- `disconnect()` - Desconectar

### Measurements
- `measure_vswr()` - VSWR ponto
- `measure_s21()` - S21 ponto
- `measure_spectrum()` - Espectro completo

### RFReceiverTestSuite
- `connect()` - Conectar
- `run_test_suite()` - Executar testes
- `save_results()` - Salvar resultados
- `disconnect()` - Desconectar

## Métodos Comuns

```python
# VSWR
result = measurements.measure_vswr(2.4e9, config)
print(f"VSWR: {result.vswr:.3f}")

# S21
result = measurements.measure_s21(2.4e9, config)
print(f"Magnitude: {result.magnitude_db:.2f} dB")

# Espectro
result = measurements.measure_spectrum(config)
print(f"Power: {result.power_dbm}")

# Salvar
db = MeasurementDatabase()
db.save_vswr_results(results)
```

---

**Para mais detalhes:** Leia [START_HERE.md](START_HERE.md)
