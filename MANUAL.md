# Manual completo — Analisador de Anulação de Questões

**Versão consolidada:** 2026-04-30
**Stack:** Python 3.12 + Streamlit + Anthropic Claude API + pdfplumber + python-docx

Este manual reúne **tudo o que foi alinhado** ao longo das 19 iterações de pareceres (`anulacoes_1.docx` → `anulacoes_19.docx`): princípios de produto, decisões travadas, arquitetura, instruções de uso e roadmap. Para uma referência rápida das decisões, consulte também [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md). Para detalhe técnico arquitetural, [ARQUITETURA.md](ARQUITETURA.md).

---

## Índice

1. [Visão geral do sistema](#1-visão-geral-do-sistema)
2. [Princípios invioláveis](#2-princípios-invioláveis)
3. [Como instalar e rodar](#3-como-instalar-e-rodar)
4. [Como usar a interface](#4-como-usar-a-interface)
5. [Estrutura do output](#5-estrutura-do-output)
6. [Pipeline em 12 fases](#6-pipeline-em-12-fases)
7. [Sistema de tiers de fonte](#7-sistema-de-tiers-de-fonte)
8. [Modelo de dados](#8-modelo-de-dados)
9. [Guardrails e validadores](#9-guardrails-e-validadores)
10. [Prompts e suas temperaturas](#10-prompts-e-suas-temperaturas)
11. [As 15 decisões travadas](#11-as-15-decisões-travadas)
12. [Histórico das iterações](#12-histórico-das-iterações)
13. [Roadmap de melhorias](#13-roadmap-de-melhorias)
14. [Solução de problemas](#14-solução-de-problemas)
15. [Para futuras conversas com IA](#15-para-futuras-conversas-com-ia)

---

## 1. Visão geral do sistema

O Analisador de Anulação de Questões recebe três PDFs como entrada — **caderno de prova**, **gabarito oficial** e **edital do concurso** — e produz como saída um **documento Word consolidado** contendo, para cada questão analisada, um parecer técnico-jurídico que identifica vícios aptos a fundamentar recurso administrativo ou ação judicial de anulação.

### Diferencial

- **Verificabilidade absoluta**: cada citação literal vem com URL clicável (Planalto, tribunais, gov.br); o juiz que receber o recurso confere com um clique.
- **Edital como ground truth**: o sistema é arquiteturado para **não inventar** conteúdo do edital — uma das fontes mais comuns de erros em análises geradas por IA.
- **Multi-vício estruturado**: quando uma questão tem mais de um defeito, cada um vira um sub-tópico autônomo na Seção III, conectado por prosa argumentativa.
- **Score honesto**: a nota da tese principal só pode ser alta se houver fonte verificável anexada — sem fonte, score capa em 5.
- **Atalho para questões já anuladas**: se a banca já anulou, o sistema gera um parecer enxuto sem chamar o LLM (economia de ~2 min e custo de API por questão).

### O que o sistema NÃO faz

- Não recomenda via processual (administrativa vs judicial). A triagem é do advogado.
- Não filtra questões por "viabilidade" — toda questão analisada vira parecer; o advogado decide o que recorrer.
- Não cita doutrina sem URL pública (livros, autores acadêmicos, normas técnicas ABNT são vetados).

---

## 2. Princípios invioláveis

Estes nove princípios orientam toda decisão de design. Foram consolidados ao longo das iterações e estão travados em [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md). **Toda alteração de comportamento do pipeline deve ser checada contra esses princípios antes de ser implementada.**

| # | Princípio | Resumo |
|---|---|---|
| 1 | **Verificabilidade** | Só fontes com URL pública (Tier A1-A5). Livros e ABNT pagos vetados. |
| 2 | **Enumeração honesta** | Toda questão analisada vira parecer, com seu score. Sem filtro silencioso. |
| 3 | **Edital ground truth** | Proibido inventar conteúdo do edital. Citações sobre o edital validadas em código. |
| 4 | **Argumento minimamente viável** | Uma tese forte > cinco fracas. Não inundar com argumentos fracos. |
| 5 | **Humano decide** | Sistema não recomenda via processual. Entrega material auditável. |
| 6 | **Não inventar** | Toda citação literal corresponde a fetch real do Planalto. |
| 7 | **Score honesto** | Sem fonte verificável → score capa em 5 (A5). |
| 8 | **Anexo VI fiel à Seção III** | Só fontes que sustentam a tese principal. Reconciliação automática prosa↔anexo. |
| 9 | **Edital ancorado, não inventado** | Etapa A (extração verbatim) + Etapa B (redação só com trechos extraídos). |

---

## 3. Como instalar e rodar

### Pré-requisitos

- **Windows 10/11** (testado), Python 3.12, Microsoft Edge (para conversões PDF).
- Conta na **Anthropic** com API key (https://console.anthropic.com/settings/keys).

### Instalação

```powershell
# Na pasta do projeto:
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Configuração

Copie `.env.example` para `.env` e preencha:

```
ANTHROPIC_API_KEY=sk-ant-api03-...
ANTHROPIC_MODEL=claude-sonnet-4-5
ANTHROPIC_MAX_TOKENS=8000
CACHE_DIR=./cache
OUTPUT_DIR=./output
MOSTRAR_DIAGNOSTICO_TECNICO=true
```

### Rodar a interface web

```powershell
streamlit run app.py
```

Abre em http://localhost:8501.

### Rodar via CLI (uso programático)

```powershell
python -m analisador.main `
  --caderno "caminho/caderno.pdf" `
  --gabarito "caminho/gabarito.pdf" `
  --edital "caminho/edital.pdf" `
  --questoes "31,46,85" `
  --output "./output" `
  --titulo "CNU 2 — Bloco 5 Administração"
```

---

## 4. Como usar a interface

1. **Slot 1 — Caderno de prova (PDF)**: caderno completo da prova com todas as questões. Para o CNU 2 Bloco 5, vem pré-carregado em modo de teste.
2. **Slot 2 — Gabarito oficial (PDF)**: gabarito divulgado pela banca. Pode ser escaneado — o sistema usa vision do Claude como fallback.
3. **Slot 3 — Edital (PDF)**: edital do concurso com o conteúdo programático.
4. **Configuração da análise**:
   - **Questões a analisar** (opcional): lista separada por vírgulas (ex.: `31, 46, 85`). Em branco = todas.
   - **Título do concurso** (opcional): aparece na capa do parecer.
5. **API key** (barra lateral): preenchida automaticamente do `.env`.
6. **Botão Analisar**: dispara o pipeline. A interface mostra:
   - Banca detectada e tipos de prova
   - Barra de progresso por questão
   - Tempo decorrido + ETA
   - Status de cada fase
7. **Resultado**: download do `anulacoes_N.docx` (N incremental). Painéis com pareceres expandíveis e log técnico.

---

## 5. Estrutura do output

Cada execução gera um arquivo `output/{timestamp}_n{N}/anulacoes_{N}.docx` com:

```
Capa
  • Concurso, banca, tipos de prova, data, número de questões

Sumário
  • Lista de todas as questões com score consolidado da tese

[Por questão analisada — em ordem crescente de número:]
QUESTÃO N — TIPO X
  I. Resumo executivo (com Gabarito oficial inline)
  II. Questão reproduzida (texto verbatim, sem print)
  III. Análise técnica
       Caso 1 vício: prosa direta sem heading interno
       Caso 2+ vícios: nota de auditoria (se houve correção) +
                       abertura + headings "Vício 1 — ", "Vício 2 — ", ...
                       + conclusão consolidada
  IV. Tese principal de anulação (com score consolidado)
  V. Conclusão (texto adapta-se a fundamentação x scorecard apenas)
  VI. Anexos referentes à questão (apenas fontes da tese principal)
  Anexo — Scorecard da questão (mini-tabela com 3 colunas)

Apêndice — Scorecard completo
  • Tabela com 13 colunas: Q, Tipo, Gabarito, 9 sub-eixos, Score tese
  • Uma linha por questão analisada

Apêndice — Diagnóstico técnico (provisório)
  • Contexto da execução (banca, tipos, parsing)
  • Contadores agregados
  • Eventos globais (severidade INFO/WARNING/ERROR colorida)
  • Eventos por questão
  • Durações por fase
```

### Casos especiais de renderização

- **Questão anulada pela banca** (gabarito `*`): parecer enxuto, score 0, conclusão "recurso desnecessário".
- **Sem fundamentação produzida**: aviso vermelho na Seção III ("⚠ Análise técnica fundamentada não foi produzida...").
- **Alucinação detectada e resolvida**: nota cinza de auditoria.
- **Alucinação residual após correção**: aviso vermelho destacado + cap de score em 5.
- **Anexo VI vazio mas com prosa**: aviso vermelho.

---

## 6. Pipeline em 12 fases

### Grupo A — Preparação (uma vez por execução)

**Fase 1 — Ingestão**
- pdfplumber extrai texto do caderno
- `detectar_banca()` reconhece FGV/Cebraspe/FCC/VUNESP/IBFC (CNU → FGV automático)

**Fase 2 — Parsing de questões + tipo + gabarito**
- `detectar_tipos_prova()` identifica TIPO 1, TIPO 2, etc.
- `extrair_gabarito_por_tipo()` tenta 4 estratégias em ordem:
  1. extract_tables() do pdfplumber
  2. Parsing por pares de linhas
  3. Parsing por pares inline
  4. **Vision do Claude** (PDFs escaneados, fallback)
- Questões anuladas pela banca (`*`) ficam no mapa para parecer enxuto
- 4 padrões de marcador testados; o que mais bate com gabarito vence

**Fase 3 — Indexação do edital**
- Carrega texto integral em memória (~100K chars)
- Disponível para prompt caching nas chamadas seguintes

### Grupo B — Análise (uma iteração por questão)

**Atalho — Questão anulada:** se gabarito é `*`, pula direto para `_parecer_questao_anulada()` e finaliza.

**Fase 5 — Análise principal** (LLM, temp default ~0.2)
- Recebe edital integral + questão + alternativas
- Retorna `scores_preliminares` por sub-eixo (0-10) + `teses_candidatas`

**Fase 6 — Passada adversária** (LLM, temp default)
- "Advogado do diabo" sobre análise principal
- Retorna `ajustes_de_score` + `teses_perdidas`

**Consolidação de scores**: `_consolidar_scores_do_llm` normaliza nomes (`fora_edital.fora_literal` → `fora_literal`), aplica ajustes da adversária, descarta sub-eixos desconhecidos.

**Fase 7 — Mapa de fontes** (LLM, temp default)
- Identifica que normas precisam ser consultadas

**Fase 9 — Fetch de normas**
- Reconhece: Lei, Decreto, LC, **Constituição Federal**
- Cache em disco (sha256 do URL)
- Múltiplos biênios candidatos para Lei/Decreto

**Fase 12 — Scoring com teto por tier**
- Cria teses (principal + acessórias) com fontes esqueleto
- `_selecionar_vicios_fortes`: escolhe até 3 teses com score ≥ 5

**Fase Extração ancorada** (LLM, **temp 0**)
- Recebe edital integral
- **Tarefa única**: copiar verbatim trechos relevantes
- Validador em código rejeita paráfrases (substring direto OR ≥70% palavras-chave em proximidade)
- Retry condicional: se `aborda_tema=True` mas <3 trechos, refaz pedindo cobertura ampla

**Fase 13 — Fundamentação** (LLM, **temp 0**)
- LLM **não recebe edital integral** — só os trechos extraídos da Etapa A
- Multi-vício (≥2 vícios fortes): `PHASE_FUNDAMENTACAO_MULTI` produz abertura + subseções{título, prosa, sub_eixos} + conclusão
- Single (1 vício forte): `PHASE_FUNDAMENTACAO` produz prosa direta
- Citação verbatim em blockquote obrigatória

**Validador anti-alucinação** (3 filtros sobre prosa):
1. Strings entre aspas próximas de "edital" — checa proximidade de bigramas
2. Itens numéricos do edital ("item 5.3 do edital")
3. Afirmações afirmativas diretas ("o edital menciona X")

Filtros: ignora negações verificáveis, citação de norma específica próxima, trecho que cruza fim de sentença (match cruzado de aspas).

**Se alucinação detectada**:
- (a) Reescrita via LLM com prosa anterior + lista de problemas + edital integral
- (b) Revalidação
- (c) Excisão cirúrgica como fallback (substitui sentença culpada por marcador)
- (d) Revalidação final → se passa, cap de score dispensado; senão, cap em 5 + aviso vermelho

**Guardrail anti-doutrina**: detecta "Autor (ano)", "(p. NN)", "ABNT NBR", aspas em inglês, "literatura especializada", lista de autores proibidos. Tolera referências históricas (Conferência de Estocolmo (1972), etc.). Se detecta, prosa = "" e subsecoes_vicios = [].

**Reconciliação prosa↔anexo** (3 cenários por norma citada):
1. Já em `novas_fontes` → nada
2. Baixada na Fase 9 mas fora do anexo → promove sem novo fetch
3. Não baixada → fetch sob demanda

**Cap por alucinação residual** (após correção falhada).

**Score consolidado** = max sub_eixos das subseções de vícios fortes (sujeito ao teto de fonte/alucinação).

### Grupo C — Produção

**Geração do .docx** ([output.py](analisador/output.py)):
- Capa + Sumário
- Um parecer por questão (Seções I-VI)
- Apêndice — Scorecard completo
- Apêndice — Diagnóstico técnico (provisório, controlado por env)

---

## 7. Sistema de tiers de fonte

| Tier | Tipo | Exemplos | Teto de score |
|---|---|---|---|
| **A1** | Norma oficial | Constituição, lei, decreto, portaria, IN, súmula | 10 |
| **A2** | Documento oficial de controle/governo | Referencial TCU, guias CGU/AGU/ENAP/MGI | 9 |
| **A3** | Publicação institucional/acadêmica | Revista TCU/AGU/FGV, Cadernos ENAP, BDTD, SciELO | 7 |
| **A4** | Profissional especializado com credencial | CONJUR, Migalhas, Jota | 6 |
| **A5** | Blog especializado, autor identificado | LinkedIn/Medium de profissional credenciado | 5 |
| **B** | Sem URL pública aberta | Livros físicos, ABNT NBR | **REJEITADO** |

**Regra cardinal**: sem fonte verificável → score capa em 5 (teto A5).

---

## 8. Modelo de dados

```python
Questao
├── numero, enunciado, alternativas, gabarito_oficial, tipo_prova
└── formato (multipla_escolha_A-E | certo_errado)

Score
├── sub_eixo: SubEixo (enum)
├── valor: 0-10
└── justificativa, fontes

Fonte
├── url, tier (A1-A5), trecho_literal
└── descricao, dispositivo, topico, premissa_fatica, explicacao_aplicada

Tese
├── tipo: "principal" | "acessoria"
├── descricao, sub_eixos_sustentantes, fontes
├── score_declarado, score_final
└── fonte_teto (computed)

SubsecaoVicio (multi-vício na Seção III)
├── titulo: "Vício 1 — Extrapolação..."
├── prosa: argumentação técnica
├── sub_eixos: [str]
└── score_vicio: int

Parecer
├── questao, scores, teses, findings
├── analise_tecnica_prosa: str (concatenada para validação)
├── subsecoes_vicios: list[SubsecaoVicio]
├── avisos_validacao: list[str]
└── alucinacao_resolvida: bool

DiagnosticoExecucao
├── eventos: list[EventoDiagnostico]
├── duracoes_por_fase: dict[(num, fase), seg]
├── contadores: dict
└── contexto_global: dict

Prova / Edital
└── (objetos de contexto)
```

### Sub-eixos de vício (enum SubEixo)

- `fora_literal`, `gap_granularidade` — vício "fora do edital"
- `ambig_comando`, `ambig_termos_tecnicos`, `ambig_criterios_implicitos`, `ambig_sintatica` — ambiguidade
- `multiplas_corretas` — mais de uma alternativa defensável
- `gabarito_incorreto` — gabarito tecnicamente errado
- `erro_factual` — questão com fato incorreto

---

## 9. Guardrails e validadores

### Sobre o edital
- Edital integral no contexto (não trunca) — Fase 5 e Fase Extração
- Etapa A → B sem edital integral — Fase 13 não pode inventar
- Validação de trechos extraídos — substring direto OU 70% palavras em proximidade
- Validador anti-alucinação — 3 filtros sobre frases-bandeira
- Reescrita via LLM — tenta corrigir mantendo argumento
- Excisão cirúrgica — fallback robusto
- Revalidação final — decide cap de score

### Sobre fontes/citações
- `_e_cabecalho_planalto` — detecta "cabeçalho institucional"
- `_podar_cabecalho_institucional` — tenta podar antes de descartar
- Dedup `_norm_dispositivo` — colapsa "Art. 1º caput" e "Art. 1º, incisos I a IX"
- `_contem_citacao_inverificavel` — detecta padrão acadêmico
- Tolerância a eventos históricos (Conferência de X (ano))
- Anexo VI estrito — só fontes da tese principal
- Cap A5 sem fonte — score capa em 5

### Sobre scoring
- `_normalizar_nome_sub_eixo` — tolera prefixos do eixo, subdivisões granulares
- Score consolidado multi-vício — max(score_vicio) entre subseções fortes
- Cap por alucinação residual — após correção falhada

---

## 10. Prompts e suas temperaturas

| Prompt | Quando | Temperatura |
|---|---|---|
| `SYSTEM_PROMPT` | Todas as chamadas | — |
| `PHASE_5_ANALISE_PRINCIPAL` | Fase 5 | default (~0.2) |
| `PHASE_6_PASSADA_ADVERSARIA` | Fase 6 | default |
| `PHASE_7_MAPA_FONTES` | Fase 7 | default |
| `PHASE_EXTRACAO_EDITAL` | Etapa A | **0.0** (determinístico) |
| `PHASE_FUNDAMENTACAO` | Fase 13 (1 vício) | **0.0** |
| `PHASE_FUNDAMENTACAO_MULTI` | Fase 13 (2+ vícios) | **0.0** |
| `PHASE_REESCRITA_SEM_ALUCINACAO` | Correção pós-validador | default |

**Temperatura mista** (ver Decisão 15): determinismo nas tarefas mecânicas (extrair, redigir estrutura), criatividade nas tarefas avaliativas (julgar gravidade, atacar como adversário). Efeito colateral aceito: número de vícios fortes pode oscilar entre 2 e 3 em rodadas diferentes.

---

## 11. As 15 decisões travadas

Cada decisão tem motivação concreta (geralmente um docx específico que falhou de uma forma específica). Ordem cronológica, não de importância.

### Decisão 1 — Fontes Tier A1-A5 com URL (2026-04-24, reforçada 27)
Só fontes online verificáveis. Livros (Cochran, Neyman, Drucker, Di Pietro, etc.) e ABNT NBR sem URL aberta são vetados. Sem fonte → score baixa.

### Decisão 2 — Toda questão analisada vira parecer (2026-04-27)
Sem threshold silencioso. Score é referência de força, não filtro de viabilidade.

### Decisão 3 — Sem print da questão no parecer (2026-04-27)
Seção II é só texto verbatim. O original integral vai como anexo do caderno.

### Decisão 4 — Seção III em prosa argumentativa (2026-04-27)
Texto corrido com conectores ("Como se vê", "Contudo", "Logo", "Diante do exposto"). Não bullets/checklists. Citação literal em blockquote sempre.

### Decisão 5 — Scorecard embutido no docx (2026-04-27)
Tabela única no docx, sem XLSX externo.

### Decisão 6 — Argumento minimamente viável (2026-04-24)
Uma tese forte > cinco fracas. Acessórias entram no scorecard, não na prosa.

### Decisão 7 — Não inventar — só citar do fetch (2026-04-27)
Toda citação literal corresponde a fetch real do Planalto. Padrões a rejeitar: "Autor (ano, p. X)", "Cochran (1977)", "ABNT NBR", citação literal sem URL no parágrafo seguinte.

### Decisão 8 — Output incremental (2026-04-27)
`anulacoes_4.docx`, `anulacoes_5.docx`, ... — contador detectado automaticamente.

### Decisão 9 — UX com progress + ETA (2026-04-27)
Barra de progresso por questão, tempo decorrido, ETA das restantes.

### Decisão 10 — Não filtrar silenciosamente (princípio geral)
Erros visíveis > silenciosos. Aviso vermelho para fundamentação ausente.

### Decisão 11 — Questão anulada pela banca pula análise (2026-04-27)
Gabarito `*` → parecer enxuto, sem chamar LLM. Recurso desnecessário (banca já reconheceu).

### Decisão 12 — Score honesto + Anexo VI fiel (2026-04-27)
Sem fonte → cap em 5. Anexo VI lista só fontes da tese principal. Reconciliação prosa→anexo via fetch sob demanda.

### Decisão 13 — Edital ground truth + validador anti-alucinação (2026-04-28)
Edital integral no contexto. Validador detecta alucinação por proximidade de palavras-chave. Reação: regenerar → revalidar → excisar.

### Decisão 14 — Pipeline preventivo em duas etapas (2026-04-28)
Etapa A: extração ancorada (LLM copia verbatim trechos). Etapa B: redação ancorada (LLM não recebe edital integral, só trechos extraídos). Eliminação preventiva da alucinação.

### Decisão 15 — Temperatura mista por fase (2026-04-28)
Extração e Fundamentação em temp 0 (determinismo); Fase 5/6 em temp default (criatividade na avaliação adversária).

Para o histórico completo das motivações, ver [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md).

---

## 12. Histórico das iterações

| Docx | Data | Principal feedback | Mudança implementada |
|---|---|---|---|
| 1 | 27/04 manhã | Repetia questão (print + texto), Seção III só listava leis sem explicar | Removido print, Seção III com explicação aplicada |
| 3 | 27/04 tarde | Q85 citou Cochran/Neyman/Kalton (livros sem URL) | Decisão 7: vedação a livros + guardrail anti-doutrina |
| 4 | 27/04 tarde | Q31/Q85 com score 0 (LLM mudou nomenclatura sub_eixo); Q46 anulada não apareceu | Normalização de sub_eixo + permitir questão anulada via `*` |
| 5 | 27/04 noite | Falso positivo grave: Q25 inventou que edital citava LRF | Decisão 13: validador anti-alucinação sobre edital |
| 6 | 27/04 noite | Q46 (anulada) gerou parecer correto mas desnecessário | Decisão 11: atalho para questões anuladas |
| 7 | 27/04 noite | Q18/Q32 score 8/10 sem anexo; Q25 anexou LC 178 quando prosa cita LC 200 | Decisão 12: score honesto + reconciliação |
| 9 | 28/04 manhã | Aviso vermelho deixou alucinação no texto final | Reescrita via LLM + excisão cirúrgica |
| 10 | 28/04 tarde | Excisão deixava marcador feio no parecer | Decisão 14: pipeline preventivo (Etapa A + Etapa B) |
| 11 | 28/04 tarde | Falso positivo: validador flagou frase de prosa entre aspas cruzadas | 3 filtros adicionais (fim de sentença, contexto de norma, negação) |
| 13 | 28/04 tarde | Argumento "leis nominadas" trazia normas off-topic | Removida lógica de leis nominadas |
| 14 | 28/04 tarde | Cobertura inconsistente da Etapa A | (1) temp 0 + (2) prompt exaustivo + (3) retry condicional |
| 15 | 28/04 noite | 3 vícios mas conclusão duplicada e `**` órfãos | Multi-vício + limpeza de markdown |
| 16 | 28/04 noite | 3 citações descartadas como cabeçalho | `_podar_cabecalho_institucional` + CF/88 baixável |
| 17 | 28/04 noite | Falso positivo "Estocolmo (1972)" como Autor (ano) | Tolerância a eventos históricos |
| 18 | 28/04 noite | Anexo VI regrediu (CF não entrou apesar de citada) | Reconciliação 3-cenários (já anexo / baixada / fetch) |
| 19 | 28/04 noite | Score consolidado oscilando entre rodadas | Decisão 15: temperatura mista validada |

---

## 13. Roadmap de melhorias

### Prioridade alta (próximo ciclo)

1. **Suite de testes douradas**: 5 questões com output esperado anotado + harness que roda e mostra diffs. Freio para regressões silenciosas em mudanças de prompt.
2. **Consolidar Fase 5 + 6 + 7 em uma chamada só**: três chamadas que recebem o mesmo edital integral viram uma. Economia esperada: 80-100s por questão + redução proporcional de tokens.
3. **Paralelização com asyncio**: 5 questões concorrentes. 90 questões em ~70-90 min em vez de 6h.

### Prioridade média

4. **Batch API da Anthropic** (50% off, SLA 24h) para análise não-urgente de prova inteira.
5. **Trocar para Sonnet 4.6** (mais rápido e consistente em extração ancorada).
6. **Threshold dinâmico** de vícios fortes (top-3 por score em vez de cutoff fixo de 5).
7. **Self-consistency na Etapa A** (3 amostras, união, dedup) para estabilidade total.

### Prioridade baixa

8. Handlers de URL para gov.br/enap, gov.br/cgu, gov.br/mgi.
9. Validador semântico via LLM (chamada extra) para casos onde a heurística sinaliza dúvida.
10. Banco histórico de anuladas por banca via RAG.
11. Suporte a mais bancas (IADES, FUNDATEC, AOCP, Quadrix, bancas estaduais).

### Limpeza

- Remover bloco PROVISÓRIO de PDFs padrão em `app.py` quando deixar o modo de teste.
- Remover apêndice de Diagnóstico técnico (env `MOSTRAR_DIAGNOSTICO_TECNICO=false`) quando estabilizar.

---

## 14. Solução de problemas

### "Erro 401 invalid x-api-key"
Chave da API expirada ou incorreta no `.env`. Gere nova em https://console.anthropic.com/settings/keys.

### "Tipo TIPO 1 – BRANCA não bateu com chaves do gabarito"
Warning informativo: vision do gabarito retornou "TIPO 1" sem "BRANCA". O fallback funciona pegando o primeiro tipo com mapa não-vazio. Não compromete análise.

### Anexo VI vazio com prosa cheia
Aviso vermelho aparece automaticamente. Significa que o LLM não colocou citações estruturadas em `citacoes_usadas`. Verificar manualmente cada citação da Seção III antes de protocolar.

### "Norma candidata não foi parseada (formato não reconhecido)"
Pipeline só baixa Lei/Decreto/LC/CF do Planalto. Editais ENAP, Portarias, IN ainda não são suportados. As citações dessas normas ficam na prosa mas não no anexo.

### Output muito demorado
Cada questão leva 4-6 min. 90 questões em série = 6h+. Para reduzir: paralelização (item 3 do roadmap) ou Batch API (item 4).

### Falso positivo no validador anti-alucinação
3 filtros já em produção (fim de sentença, contexto de norma, negação, eventos históricos). Se aparecer caso novo, registrar no diagnóstico e ampliar filtros.

---

## 15. Para futuras conversas com IA

Se você está retomando este projeto numa nova conversa de IA, pontos importantes:

### Antes de mexer no pipeline

**Ler [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md)** — 15 decisões travadas que não devem ser revertidas sem discussão. Cada uma tem motivação concreta (geralmente um docx específico que falhou). Reverter implica retrabalho.

### Antes de mudar prompts

Sem suite de testes douradas (item 1 do roadmap), qualquer mudança de prompt pode introduzir regressão silenciosa. Forma manual de validar: rodar o pipeline com Q25 do CNU bloco 5 (prova de calibração) e comparar com `anulacoes_19.docx` (último output validado).

### Estado atual do pipeline (28/04/2026)

- Multi-vício estruturado em sub-tópicos: ✅
- Validador anti-alucinação com 3 filtros + reescrita + excisão: ✅
- Pipeline em duas etapas (A: extração, B: redação): ✅
- Reconciliação prosa↔anexo em 3 cenários: ✅
- CF/88 baixável: ✅
- Cap A5 sem fonte: ✅
- Cap A5 com alucinação residual: ✅
- Cap dispensado quando correção limpou: ✅
- Limpeza de markdown (`**` órfão, headers duplicados): ✅
- Tolerância a eventos históricos: ✅

### O que ainda não está pronto

- Paralelização entre questões (sequencial)
- Suporte a Editais/Portarias ENAP/MGI (só Lei/Decreto/LC/CF do Planalto)
- Mais bancas (só FGV/Cebraspe/FCC/VUNESP/IBFC)
- Suite de testes automatizada
- Modelo Sonnet 4.6 (ainda em 4.5)

### Princípio de design

Quando uma decisão de arquitetura entrar em conflito com uma decisão travada do REGRAS_DECIDIDAS, **discutir explicitamente** antes de mudar. Várias dessas decisões custaram iterações de tentativa-e-erro para serem descobertas (ex.: "manter prosa intacta + sinalizar" não funciona; "regenerar + excisar" funciona).

---

## Arquivos de referência

- [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md) — 15 decisões travadas
- [ARQUITETURA.md](ARQUITETURA.md) — diagrama técnico detalhado
- [README.md](README.md) — instruções de instalação
- [requirements.txt](requirements.txt) — dependências Python

---

**Última atualização**: 2026-04-30 (consolidação após docx 19).
