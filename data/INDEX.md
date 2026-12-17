# 📊 Índice de Medidas

## Organização

```
data/
├── SA/           → Análise Espectral (Spectrum Analysis)
├── CAT/          → Medidas em Modo CAT
├── VSWR/         → VSWR / Parâmetros S (Network Analyzer)
├── ARCHIVED/     → Medidas antigas (por data)
├── parts.json    → Catálogo de componentes
└── INDEX.md      → Este arquivo
```

## Medidas Ativas (Referência)

As medidas mais recentes são mantidas em suas pastas por tipo.
Medidas de testes anteriores são arquivadas em `ARCHIVED/`.

### Política de Retenção

- **Últimas 10 medidas**: Mantidas nas pastas (SA/, CAT/, VSWR/)
- **Medidas antigas**: Arquivadas em `ARCHIVED/YYYY-MM-DD/`
- **Período de guarda**: 90 dias (depois: apagar)

## Como Recuperar Medidas Arquivadas

```bash
ls data/ARCHIVED/2026-10-20/
```

## Como Arquivar Medidas Antigas

```bash
python scripts/archive_old_measurements.py --days 7
```

