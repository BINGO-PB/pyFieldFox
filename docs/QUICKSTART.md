# 🚀 Quick Start - RF Receiver Test Automation

Comece em **5 minutos**!

## 1️⃣ Verificar Python

```bash
python --version  # Deve ser 3.8 ou superior
```

## 2️⃣ Instalar Dependências

```bash
cd /share/public/pyFieldFox
pip install -r requirements.txt
```

## 3️⃣ Executar Demonstração

```bash
python demo.py
```

Você deve ver:
```
✓ Conectado com sucesso
Taxa de aprovação: 100.0%
✓ Demonstração concluída com sucesso!
```

## 4️⃣ Executar Testes

```bash
cd src
python -m unittest discover -s . -p "test_*.py" -v
```

Esperado: **15 tests OK**

## 5️⃣ Usar com Seu FieldFox

### A. Descobrir IP do FieldFox

No equipamento:
```
Menu → System → Network → IP Address
```

### B. Editar Configuração

Arquivo: `config.ini`

```ini
HOST = 192.168.1.100  # Substituir pelo IP real
PORT = 5025
```

### C. Criar Script de Teste

Arquivo: `my_test.py`

```python
from scpi_client import SCPIConfig
from test_suite import RFReceiverTestSuite, create_default_test_suite

# Configurar
config = SCPIConfig(host="192.168.1.100")

# Executar
suite = RFReceiverTestSuite(config)
if suite.connect():
    results = suite.run_test_suite(create_default_test_suite())
    suite.save_results("My_RF_Test")
    print(suite.generate_summary())
    suite.disconnect()
```

### D. Executar

```bash
python my_test.py
```

## 📚 Próximos Passos

| O que fazer | Onde | Tempo |
|------------|------|-------|
| Entender a arquitetura | [README.md](README.md) | 10 min |
| Aprender comandos SCPI | [SCPI_COMMANDS.md](docs/SCPI_COMMANDS.md) | 15 min |
| Testar com Jupyter | [example_usage.ipynb](notebooks/example_usage.ipynb) | 20 min |
| Customizar testes | [test_suite.py](src/test_suite.py) | 30 min |
| Troubleshoot problemas | [INSTALLATION.md](docs/INSTALLATION.md) | on demand |

## 🔧 Problemas Comuns

### ❌ "Connection refused"
```bash
# Verificar IP do FieldFox
ping 192.168.1.100

# Confirmar SCPI ativo
telnet 192.168.1.100 5025
```

### ❌ "No module named 'socket'"
Socket é built-in. Se erro persiste, reinstale Python 3.8+

### ❌ Testes falhando
```bash
# Adicione path
export PYTHONPATH="${PYTHONPATH}:$(pwd)/src"

# Ou execute do src/
cd src
python -m unittest test_measurements
```

## ✅ Checklist

- [ ] Python 3.8+ instalado
- [ ] Dependências instaladas: `pip install -r requirements.txt`
- [ ] Demo funciona: `python demo.py` ✅
- [ ] Testes passam: `python -m unittest discover` ✅ 15/15
- [ ] FieldFox conectável via ping
- [ ] IP do FieldFox anotado
- [ ] config.ini atualizado com IP real
- [ ] Script de teste criado e funcionando

## 💡 Dicas

1. **Use o demo.py** para entender a API sem equipamento
2. **Comece simples**: 1 teste antes de múltiplos
3. **Leia docstrings**: `python -c "import src.scpi_client; help(src.scpi_client.SCPIClient)"`
4. **Use logging**: Ative DEBUG para diagnosticar problemas
5. **Salve resultados**: Dados em CSV/JSON em `data/`

## 📞 Suporte

```bash
# Ver help de um módulo
python -c "from src.measurements import Measurements; help(Measurements.measure_vswr)"

# Executar teste específico
python -m unittest src.test_measurements.TestSCPICommandBuilder

# Ver versão do projeto
python -c "from src import __version__; print(__version__)"
```

## 🎯 Exemplo Completo em 30 Segundos

```bash
# Terminal 1: Setup
cd /share/public/pyFieldFox
pip install -r requirements.txt > /dev/null 2>&1

# Terminal 2: Demo
python demo.py

# Resultado
✓ Demonstração concluída com sucesso!
```

---

**Você está pronto para começar!** 🎉

Próximo: Leia [README.md](README.md) para documentação completa.
