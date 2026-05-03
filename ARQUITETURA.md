# Arquitetura — Analisador de Anulação de Questões

**Versão:** consolidada após docx 19 (28/04/2026)
**Stack:** Python 3.12 + Streamlit + Anthropic Claude API + pdfplumber + python-docx

---

## 1. Visão geral

Sistema que recebe **caderno de prova + gabarito + edital** (PDFs) e produz um **documento consolidado (DOCX)** com parecer técnico-jurídico de cada questão analisada, indicando vícios aptos a fundamentar recurso administrativo ou ação judicial de anulação.

**Princípios invioláveis** (ver [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md) para a íntegra):

1. **Verificabilidade** — só cita fontes online com URL pública (Tier A1-A5).
2. **Enumeração honesta** — registra todo vício, mesmo fraco.
3. **Edital é ground truth** — proibido inventar conteúdo do edital.
4. **Argumento minimamente viável** — uma tese forte > cinco fracas.
5. **Humano decide, sistema analisa** — não recomenda via processual.
6. **Toda questão analisada vira parecer** — sem threshold silencioso.
7. **Score honesto** — sem fonte verificável, score capa em 5 (A5).
8. **Anexo VI fiel à Seção III** — só fontes da tese principal.
9. **Edital ancorado, não inventado** — Etapa B redige só com trechos pré-extraídos.

---

## 2. Estrutura de diretórios

```
analisador-questoes/
├── app.py                    # UI Streamlit + orquestração
├── analisador/               # Pacote Python
│   ├── __init__.py
│   ├── claude_client.py      # Wrapper da API da Anthropic
│   ├── pdf_tools.py          # Extração de PDF + OCR/vision
│   ├── fetch.py              # Download de normas (Planalto)
│   ├── prompts.py            # Templates de prompts do LLM
│   ├── pipeline.py           # Orquestrador das fases
│   ├── models.py             # Dataclasses (Questao, Tese, Parecer, ...)
│   ├── output.py             # Geração do .docx final
│   ├── scoring.py            # Aplicação de teto por tier de fonte
│   ├── validators.py         # Diagnóstico de saída
│   └── main.py               # CLI alternativa (não usada na UI)
├── REGRAS_DECIDIDAS.md       # 15 decisões travadas (fonte da verdade)
├── ARQUITETURA.md            # Este documento
├── README.md                 # Instruções de instalação
├── requirements.txt          # Dependências Python
├── .env                      # ANTHROPIC_API_KEY + config
├── cache/                    # Normas já baixadas (HTMLs do Planalto)
└── output/                   # docx consolidados gerados
```

---

## 3. Stack técnica

| Camada | Tecnologia | Função |
|---|---|---|
| UI | Streamlit | Upload de PDFs, configuração, progress bar com ETA, download |
| LLM | Claude Sonnet 4.5 (via API Anthropic) | Análise, fundamentação, extração ancorada |
| Vision (LLM) | Claude Sonnet 4.5 (via vision) | Leitura de gabaritos escaneados |
| Parsing PDF | pdfplumber + pytesseract (fallback) | Texto + tabelas + bounding boxes |
| Fetch HTTP | requests + BeautifulSoup | Download e parsing de normas do Planalto |
| Geração de DOCX | python-docx | Documento consolidado |
| Cache | Filesystem (`cache/`) | HTMLs do Planalto (sha256 do URL) |
| Prompt caching | API Anthropic | Edital cacheado entre chamadas |

---

## 4. Pipeline em fases

```
INPUT: 3 PDFs (caderno, gabarito, edital) + opcional: lista de questões
   │
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ GRUPO A — PREPARAÇÃO (uma vez por execução)                          │
│                                                                      │
│  Fase 1 — Ingestão                                                   │
│    • pdfplumber extrai texto do caderno                              │
│    • detectar_banca() reconhece FGV/Cebraspe/FCC/VUNESP/IBFC         │
│    • Padrão CNU → FGV (CNU é sempre FGV)                            │
│                                                                      │
│  Fase 2 — Parsing de questões + tipo                                 │
│    • detectar_tipos_prova() → ["TIPO 1 – BRANCA", ...]               │
│    • extrair_gabarito_por_tipo() — 4 estratégias em ordem:           │
│       1. extract_tables() do pdfplumber                              │
│       2. Parsing por pares de linhas                                 │
│       3. Parsing por pares inline                                    │
│       4. Vision do Claude (PDFs escaneados)                          │
│    • _extrair_questoes() — 4 padrões de marcador testados            │
│    • Guardrail: nº questões parseadas vs nº gabarito                 │
│                                                                      │
│  Fase 3 — Indexação do edital (carrega texto integral em memória)    │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ GRUPO B — ANÁLISE (uma iteração por questão)                         │
│                                                                      │
│  Atalho: gabarito == "*" (anulada pela banca)                        │
│    → _parecer_questao_anulada(): pula Fases 5-13                    │
│                                                                      │
│  Fase 5 — Análise principal (LLM, temp default)                      │
│    • Recebe edital integral (com prompt caching)                     │
│    • Retorna scores_preliminares por sub_eixo + teses_candidatas     │
│                                                                      │
│  Fase 6 — Passada adversária (LLM, temp default)                     │
│    • "Advogado do diabo" sobre análise principal                     │
│    • Retorna ajustes_de_score + teses_perdidas                       │
│                                                                      │
│  _consolidar_scores_do_llm()                                         │
│    • Normaliza nomes de sub_eixos (tolera prefixos do eixo)          │
│    • Aplica ajustes da adversária                                    │
│                                                                      │
│  Fase 7 — Mapa de fontes necessárias (LLM, temp default)             │
│  Fase 9 — Fetch de normas (Planalto)                                 │
│    • Reconhece: Lei, Decreto, LC, Lei Complementar, CF/88            │
│    • CF/88 com URL fixa                                              │
│    • Cache em disco                                                  │
│                                                                      │
│  Fase 12 — Scoring com teto por tier de fonte                        │
│    • Cria teses (principal + acessórias) com fontes esqueleto        │
│                                                                      │
│  _selecionar_vicios_fortes() — score declarado >= 5                  │
│                                                                      │
│  Fase Extração ancorada (LLM, TEMP 0.0)                              │
│    • Recebe edital integral                                          │
│    • Tarefa única: copiar verbatim trechos relevantes                │
│    • Validador em código: substring direto OR ≥70% palavras-chave    │
│      em proximidade — descarta paráfrases                            │
│    • Retry condicional: se aborda_tema=True mas <3 trechos, refaz    │
│                                                                      │
│  Fase 13 — Fundamentação (LLM, TEMP 0.0)                             │
│    • LLM NÃO recebe edital integral — só trechos extraídos           │
│    • Multi-vício: PHASE_FUNDAMENTACAO_MULTI                          │
│      Output: abertura + subseções[título, prosa, sub_eixos] + concl. │
│    • Single: PHASE_FUNDAMENTACAO (1 vício forte)                     │
│    • Citação verbatim em blockquote obrigatória                      │
│                                                                      │
│  Validador anti-alucinação (3 filtros sobre prosa)                   │
│    1. Strings entre aspas próximas de "edital" — proximidade         │
│       de bigramas (não basta substring isolado)                      │
│    2. Itens numéricos do edital ("item 5.3 do edital")               │
│    3. Afirmações afirmativas diretas ("o edital menciona X")         │
│    Filtros: ignora negação, citação de norma específica próxima,     │
│      trecho que cruza fim de sentença (match cruzado de aspas)       │
│                                                                      │
│  Se alucinação detectada:                                            │
│    a. Reescrita via LLM (PHASE_REESCRITA_SEM_ALUCINACAO)             │
│    b. Revalidação                                                    │
│    c. Excisão cirúrgica como fallback                                │
│    d. Revalidação final → se passa: cap de score dispensado          │
│                                                                      │
│  Guardrail anti-doutrina (sobre prosa)                               │
│    • Detecta "Autor (ano)", "(p. NN)", "ABNT NBR", aspas inglês,     │
│      "literatura especializada", lista de autores proibidos          │
│    • Tolera referências históricas (Conferência de X (1972), etc.)   │
│    • Se detecta: prosa = "" e subsecoes_vicios = []                  │
│                                                                      │
│  Reconciliação prosa↔anexo (3 cenários por norma citada)             │
│    1. Já em novas_fontes → nada                                      │
│    2. Baixada na Fase 9 mas fora do anexo → promove sem fetch        │
│    3. Não baixada → fetch sob demanda                                │
│                                                                      │
│  Cap de score por alucinação residual (após correção falhada)        │
│  Score consolidado = max sub_eixos das subseções de vícios fortes    │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ GRUPO C — PRODUÇÃO                                                   │
│                                                                      │
│  Fase 13 (cont.) — Validação final do parecer                        │
│  gerar_documento_consolidado() (output.py)                           │
│    • Capa + Sumário                                                  │
│    • Um parecer por questão (Seções I a VI + scorecard mini)         │
│    • Apêndice — Scorecard completo (tabela embutida)                 │
│    • Apêndice — Diagnóstico técnico (provisório)                     │
│                                                                      │
│  Output em ./output/{timestamp}_n{N}/anulacoes_{N}.docx              │
│    N = max(N existente em ./output) + 1                              │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 5. Modelo de dados ([models.py](analisador/models.py))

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
├── descricao, dispositivo
└── topico, premissa_fatica, explicacao_aplicada (legacy)

Tese
├── tipo: "principal" | "acessoria"
├── descricao, sub_eixos_sustentantes, fontes
├── score_declarado, score_final
└── fonte_teto (computed)

SubsecaoVicio (NEW v2.7)
├── titulo: "Vício 1 — Extrapolação..."
├── prosa: argumentação técnica
├── sub_eixos: [str]
└── score_vicio: int

Parecer
├── questao, scores, teses, findings
├── analise_tecnica_prosa: str (concatenada para validação)
├── subsecoes_vicios: list[SubsecaoVicio] (renderização estruturada)
├── avisos_validacao: list[str]
└── alucinacao_resolvida: bool

DiagnosticoExecucao
├── eventos: list[EventoDiagnostico]
├── duracoes_por_fase: dict[(num, fase), seg]
├── contadores: dict
└── contexto_global: dict (banca, tipos, etc.)

Prova
├── questoes, tipos, banca_detectada
└── concurso, pdf_path, gabarito_path

Edital
├── texto_completo, conteudo_programatico
└── legislacao_por_cargo
```

---

## 6. Sistema de tiers de fonte

| Tier | Tipo | Exemplos | Score teto |
|---|---|---|---|
| **A1** | Norma oficial | Constituição, lei, decreto, portaria, IN, súmula | 10 |
| **A2** | Documento oficial de controle | Referencial TCU, guias CGU/AGU/ENAP/MGI | 9 |
| **A3** | Publicação institucional/acadêmica | Revista TCU/AGU/FGV, Cadernos ENAP, BDTD, SciELO | 7 |
| **A4** | Profissional especializado com credencial | CONJUR, Migalhas, Jota | 6 |
| **A5** | Blog especializado, autor identificado | LinkedIn/Medium de profissional credenciado | 5 |
| **B** | Sem URL pública aberta | Livros físicos, ABNT NBR | **Rejeitado** |

**Regra:** sem fonte verificável → score capa em 5 (A5).

---

## 7. Guardrails (em ordem de execução)

### 7.1. Sobre o edital

| Guardrail | Onde | Ação |
|---|---|---|
| Edital integral no contexto (não truncar) | `_fase_5_analise_principal`, `_fase_extracao_edital` | Previne alucinação |
| Etapa A → B sem edital integral | `_fase_fundamentacao` | LLM fisicamente incapaz de inventar |
| Validação de trechos extraídos | `_fase_extracao_edital` | Substring direto OU 70% palavras-chave em proximidade |
| Validador anti-alucinação (3 filtros) | `_validar_afirmacoes_sobre_edital` | Detecta frases-bandeira sobre o edital |
| Reescrita via LLM | `_reescrever_prosa_sem_alucinacao` | Tenta corrigir mantendo argumento |
| Excisão cirúrgica | `_excisao_cirurgica_alucinacao` | Fallback robusto |
| Revalidação final | `_fase_fundamentacao` | Decide cap de score |

### 7.2. Sobre fontes/citações

| Guardrail | Ação |
|---|---|
| `_e_cabecalho_planalto` | Detecta cabeçalho institucional como "dispositivo" |
| `_podar_cabecalho_institucional` | Tenta podar antes de descartar |
| Dedup `_norm_dispositivo` | Colapsa "Art. 1º caput" e "Art. 1º, incisos I a IX" |
| `_contem_citacao_inverificavel` | Detecta "Autor (ano)", livros, ABNT, inglês |
| `_detalhe_citacao_inverificavel` | Tolera eventos históricos (Conferência de X, etc.) |
| Anexo VI estrito | Só fontes da tese principal |
| Cap A5 sem fonte | `tese.score_final = min(score, 5)` |

### 7.3. Sobre scoring

| Guardrail | Ação |
|---|---|
| `_normalizar_nome_sub_eixo` | Tolera "fora_edital.fora_literal", "ambiguidade.comando", etc. Mapeia subdivisões granulares para o eixo principal |
| Score consolidado multi-vício | `max(score_vicio)` entre subseções fortes (>=5) |
| Cap por alucinação residual | Após correção falhada, score capa em 5 |

---

## 8. Prompts ([prompts.py](analisador/prompts.py))

| Prompt | Quando | Temperatura |
|---|---|---|
| `SYSTEM_PROMPT` | Todas as chamadas | — |
| `PHASE_5_ANALISE_PRINCIPAL` | Fase 5 | default (~0.2) |
| `PHASE_6_PASSADA_ADVERSARIA` | Fase 6 | default |
| `PHASE_7_MAPA_FONTES` | Fase 7 | default |
| `PHASE_EXTRACAO_EDITAL` | Etapa A | **0.0** |
| `PHASE_FUNDAMENTACAO` | Fase 13 (1 vício) | **0.0** |
| `PHASE_FUNDAMENTACAO_MULTI` | Fase 13 (2+ vícios) | **0.0** |
| `PHASE_REESCRITA_SEM_ALUCINACAO` | Correção pós-validador | default |

Razão da temperatura mista: ver Decisão 15 do REGRAS_DECIDIDAS.md.

---

## 9. Output ([output.py](analisador/output.py))

### Estrutura do .docx

```
Capa
  • Banca, tipos, data, número de questões

Sumário
  • Lista de todas as questões com score

[Por questão analisada:]
QUESTÃO N — TIPO X
  I. Resumo executivo (com Gabarito oficial inline)
  II. Questão reproduzida (texto, sem print)
  III. Análise técnica
       [Se 2+ vícios: nota de auditoria (se houve correção) + abertura
        + headings "Vício 1 —", "Vício 2 —", ... + conclusão]
       [Se 1 vício: prosa direta sem heading interno]
  IV. Tese principal de anulação (com score consolidado)
  V. Conclusão (texto adapta a fundamentação x scorecard apenas)
  VI. Anexos referentes à questão (apenas fontes da tese principal)
  Anexo — Scorecard da questão (mini-tabela com 3 colunas)

Apêndice — Scorecard completo
  • Tabela com 13 colunas: Q, Tipo, Gabarito, 9 sub-eixos, Score tese

Apêndice — Diagnóstico técnico (provisório)
  • Contexto da execução (banca, tipos, parsing)
  • Contadores (eventos agregados)
  • Eventos globais (com severidade colorida)
  • Eventos por questão
  • Durações por fase

→ Arquivo: anulacoes_{N}.docx (N incremental detectado em ./output/)
```

### Casos especiais de renderização

- **Questão anulada pela banca** (gabarito `*`): parecer enxuto, score 0, conclusão "recurso desnecessário".
- **Sem fundamentação produzida**: aviso vermelho na Seção III.
- **Alucinação detectada e resolvida**: nota cinza de auditoria.
- **Alucinação residual após correção**: aviso vermelho destacado + cap em 5.
- **Anexo VI vazio mas com prosa**: aviso vermelho.

---

## 10. Configuração

### `.env`

```
ANTHROPIC_API_KEY=sk-ant-api03-...
ANTHROPIC_MODEL=claude-sonnet-4-5
ANTHROPIC_MAX_TOKENS=8000
CACHE_DIR=./cache
OUTPUT_DIR=./output
MOSTRAR_DIAGNOSTICO_TECNICO=true   # apêndice provisório no docx
```

### Arquivos padrão pré-carregados (modo de teste)

`app.py` aponta para PDFs do CNU 2 Bloco 5 em `c:/Users/Pichau/Desktop/Claude AI/`. Marcar para remover quando pipeline estabilizar.

---

## 11. Princípios de design (resumo dos REGRAS_DECIDIDAS)

| # | Princípio | Implementação |
|---|---|---|
| 1 | Fontes — só Tier A1-A5 com URL | `fetch.py`, `_e_cabecalho_planalto`, `_contem_citacao_inverificavel` |
| 2 | Toda questão analisada vira parecer | `Parecer.tem_tese_principal` sempre True com tese |
| 3 | Sem print da questão | Seção II é só texto |
| 4 | Seção III em prosa argumentativa | `PHASE_FUNDAMENTACAO`, `_renderizar_prosa_argumentativa` |
| 5 | Scorecard embutido no docx | `_escrever_apendice_scorecard` |
| 6 | Argumento minimamente viável | `_selecionar_vicios_fortes` (até 3 com score ≥5) |
| 7 | Não inventar — só citar do fetch | Validadores em cadeia |
| 8 | Output incremental | `_proximo_numero_output` |
| 9 | UX com progress + ETA | `app.py` com `st.progress` + cronômetro |
| 10 | Não filtrar silenciosamente | Diagnóstico técnico provisório |
| 11 | Questão anulada pula análise | `_parecer_questao_anulada` |
| 12 | Score honesto + Anexo fiel | Cap A5 + reconciliação prosa↔anexo |
| 13 | Edital ground truth + validador | `_validar_afirmacoes_sobre_edital` + reescrita/excisão |
| 14 | Pipeline em duas etapas (A: extração, B: redação) | `_fase_extracao_edital` + `_fase_fundamentacao` |
| 15 | Temperatura mista por fase | Determinismo onde extrai, criatividade onde julga |

---

## 12. Fluxo de uma questão (linha do tempo típica)

Para uma questão como Q25 do CNU bloco 5, com 3 vícios fortes:

```
t=0s     Fase 5 análise principal           ~50-70s
t=50s    Fase 6 adversária                  ~50-70s
t=120s   Fase 7 mapa de fontes              ~20-30s
t=150s   Fase 9 fetch de normas             ~5-15s (depende de cache)
t=160s   Fase Extração ancorada (temp 0)    ~10-15s
t=175s   Fase 13 fundamentação multi        ~25-50s
         ├─ Validador anti-alucinação      <1s (em código)
         ├─ Reescrita (se necessário)       ~30s
         └─ Reconciliação prosa↔anexo       ~5s
t=220s   Total ≈ 4 minutos por questão
```

Para 90 questões da prova inteira, paralelizado a 5 concorrentes ≈ ~70 min.

---

## 13. Próximos passos sugeridos (roadmap)

| Item | Esforço | Impacto |
|---|---|---|
| Normalizar tipo do caderno por número (ignorar "BRANCA") | Baixo | Médio (segurança) |
| Threshold dinâmico de vícios fortes (5→4 quando < 2 fortes) | Baixo | Médio (cobertura) |
| Self-consistency na Etapa A (3 amostras) | Médio | Alto (estabilidade) |
| Handlers de URL para gov.br/enap, gov.br/cgu | Médio | Alto (Editais ENAP, etc.) |
| Validador semântico de citações de norma | Alto | Alto (anti-alucinação L2) |
| Modo Sonnet 4.6 + prompt caching com checkpoint | Baixo | Médio (rapidez+custo) |
| Paralelização de questões (asyncio) | Médio | Alto (escala) |
| Banco histórico de anuladas por banca (RAG) | Alto | Alto (calibração) |
| Remover bloco PROVISÓRIO de PDFs padrão em app.py | Baixo | Alto (uso geral) |

---

## 14. Arquivos de referência

- [REGRAS_DECIDIDAS.md](REGRAS_DECIDIDAS.md) — fonte da verdade sobre decisões
- [README.md](README.md) — instalação e uso
- [SKILL.md](../../.claude/skills/analise-de-questao/SKILL.md) — manual conceitual versionado
