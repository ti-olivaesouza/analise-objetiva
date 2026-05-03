# Analisador de Anulação de Questões — MVP v0.1

Aplicação CLI que analisa questões de concurso público brasileiro e identifica vícios aptos a fundamentar recurso administrativo ou ação judicial de anulação.

Implementa o pipeline descrito no manual `~/.claude/skills/analise-de-questao/SKILL.md`.

---

## O que o sistema faz

1. Recebe três PDFs: **caderno de prova**, **gabarito oficial** e **edital** do concurso.
2. Parseia as questões, identifica tipo de prova e mapeia gabarito.
3. Para cada questão escolhida:
   - Análise principal por eixos e sub-eixos de vício (via Claude API).
   - Passada adversária em chamada separada.
   - Busca de fontes necessárias no Planalto (fetch real, nunca de memória).
   - Consolidação de scores com teto por tier de fonte.
   - Geração de recorte visual da questão.
4. Produz três artefatos:
   - `anulacoes.docx` — documento consolidado com pareceres por questão.
   - `scorecard.xlsx` — planilha de scores auditável.
   - `output/recortes/` — PNGs das questões.

---

## Pré-requisitos

- Windows 10 ou superior (também funciona em Linux/macOS).
- **Python 3.10 ou superior** ([download](https://www.python.org/downloads/)).
- Chave de API da Anthropic ([console.anthropic.com](https://console.anthropic.com/)).

---

## Instalação (passo a passo — Windows)

Abra o **PowerShell** na pasta `analisador-questoes`.

### 1. Criar ambiente virtual isolado

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Se aparecer erro de execução de scripts, execute uma vez:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 2. Instalar dependências

```powershell
pip install -r requirements.txt
```

### 3. Configurar API key

Copie `.env.example` para `.env`:

```powershell
Copy-Item .env.example .env
```

Edite o `.env` (bloco de notas): substitua `sk-ant-xxxxxxxxxxxxxxxxxxxxx` pela sua chave real.

---

## Uso

Duas formas de operar: **aplicação web** (recomendada para a equipe jurídica) ou **linha de comando** (para automação).

### Opção A — Aplicação web (Streamlit)

Com o ambiente virtual ativo, execute:

```powershell
streamlit run app.py
```

O navegador abre automaticamente em `http://localhost:8501`. A interface oferece:

1. **Barra lateral**: configuração da chave Anthropic e escolha do modelo.
2. **Área principal**:
   - Upload dos três PDFs (caderno, gabarito, edital).
   - Campo de questões a analisar (opcional; vazio = todas).
   - Campo de título do concurso (para a capa do documento).
   - Botão **Analisar**.
3. **Durante a análise**: progresso fase a fase com status visual.
4. **Ao final**: abas com
   - **Downloads** do DOCX consolidado e XLSX de scorecard.
   - **Pareceres** expandíveis por questão, incluindo o recorte visual.
   - **Scorecard** interativo em tabela filtrável.
   - **Log** completo da execução e problemas detectados pelos guardrails.

Para interromper o servidor: `Ctrl+C` no terminal.

### Opção B — Linha de comando

Com o ambiente virtual ativo:

```powershell
python -m analisador.main `
    --caderno "caminho\para\b5501.pdf" `
    --gabarito "caminho\para\Gabarito Bloco 5.pdf" `
    --edital "caminho\para\cpnu2_anexo_blocotematico5.pdf" `
    --questoes "31,46,85" `
    --titulo "CNU 2 - Bloco 5 Administração"
```

### Parâmetros

| Parâmetro | Obrigatório | Descrição |
|---|---|---|
| `--caderno` | sim | PDF do caderno de prova |
| `--gabarito` | sim | PDF do gabarito oficial |
| `--edital` | sim | PDF do edital (com Anexo V) |
| `--questoes` | não | Números separados por vírgula. Vazio = todas |
| `--output` | não | Pasta de saída (padrão: `./output`) |
| `--titulo` | não | Título do concurso para a capa |

---

## Saídas

Na pasta `output/`:

- **`anulacoes.docx`** — documento consolidado. Para cada questão com tese principal (score ≥ 5):
  - Título `QUESTÃO N — TIPO X`
  - Recorte visual da questão (PNG)
  - I. Resumo executivo (com gabarito oficial inline)
  - II. Questão reproduzida
  - III. Análise técnica com quotes literais das normas
  - IV. Tese principal
  - V. Conclusão
  - VI. Anexos
  - Scorecard da questão
- **`scorecard.xlsx`** — linha por questão com scores de todos os sub-eixos.
- **`output/recortes/`** — PNGs dos recortes usados nos pareceres.
- **`cache/`** — HTMLs das normas baixadas do Planalto (reuso em análises subsequentes).

---

## Princípios (do manual)

O sistema opera sob cinco princípios invioláveis:

1. **Verificabilidade** — só fonte pública online é aceita como sustentação principal.
2. **Enumeração honesta** — todo vício é registrado, mesmo fraco.
3. **Separação raciocinar/fundamentar** — LLM nunca cita de memória; sempre fetcha.
4. **Argumento minimamente viável** — uma tese forte prevalece sobre várias fracas.
5. **Humano decide, sistema analisa** — sistema não recomenda via processual.

---

## Escopo do MVP v0.1

### Implementado

- Ingestão de PDFs digitais com pdfplumber
- Detecção automática de banca (FGV, Cebraspe, FCC, VUNESP, IBFC)
- Detecção de tipos de prova e matching de gabarito
- Bounding box das questões para recorte visual
- Análise principal + passada adversária via Claude API com prompt caching
- Fetch de leis e decretos federais no Planalto
- Classificação de fontes em tiers A1-A5 com teto de score
- Geração de recorte visual em PNG via PyMuPDF
- Documento consolidado DOCX com capa, sumário, pareceres, apêndices
- Scorecard XLSX auditável

### Não implementado (v0.2+)

- OCR fallback para PDFs escaneados (código presente, dependência Tesseract não instalada por padrão)
- Vision para questões com imagens/gráficos/fórmulas
- Cross-check automático entre tipos de prova
- Base de conhecimento histórica (banco de anuladas por banca)
- Jurisprudência (STF/STJ/TCU)
- Destaques programáticos nos PDFs anexos
- Interface web

---

## Custo operacional estimado

Com prompt caching ativo e modelo Sonnet 4.5:

- Prova de 90-120 questões: **US$ 3 a US$ 8**
- Com Batch API (se aplicável): **US$ 1,50 a US$ 4**

Tempo: ~15 min por prova com paralelização (a v0.1 roda sequencial por padrão).

---

## Estrutura de diretórios

```
analisador-questoes/
├── README.md
├── requirements.txt
├── .env.example
├── .gitignore
├── analisador/
│   ├── __init__.py
│   ├── main.py           # CLI
│   ├── models.py         # dataclasses
│   ├── prompts.py        # system prompt + prompts por fase
│   ├── pdf_tools.py      # parsing PDF + bounding boxes + recorte
│   ├── fetch.py          # busca no Planalto + cache
│   ├── claude_client.py  # wrapper API Claude
│   ├── scoring.py        # lógica de scores e tetos
│   ├── validators.py     # guardrails
│   ├── output.py         # geração DOCX + XLSX
│   └── pipeline.py       # orquestrador das 15 fases
├── cache/                # normas baixadas (reuso)
└── output/               # documentos gerados
```

---

## Próximos passos sugeridos

1. Testar o MVP na Q31 do CNU 2 Bloco 5 (caso já calibrado na conversa de desenvolvimento).
2. Validar que o fetch recupera a Lei 11.357/2006 e o Decreto 7.133/2010 corretamente.
3. Confirmar que a detecção de tipo TIPO 1 BRANCA funciona.
4. Iterar no prompt caso a qualidade da tese gerada pela API diverja do esperado.
5. Expandir para buscar jurisprudência (STF/STJ) quando necessário.

## Como reportar erros

Cada erro detectado pela equipe jurídica na revisão deve ser registrado com:

- Número da questão
- Prova analisada
- O que o sistema decidiu
- O que seria o correto
- Artefatos de output (DOCX, XLSX, log)

Erros viram casos de teste na suíte de calibração e ajustes no prompt ou nos guardrails.
