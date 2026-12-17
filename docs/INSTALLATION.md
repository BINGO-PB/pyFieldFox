# Guia de Instalação e Configuração

## Pré-requisitos

- **Python 3.8 ou superior**
- **Keysight FieldFox N9912A** com SCPI habilitado
- **Conexão Ethernet** entre PC e FieldFox
- **pip** (gerenciador de pacotes Python)

## Instalação

### 1. Clonar ou Descarregar o Projeto

```bash
cd /share/public/pyFieldFox
```

### 2. Criar Ambiente Virtual (Recomendado)

```bash
# Linux/macOS
python3 -m venv venv
source venv/bin/activate

# Windows
python -m venv venv
venv\Scripts\activate
```

### 3. Instalar Dependências

```bash
pip install -r requirements.txt
```

Dependências principais:
- `socket` (built-in) - Comunicação com FieldFox
- `unittest` (built-in) - Testes

Dependências opcionais:
- `matplotlib` - Gráficos
- `jupyter` - Notebooks
- `pytest` - Framework de testes

## Configuração do FieldFox

### 1. Descobrir IP do FieldFox

**No FieldFox:**
```
Menu → System → Network → IP Address
```

Anote o endereço IP (ex: 192.168.1.100)

### 2. Verificar Conectividade

**From PC:**

Via Python:
```python
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
if s.connect_ex(('192.168.1.100', 5025)) == 0:
    print("✓ Conectado")
else:
    print("✗ Falha na conexão")
s.close()
```

Via Terminal (Linux/macOS):
```bash
telnet 192.168.1.100 5025
# Ctrl+] para sair
```

Via Terminal (Windows):
```powershell
Test-NetConnection -ComputerName 192.168.1.100 -Port 5025
```

### 3. Configurar Arquivo de Configuração

Edite `config.ini` e atualize:

```ini
HOST = 192.168.1.100
PORT = 5025
```

## Uso Básico

### Executar Demonstração

```bash
cd /share/public/pyFieldFox
python demo.py
```

Saída esperada:
```
============================================================
RF Receiver Test Automation - Demonstração
============================================================

Inicializando suite de testes...
Conectando ao FieldFox (simulado)...
✓ Conectado com sucesso

Executando medições simuladas...
...
Taxa de aprovação: 100.0%

✓ Demonstração concluída com sucesso!
```

### Executar Testes Unitários

```bash
cd src
python -m unittest discover -s . -p "test_*.py" -v
```

Esperado: 15 testes passam

### Usar no Seu Código

```python
from scpi_client import SCPIConfig
from test_suite import RFReceiverTestSuite, create_default_test_suite

# Configurar
scpi_config = SCPIConfig(
    host="192.168.1.100",
    port=5025,
    timeout=10.0
)

# Conectar
suite = RFReceiverTestSuite(scpi_config)
if not suite.connect():
    print("Erro na conexão")
    exit(1)

# Executar testes
test_cases = create_default_test_suite()
results = suite.run_test_suite(test_cases)

# Salvar resultados
suite.save_results("Meu_Teste")

# Desconectar
suite.disconnect()

# Resumo
print(suite.generate_summary())
```

### Usar Notebook Jupyter

```bash
jupyter notebook notebooks/example_usage.ipynb
```

## Estrutura de Diretórios

```
pyFieldFox/
├── src/                          # Código-fonte
│   ├── __init__.py
│   ├── scpi_client.py            # Cliente SCPI
│   ├── measurements.py           # Medições
│   ├── data_storage.py           # Armazenamento
│   ├── test_suite.py             # Suite de testes
│   ├── main.py                   # App principal
│   └── test_measurements.py      # Testes
├── data/                         # Resultados (criado automaticamente)
├── notebooks/                    # Jupyter notebooks
├── docs/                         # Documentação
│   └── SCPI_COMMANDS.md
├── README.md                     # Documentação principal
├── requirements.txt              # Dependências
├── config.ini                    # Configuração
├── demo.py                       # Demonstração
└── plan.md                       # Plano do projeto
```

## Troubleshooting

### Erro: "Connection refused"

**Possíveis causas:**
1. FieldFox não está ligado
2. IP incorreto
3. Porta SCPI não está habilitada
4. Firewall bloqueando

**Solução:**
```bash
# Verificar IP
ping 192.168.1.100

# Verificar porta
telnet 192.168.1.100 5025

# Verificar no FieldFox: Menu → System → Network
```

### Erro: "Timeout"

**Possíveis causas:**
1. FieldFox ocupado
2. Timeout muito curto
3. Problema de rede

**Solução:**
```python
# Aumentar timeout
scpi_config = SCPIConfig(
    host="192.168.1.100",
    timeout=20.0  # Aumentar de 10 para 20 segundos
)
```

### Erro: "No module named 'socket'"

**Solução:**
Socket é built-in no Python. Se o erro persiste, reinstale Python.

### Erro ao Importar Módulos

**Solução:**
```bash
# Certifique-se de estar no diretório correto
cd /share/public/pyFieldFox

# Adicione ao PYTHONPATH
export PYTHONPATH="${PYTHONPATH}:$(pwd)/src"

# Ou execute do diretório correto
python src/test_measurements.py
```

## Próximos Passos

1. **Customizar testes**: Edite `create_default_test_suite()` em `src/test_suite.py`

2. **Adicionar novas medições**: Estenda `Measurements` em `src/measurements.py`

3. **Plotar resultados**: Use matplotlib no Jupyter notebook

4. **Criar workflow CI/CD**: Integre com GitHub Actions ou Jenkins

5. **Adicionar UI web**: Use Flask ou FastAPI

## Recursos

- [README.md](../README.md) - Documentação geral
- [SCPI_COMMANDS.md](SCPI_COMMANDS.md) - Referência de comandos
- [example_usage.ipynb](../notebooks/example_usage.ipynb) - Exemplos práticos
- [FieldFox User Guide](https://www.keysight.com/) - Manual oficial

## Suporte

Para problemas ou dúvidas:
1. Verifique a documentação
2. Execute testes: `python -m unittest discover -s src`
3. Verifique logs: `grep -r "ERROR" . 2>/dev/null`

---

**Desenvolvido para automação de testes RF com Keysight FieldFox N9912A**
