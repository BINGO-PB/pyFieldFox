# 📋 Guia de Campanhas

## Estrutura de uma Campanha JSON

```json
{
  "name": "Nome da campanha",
  "description": "Descrição detalhada",
  "layout": "Diagrama de conexão (Mermaid)",
  "defaults": {
    "start_freq_hz": 960000000,
    "stop_freq_hz": 1360000000,
    "rbw_hz": 20000,
    "vbw_hz": 100000,
    "num_points": 401,
    "duration_sec": 120,
    "sweeps": 20,
    "detector_mode": "POS",
    "vswr_mode": "CAT"
  },
  "steps": [...]
}
```

## Campos de uma Etapa (Step)

### Identificação
- `label`: Identificador único (ex: "VSWR_cable_test")
- `tipo`: Tipo de medida ("SA", "VSWR", "S21", "YFactor")
- `descricao`: Descrição legível
- `component`: Componente sendo medido (deve estar em `data/parts.json`)

### Configuração
- `start_freq_hz`, `stop_freq_hz`: Faixa de frequência
- `rbw_hz`: Resolution BandWidth
- `vbw_hz`: Video BandWidth
- `num_points`: Número de pontos na varredura
- `duration_sec`: Duração total (modo SA)
- `sweeps`: Número de varreduras (modo CAT/NA)
- `detector_mode`: "POS", "NEG", "SAMP", "AVER"

### Modelo do Dispositivo
```json
"dev": {
  "kind": "flat|bandpass|highpass|lowpass",
  "il_db": 0.9,
  "floor_dbm": -96.0,
  "ripple_db": 0.05,
  "reject_db": 50.0,
  "tones": [1200000000, 1300000000],
  "vswr_nom": 1.14,
  "faults": []
}
```

### Critérios de Aceitação
```json
"pass_criteria": {
  "max_vswr": 2.0,
  "min_return_loss_db": 9.5,
  "max_insertion_loss_db": 3.0,
  "min_s21_db": -20.0
}
```

## Tipos de Medida

### SA (Spectrum Analysis)
- Modo: SA
- Parâmetro: Potência vs Frequência
- Usa: `duration_sec` (varreduras repetidas durante N segundos)
- Critérios: min_power_dbm, max_power_dbm, etc

### VSWR (Voltage Standing Wave Ratio)
- Modo: CAT ou NA (configurável via `vswr_mode`)
- Parâmetro: VSWR vs Frequência
- Usa: `sweeps` (número fixo de varreduras)
- Critérios: max_vswr, min_return_loss_db

### S21 (Parâmetros de Transmissão)
- Modo: NA
- Parâmetro: Magnitude (dB) e Fase vs Frequência
- Usa: `sweeps`
- Critérios: min_s21_db, max_insertion_loss_db

### YFactor (Ruído - Y-factor)
- Modo: SA
- Parâmetro: Temperatura do sistema (K), figura de ruído (dB) e Y (dB)
- Usa: `duration_sec` **por fase** (fonte ligada e desligada -> 2 x `duration_sec`)
- Requer: fonte de ruído + carga fria (o operador desliga a fonte entre as fases)
- Salvamento: `data/YFACTOR/<label>_<timestamp>.csv` (+ `.json` com as medianas)
- Critérios aceitos: `max_system_temp_k`, `min_system_temp_k`,
  `max_noise_figure_db`, `min_noise_figure_db`, `max_path_gain_db`,
  `min_path_gain_db` (avaliados sobre a **mediana** da curva)
- Parâmetros de ruído (no bloco `noise_config` da campanha ou na etapa):
  - `T_COLD_K` (K, padrão 290)
  - `SA_PATH_GAIN_DB` — ganho **líquido da cadeia inteira** entre o conector da
    fonte de ruído e a entrada do analisador; converte a diferença de potência
    em `T_NS = ΔP / (k·RBW·G)`.
    ⚠️ Se a cadeia tem amplificação (LNA solto ou **BOX com LNAs**, como no
    UIRAPURU: `NOISE → BOX (LNAs) → cabo → filtro → SA`), **esse ganho precisa
    incluir os LNAs**. Subestimar o ganho em *d* dB superestima `T_NS` (e
    `T_sys`) exatamente em *d* dB — é a causa mais comum de `T_sys` de 10⁵-10⁶ K.
    Use o `layout` da etapa para documentar a cadeia e
    `report.noise_gain_scenarios()` para ver o efeito de cada ganho candidato.
  - `YF_AVERAGE_POINTS` — média móvel aplicada às curvas (padrão 1)
  - `T_HOT_K` ou `ENR_DB` — temperatura quente da fonte; quando informados,
    **dispensam** `SA_PATH_GAIN_DB`

A etapa pode sobrescrever qualquer um desses valores com os campos
`t_cold_k`, `sa_path_gain_db`, `yf_average_points`, `t_hot_k`, `enr_db`.

## Exemplo: Adicionando NoiseSource

```json
{
  "label": "YFactor_noisesource",
  "tipo": "YFactor",
  "descricao": "Medida de figura de ruído com fonte de ruído",
  "component": "NoiseSource",
  "start_freq_hz": 1000000000,
  "stop_freq_hz": 1300000000,
  "rbw_hz": 1000000,
  "num_points": 50,
  "duration_sec": 120,
  "layout": "SA --> CABLE --> NoiseSource",
  "pass_criteria": {
    "max_system_temp_k": 500,
    "max_path_gain_db": 31.5
  }
}
```

`max_path_gain_db` serve como conferência de que o ganho configurado para o
trajeto é o esperado. No baseline (fonte ligada direto no analisador) use
`"sa_path_gain_db": 0.0` e `"max_path_gain_db": 2.0`.

O `layout` da etapa é a documentação legível da cadeia — inclusive para o
relatório de ruído, que mostra a cadeia de cada medida Y-factor:

```json
"layout": "SA --> CABLE --> FILTER_01 --> CABLE_01 --> CHAIN_01 --> NOISE"
```

(`CHAIN_01`/`CHAIN_02` são as BOX com os LNAs.)

O campo `chain_gain_db` guarda o ganho **medido** dessa cadeia (usualmente
somando os `.s2p` dos componentes) e serve de conferência contra o
`SA_PATH_GAIN_DB`:

```json
"layout": "SA --> CABLE --> FILTER_01 --> CABLE_01 --> CHAIN_01 --> NOISE",
"chain_gain_db": 76.9
```

Se os dois divergirem, o `T_sys` sai errado pelos mesmos dB. Além disso o
relatório checa o nível absoluto da fase fria: com a fonte desligada,
`P_cold = -174 + 10·log10(RBW) + NF + G`, logo **NF = P_cold + 174 −
10·log10(RBW) − G**. NF < 0 dB é impossível e prova que nem todo o ganho
declarado estava no caminho (ou que a fase fria não estava fria).

## Configuração Global para Y-factor

```json
{
  "noise_config": {
    "T_COLD_K": 290.0,
    "SA_PATH_GAIN_DB": 31.5,
    "YF_AVERAGE_POINTS": 5
  }
}
```

Alternativa com a fonte caracterizada por ENR (dispensa o ganho):

```json
{
  "noise_config": {
    "T_COLD_K": 290.0,
    "ENR_DB": 15.0,
    "YF_AVERAGE_POINTS": 5
  }
}
```

## Validação

Cada campanha é validada contra:
1. Campos obrigatórios (label, tipo, descricao, component)
2. Componentes existem em `data/parts.json`
3. Tipo de medida é suportado
4. Faixa de frequência está dentro dos limites do equipamento
5. Critérios de aceitação são válidos para o tipo

## Exemplo Completo: UIRAPURU com NoiseSource

```json
{
  "name": "UIRAPURU_v2",
  "description": "Campanha UIRAPURU com medidas de ruído",
  "layout": "SA --> CABLE --> (FILTER_01|FILTER_02) --> (LOAD50|NoiseSource)",
  "defaults": { ... },
  "steps": [
    { "tipo": "SA", ... },
    { "tipo": "VSWR", ... },
    { "tipo": "YFactor", "component": "NoiseSource", ... }
  ]
}
```

