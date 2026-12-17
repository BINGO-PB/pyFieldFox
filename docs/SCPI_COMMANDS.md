# Comandos SCPI — Keysight FieldFox N9912A

Referência **verificada no equipamento** do laboratório:

```
*IDN? -> Keysight Technologies,N9912A,MY51464286,A.08.19
```

Comunicação SCPI sobre TCP, porta **5025** (`config.ini`: `HOST`, `PORT`,
`TIMEOUT`).

## Como os comandos foram verificados

`src/scpi_check.py` (`run_scpi_check`) não confia na documentação:

1. `*IDN?` — modelo e firmware;
2. `SYST:HELP:HEADers?` — lista declarada pelo instrumento;
3. cada comando é **enviado** e a confirmação vem da fila de erros
   (`SYST:ERR?`), que é a resposta do equipamento;
4. os parâmetros são **lidos de volta** (`SENS:FREQ:STAR?`, `SENS:BAND:RES?`,
   `SENS:SWE:POIN?`, `SENS:BAND:VID?`, `SENS:DET:FUNC?`);
5. uma varredura é executada em SA e em NA/VSWR (sequência do fabricante) para
   confirmar o comando de leitura do traço e o número de pontos em cada modo.

> **A lista de `SYST:HELP:HEADers?` é incompleta.** Ela não cita `:TRACe:DATA?`
> (que funciona em SA) nem `:SENSe:BANDwidth` (que funciona em todos os modos).
> Por isso o driver **nunca descarta** um comando só porque ele não aparece na
> lista: a lista define a ordem das tentativas; a decisão vem da fila de erros.

## Formato dos comandos

```
[:SENSe]:<subsistema>:<parâmetro> <valor>      ; ajuste
[:SENSe]:<subsistema>:<parâmetro>?             ; consulta
:INITiate[:IMMediate]                          ; dispara uma varredura
```

Forma curta = letras MAIÚSCULAS da forma longa (`SENSe` → `SENS`,
`FREQuency` → `FREQ`, `STARt` → `STAR`).

## Seleção de modo e de medida

O FieldFox **não** usa `CONF:<modo>`.

| Função | Comando | Verificado |
|--------|---------|------------|
| Modos disponíveis | `INST:CAT?` | `"Power Meter","SA","NA","CAT"` |
| Modo analisador de espectro | `INST:SEL "SA"` | OK |
| Modo cabo/antena (CAT) | `INST:SEL "CAT"` | OK — **modo indicado para cabos** |
| Modo network analyzer | `INST:SEL "NA"` | OK |
| Tipo de medida em NA | `CALC:PAR1:DEF R1` + `CALC:PAR1:SEL` | OK |
| Formato da medida | `CALC:FORMat SWR` / `MLOG` | OK **só no NA** (`CALC:FORM?` → `SWR`) |
| Medida ativa | `CALC:PAR1:DEF?` | `"R1"` |
| Tipo de medida ativo | `CALC:PAR:DEF?` | devolve `"VSWR"` |
| Tipo de medida CAT (firmwares novos) | `CALC:MEAS:TYPE VSWR` | **não existe no A.08.19** (`-113`) |
| Medida CAT no A.08.19 | `CALC:PAR:DEF VSWR` / `CALC:PAR:DEF CLOS` | OK (só `VSWR` e `CLOS` são aceitos) |

`CALC:MEAS:FORM` (usado em outros firmwares) **não existe** no A.08.19; fica como
alternativa automática. Também não existem `FETC:VSWR?`, `FETC:S21?`,
`CONF:VSWR`, `CONF:S21` e — confirmado com `SYST:HELP:HEADers?` (402 cabeçalhos,
**zero** ocorrências de `MEAS`) — nenhum comando `CALC:MEAS:*`.

### Tipos de medida do modo CAT (lista do fabricante)

| Comando SCPI | Tipo de medição CAT |
|--------------|---------------------|
| `:CALC:MEAS:TYPE RL` | Return Loss (padrão) |
| `:CALC:MEAS:TYPE VSWR` | VSWR |
| `:CALC:MEAS:TYPE LOSS` | 1-Port Cable Loss |
| `:CALC:MEAS:TYPE ILOS` | 2-Port Insertion Loss |
| `:CALC:MEAS:TYPE DTFL` | DTF (Return Loss) |
| `:CALC:MEAS:TYPE DTFV` | DTF (VSWR) |
| `:CALC:MEAS:TYPE TDR` | TDR |

O driver envia `CALC:MEAS:TYPE <tipo>` **somente quando o cabeçalho existe**
(conferido com `client.supports()`, que consulta `SYST:HELP:HEADers?`); no
A.08.19 a seleção fica por `CALC:PAR:DEF VSWR` (`select_measurement`). Assim o
mesmo código funciona nas duas famílias de firmware, sem gerar `-113`.

> Cada modo tem **sua própria** configuração de varredura. Depois de
> `INST:SEL`, os parâmetros de frequência/pontos precisam ser reaplicados — é o
> que `Measurements.configure_sweep()` faz a cada medida.

## Frequência, bandas e varredura (todos os modos)

```scpi
SENS:FREQ:STAR 960000000        ; Hz            (leitura: SENS:FREQ:STAR?)
SENS:FREQ:STOP 1360000000       ; Hz            (leitura: SENS:FREQ:STOP?)
SENS:FREQ:CENT 1160000000       ; Hz
SENS:FREQ:SPAN 400000000        ; Hz
SENS:BAND:RES 20000             ; RBW  (leitura: SENS:BAND:RES? -> 2.00000E+04)
SENS:BAND:VID 100000            ; VBW  (leitura: SENS:BAND:VID? -> 1.000000E+05)
SENS:SWE:POIN 1001              ; pontos (leitura: SENS:SWE:POIN? -> 1001)
SENS:SWE:TIME 0.002             ; tempo de varredura (valor de ajuste)
SENS:SWE:MTIM?                  ; duração REAL de uma varredura
SENS:DET:FUNC POS               ; detector (aceito; padrão POS)
INIT:CONT OFF                   ; desliga varredura contínua
```

- `SENS:BWID` **consta** na lista de `SYST:HELP:HEADers?` mas é **rejeitado**
  em SA (`-113 Undefined header`), e o `SENS:BAND:RES` (correto em SA) **não**
  consta nessa lista. A banda depende do modo — medido neste equipamento:

| Modo | `BWID` | `SENS:BWID` | `SENS:BAND:RES` |
|------|--------|-------------|-----------------|
| SA | `-113` | `-113` | **OK** (2.00000E+04) |
| NA | **OK** (`BWID?` → 30000) | **OK** | `-113` |
| CAT | **OK** (`BWID?` → 30000) | **OK** | `-113` |

  Por isso o driver usa **só** `SENS:BAND:RES` em SA e **só** `BWID`/
  `SENS:BWID` em CAT/NA (`rbw_candidates` / `ifbw_candidates`). Como a lista de
  cabeçalhos só define a ordem das tentativas, deixar as duas formas juntas
  fazia o SA enviar `SENS:BWID` primeiro e gerar `-113` a cada varredura.
- **Ordem importa** (SA): `SENS:BAND:RES:AUTO OFF` / `SENS:BAND:VID:AUTO OFF`
  devem sair **antes** de `SENS:BAND:RES` / `SENS:BAND:VID`, e os valores da
  banda **depois** de `SENS:FREQ:STAR|STOP` e `SENS:SWE:POIN`. Com AUTO ligado
  (estado de fábrica) o instrumento reacopla a banda ao span/pontos e o valor
  da config era descartado — o sintoma era o SA não honrar `rbw_hz`/`vbw_hz`.
  Depois de configurar, o driver **lê de volta** (`SENS:BAND:RES?`,
  `SENS:BAND:VID?`) e grava/usa o valor real; divergência gera *warning*
  (`Measurements._record_bandwidths`).
- Faixa válida do N9912A: **100 kHz – 4 GHz**; fora disso:
  `-222,Data out of range`.
- Medido neste equipamento (1001 pontos, RBW 20 kHz, 960–1360 MHz):
  **~7 s por varredura em SA**.

## Aquisição

```scpi
INIT:CONT OFF;*OPC?     ; HOLD sincronizado (resposta "1")
INIT:IMM;*OPC?          ; disparo único sincronizado (resposta "1")
INIT:CONT ON            ; volta ao modo contínuo ao terminar
```

Sincronizar no **mesmo comando** (padrão dos exemplos do fabricante) é melhor
que enviar `INIT:IMM` e depois `*OPC?`: o `*OPC?` fica armado antes de a
varredura terminar, sem risco de ler um "1" de uma varredura anterior. Além
disso o laço consegue executar mais varreduras dentro do mesmo `duration_sec`
(medido: 2 varreduras SA em 3 s, contra 1 no esquema em dois passos).

`ABOR` **não existe** no A.08.19 (erro `-113`). Como a varredura é sempre
disparada com `INIT:CONT OFF`, não é necessário abortar.

O timeout do `*OPC?` é calculado a partir de `SENS:SWE:MTIM?` (tempo real de
uma varredura) e **cresce conforme a varredura mais lenta já observada**
(`10 s + 4×`). Quando o `*OPC?` expira, o socket é drenado (`resync()`) antes da
tentativa seguinte — sem isso o "1" atrasado seria lido pela consulta seguinte
e todas as leituras ficariam defasadas.

Dois erros são tratados como **não fatais**:

| Erro | Tratamento |
|------|------------|
| `-213 Init ignored` (varredura anterior ainda em curso) | espera o `*OPC?` e usa o traço da varredura em curso |
| traço com nº de pontos errado ou valor fora da faixa física (ex.: `9.9e33` por desync) | descarta, ressincroniza e relê uma vez |

## Leitura do traço — muda com o modo

| Modo | Comando | Resultado verificado |
|------|---------|----------------------|
| SA | `TRAC:DATA?` (ou `TRACE:DATA?`) | 1001 valores em dBm |
| NA / CAT | `CALC:DATA:FDAT?` ou `CALC:DATA:FDATA?` | 1001 valores no formato ativo (**SWR** → VSWR) |

- Em SA, `CALC:DATA:FDATA?` **não responde** (timeout).
- Em CAT/NA, `TRAC:DATA?` → `-109 Missing parameter`; com argumento,
  `TRAC:DATA? TRACE1` e `TRACE:DATA? TRACE1` → `-224 Illegal parameter value;
  TRACE1 is not a valid choice`. **Não existe `TRACE<num>` no modo NA** — o
  driver só envia as formas `CALC:DATA:FDAT?` / `CALC:DATA:FDATA?` nesses modos
  (`SCPICommandBuilder.trace_data_candidates`).
- As duas formas `FDAT?` e `FDATA?` retornam exatamente o mesmo bloco.
- `CALC:DATA:FMEM?` devolve o traço em memória (não é o traço atual).
- Eixo de frequência: `SENS:FREQ:DATA?` funciona em **CAT/NA** e é
  **rejeitado em SA** — nesse caso o eixo é calculado a partir de
  start/stop/nº de pontos.

### Marcador

```scpi
CALC:MARK1:X 1160000000         ; posiciona o marcador (Hz)
CALC:MARK1:Y?                   ; valor: "3.559426E+00,0.000000E+00" (valor, delta)
CALC:MARK1:FUNC:MAX             ; busca de pico
```

`CALC:MARK1:STAT ON` e `... STAT 1` são **rejeitados**
(`-224` / `-140`), mas `Y?` funciona sem ligar o marcador.

## Unidades: VSWR x perda de retorno

Em NA/CAT, o traço é **VSWR** quando `CALC:PAR1:DEF?`/`CALC:FORM?` indicam
`R1` + `SWR`; se o formato for `MLOG`, os valores são dB. O driver pergunta o
parâmetro e o formato ativos e converte:

```
Γ   = (VSWR - 1) / (VSWR + 1)
RL  = -20·log10(Γ)      [dB]
VSWR = (1 + Γ) / (1 - Γ),  Γ = 10^(-RL/20)
```

## Erros e capacidades

```scpi
SYST:ERR?         ; "+0,\"No error\""  ou  "-113,\"Undefined header;...\""
SYST:HELP:HEADers? ; bloco IEEE 488.2  (#4<bytes>...) com ~9 kB, ~245 linhas
*CLS              ; limpa a fila
*OPC / *OPC?      ; conclusão de operação
```

O bloco de `SYST:HELP:HEADers?` **precisa ser consumido inteiro**
(`#<n><bytes><dados>`); caso contrário, todas as leituras seguintes ficam
defasadas em uma resposta. O transporte em `src/scpi_client.py` faz isso
(`SocketTransport.receive`), e qualquer consulta sem resposta dispara
`resync()` (drena o socket) antes da próxima tentativa.

Códigos observados:

| Código | Significado |
|--------|-------------|
| -102 | Syntax error (ex.: `CALC:PAR:SEL VSWR` sem índice) |
| -104 | Data type error |
| -110 | Command header error (consulta ilegal, ex.: `CALC:PAR:SEL?`) |
| -113 | Undefined header (comando inexistente) |
| -140 | Character data error (`CALC:MARK1:STAT 1`) |
| -221 | Settings conflict (stop ≤ start) |
| -222 | Data out of range (fora de 100 kHz – 4 GHz) |
| -224 | Illegal parameter value (`CALC:MARK1:STAT ON`) |
| 0 | No error |

## Duração em segundos

`measure_spectrum(..., duration_sec=N)` / `measure_vswr_trace(..., duration_sec=N)`
repetem `INIT:IMM` → `*OPC?` → leitura do traço até completar `N` segundos,
acumulando **max-hold**, **min-hold** e **média** (SA) ou o **pior caso por
ponto** (VSWR). Como cada varredura pode durar mais que `N`, o total executa
**no mínimo uma** varredura — na prática o tempo efetivo fica entre `N` e
`N + tempo de uma varredura`.

## Sequências de referência

As duas sequências abaixo são as **fornecidas pelo fabricante** e foram
executadas neste instrumento sem nenhum erro na fila (`SYST:ERR?` = `+0`).

### Modo SA (espectro)

```scpi
*CLS                                ; limpa status/fila de erros
*IDN?                               ; identificação
SYST:PRES;*OPC?                     ; preset (apaga a configuração atual)
INST:SEL 'SA';*OPC?                 ; modo analisador de espectro
SENS:SWE:POIN 1001                  ; pontos
SENS:FREQ:START 960e6               ; início (aceita STAR e START)
SENS:FREQ:STOP 1360e6               ; fim
SENS:SWE:POIN? / SENS:FREQ:START? / SENS:FREQ:STOP?   ; conferência
INIT:CONT OFF;*OPC?                 ; HOLD
INIT:IMM;*OPC?                      ; varredura única
TRACE:DATA?                         ; 1001 valores em dBm
INIT:CONT ON                        ; devolve ao modo contínuo
```

| No projeto | Equivalente |
|------------|-------------|
| `Measurements.preset()` | `SYST:PRES;*OPC?` |
| `select_mode("SA")` | `INST:SEL "SA"` |
| `configure_sweep()` | `SENS:FREQ:START/STOP`, `SENS:SWE:POIN`, `SENS:BAND:RES`, … |
| `hold_mode()` | `INIT:CONT OFF;*OPC?` |
| `_sweep_once()` | `INIT:IMM;*OPC?` + `TRAC:DATA?` |
| `continuous_mode(True)` | `INIT:CONT ON` |

### Modo NA (VSWR / return loss)

```scpi
INST:SEL "NA";*OPC?                 ; modo network analyzer
CALC:PAR1:DEF R1                    ; define a medida (R1 = reflexão 1 porta)
CALC:PAR1:SEL                       ; seleciona a janela/parâmetro
CALC:FORMat SWR                     ; formato SWR (VSWR); MLOG = dB
DISP:WIND:TRAC1:Y:AUTO              ; autoscale
SENS:FREQ:CENT 1160e6               ; centro
SENS:FREQ:SPAN 400e6                ; span
BWID 20e3                           ; IFBW (no NA é a banda do filtro IF)
AVER:COUNt 5                        ; média de 5 varreduras
INIT:CONT 0;*OPC?                   ; HOLD
INIT:IMMediate;*OPC?                ; varredura única
CALC:DATA:FDATA?                    ; traço no formato escolhido (SWR -> VSWR)
```

Verificado neste equipamento:

| Item | Resultado |
|------|-----------|
| `INST:SEL "NA"` | OK |
| `CALC:PAR1:DEF R1` / `CALC:PAR1:SEL` | OK |
| `CALC:FORM SWR` → `CALC:FORM?` | `"SWR"` |
| `CALC:PAR1:DEF?` | `"R1"` |
| `BWID 20e3` → `BWID?` | **30 kHz** (IFBW é discreto: o valor pedido é arredondado) |
| `AVER:COUN 5` | OK |
| `CALC:DATA:FDATA?` | 1001 valores de VSWR |
| tempo de varredura | **~2,5 s** (contra ~34 s no modo CAT — preferir NA) |

No projeto: `measure_vswr_trace()` / `measure_vswr()` usam exatamente esta
sequência (`NA` + `R1` + `SWR`), com `config.rbw_hz` como IFBW e
`config.averages` como `AVER:COUN`.

### Modo CAT (cabo/antena) — VSWR de cabos

É o modo adequado para medidas de cabos. Sequência usada pelo driver
(`--vswr-mode CAT`, padrão da campanha):

```scpi
INST:SEL "CAT";*OPC?               ; modo cable & antenna test
CALC:MEAS:TYPE VSWR                 ; firmwares novos (no A.08.19: -113)
CALC:PAR:DEF VSWR                   ; seleção da medida no A.08.19
CALC:PAR:SEL                        ; seleciona a janela
SENS:FREQ:STAR 960e6                ; faixa
SENS:FREQ:STOP 1360e6
BWID 20e3                           ; IFBW (lido de volta: 30000, valores discretos)
SENS:SWE:POIN 401                   ; pontos
INIT:CONT 0;*OPC?                   ; HOLD
INIT:IMMediate;*OPC?                ; varredura única (resposta "1")
CALC:DATA:FDAT?                     ; traço (VSWR ou dB conforme o tipo)
SENS:FREQ:DATA?                     ; eixo de frequência (só em CAT/NA)
INIT:CONT ON                        ; devolve ao contínuo ao terminar
```

Medido neste equipamento (401 pontos, IFBW 30 kHz, 960–1360 MHz): **~1,3 s por
varredura** em CAT.

> ⚠️ No modo CAT **não existe `CALC:FORMat`** (`CALC:FORM SWR` → `-113`,
> `CALC:FORM?` não responde): o "formato" é o próprio tipo de medida
> (`CALC:MEAS:TYPE` / `CALC:PAR:DEF VSWR|CLOS`). O driver só envia
> `CALC:FORM` no NA (`Measurements.set_display_format` ignora em CAT e
> `select_measurement` não inclui o formato).

⚠️ **Estado de calibração do CAT:** com a mesma ligação física deste bancada, o
CAT devolveu VSWR de 9,9 a 21,9 (média ≈ 12,5; pior caso 21,5 em 960 MHz)
enquanto o NA devolveu ≈ 1,59. `CORR:STAT OFF` leva o CAT a ≈ 3,2 e **não muda
o NA** — ou seja, é estado de calibração do modo CAT, não erro de leitura do
traço (o marcador `CALC:MARK1:Y?` concorda com o traço). Antes de aprovar uma
campanha em CAT, refaça o QuickCal no modo CAT (ou rode `--vswr-mode NA` para
comparar).

> Ao trocar de modo, o instrumento pode responder ao `CALC:DATA:FDAT?` com o
> traço do modo **anterior** (observado: CAT devolvendo o traço do NA). O driver
> faz uma varredura descartada na primeira leitura após `INST:SEL`.

> O modo `CAT` mede VSWR sem `AVER:COUNt`/detector (que só existem no SA) e
> também aceita `CALC:PAR:DEF CLOS` (1-port cable loss) nos firmwares antigos.


1. Ethernet no FieldFox: `System → Network → TCP/IP`
2. SCPI na porta **5025**
3. IP configurado em `config.ini`

Teste rápido:

```bash
python -c "
import socket
s = socket.create_connection(('192.168.10.150', 5025), timeout=3)
s.sendall(b'*IDN?\n')
print(s.recv(1024).decode().strip())
s.close()
"
```

Sem equipamento na bancada, use `SCPIConfig(simulate=True)`: `src/fieldfox_sim.py`
responde aos mesmos comandos (inclusive com a lista de cabeçalhos incompleta) e
mantém a fila de erros, permitindo ensaiar o roteiro e testar o plano SCPI.
