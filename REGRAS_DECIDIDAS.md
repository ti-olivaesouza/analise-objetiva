# Regras decididas — Analisador de Anulação

Este arquivo é a **fonte da verdade** sobre decisões de produto e metodologia que **não devem ser revertidas** sem discussão explícita. Foi criado em 2026-04-27 a partir do feedback do output `anulacoes3.docx`, consolidando decisões dispersas em conversas anteriores. Toda alteração de comportamento do pipeline deve ser checada contra este documento antes de ser implementada.

---

## 1. Fontes — só Tier A1-A5, sempre com URL

**Decisão travada em 2026-04-24 e reforçada em 2026-04-27.**

- **Aceitar** apenas fontes que possam ser **abertas em navegador agora**, com URL pública. Tiers permitidos:
  - **A1** — Constituição, lei, decreto, portaria, IN, acórdão, súmula. Domínio Planalto, STF, STJ, TCU, TRFs. Teto de score: 10.
  - **A2** — Documento oficial de controle/governo (TCU, CGU, AGU, ENAP, MGI, gov.br). Teto: 9.
  - **A3** — Publicação institucional/acadêmica verificável (Revista TCU/AGU/FGV, Cadernos ENAP, BDTD, SciELO). Teto: 7.
  - **A4** — Publicação profissional especializada com autor identificado e credencial (CRC, OAB, professor com afiliação) em portal estabelecido (CONJUR, Migalhas, Jota). Teto: 6.
  - **A5** — Blog especializado com credencial verificável em canal informal. Teto: 5.

- **Rejeitar — explicitamente vedado:**
  - **Livros sem versão digital aberta** (mesmo se a referência estiver correta). Ex.: Cochran (1977), Neyman (1934), Kish (1965), Kalton (1983), Lohr (2010).
  - **Citações no estilo "Autor (ano, p. X)"** com aspas — esse padrão é assinatura de obra física não-verificável.
  - **Normas técnicas ABNT** sem URL aberta (a maioria é paga e não está em portal aberto).
  - **Citações inventadas** que o LLM não viu literalmente em nenhuma das normas baixadas.

- **Quando a fonte certa não está disponível:** rebaixar o score da tese, **não** empurrar fonte fraca. Melhor parecer com aviso visível "fundamentação manual necessária" do que parecer com citação inventada.

**Por quê:** o advogado precisa anexar a fonte literal ao recurso. Citação inverificável vira insegurança jurídica. O juiz que receber o recurso clica no link e confere — se não conferir, perde-se a credibilidade.

**Onde está implementado:** `analisador/prompts.py` (PHASE_FUNDAMENTACAO), `analisador/pipeline.py` (`_fase_fundamentacao` + guardrails contra citação acadêmica).

---

## 2. Toda questão analisada vira parecer

**Decisão travada em 2026-04-27 (versão 2.2 da skill).**

- **Sem threshold** de score que segrega "anuláveis" vs "não-anuláveis". Toda questão submetida ao pipeline produz seu parecer.
- O **score é referência de força do argumento**, não filtro de viabilidade. Tese com score 3 ainda pode ser combinada com outras questões em recurso por padrão de banca; tese com score 9 pode ser estrategicamente descartada.
- **Quem decide é o advogado**, lendo parecer + scorecard.

**Por quê:** filtragem silenciosa pelo motor é incompatível com este projeto. Falso negativo (deixar passar) é pior que falso positivo nessa fase, porque falso positivo é barato de descartar na revisão humana.

**Onde está implementado:** `analisador/models.py` (`Parecer.tem_tese_principal` retorna `True` para qualquer tese principal, sem threshold), `analisador/output.py` (loop sem filtro), `app.py` (sem split anuláveis/não-anuláveis).

---

## 3. Sem print da questão no parecer — só texto

**Decisão travada em 2026-04-27 (versão 2.1 da skill).**

- Seção II "Questão reproduzida" mostra **apenas o texto** do enunciado e alternativas, com quebras de linha preservadas.
- **Não embute imagem/print da questão**. Quem quiser conferir o original abre o caderno integral em anexo.

**Por quê:** texto é pesquisável, copiável e citável; imagem não. Imagem aumenta tamanho do arquivo sem agregar conteúdo argumentativo. Reprodução em texto também elimina a duplicação que existia antes (print + texto).

---

## 4. Seção III em prosa argumentativa, não em bullets

**Decisão travada em 2026-04-27 (versão 2.2 da skill).**

A Seção III "Análise técnica" deve ser **texto corrido em prosa jurídica**, no tom de um recurso administrativo, **não** uma lista de subseções com rótulos visíveis (Tópico/Premissa/Conclusão).

**Modelo de redação obrigatório:**

> "Como se vê, a Questão X exige do candidato a identificação da alternativa compatível com [conceito]. Contudo, além do gabarito oficial (D), as alternativas B e C também se apresentam tecnicamente corretas, conforme se demonstra a seguir.
>
> A alternativa C propõe [paráfrase]. Esta proposição encontra respaldo direto no Decreto nº X, em seu art. Y, segundo o qual:
>
> > 'Art. Y — [texto literal]'
>
> Como se infere de sua leitura, [explicação]. Logo, a alternativa C descreve arranjo legalmente previsto e não pode ser tida por incorreta. [...]
>
> Diante do exposto, conclui-se que [vício identificado]."

Elementos obrigatórios:
- Conectores: "Como se vê", "Contudo", "Logo", "Diante do exposto".
- **Gabarito oficial entre parênteses na abertura**.
- Cada alternativa defensável é **introduzida em prosa**, depois citação literal em blockquote, depois interpretação em prosa.
- **Conclusão objetiva** ao final.

**Onde está implementado:** `analisador/prompts.py` (PHASE_FUNDAMENTACAO com modelo de redação no prompt), `analisador/output.py` (`_renderizar_prosa_argumentativa` que respeita blockquote e parágrafos do markdown).

---

## 5. Scorecard embutido no docx — sem planilha XLSX externa

**Decisão travada em 2026-04-27 (versão 2.2 da skill).**

- O scorecard completo (todas as questões × todos os sub-eixos) é uma **tabela única dentro do documento consolidado**, no Apêndice.
- **Sem mais geração de XLSX separado**. Mantém tudo num lugar só, evita inconsistência entre dois artefatos.

**Onde está implementado:** `analisador/output.py` (função `_escrever_apendice_scorecard` constrói a tabela no docx; função `gerar_scorecard_xlsx` foi removida).

---

## 6. Argumento minimamente viável — uma tese forte > cinco fracas

**Decisão travada em 2026-04-24.**

- O parecer **lidera com uma tese principal**, sustentada pelo melhor tier de fonte disponível.
- Teses acessórias podem existir, mas não devem inundar o parecer com argumentos fracos — isso prejudica a credibilidade junto ao julgador.

**Onde está implementado:** `analisador/pipeline.py` (`_fase_fundamentacao` foca na tese principal; teses acessórias entram apenas no scorecard, não na prosa).

---

## 7. Não inventar — só citar o que veio do fetch

**Decisão travada em 2026-04-27 (reforçada após Q85 do `anulacoes3.docx`).**

- Toda citação literal na Seção III deve corresponder a um **fetch realizado nesta sessão** (norma baixada do Planalto/Tier A).
- Se nenhuma norma sustenta a tese, retornar **prosa vazia** + aviso visível "fundamentação manual necessária" — **nunca** preencher com livros, autores ou normas técnicas inventadas.

**Padrão a rejeitar (assinatura de violação):**
- "Autor (ano), em obra de referência, afirma que '...' (p. XX)"
- "Cochran (1977)", "Neyman (1934)", "Kish (1965)", "Kalton (1983)", "Lohr (2010)"
- "ABNT NBR XXXX:YYYY"
- Citação literal entre aspas sem URL no parágrafo seguinte

**Onde está implementado:** `analisador/prompts.py` (vedações explícitas no PHASE_FUNDAMENTACAO), `analisador/pipeline.py` (guardrail `_contem_citacao_inverificavel` que detecta padrões e descarta a prosa).

---

## 8. Output incremental — contador no nome do arquivo

**Decisão travada em 2026-04-27.**

- Cada execução produz um docx com **número incrementado**: `anulacoes_4.docx`, `anulacoes_5.docx`, `anulacoes_6.docx`, …
- O contador é detectado automaticamente a partir dos arquivos existentes em `./output/`.

**Onde está implementado:** `app.py` (função `_proximo_numero_output` antes de gerar o doc).

---

## 9. UX — barra de progresso com ETA durante análise

**Decisão travada em 2026-04-27.**

- Quando o usuário clica em "Analisar", o app deve mostrar:
  - Barra de progresso (questão atual / total)
  - Tempo decorrido
  - Tempo estimado restante (ETA), calculado pela média dos tempos das questões já processadas

**Onde está implementado:** `app.py` (loop de questões com `st.progress` + cronômetro).

---

## 15. Temperatura mista por fase — determinismo onde extrai, criatividade onde julga

**Decisão travada em 2026-04-28 (após análise comparativa dos docx 14-19).**

Cada chamada de LLM no pipeline usa temperatura conforme a natureza da tarefa:

| Fase | Temperatura | Justificativa |
|---|---|---|
| Fase 5 — Análise principal | **default (~0.2)** | Avaliar gravidade dos sub-eixos exige algum grau de exploração; temp 0 pode "amarrar" a análise a um único ângulo. |
| Fase 6 — Passada adversária | **default (~0.2)** | É justamente para mudar de ângulo e captar pontos cegos da Fase 5. Temp 0 mataria o propósito. |
| Fase 7 — Mapa de fontes | **default** | Listagem de buscas necessárias. |
| Fase 9 — Fetch | (não é LLM) | Determinístico por natureza. |
| Fase Extração ancorada | **0.0** | Tarefa de copiar verbatim — não há ângulo criativo. Determinismo é puro ganho. |
| Fase 13 — Fundamentação | **0.0** | Redigir prosa argumentativa estruturada. Estilo e estrutura ficam estáveis entre rodadas. |
| Reescrita anti-alucinação | **default** | (parte da Fase 13, mas como é correção, deixar default) |

**Efeito colateral aceito:** o **número de vícios fortes** detectados pode oscilar entre rodadas (típicamente 2 ou 3, dependendo se `ambig_termos_tecnicos` cruza o threshold de 5 na Fase 5). Não é bug — é consequência de manter criatividade nas fases avaliativas.

**Como reverter caso precise estabilidade total:** mudar `chamar_json(prompt)` para `chamar_json(prompt, temperatura=0.0)` em `_fase_5_analise_principal` e `_fase_6_passada_adversaria` no `pipeline.py`. Trade-off: peças idênticas entre runs, mas pode perder vícios que a "passada adversária" capturava por exploração.

**Onde está implementado:** `analisador/pipeline.py` (`_fase_extracao_edital` e `_fase_fundamentacao` chamam `chamar_json(..., temperatura=0.0)` explicitamente; demais fases usam o default da `ClaudeClient`).

---

## 14. Pipeline de duas etapas para falar do edital — extração ancorada antes da redação

**Decisão travada em 2026-04-28 (após `anulacoes_9.docx`).**

A correção pós-hoc (regenerar/excisar) deixava resíduo perceptível no parecer (sentenças cortadas com marcador, prosa truncada). A solução verdadeira é **prevenir na origem**.

**Pipeline preventivo:**

1. **Etapa A — Extração ancorada** (`_fase_extracao_edital`): o LLM recebe o edital integral + tese candidata, e tem **uma única tarefa**: copiar verbatim os trechos do edital relevantes ao tema. Não interpreta, não argumenta. Output validado em código (substring direto OR ≥70% palavras-chave em proximidade) descarta paráfrases.
2. **Etapa B — Redação ancorada** (`_fase_fundamentacao`): o LLM **NÃO recebe o edital integral** — recebe apenas os trechos extraídos. Pode citar/parafrasear esses trechos, dizer "edital aborda X de forma genérica" se cobertura ampla, ou "edital não cobre o tema" se ausente. Mas **não tem como inventar** — não tem o documento ali pra gerar prior.

**Por que funciona:** alucinação típica vem do prior do LLM ("edital de Direito Financeiro tem LRF") sobrepondo instruções. Tirar o edital integral da etapa de redação remove o trigger do prior. O modelo só pode citar o que ele mesmo extraiu literalmente um turno atrás.

**Custo:** +1 chamada de API por questão (sempre, não só nas problemáticas). ~30s a mais.

**Validador anti-alucinação (Decisão 13) mantido como rede de segurança** — raramente deve disparar, mas se disparar há regenerar/excisar como fallback final.

**Onde está implementado:** `analisador/prompts.py` (PHASE_EXTRACAO_EDITAL + PHASE_FUNDAMENTACAO modificada para receber `trechos_edital_extraidos` em vez de edital integral), `analisador/pipeline.py` (`_fase_extracao_edital`, `_trecho_aparece_no_edital`, `_formatar_trechos_extraidos`).

---

## 13. Edital é ground truth — validador anti-alucinação

**Decisão travada em 2026-04-28 (após análise da Q25 do `anulacoes_7.docx`).**

**Caso real que motivou a regra:** o LLM afirmou que "o item de Direito Financeiro do edital limita-se a mencionar 'Lei de Responsabilidade Fiscal (Lei Complementar nº 101/2000)'" quando o edital **nem sequer cita LRF**. A alucinação enfraqueceu o próprio argumento — sem ela, a tese seria mais forte ("o edital sequer menciona LRF, qualquer questão sobre o tema é fora do programa").

**Implementação obrigatória:**

1. **Edital integral no contexto.** Removido truncamento `[:8000]` da Fase 5 e Fase 7. Edital de 100K chars cabe sobrando com prompt caching ativo. Truncar era a causa raiz: o LLM "completava" o edital com prior.

2. **Validador pós-prosa em `_validar_afirmacoes_sobre_edital`** detecta:
   - **Strings entre aspas próximas de "edital"** (até 200 chars de proximidade) — checa se palavras-chave aparecem **com proximidade** no edital (não basta cada palavra isolada — a busca exige bigramas adjacentes dentro de janela de 60 chars).
   - **Itens numerados** ("item 5.3 do edital") — checa se o número aparece literalmente no edital.
   - **Afirmações afirmativas diretas** ("o edital menciona X", "o edital limita-se a Y") — extrai o complemento e aplica a mesma checagem de proximidade.
   - **Negações são ignoradas** ("o edital NÃO menciona X") — ausência confirmada não é alucinação.

3. **Reação à alucinação (revisão de 28/04/2026):** o caminho original "manter prosa intacta + sinalizar" deixava a invenção no texto que o advogado usaria. **Caminho atual: regenerar → revalidar → excisar:**
   - **(a) Reescrita via LLM** com a prosa anterior + lista de problemas + edital integral. Pede para preservar argumento técnico mas eliminar afirmações falsas sobre o edital.
   - **(b) Revalidação** da reescrita: se ainda contém alucinação, vai para (c).
   - **(c) Excisão cirúrgica** (fallback robusto): identifica sentenças culpadas e substitui cada uma por "[Trecho removido pelo validador anti-alucinação...]" preservando o resto da prosa.
   - Cap o score consolidado em **5** (teto A5) **independente do sucesso da reescrita** — a presença da alucinação na primeira tentativa indica premissa frágil.
   - Marcar `parecer.avisos_validacao` com a lista das afirmações **originalmente suspeitas** (mesmo após reescrita bem-sucedida — para auditoria humana).
   - Output renderiza aviso vermelho destacado no topo da Seção III.
   - Diagnóstico registra contadores `alucinacoes_edital_detectadas`, `reescritas_bem_sucedidas`, `excisoes_cirurgicas_aplicadas`.

**Custo:** +1 chamada de API (~30s) para questões com alucinação detectada. Aceitável dado o ganho em qualidade da peça final.

**Onde está implementado:** `analisador/pipeline.py` (`_validar_afirmacoes_sobre_edital` + cap de score em `_fase_fundamentacao`), `analisador/output.py` (aviso vermelho no topo da Seção III), `analisador/prompts.py` (vedação explícita nos prompts de Fase 5 e Fase 13).

---

## 12. Score honesto e Anexo VI fiel à Seção III

**Decisão travada em 2026-04-27 (após análise do `anulacoes_7.docx`).**

**Rebaixamento de score por falta de fonte:**
- Se a tese principal sai sem fonte verificável anexada (Anexo VI vazio), o score consolidado é capado em **5** (teto A5).
- Antes, o pipeline mantinha scores 8-10 mesmo sem norma anexada. Isso enganava o advogado, fazendo-o priorizar tese fraca.
- Implementação: em `_fase_fundamentacao`, quando `tese_principal.fontes` vai pra vazio, `score_final = min(score_final, 5)`.

**Reconciliação automática prosa × anexo:**
- Após gerar a prosa argumentativa, o pipeline extrai todas as referências a Lei/Decreto/LC mencionadas no texto e faz **fetch sob demanda** das que ainda não foram baixadas.
- Resolve dois bugs reais:
  - `anulacoes_7.docx` Q25: prosa cita "Lei Complementar nº 200/2023" mas anexo lista "Lei nº 178/2021" (norma diferente, baixada por engano em fase anterior).
  - `anulacoes_7.docx` Q18: prosa cita "Decreto nº 4.887/2003" mas anexo vazio (decreto não foi pedido na Fase 7).
- Implementação: `fetch.extrair_referencias_normativas(prosa)` retorna lista (tipo, numero, ano); o pipeline checa quais ainda não estão nas fontes e faz fetch sob demanda.

**Anexo VI estrito:**
- Lista **apenas** fontes que sustentam a tese principal (`tese_principal.fontes`).
- Fontes esqueleto de teses acessórias **não entram** — elas foram baixadas pela Fase 9 mas não foram validadas como sustentação da Seção III.
- Se Anexo VI fica vazio mas há prosa, o output mostra aviso vermelho recomendando verificação manual.

**Onde está implementado:** `analisador/pipeline.py` (`_fase_fundamentacao` faz reconciliação e cap de score), `analisador/fetch.py` (`extrair_referencias_normativas`), `analisador/output.py` (Anexo VI estrito com aviso visível).

---

## 11. Questão já anulada pela banca → não passa pela análise

**Decisão travada em 2026-04-27 (após validação de Q46 do CNU TIPO 1 BRANCA).**

Quando o gabarito oficial vem como `*` (anulada pela banca), o pipeline **pula as Fases 5 a 13** e gera direto um parecer enxuto registrando que a banca já reconheceu o vício. Não chama LLM, não baixa norma, não tenta fundamentação.

**Conteúdo do parecer enxuto:**
- Resumo executivo: "Questão oficialmente anulada pela banca examinadora — recurso desnecessário."
- Seção III: prosa curta explicando que a banca reconheceu o vício e que recurso é desnecessário (eventual recurso prévio do candidato fica prejudicado pela anulação geral).
- Conclusão: "Recurso administrativo ou ação judicial é desnecessário."
- Scorecard: zerado (a banca já anulou; força do argumento original perde relevância).

**Por quê:** quando a banca anula, o pleito do candidato foi acolhido implicitamente. Pontuar a questão para todos é o efeito procedimental da anulação. Gastar 2 min de pipeline e custo de API para "confirmar" o que já é fato consumado é desperdício, e pode até confundir o advogado fazendo achar que precisa de recurso adicional.

**Onde está implementado:** `analisador/pipeline.py` — `analisar_questao` checa `questao.gabarito_oficial == "*"` no início e retorna `_parecer_questao_anulada(questao)` direto, sem rodar Fases 5-13. `analisador/output.py` — Resumo executivo e Conclusão ganham caminhos específicos para questão anulada.

---

## 10. Não filtrar nada silenciosamente

**Princípio geral, decorrente das decisões 2 e 6.**

- Erros visíveis > erros silenciosos. Se a fundamentação falhou, mostrar warning vermelho — não esconder o problema.
- Se uma questão tem score baixo, ainda gera parecer (com score baixo); não some do output.
- Se uma fonte não foi baixada, mostrar isso explicitamente em vez de fingir que tem fundamentação.

---

## Histórico de revisões

- **2026-04-24** — Decisões iniciais (1, 2, 6, fontes A1-A5, MVP).
- **2026-04-27 (manhã)** — Decisões 3, 4 a partir de feedback do `anulacoes (1).docx`.
- **2026-04-27 (tarde)** — Decisões 5, 7, 8, 9 a partir de feedback do `anulacoes3.docx`. Decisão 7 é reforço explícito da regra do MVP que foi violada na Q85.
- **2026-04-27 (noite)** — Decisão 11 (atalho para questões já anuladas pela banca) após validação no `anulacoes_6.docx`, em que Q46 — anulada oficialmente pela FGV — gerou parecer correto mas desnecessário.
- **2026-04-27 (noite)** — Decisão 12 (score honesto + reconciliação prosa × anexo) após análise do `anulacoes_7.docx`, em que Q18 e Q32 saíram com score 8 e 10 sem nenhum anexo normativo, e Q25 anexou LC 178/2021 quando a Seção III citava LC 200/2023.
- **2026-04-28 (madrugada)** — Decisão 13 (validador anti-alucinação sobre edital) após verificação manual: Q25 do `anulacoes_7.docx` afirmou que o edital "limita-se a mencionar 'Lei de Responsabilidade Fiscal (Lei Complementar nº 101/2000)'" quando o edital nem cita LRF. Edital integral no contexto + validador de proximidade pós-prosa + cap em 5 + aviso vermelho no docx.
- **2026-04-28 (manhã)** — Revisão da Decisão 13 após `anulacoes_9.docx`: a abordagem "manter prosa intacta + sinalizar" deixou a invenção no texto do parecer ("o edital limita-se a prever Lei Complementar nº 101/2000 e suas alterações" ainda apareceu na Q25 mesmo com aviso). Mudança para fluxo regenerar → revalidar → excisar: reescrita via LLM como primeira tentativa e excisão cirúrgica como fallback robusto.
- **2026-04-28 (tarde)** — Decisão 14 (pipeline preventivo): correção pós-hoc deixava resíduo perceptível (sentenças cortadas com marcador). Refatoração para abordagem preventiva em duas etapas: extração ancorada do edital antes da redação, e a redação não recebe mais o edital integral. Validador anti-alucinação mantido como rede de segurança.
- **2026-04-28 (noite)** — Decisão 15 (temperatura mista por fase): Extração e Fundamentação em temp 0 (determinismo); Fase 5/6 em temp default (criatividade na avaliação). Calibração validada nos docx 16-19.
