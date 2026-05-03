from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from .models import DiagnosticoExecucao, Parecer, Prova, SubEixo


def gerar_documento_consolidado(
    pareceres: list[Parecer],
    prova: Prova,
    output_path: str,
    titulo_concurso: str = "",
    diagnostico: "DiagnosticoExecucao | None" = None,
    incluir_diagnostico: bool = True,
) -> str:
    """Gera o documento consolidado com pareceres + apêndice de scorecard.

    Quando `incluir_diagnostico=True` e `diagnostico` é fornecido, anexa um
    Apêndice provisório de Diagnóstico Técnico ao final, mostrando warnings,
    descartes silenciosos e durações por fase. Útil enquanto o pipeline
    estabiliza — controle pelo env var MOSTRAR_DIAGNOSTICO_TECNICO."""
    doc = Document()
    _escrever_capa(doc, prova, pareceres, titulo_concurso)
    doc.add_page_break()
    _escrever_sumario(doc, pareceres)
    doc.add_page_break()

    # Toda questão analisada gera parecer — a triagem é do advogado.
    for parecer in pareceres:
        _escrever_parecer_questao(doc, parecer)
        doc.add_page_break()

    _escrever_apendice_scorecard(doc, pareceres)

    if incluir_diagnostico and diagnostico is not None:
        doc.add_page_break()
        _escrever_apendice_diagnostico(doc, diagnostico, pareceres)

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(output_path)
    return output_path


def _escrever_apendice_diagnostico(
    doc: Document, diag: "DiagnosticoExecucao", pareceres: list[Parecer]
):
    """Apêndice provisório com diagnóstico de execução: descartes silenciosos,
    rejeições de guardrails, durações por fase. Para revisão técnica enquanto
    o pipeline estabiliza."""
    doc.add_heading("Apêndice — Diagnóstico técnico (provisório)", level=1)
    doc.add_paragraph(
        "Esta seção é provisória e existe para auditoria do pipeline durante a fase de "
        "estabilização. Mostra warnings, dados descartados pelos guardrails e durações "
        "de cada fase. Será removida quando o pipeline estiver maduro. Controle pela "
        "variável de ambiente MOSTRAR_DIAGNOSTICO_TECNICO."
    )

    # 1. Contexto da execução
    doc.add_heading("Contexto da execução", level=2)
    ctx = diag.contexto_global
    if ctx:
        for k in ("banca", "tipos_detectados", "blocos_gabarito",
                  "questoes_parseadas", "alvo_gabarito", "caracteres_caderno"):
            if k in ctx:
                p = doc.add_paragraph()
                p.add_run(f"{k}: ").bold = True
                p.add_run(str(ctx[k]))
    else:
        doc.add_paragraph("(Sem dados de contexto registrados.)")

    # 2. Contadores agregados
    doc.add_heading("Contadores", level=2)
    if diag.contadores:
        for nome, valor in sorted(diag.contadores.items()):
            p = doc.add_paragraph()
            p.add_run(f"{nome}: ").bold = True
            p.add_run(str(valor))
    else:
        doc.add_paragraph("(Nenhum contador agregado registrado.)")

    # 3. Eventos globais (sem questao específica)
    doc.add_heading("Eventos globais", level=2)
    eventos_globais = [e for e in diag.eventos if e.questao is None]
    if eventos_globais:
        _renderizar_tabela_eventos(doc, eventos_globais)
    else:
        doc.add_paragraph("(Sem eventos globais registrados.)")

    # 4. Eventos por questão
    doc.add_heading("Eventos por questão", level=2)
    questoes_com_eventos = sorted({e.questao for e in diag.eventos if e.questao is not None})
    if not questoes_com_eventos:
        doc.add_paragraph("(Sem eventos por questão registrados.)")
    else:
        for num in questoes_com_eventos:
            doc.add_heading(f"Questão {num}", level=3)
            eventos_q = [e for e in diag.eventos if e.questao == num]
            _renderizar_tabela_eventos(doc, eventos_q)

    # 5. Durações por fase
    doc.add_heading("Durações por fase (segundos)", level=2)
    if not diag.duracoes_por_fase:
        doc.add_paragraph("(Sem dados de duração registrados.)")
    else:
        # Globais (questao=None)
        globais = {fase: dur for (q, fase), dur in diag.duracoes_por_fase.items() if q is None}
        if globais:
            doc.add_paragraph("Fases globais:", style="Intense Quote")
            tab = doc.add_table(rows=1, cols=2)
            tab.style = "Light Grid Accent 1"
            tab.rows[0].cells[0].text = "Fase"
            tab.rows[0].cells[1].text = "Tempo (s)"
            for run in tab.rows[0].cells[0].paragraphs[0].runs:
                run.bold = True
            for run in tab.rows[0].cells[1].paragraphs[0].runs:
                run.bold = True
            for fase, dur in sorted(globais.items()):
                row = tab.add_row().cells
                row[0].text = fase
                row[1].text = f"{dur:.1f}"

        # Por questão
        nums = sorted({q for (q, fase) in diag.duracoes_por_fase.keys() if q is not None})
        if nums:
            doc.add_paragraph("Fases por questão:", style="Intense Quote")
            fases_unicas = sorted({fase for (q, fase) in diag.duracoes_por_fase.keys() if q is not None})
            tab = doc.add_table(rows=1, cols=1 + len(fases_unicas) + 1)
            tab.style = "Light Grid Accent 1"
            hdr = tab.rows[0].cells
            hdr[0].text = "Q"
            for i, fase in enumerate(fases_unicas, 1):
                hdr[i].text = fase
            hdr[-1].text = "Total (s)"
            for c in hdr:
                for run in c.paragraphs[0].runs:
                    run.bold = True
            for num in nums:
                row = tab.add_row().cells
                row[0].text = str(num)
                total = 0.0
                for i, fase in enumerate(fases_unicas, 1):
                    dur = diag.duracoes_por_fase.get((num, fase))
                    row[i].text = f"{dur:.1f}" if dur is not None else "—"
                    if dur is not None:
                        total += dur
                row[-1].text = f"{total:.1f}"


def _renderizar_tabela_eventos(doc: Document, eventos):
    if not eventos:
        return
    tab = doc.add_table(rows=1, cols=3)
    tab.style = "Light Grid Accent 1"
    hdr = tab.rows[0].cells
    hdr[0].text = "Severidade"
    hdr[1].text = "Fase"
    hdr[2].text = "Mensagem"
    for c in hdr:
        for run in c.paragraphs[0].runs:
            run.bold = True
    cores = {
        "info": RGBColor(0x66, 0x66, 0x66),
        "warning": RGBColor(0xC0, 0x80, 0x00),
        "error": RGBColor(0xC0, 0x39, 0x2B),
    }
    for e in eventos:
        row = tab.add_row().cells
        row[0].text = e.severidade.upper()
        row[1].text = e.fase
        row[2].text = e.mensagem
        for run in row[0].paragraphs[0].runs:
            run.font.color.rgb = cores.get(e.severidade, RGBColor(0, 0, 0))
            run.bold = True


def _escrever_capa(doc: Document, prova: Prova, pareceres: list[Parecer], titulo: str):
    h = doc.add_heading("ANÁLISE DE ANULAÇÃO DE QUESTÕES", level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph()

    def kv(rotulo, valor):
        p = doc.add_paragraph()
        p.add_run(f"{rotulo}: ").bold = True
        p.add_run(str(valor))

    kv("Concurso", titulo or prova.concurso)
    kv("Banca examinadora", prova.banca_detectada)
    kv("Tipos de prova identificados", ", ".join(prova.tipos))
    kv("Data da análise", datetime.now().strftime("%d/%m/%Y"))
    kv("Questões analisadas", len(pareceres))
    anulaveis = sum(1 for p in pareceres if p.tem_tese_principal)
    kv("Questões anuláveis identificadas", anulaveis)


def _escrever_sumario(doc: Document, pareceres: list[Parecer]):
    doc.add_heading("SUMÁRIO", level=1)
    doc.add_paragraph("Questões analisadas (todas com parecer; cabe ao advogado decidir o que recorrer):", style="Intense Quote")
    for p in sorted(pareceres, key=lambda x: x.questao.numero):
        tipo = f" — {p.questao.tipo_prova}" if p.questao.tipo_prova and p.questao.tipo_prova != "ÚNICO" else ""
        score = p.score_tese_principal
        doc.add_paragraph(
            f"Questão {p.questao.numero}{tipo} — score {score}",
            style="List Bullet",
        )


def _escrever_parecer_questao(doc: Document, parecer: Parecer):
    q = parecer.questao
    tipo_str = f" — {q.tipo_prova}" if q.tipo_prova and q.tipo_prova != "ÚNICO" else ""
    doc.add_heading(f"QUESTÃO {q.numero}{tipo_str}", level=1)

    tese_principal = next((t for t in parecer.teses if t.tipo == "principal"), None)

    # I. Resumo executivo
    doc.add_heading("I. Resumo executivo", level=2)
    algum_score = any(s.valor >= 1 for s in parecer.scores)
    questao_anulada = q.gabarito_oficial == "*"
    if questao_anulada:
        resumo = (
            "Questão oficialmente anulada pela banca examinadora — "
            "vício reconhecido pela própria organizadora; recurso desnecessário."
        )
    elif tese_principal and algum_score:
        resumo = tese_principal.descricao
    elif algum_score:
        resumo = "Análise realizada; vícios menores registrados no scorecard, sem tese principal estruturada."
    else:
        resumo = (
            "Análise realizada; nenhum vício material identificado em nenhum dos sub-eixos. "
            "Questão sem viabilidade de recurso pelo exame automático."
        )
    p = doc.add_paragraph(resumo)
    if q.gabarito_oficial == "*":
        gab = "ANULADA pela banca"
    elif not q.gabarito_oficial:
        gab = "[NÃO IDENTIFICADO NO GABARITO]"
    else:
        gab = q.gabarito_oficial
    p.add_run(f" Gabarito oficial: {gab}. ").bold = True

    # II. Questão reproduzida (texto, sem print)
    doc.add_heading("II. Questão reproduzida", level=2)
    if q.enunciado:
        doc.add_paragraph(q.enunciado)
    for alt in q.alternativas:
        doc.add_paragraph(f"({alt.letra}) {alt.texto}", style="List Bullet")

    # III. Análise técnica — prosa argumentativa
    doc.add_heading("III. Análise técnica", level=2)

    # Aviso sobre validação anti-alucinação — duas formas:
    # (a) Se há alucinação RESIDUAL na prosa (correção não deu conta): aviso vermelho de
    #     atenção, score já foi rebaixado pelo pipeline.
    # (b) Se houve alucinação inicial mas a correção limpou (revalidação OK): nota cinza
    #     leve apenas para auditoria, sem alarme.
    if parecer.avisos_validacao and not parecer.alucinacao_resolvida:
        # Caso (a) — resíduo na prosa final
        p = doc.add_paragraph()
        r = p.add_run("⚠ ATENÇÃO — premissa fática a verificar manualmente:")
        r.bold = True
        r.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
        for aviso in parecer.avisos_validacao:
            ap = doc.add_paragraph()
            ar = ap.add_run(f"• {aviso}")
            ar.italic = True
            ar.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
        sub = doc.add_paragraph()
        sr = sub.add_run(
            "A análise abaixo contém afirmação sobre o edital que o pipeline não conseguiu "
            "confirmar literalmente, mesmo após tentativa de correção automática. O argumento "
            "técnico pode ainda ser válido, mas a premissa fática precisa ser revisada antes de "
            "usar este parecer em recurso. Score consolidado rebaixado para refletir a incerteza."
        )
        sr.italic = True
        sr.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
    elif parecer.avisos_validacao and parecer.alucinacao_resolvida:
        # Caso (b) — corrigida automaticamente; nota leve de auditoria
        nota = doc.add_paragraph()
        nr = nota.add_run(
            "ℹ Nota de auditoria: a primeira passada do motor produziu afirmações sobre o edital "
            "sem confirmação literal; o validador detectou e a correção automática (reescrita/excisão) "
            "eliminou as passagens inverificáveis. A análise abaixo é a versão revalidada e está "
            "sustentada apenas por trechos do edital efetivamente extraídos."
        )
        nr.italic = True
        nr.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
        nr.font.size = Pt(9)

    if parecer.subsecoes_vicios and len([s for s in parecer.subsecoes_vicios if s.titulo]) >= 2:
        # Renderização multi-vício: cada subseção vira um sub-tópico com heading próprio.
        # A primeira subseção ainda pode ter um parágrafo de abertura (concatenado na prosa)
        # — esse caso é tratado pelo split entre headings.
        _renderizar_subsecoes_vicios(doc, parecer)
    elif parecer.analise_tecnica_prosa:
        # Single (1 vício) ou subseção sem heading — prosa direta como antes
        _renderizar_prosa_argumentativa(doc, parecer.analise_tecnica_prosa)
    else:
        p = doc.add_paragraph()
        r = p.add_run(
            "⚠ Análise técnica fundamentada não foi produzida (norma necessária não foi baixada "
            "ou o motor falhou ao gerar a redação). Os scores do scorecard sinalizam o vício; "
            "verificação manual é necessária antes do recurso."
        )
        r.italic = True
        r.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)

    # IV. Tese principal
    doc.add_heading("IV. Tese principal de anulação", level=2)
    if tese_principal:
        doc.add_paragraph(tese_principal.descricao)
        p = doc.add_paragraph()
        p.add_run(f"Score consolidado da tese: {tese_principal.score_final}").bold = True
        if tese_principal.fontes:
            p.add_run(f" (sustentado por fonte tier {tese_principal.fonte_teto.value})")
    else:
        doc.add_paragraph("Tese principal não identificada para esta questão.")

    # V. Conclusão
    doc.add_heading("V. Conclusão", level=2)
    tem_fundamentacao = bool(parecer.analise_tecnica_prosa)
    algum_score_relevante = any(s.valor >= 5 for s in parecer.scores)
    if questao_anulada:
        doc.add_paragraph(
            f"A Questão {q.numero} foi oficialmente anulada pela banca examinadora. "
            "Recurso administrativo ou ação judicial é desnecessário — o vício já foi reconhecido "
            "pela organizadora. Registrada para documentação e calibração."
        )
    elif tem_fundamentacao:
        doc.add_paragraph(
            f"A Questão {q.numero} apresenta vício apto à anulação conforme fundamentação acima. "
            "Os dispositivos normativos citados são verificáveis nos endereços oficiais indicados."
        )
    elif algum_score_relevante:
        doc.add_paragraph(
            f"A Questão {q.numero} apresenta vício identificado pelo scorecard, mas a fundamentação "
            "normativa específica não foi construída automaticamente — o vício pode depender de "
            "literatura técnica ou de norma não baixada. Verificação manual é necessária antes "
            "do recurso."
        )
    else:
        doc.add_paragraph(
            f"A Questão {q.numero} foi analisada e não apresentou vício relevante em nenhum dos "
            "sub-eixos avaliados. Recurso de anulação não é viável com base no exame automático."
        )

    # VI. Anexos — apenas fontes que sustentam a tese principal (que aparecem na Seção III).
    # Fontes esqueleto de teses acessórias NÃO entram aqui — elas foram baixadas durante
    # a análise mas não foram validadas como sustentação do argumento exposto.
    doc.add_heading("VI. Anexos referentes à questão", level=2)
    fontes_unicas: dict[str, "Fonte"] = {}
    if tese_principal:
        for fonte in tese_principal.fontes:
            if fonte.url:
                fontes_unicas.setdefault(fonte.url, fonte)
    if not fontes_unicas:
        if parecer.analise_tecnica_prosa:
            p = doc.add_paragraph()
            r = p.add_run(
                "⚠ Nenhuma fonte verificável foi confirmada como anexo desta análise. "
                "A Seção III pode mencionar normas que não foram baixadas pelo pipeline; "
                "verifique manualmente cada citação antes de protocolar o recurso."
            )
            r.italic = True
            r.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
        else:
            doc.add_paragraph("(Nenhum anexo normativo associado a esta questão.)")
    else:
        for i, fonte in enumerate(fontes_unicas.values(), 1):
            doc.add_paragraph(f"{i}. {fonte.descricao} — {fonte.url}", style="List Number")

    # Scorecard da questão (mini-tabela embutida no parecer)
    doc.add_heading("Anexo — Scorecard da questão", level=3)
    tabela = doc.add_table(rows=1, cols=3)
    tabela.style = "Light Grid Accent 1"
    hdr = tabela.rows[0].cells
    hdr[0].text = "Sub-eixo"
    hdr[1].text = "Score"
    hdr[2].text = "Justificativa (resumo)"
    for score in parecer.scores:
        row = tabela.add_row().cells
        row[0].text = score.sub_eixo.value
        row[1].text = str(score.valor)
        row[2].text = (score.justificativa[:150] + "...") if len(score.justificativa) > 150 else score.justificativa


def _renderizar_subsecoes_vicios(doc: Document, parecer: Parecer):
    """Renderiza a Seção III com sub-tópicos por vício. Estrutura:
    - Primeira subseção (sem heading) é a abertura (caso o LLM tenha enviado)
    - Cada SubsecaoVicio com título vira um Heading 3 + prosa argumentativa
    - Conclusão final fica embutida na última subseção (na prosa concatenada do LLM)
    """
    # Reconstruir abertura/conclusão a partir de analise_tecnica_prosa concatenada:
    # tudo que está ANTES do primeiro título de subseção é abertura, tudo DEPOIS
    # do último parágrafo da última subseção é conclusão. Como a concatenação foi feita
    # em ordem (abertura → subseções → conclusão), basta usar parecer.subsecoes_vicios.
    prosa_completa = parecer.analise_tecnica_prosa or ""
    titulos = [s.titulo for s in parecer.subsecoes_vicios if s.titulo]

    # Abertura: parte da prosa antes do primeiro título de subseção
    abertura = prosa_completa
    primeiro_titulo = titulos[0] if titulos else ""
    if primeiro_titulo and primeiro_titulo in prosa_completa:
        abertura = prosa_completa.split(primeiro_titulo, 1)[0].strip()
    if abertura:
        _renderizar_prosa_argumentativa(doc, abertura)

    # Subseções
    for s in parecer.subsecoes_vicios:
        if not s.prosa.strip():
            continue
        if s.titulo:
            doc.add_heading(s.titulo, level=3)
        _renderizar_prosa_argumentativa(doc, s.prosa)

    # Conclusão: parte da prosa após a última subseção
    if titulos:
        ultimo_titulo = titulos[-1]
        ultima_subsecao = next((s for s in parecer.subsecoes_vicios if s.titulo == ultimo_titulo), None)
        if ultima_subsecao and ultima_subsecao.prosa:
            ultima_prosa = ultima_subsecao.prosa.strip()
            if ultima_prosa in prosa_completa:
                depois = prosa_completa.split(ultima_prosa, 1)[1].strip()
                if depois:
                    doc.add_heading("Conclusão da análise técnica", level=3)
                    _renderizar_prosa_argumentativa(doc, depois)


def _limpar_artefatos_markdown(prosa: str) -> str:
    """Remove artefatos de markdown que sobram quando o LLM gera prosa com formatação
    inline e o renderer não suporta:
    - Linhas que contêm SÓ '**' (bold sem texto), resultam em ** órfãos antes de uma seção.
    - Linhas que são headers redundantes em bold ('**Conclusão**', '**Vício 1**') que
      duplicariam os Heading 3 já adicionados pelo renderer.
    - Inline ** dentro de parágrafos é PRESERVADO (apenas remove o marcador, mantém texto).
    """
    import re as _re
    if not prosa:
        return prosa
    linhas_limpas = []
    headers_redundantes = (
        "conclusão", "conclusao", "conclusão da análise técnica",
        "conclusao da analise tecnica", "vício", "vicio",
    )
    for linha in prosa.split("\n"):
        s = linha.strip()
        # Linha vazia ou só com **
        if not s or _re.fullmatch(r"\*+\s*\*+", s):
            linhas_limpas.append("")
            continue
        # Linha que é só **Header** (header markdown que duplica heading)
        m = _re.fullmatch(r"\*\*([^*]+)\*\*\s*[:.]?\s*", s)
        if m:
            header_text = m.group(1).strip().lower()
            if any(h in header_text for h in headers_redundantes):
                # Suprime — heading já está no docx
                continue
            # Outros headers em bold (ex: subtítulos) — preserva como negrito inline
            linhas_limpas.append(s)
            continue
        # Inline: remove marcadores ** mantendo o texto
        s_limpo = _re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        linhas_limpas.append(s_limpo)
    return "\n".join(linhas_limpas)


def _renderizar_prosa_argumentativa(doc: Document, prosa: str):
    """Renderiza prosa argumentativa em parágrafos, tratando blockquote ('> texto')
    como citação destacada (estilo Intense Quote), mantendo parágrafos separados por
    linhas em branco. Suporta blockquote multi-linha consecutivo. Limpa artefatos
    de markdown (** órfãos, headers em bold redundantes que duplicariam os Heading do
    docx)."""
    prosa = _limpar_artefatos_markdown(prosa)
    linhas = prosa.split("\n")
    buffer_paragrafo: list[str] = []
    buffer_quote: list[str] = []

    def flush_paragrafo():
        if buffer_paragrafo:
            texto = " ".join(l.strip() for l in buffer_paragrafo).strip()
            if texto:
                doc.add_paragraph(texto)
            buffer_paragrafo.clear()

    def flush_quote():
        if buffer_quote:
            # Junta linhas do mesmo blockquote num único parágrafo destacado
            texto = " ".join(l.strip() for l in buffer_quote).strip()
            if texto:
                quote = doc.add_paragraph(style="Intense Quote")
                r = quote.add_run(texto)
                r.italic = True
            buffer_quote.clear()

    for linha in linhas:
        s = linha.rstrip()
        if not s.strip():
            # Linha em branco fecha o parágrafo/quote em construção
            flush_paragrafo()
            flush_quote()
            continue
        if s.lstrip().startswith(">"):
            # Linha de blockquote
            flush_paragrafo()
            buffer_quote.append(s.lstrip().lstrip(">").lstrip())
        else:
            flush_quote()
            buffer_paragrafo.append(s)

    flush_paragrafo()
    flush_quote()


def _escrever_apendice_scorecard(doc: Document, pareceres: list[Parecer]):
    doc.add_heading("Apêndice — Scorecard completo", level=1)
    doc.add_paragraph(
        "Scorecard consolidado de todas as questões analisadas. Cada linha mostra os "
        "scores por sub-eixo de vício (0 a 10) e o score consolidado da tese principal. "
        "O score é referência de força do argumento; cabe ao advogado decidir o que recorrer."
    )

    if not pareceres:
        return

    headers = [
        "Q",
        "Tipo",
        "Gabarito",
        "Fora literal",
        "Gap granul.",
        "Amb. comando",
        "Amb. termos",
        "Amb. critérios",
        "Amb. sintática",
        "Múlt. corretas",
        "Gabar. incorr.",
        "Erro factual",
        "Score tese",
    ]
    tabela = doc.add_table(rows=1, cols=len(headers))
    tabela.style = "Light Grid Accent 1"
    hdr_cells = tabela.rows[0].cells
    for i, h in enumerate(headers):
        hdr_cells[i].text = h
        for run in hdr_cells[i].paragraphs[0].runs:
            run.bold = True

    sub_eixo_ordem = [
        SubEixo.FORA_LITERAL,
        SubEixo.GAP_GRANULARIDADE,
        SubEixo.AMBIG_COMANDO,
        SubEixo.AMBIG_TERMOS_TECNICOS,
        SubEixo.AMBIG_CRITERIOS_IMPLICITOS,
        SubEixo.AMBIG_SINTATICA,
        SubEixo.MULTIPLAS_CORRETAS,
        SubEixo.GABARITO_INCORRETO,
        SubEixo.ERRO_FACTUAL,
    ]

    for p in sorted(pareceres, key=lambda x: x.questao.numero):
        q = p.questao
        scores_dict = {s.sub_eixo: s.valor for s in p.scores}
        row = tabela.add_row().cells
        row[0].text = str(q.numero)
        row[1].text = q.tipo_prova or ""
        row[2].text = q.gabarito_oficial or "—"
        for i, se in enumerate(sub_eixo_ordem, start=3):
            v = scores_dict.get(se, 0)
            row[i].text = str(v)
        row[12].text = str(p.score_tese_principal)


