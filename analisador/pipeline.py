"""
Orquestrador do pipeline de análise — 15 fases agrupadas em Preparação, Análise e Produção.

A primeira versão do MVP implementa fluxo funcional end-to-end para uma ou várias questões
de uma mesma prova, com fetch real de normas e geração de parecer.

Limitações conhecidas (a endereçar em versões futuras):
- OCR fallback e vision em questões com imagens não estão plugados
- Cross-check entre tipos de prova ainda não implementado
- Base de conhecimento histórica (anuladas por banca) ainda não populada
"""
from pathlib import Path
from typing import Optional

import time
from . import pdf_tools, fetch, prompts
from .claude_client import ClaudeClient
from .models import (
    Alternativa,
    BoundingBox,
    DiagnosticoExecucao,
    Edital,
    Fonte,
    FormatoQuestao,
    Parecer,
    Prova,
    Questao,
    Score,
    SubEixo,
    SubsecaoVicio,
    Tese,
    Tier,
    TIER_CEILING,
)
from .scoring import aplicar_teto_tese


class Pipeline:
    def __init__(
        self,
        caderno_path: str,
        gabarito_path: str,
        edital_path: str,
        claude: Optional[ClaudeClient] = None,
        output_dir: str = "./output",
    ):
        self.caderno_path = caderno_path
        self.gabarito_path = gabarito_path
        self.edital_path = edital_path
        self.claude = claude or ClaudeClient()
        self.output_dir = output_dir
        Path(output_dir).mkdir(parents=True, exist_ok=True)

        self.prova: Optional[Prova] = None
        self.edital: Optional[Edital] = None
        self.gabarito_map: dict[str, dict[int, str]] = {}
        self.diagnostico = DiagnosticoExecucao()

    # ------------------------- GRUPO A — PREPARAÇÃO -------------------------

    def fase_1_ingestao(self):
        t0 = time.monotonic()
        print("[Fase 1] Ingestão de documentos")
        texto_caderno = pdf_tools.extrair_texto(self.caderno_path)
        banca = pdf_tools.detectar_banca(texto_caderno)
        print(f"  banca detectada: {banca}")
        self.diagnostico.contexto_global["banca"] = banca
        self.diagnostico.contexto_global["caracteres_caderno"] = len(texto_caderno)
        if banca == "DESCONHECIDA":
            self.diagnostico.warning(
                "Fase 1",
                "Banca não detectada — análise pode ficar genérica. "
                "Cabeçalho do caderno não bate com nenhum padrão conhecido (FGV, Cebraspe, FCC, VUNESP, IBFC).",
            )
        self.diagnostico.registrar_duracao("Fase 1 (ingestão)", time.monotonic() - t0)
        return texto_caderno, banca

    def fase_2_parsing_tipo(self, texto_caderno: str, banca: str, numeros_alvo: Optional[list[int]] = None):
        t0 = time.monotonic()
        print("[Fase 2] Parsing de questões e identificação de tipo")
        tipos = pdf_tools.detectar_tipos_prova(texto_caderno)
        print(f"  tipos detectados: {tipos}")
        self.diagnostico.contexto_global["tipos_detectados"] = tipos

        self.gabarito_map = pdf_tools.extrair_gabarito_por_tipo(
            self.gabarito_path, claude_client=self.claude
        )
        print(f"  blocos de gabarito detectados: {list(self.gabarito_map.keys())}")
        self.diagnostico.contexto_global["blocos_gabarito"] = list(self.gabarito_map.keys())

        # Resumo do gabarito por tipo (incl. anuladas)
        for tipo_nome, mapa in self.gabarito_map.items():
            anuladas = [n for n, l in mapa.items() if l == "*"]
            validas = [n for n, l in mapa.items() if l != "*"]
            self.diagnostico.info(
                "Fase 2",
                f"Gabarito {tipo_nome}: {len(validas)} questões com letra + {len(anuladas)} anuladas (números: {anuladas[:10]}{'...' if len(anuladas)>10 else ''})",
            )

        tipo_ativo = tipos[0] if tipos else "ÚNICO"
        gabarito_tipo = self.gabarito_map.get(tipo_ativo, {})
        if not gabarito_tipo:
            for k, v in self.gabarito_map.items():
                if v:
                    gabarito_tipo = v
                    tipo_ativo = k
                    self.diagnostico.warning(
                        "Fase 2",
                        f"Tipo {tipos[0] if tipos else 'ÚNICO'} não bateu com chaves do gabarito ({list(self.gabarito_map.keys())}); usando fallback {k}",
                    )
                    break

        questoes = self._extrair_questoes(texto_caderno, gabarito_tipo, tipo_ativo, numeros_alvo)
        print(f"  questões parseadas: {len(questoes)} (alvo: {len(gabarito_tipo)})")
        self.diagnostico.contexto_global["questoes_parseadas"] = len(questoes)
        self.diagnostico.contexto_global["alvo_gabarito"] = len(gabarito_tipo)

        # Reportar questões pedidas que não foram parseadas
        if numeros_alvo:
            extraidas = {q.numero for q in questoes}
            faltando = sorted(set(numeros_alvo) - extraidas)
            if faltando:
                self.diagnostico.error(
                    "Fase 2",
                    f"Questões pedidas que NÃO foram parseadas do caderno: {faltando}. "
                    f"Possíveis causas: número fora do gabarito, padrão de marcador não bate, questão anulada removida do gabarito.",
                )

        if numeros_alvo is None and len(questoes) != len(gabarito_tipo):
            print(
                f"  ⚠ guardrail: divergência entre parsed ({len(questoes)}) e gabarito ({len(gabarito_tipo)})"
            )
            self.diagnostico.warning(
                "Fase 2",
                f"Divergência: {len(questoes)} questões parseadas vs {len(gabarito_tipo)} no gabarito",
            )

        numeros = [q.numero for q in questoes]
        boxes = pdf_tools.localizar_bounding_boxes_questoes(self.caderno_path, numeros)
        for q in questoes:
            q.bounding_box = boxes.get(q.numero)

        self.prova = Prova(
            questoes=questoes,
            tipos=tipos,
            banca_detectada=banca,
            concurso="",
            pdf_path=self.caderno_path,
            gabarito_path=self.gabarito_path,
        )
        return self.prova

    def fase_3_indexacao_edital(self):
        print("[Fase 3] Indexação do edital")
        texto = pdf_tools.extrair_texto(self.edital_path)
        self.edital = Edital(texto_completo=texto)
        return self.edital

    # ------------------------- GRUPO B — ANÁLISE -------------------------

    def analisar_questao(self, questao: Questao) -> Parecer:
        print(f"\n=== Analisando Questão {questao.numero} ({questao.tipo_prova}) ===")

        # Atalho: questão já anulada pela banca não precisa de análise.
        # A banca reconheceu o vício e cancelou — recurso é desnecessário (ou já foi acolhido
        # implicitamente). Geramos parecer enxuto e pulamos Fases 5-13 (economia ~2 min).
        if questao.gabarito_oficial == "*":
            print(f"  [atalho] Questão {questao.numero} já anulada pela banca — pulando análise.")
            self.diagnostico.info(
                "Atalho",
                "Questão já anulada pela banca; análise dispensada (banca reconheceu o vício)",
                questao.numero,
            )
            return self._parecer_questao_anulada(questao)

        dados_acumulados = {"questao": questao}

        t = time.monotonic()
        analise_principal = self._fase_5_analise_principal(questao)
        self.diagnostico.registrar_duracao("Fase 5 (análise principal)", time.monotonic() - t, questao.numero)
        dados_acumulados["analise_principal"] = analise_principal

        t = time.monotonic()
        adversario = self._fase_6_passada_adversaria(questao, analise_principal)
        self.diagnostico.registrar_duracao("Fase 6 (adversária)", time.monotonic() - t, questao.numero)
        dados_acumulados["adversario"] = adversario

        scores_consolidados = self._consolidar_scores_do_llm(analise_principal, adversario, num_questao=questao.numero)

        claims = self._coletar_claims(analise_principal, adversario)
        t = time.monotonic()
        mapa_fontes = self._fase_7_mapa_fontes(claims)
        self.diagnostico.registrar_duracao("Fase 7 (mapa de fontes)", time.monotonic() - t, questao.numero)
        dados_acumulados["mapa_fontes"] = mapa_fontes

        t = time.monotonic()
        normas_fetchadas = self._fase_9_fetch(mapa_fontes, num_questao=questao.numero)
        self.diagnostico.registrar_duracao("Fase 9 (fetch)", time.monotonic() - t, questao.numero)
        dados_acumulados["normas_fetchadas"] = normas_fetchadas

        teses = self._fase_12_scoring_com_teto(
            analise_principal, adversario, normas_fetchadas
        )

        # Se a fase 12 não produziu nenhuma tese (faltam normas), criar uma tese
        # principal mínima a partir da descrição da tese candidata mais forte da fase 5.
        # Toda questão deve gerar parecer; o advogado decide se vale recorrer.
        if not teses:
            teses = self._criar_tese_minima_sem_fontes(analise_principal, adversario)
            self.diagnostico.warning(
                "Fase 12",
                "Nenhuma tese com fonte gerada — criando tese mínima a partir da Fase 5/6",
                questao.numero,
            )

        # Fase de Extração Ancorada do Edital — etapa preventiva contra alucinação.
        # Antes de redigir a prosa, pedimos ao LLM para COPIAR VERBATIM os trechos
        # do edital relevantes para a tese. A fundamentação seguinte usa SÓ esses
        # trechos como fonte para falar do edital.
        tese_principal_pre = next((t for t in teses if t.tipo == "principal"), teses[0] if teses else None)
        tese_desc = tese_principal_pre.descricao if tese_principal_pre else ""
        t = time.monotonic()
        extracao = self._fase_extracao_edital(questao, tese_desc)
        self.diagnostico.registrar_duracao("Fase Extração (edital)", time.monotonic() - t, questao.numero)

        t = time.monotonic()
        prosa, subsecoes_vicios = self._fase_fundamentacao(
            questao, teses, normas_fetchadas, extracao_edital=extracao
        )
        self.diagnostico.registrar_duracao("Fase 13 (fundamentação)", time.monotonic() - t, questao.numero)

        parecer = Parecer(
            questao=questao,
            scores=scores_consolidados,
            teses=teses,
            findings=analise_principal.get("findings", []) if isinstance(analise_principal, dict) else [],
            recorte_visual_path=None,
            analise_tecnica_prosa=prosa,
            subsecoes_vicios=subsecoes_vicios,
            avisos_validacao=list(getattr(self, "_aviso_edital_para_questao", []) or []),
            alucinacao_resolvida=bool(getattr(self, "_alucinacao_resolvida_questao", False)),
        )
        return parecer

    def _reescrever_prosa_sem_alucinacao(
        self, prosa_anterior: str, problemas: list[str], q: Questao
    ) -> str:
        """Chama o LLM com a prosa anterior + lista de afirmações suspeitas + edital
        integral, pedindo reescrita que elimine as alucinações preservando o argumento
        técnico. Retorna a prosa reescrita ou string vazia se falhar."""
        if not self.edital or not self.edital.texto_completo:
            return ""
        prompt = prompts.PHASE_REESCRITA_SEM_ALUCINACAO.format(
            prosa_anterior=prosa_anterior,
            problemas="\n".join(f"- {p}" for p in problemas),
            edital_integral=self.edital.texto_completo,
        )
        try:
            resp = self.claude.chamar_json(
                prompt, edital_cacheado=self.edital.texto_completo
            )
        except Exception as e:
            self.diagnostico.warning(
                "Fase 13", f"reescrita falhou (erro do LLM): {e}", q.numero
            )
            return ""
        if not isinstance(resp, dict):
            return ""
        return (resp.get("analise_tecnica_prosa") or "").strip()

    def _parecer_questao_anulada(self, questao: Questao) -> Parecer:
        """Gera parecer enxuto para questão já anulada pela banca. Não chama LLM."""
        prosa = (
            "Esta questão foi **oficialmente anulada pela banca examinadora**. "
            "A banca reconheceu a existência de vício na elaboração ou no gabarito da questão e "
            "determinou seu cancelamento, com atribuição de pontuação a todos os candidatos.\n\n"
            "Diante do exposto, recurso administrativo ou ação judicial de anulação é "
            "desnecessário em relação a esta questão — o pleito já foi acolhido pela própria "
            "organizadora. Caso o candidato tenha apresentado recurso prévio, ele deve ter sido "
            "considerado prejudicado pela anulação geral. Esta questão fica registrada no parecer "
            "apenas para fins de documentação e calibração analítica."
        )
        tese = Tese(
            tipo="principal",
            descricao=(
                "Questão oficialmente anulada pela banca examinadora — "
                "vício reconhecido pela própria organizadora; recurso desnecessário."
            ),
            sub_eixos_sustentantes=[],
            fontes=[],
            score_declarado=0,
            score_final=0,
        )
        return Parecer(
            questao=questao,
            scores=[],
            teses=[tese],
            findings=[],
            recorte_visual_path=None,
            analise_tecnica_prosa=prosa,
        )

    def _criar_tese_minima_sem_fontes(self, analise: dict, adversario: dict) -> list[Tese]:
        """Quando a Fase 12 não produz teses (normas não baixadas), monta uma tese
        principal a partir da descrição da tese candidata da Fase 5/6 com maior score.
        Sem fontes, a tese sai com score_final = score_declarado (sem teto)."""
        tcs = list(analise.get("teses_candidatas", []))
        for tp in adversario.get("teses_perdidas", []):
            tcs.append(tp)
        if not tcs:
            return []
        # Escolher a com maior score declarado
        tcs_scored = [(_estimar_score_de_tese(analise, adversario, tc), tc) for tc in tcs]
        tcs_scored.sort(reverse=True, key=lambda x: x[0])
        score, tc = tcs_scored[0]
        sub_eixos = [SubEixo(_normalizar_nome_sub_eixo(s)) for s in tc.get("sub_eixos_sustentantes", []) if _e_sub_eixo_valido(s)]
        tese = Tese(
            tipo="principal",
            descricao=tc.get("descricao", "Tese identificada pelo scorecard."),
            sub_eixos_sustentantes=sub_eixos,
            fontes=[],
            score_declarado=score,
            score_final=score,
        )
        return [tese]

    def _fase_5_analise_principal(self, q: Questao) -> dict:
        print("  [Fase 5] Análise principal")
        alt_str = "\n".join(f"({a.letra}) {a.texto}" for a in q.alternativas)
        # Edital integral no contexto (com prompt caching para reusar entre questões).
        # Antes truncávamos em 8000 chars — fonte de alucinações: o LLM "completava" o
        # edital com o que esperava ver em prova daquela disciplina (p. ex. inventou
        # "Lei de Responsabilidade Fiscal" no Bloco 5 do CNU, sendo que o edital nem
        # menciona LRF). Edital de 100K chars cabe sobrando no contexto do Sonnet.
        edital_completo = self.edital.texto_completo if self.edital else ""
        prompt = prompts.PHASE_5_ANALISE_PRINCIPAL.format(
            numero=q.numero,
            tipo_prova=q.tipo_prova or "ÚNICO",
            gabarito=q.gabarito_oficial,
            enunciado=q.enunciado,
            alternativas=alt_str,
            edital_conteudo=edital_completo,
            edital_legislacao=edital_completo,
        )
        return self.claude.chamar_json(prompt, edital_cacheado=edital_completo or None)

    def _fase_6_passada_adversaria(self, q: Questao, analise_anterior: dict) -> dict:
        print("  [Fase 6] Passada adversária")
        import json
        prompt = prompts.PHASE_6_PASSADA_ADVERSARIA.format(
            analise_anterior=json.dumps(analise_anterior, ensure_ascii=False, indent=2),
            questao_resumida=f"Q{q.numero}: {q.enunciado[:500]}",
        )
        return self.claude.chamar_json(prompt)

    def _fase_7_mapa_fontes(self, claims: list[str]) -> dict:
        print("  [Fase 7] Mapa de fontes necessárias")
        # Edital integral também aqui — para o LLM ver toda a legislação realmente citada.
        edital_leg = self.edital.texto_completo if self.edital else ""
        prompt = prompts.PHASE_7_MAPA_FONTES.format(
            claims="\n".join(f"- {c}" for c in claims),
            edital_legislacao=edital_leg,
        )
        return self.claude.chamar_json(prompt)

    def _fase_9_fetch(self, mapa_fontes: dict, num_questao: Optional[int] = None) -> list[dict]:
        print("  [Fase 9] Fetch de normas")
        resultados = []
        buscas = mapa_fontes.get("buscas_necessarias", [])
        for busca in buscas:
            candidata = busca.get("norma_candidata") or ""
            parsed = _parsear_referencia_norma(candidata)
            if not parsed:
                if candidata:
                    self.diagnostico.warning(
                        "Fase 9",
                        f"Norma candidata não foi parseada (formato não reconhecido): {candidata!r}",
                        num_questao,
                    )
                continue
            tipo, numero, ano = parsed
            print(f"    fetch {tipo} {numero}/{ano}")
            norma = fetch.fetch_norma(tipo, numero, ano)
            if norma:
                resultados.append({
                    "tipo": tipo, "numero": numero, "ano": ano,
                    "url": norma["url"], "texto": norma["texto"],
                    "ementa": norma["ementa"], "claim_original": busca.get("claim"),
                    "tier": fetch.classificar_tier_url(norma["url"]),
                })
            else:
                self.diagnostico.warning(
                    "Fase 9",
                    f"Fetch falhou para {tipo} {numero}/{ano} (URL Planalto não respondeu)",
                    num_questao,
                )
        self.diagnostico.info(
            "Fase 9",
            f"{len(buscas)} buscas pedidas → {len(resultados)} normas baixadas com sucesso",
            num_questao,
        )
        return resultados

    def _fase_12_scoring_com_teto(
        self, analise: dict, adversario: dict, normas: list[dict]
    ) -> list[Tese]:
        print("  [Fase 12] Scoring com teto por fonte")
        teses = []
        for tc in analise.get("teses_candidatas", []):
            descricao = tc.get("descricao", "")
            fontes = self._fontes_relevantes_para_tese(descricao, normas)
            if not fontes:
                continue
            score_declarado = _estimar_score_de_tese(analise, adversario, tc)
            tese = Tese(
                tipo="principal" if not teses else "acessoria",
                descricao=descricao,
                sub_eixos_sustentantes=[
                    SubEixo(_normalizar_nome_sub_eixo(s)) for s in tc.get("sub_eixos_sustentantes", []) if _e_sub_eixo_valido(s)
                ],
                fontes=fontes,
                score_declarado=score_declarado,
            )
            aplicar_teto_tese(tese)
            teses.append(tese)
        return teses

    def _fase_13_gerar_recorte(self, q: Questao) -> Optional[str]:
        if not q.bounding_box:
            return None
        out = Path(self.output_dir) / "recortes" / f"q{q.numero:03d}_{q.tipo_prova or 'unico'}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        ok = pdf_tools.recortar_questao_como_imagem(
            self.caderno_path, q.bounding_box, str(out)
        )
        return str(out) if ok else None

    # ------------------------- Helpers -------------------------

    def _extrair_questoes(
        self, texto: str, gabarito: dict[int, str], tipo: str, alvo: Optional[list[int]]
    ) -> list[Questao]:
        """
        Parser de questões por linha. Tenta múltiplos padrões de marcador de
        questão e escolhe o que encontra mais matches válidos contra o gabarito.

        Padrões suportados:
        - Número isolado em linha: '1', '23', '90' (FGV, FCC, VUNESP)
        - 'Questão N' ou 'QUESTÃO N' (vários)
        - 'N.' ou 'N)' isolado em linha (alguns formatos)
        - Cebraspe certo/errado: itens numerados 1-120 cada um isolado
        """
        import re as _re

        linhas = texto.split("\n")
        candidatos_padroes: list[list[tuple[int, int]]] = []

        # Padrão 1: número puro em linha isolada (FGV, FCC, VUNESP)
        m1 = []
        for i, linha in enumerate(linhas):
            s = linha.strip()
            if s.isdigit() and 1 <= int(s) <= 200:
                m1.append((i, int(s)))
        candidatos_padroes.append(m1)

        # Padrão 2: "Questão N" ou "QUESTÃO N"
        m2 = []
        rx_questao = _re.compile(r"^\s*Quest[ãa]o\s+(\d{1,3})\s*$", _re.IGNORECASE)
        for i, linha in enumerate(linhas):
            mm = rx_questao.match(linha)
            if mm and 1 <= int(mm.group(1)) <= 200:
                m2.append((i, int(mm.group(1))))
        candidatos_padroes.append(m2)

        # Padrão 3: número seguido de ponto ou parêntese isolado em linha ("1." ou "1)")
        m3 = []
        rx_pont = _re.compile(r"^\s*(\d{1,3})\s*[.\)]\s*$")
        for i, linha in enumerate(linhas):
            mm = rx_pont.match(linha)
            if mm and 1 <= int(mm.group(1)) <= 200:
                m3.append((i, int(mm.group(1))))
        candidatos_padroes.append(m3)

        # Padrão 4: "Q1", "Q01.", "Q-1" etc.
        m4 = []
        rx_q = _re.compile(r"^\s*Q\.?\s*-?\s*(\d{1,3})\s*[.\):\s]?\s*$", _re.IGNORECASE)
        for i, linha in enumerate(linhas):
            mm = rx_q.match(linha)
            if mm and 1 <= int(mm.group(1)) <= 200:
                m4.append((i, int(mm.group(1))))
        candidatos_padroes.append(m4)

        # Escolher padrão com mais matches válidos contra gabarito (se houver)
        if gabarito:
            scored = [
                (len([n for _, n in marc if n in gabarito]), idx, marc)
                for idx, marc in enumerate(candidatos_padroes)
            ]
        else:
            scored = [(len(marc), idx, marc) for idx, marc in enumerate(candidatos_padroes)]
        scored.sort(reverse=True)

        nomes_padroes = ["número-isolado", "Questão-N", "N. ou N)", "QN"]
        melhor_idx = scored[0][1] if scored else 0
        marcadores = scored[0][2] if scored else []
        print(
            f"  padrões testados: "
            + " | ".join(
                f"{nomes_padroes[i]}={len(c)}" for i, c in enumerate(candidatos_padroes)
            )
        )
        print(f"  padrão escolhido: '{nomes_padroes[melhor_idx]}' ({len(marcadores)} marcadores)")

        # Filtrar marcadores: se há gabarito, exigimos que o número apareça no gabarito
        # (descarta números que não são marcadores de questão — ex: paginação, ano,
        # número de tabela). Mas se o usuário pediu números específicos via `alvo`, sempre
        # aceitamos esses números independentemente do gabarito (atende caso de questão
        # anulada que sumiu do mapa, ou questão que o vision não leu).
        alvo_set = set(alvo) if alvo else set()
        if gabarito:
            marcadores_validos = [
                (idx, n) for idx, n in marcadores
                if n in gabarito or n in alvo_set
            ]
        else:
            marcadores_validos = marcadores

        # Deduplicar por número (manter primeira ocorrência)
        vistos = set()
        marcadores_unicos = []
        for idx, num in marcadores_validos:
            if num not in vistos:
                vistos.add(num)
                marcadores_unicos.append((idx, num))

        print(f"  candidatos a marcador de questão: {len(marcadores)}")
        print(f"  marcadores validados contra gabarito: {len(marcadores_unicos)}")

        # Detectar se a banca usa certo/errado (Cebraspe). Heurística:
        # se quase nenhum bloco tem alternativas A-E mas tem gabarito com 'C'/'E'
        # como respostas, é formato certo/errado.
        formato_certo_errado = self._eh_formato_certo_errado(gabarito)

        questoes = []
        for idx_atual, (linha_inicio, num) in enumerate(marcadores_unicos):
            if alvo and num not in alvo:
                continue
            if idx_atual + 1 < len(marcadores_unicos):
                linha_fim = marcadores_unicos[idx_atual + 1][0]
            else:
                linha_fim = len(linhas)
            bloco = "\n".join(linhas[linha_inicio + 1:linha_fim]).strip()

            if formato_certo_errado:
                # No Cebraspe certo/errado, o "enunciado" é o item inteiro
                # e as "alternativas" são fixas: Certo / Errado
                from .models import Alternativa, FormatoQuestao
                alternativas = [
                    Alternativa(letra="C", texto="Certo"),
                    Alternativa(letra="E", texto="Errado"),
                ]
                if not bloco.strip():
                    print(f"  ⚠ Q{num}: bloco vazio, ignorando")
                    continue
                questoes.append(Questao(
                    numero=num,
                    enunciado=bloco.strip(),
                    alternativas=alternativas,
                    gabarito_oficial=gabarito.get(num, ""),
                    tipo_prova=tipo,
                    formato=FormatoQuestao.CERTO_ERRADO,
                ))
            else:
                enunciado, alternativas = self._separar_enunciado_alternativas(bloco)
                if not alternativas:
                    print(f"  ⚠ Q{num}: sem alternativas extraíveis, ignorando")
                    continue
                questoes.append(Questao(
                    numero=num,
                    enunciado=enunciado,
                    alternativas=alternativas,
                    gabarito_oficial=gabarito.get(num, ""),
                    tipo_prova=tipo,
                ))
        return questoes

    def _eh_formato_certo_errado(self, gabarito: dict[int, str]) -> bool:
        """Detecta se é formato Cebraspe certo/errado pelo gabarito."""
        if not gabarito:
            return False
        valores = list(gabarito.values())
        ce_count = sum(1 for v in valores if v.upper() in ("C", "E"))
        outros = sum(1 for v in valores if v.upper() in ("A", "B", "D"))
        return ce_count >= len(valores) * 0.8 and outros == 0

    def _separar_enunciado_alternativas(self, bloco: str):
        """
        Separa enunciado das alternativas tentando múltiplos padrões.
        Padrões suportados (em ordem de prioridade):
          1. (A), (B), (C), (D), (E) — FGV, FCC, VUNESP
          2. A), B), C), D), E)
          3. A. ou A - no início de linha
          4. a), b), c), d), e) — letra minúscula
        Suporta de 2 a 5 alternativas (algumas bancas usam 4).
        """
        import re

        padroes = [
            ("parenteses_maiusculas", re.compile(r"\(([A-Ea-e])\)\s*(.*?)(?=\([A-Ea-e]\)|\Z)", re.DOTALL)),
            ("letra_parentese_lin", re.compile(r"(?:^|\n)\s*([A-E])\)\s+(.*?)(?=(?:^|\n)\s*[A-E]\)|\Z)", re.DOTALL)),
            ("letra_ponto_lin", re.compile(r"(?:^|\n)\s*([A-E])\.\s+(.*?)(?=(?:^|\n)\s*[A-E]\.|\Z)", re.DOTALL)),
            ("letra_traco_lin", re.compile(r"(?:^|\n)\s*([A-E])\s*[\-–]\s+(.*?)(?=(?:^|\n)\s*[A-E]\s*[\-–]|\Z)", re.DOTALL)),
        ]

        melhor_alts = []
        melhor_padrao_nome = None
        melhor_inicio = -1

        for nome, regex in padroes:
            achados = regex.findall(bloco)
            if len(achados) >= len(melhor_alts) and len(achados) >= 2:
                melhor_alts = achados
                melhor_padrao_nome = nome
                primeira_letra = achados[0][0].upper()
                # Encontrar a primeira posição do marcador no bloco
                if nome == "parenteses_maiusculas":
                    melhor_inicio = bloco.upper().find(f"({primeira_letra})")
                elif nome == "letra_parentese_lin":
                    m = re.search(rf"(?:^|\n)\s*{primeira_letra}\)", bloco)
                    melhor_inicio = m.start() if m else -1
                elif nome == "letra_ponto_lin":
                    m = re.search(rf"(?:^|\n)\s*{primeira_letra}\.", bloco)
                    melhor_inicio = m.start() if m else -1
                elif nome == "letra_traco_lin":
                    m = re.search(rf"(?:^|\n)\s*{primeira_letra}\s*[\-–]", bloco)
                    melhor_inicio = m.start() if m else -1

        if not melhor_alts or len(melhor_alts) < 2:
            return bloco.strip(), []

        enunciado = bloco[:melhor_inicio].strip() if melhor_inicio > 0 else ""
        alternativas = [
            Alternativa(letra=l.upper(), texto=t.strip()) for l, t in melhor_alts
        ]
        return enunciado, alternativas

    def _consolidar_scores_do_llm(self, principal: dict, adversario: dict, num_questao: Optional[int] = None) -> list[Score]:
        """Combina scores preliminares (Fase 5) com ajustes da adversária (Fase 6),
        tolerando variações de nomenclatura do LLM (ex: 'fora_edital.fora_literal',
        'ambiguidade.comando' → mapeados para os valores canônicos do enum).
        Deduplica por sub_eixo canônico — se vierem dois scores para o mesmo sub-eixo,
        usa o maior."""
        scores_dict: dict[str, dict] = {}
        recebidos = principal.get("scores_preliminares", [])
        self.diagnostico.info(
            "Fase 5", f"Scores preliminares recebidos do LLM: {len(recebidos)}", num_questao
        )
        # Indexar preliminares por nome canônico
        for s in recebidos:
            nome_cru = s.get("sub_eixo", "")
            canon = _normalizar_nome_sub_eixo(nome_cru)
            if not canon:
                msg = f"score descartado (sub_eixo desconhecido): {nome_cru!r}"
                print(f"  ⚠ {msg}")
                self.diagnostico.warning("Fase 5", msg, num_questao)
                self.diagnostico.incrementar("scores_descartados_sub_eixo_desconhecido")
                continue
            existente = scores_dict.get(canon)
            if existente is None or s.get("valor", 0) > existente.get("valor", 0):
                scores_dict[canon] = dict(s, sub_eixo_canon=canon)

        # Aplicar ajustes da adversária (mesma normalização)
        for a in adversario.get("ajustes_de_score", []):
            canon = _normalizar_nome_sub_eixo(a.get("sub_eixo", ""))
            if not canon:
                continue
            if canon in scores_dict:
                ajustado = a.get("score_ajustado")
                if ajustado is not None:
                    scores_dict[canon]["valor"] = ajustado
                    scores_dict[canon]["justificativa"] = (
                        scores_dict[canon].get("justificativa", "")
                        + f" [Ajuste adversária: {a.get('razao_do_ajuste', '')}]"
                    )

        scores: list[Score] = []
        for canon, prel in scores_dict.items():
            valor = prel.get("valor", 0)
            justificativa = prel.get("justificativa", "") or "[sem justificativa explícita]"
            try:
                score = Score(
                    sub_eixo=SubEixo(canon),
                    valor=int(valor),
                    justificativa=justificativa,
                    fontes=[],
                )
                scores.append(score)
            except (ValueError, TypeError) as e:
                msg = f"score inválido descartado ({canon}={valor}): {e}"
                print(f"  ⚠ {msg}")
                self.diagnostico.warning("Fase 5", msg, num_questao)
                self.diagnostico.incrementar("scores_descartados_valor_invalido")
        self.diagnostico.info(
            "Fase 5", f"Scores aceitos após normalização: {len(scores)}", num_questao
        )
        return scores

    def _coletar_claims(self, principal: dict, adversario: dict) -> list[str]:
        claims = []
        for tc in principal.get("teses_candidatas", []):
            claims.extend(tc.get("claims_a_verificar", []))
        for alt in principal.get("alternativas_defensaveis_como_corretas", []):
            claim = alt.get("claim_a_verificar")
            if claim:
                claims.append(claim)
        for tp in adversario.get("teses_perdidas", []):
            claims.extend(tp.get("claims_a_verificar", []))
        return list(dict.fromkeys(claims))

    def _fontes_relevantes_para_tese(self, descricao: str, normas: list[dict]) -> list[Fonte]:
        """Fontes 'esqueleto' por tese — apenas URL/descrição/tier. O trecho_literal,
        dispositivo e explicacao_aplicada são preenchidos depois, por _fase_fundamentacao,
        que chama o LLM com o texto integral da norma para extrair o artigo certo e
        produzir explicação aplicada."""
        relevantes = []
        for norma in normas:
            fonte = Fonte(
                url=norma["url"],
                tier=norma.get("tier", Tier.A1),
                trecho_literal="",  # preenchido na fundamentação
                descricao=f"{norma.get('tipo', '').title()} nº {norma.get('numero')}/{norma.get('ano')}",
            )
            relevantes.append(fonte)
        return relevantes

    def _fase_extracao_edital(self, q: Questao, tese_descricao: str, _retry: int = 0) -> dict:
        """Etapa A do pipeline ancorado: pede ao LLM para COPIAR VERBATIM os trechos
        do edital relevantes para o tema da questão. Sem redação argumentativa nesta
        etapa — só extração literal. Output será passado para a Fase 13 (redação) como
        única fonte para falar do edital.

        Determinismo: temperatura 0.0 — mesmo edital + mesma questão = mesma extração.
        Reduz a variação que estava causando perda de qualidade entre rodadas.

        Retry condicional: se o LLM voltar com poucos trechos quando o edital aborda
        o tema (3+ esperados), faz uma segunda chamada pedindo cobertura mais ampla.
        Limite de 1 retry para não estourar custo.
        """
        if not self.edital or not self.edital.texto_completo:
            return {"tema_questao": "", "trechos_extraidos": [], "edital_aborda_tema": False}

        alt_str = "\n".join(f"({a.letra}) {a.texto}" for a in q.alternativas)
        prompt = prompts.PHASE_EXTRACAO_EDITAL.format(
            numero=q.numero,
            enunciado=q.enunciado,
            alternativas=alt_str,
            tese_descricao=tese_descricao,
            edital_integral=self.edital.texto_completo,
        )
        if _retry > 0:
            # Ajuste de prompt no retry: dobra a ênfase em exaustão.
            prompt = (
                "ATENÇÃO: na sua resposta anterior você trouxe poucos trechos do edital relacionados "
                "ao tema. Refaça **com cobertura ampla**: liste TODOS os trechos que tenham "
                "qualquer conexão com o tema, incluindo seções adjacentes. Mínimo de 3 trechos "
                "se o tema for abordado.\n\n"
                + prompt
            )

        try:
            resp = self.claude.chamar_json(
                prompt,
                edital_cacheado=self.edital.texto_completo,
                temperatura=0.0,  # determinístico para reduzir variação entre rodadas
            )
        except Exception as e:
            self.diagnostico.warning(
                "Fase Extração", f"extração ancorada falhou: {e}", q.numero
            )
            return {"tema_questao": "", "trechos_extraidos": [], "edital_aborda_tema": False}

        if not isinstance(resp, dict):
            return {"tema_questao": "", "trechos_extraidos": [], "edital_aborda_tema": False}

        # Validar que os trechos extraídos realmente aparecem no edital (substring direto).
        # Filtra trechos que o LLM possa ter parafraseado mesmo proibido.
        trechos = resp.get("trechos_extraidos", []) or []
        trechos_validados = []
        edital = self.edital.texto_completo
        for t in trechos:
            literal = (t.get("trecho_literal") or "").strip()
            if not literal:
                continue
            # Aceita match direto OU aproximado (pelo menos 70% das palavras-chave em proximidade)
            if literal in edital or _trecho_aparece_no_edital(literal, edital):
                trechos_validados.append(t)
            else:
                self.diagnostico.warning(
                    "Fase Extração",
                    f"trecho extraído rejeitado (não bate com edital): '{literal[:80]}...'",
                    q.numero,
                )
        resp["trechos_extraidos"] = trechos_validados

        n = len(trechos_validados)
        aborda = resp.get("edital_aborda_tema", False)
        self.diagnostico.info(
            "Fase Extração",
            f"tema='{resp.get('tema_questao','')}'; {n} trechos extraídos; "
            f"aborda_tema={aborda}"
            + (f" (retry #{_retry})" if _retry else ""),
            q.numero,
        )

        # Validador de cobertura: se aborda_tema=True mas vieram poucos trechos, retry uma vez.
        if _retry == 0 and aborda and n < 3:
            self.diagnostico.warning(
                "Fase Extração",
                f"poucos trechos extraídos ({n}) com aborda_tema=True; tentando retry com instrução de exaustão",
                q.numero,
            )
            self.diagnostico.incrementar("retries_extracao_cobertura")
            resp_retry = self._fase_extracao_edital(q, tese_descricao, _retry=1)
            # Mesclar: usar retry se trouxer mais trechos
            if len(resp_retry.get("trechos_extraidos", [])) > n:
                self.diagnostico.info(
                    "Fase Extração",
                    f"retry trouxe mais trechos ({len(resp_retry['trechos_extraidos'])} > {n}); usando retry",
                    q.numero,
                )
                return resp_retry

        return resp

    def _selecionar_vicios_fortes(
        self, teses: list[Tese], scores: list[Score], threshold: int = 5, limite: int = 3
    ) -> list[Tese]:
        """Seleciona teses 'fortes' para virarem subseções da Seção III. Critério:
        score declarado >= threshold. Mantém ordem (principal primeiro). Limita a N
        para não inundar o parecer."""
        if not teses:
            return []
        ordenadas = sorted(
            teses,
            key=lambda t: (0 if t.tipo == "principal" else 1, -t.score_declarado),
        )
        fortes = [t for t in ordenadas if t.score_declarado >= threshold]
        if not fortes:
            # Ainda que nenhuma cruze o threshold, garantir pelo menos a principal
            fortes = [next((t for t in teses if t.tipo == "principal"), teses[0])]
        return fortes[:limite]

    def _fase_fundamentacao(
        self, q: Questao, teses: list[Tese], normas: list[dict],
        extracao_edital: Optional[dict] = None,
    ) -> tuple[str, list[SubsecaoVicio]]:
        """Pede ao LLM uma análise técnica em **prosa argumentativa** (Seção III). Quando
        a questão tem 2+ vícios fortes (score declarado >= 5 em eixos diferentes),
        usa o prompt MULTI que produz uma subseção argumentativa por vício; caso
        contrário, prosa única.

        O LLM **NÃO recebe o edital integral** — só os trechos pré-extraídos. Isso
        elimina a alucinação na origem: o modelo é fisicamente incapaz de inventar
        conteúdo do edital, porque não tem acesso a ele.

        Retorna `(prosa_concatenada, subsecoes_vicios)` — a prosa concatenada vai
        para validação anti-alucinação; subsecoes_vicios para renderização estruturada."""
        if not teses:
            return "", []
        tese_principal = next((t for t in teses if t.tipo == "principal"), teses[0])

        # Bloco de normas para o prompt (texto integral, capado para não estourar contexto)
        if normas:
            normas_textos_blocos = []
            for n in normas:
                texto = n.get("texto", "")
                cabeca = texto[:8000]
                normas_textos_blocos.append(
                    f"### {n.get('tipo','').title()} nº {n.get('numero')}/{n.get('ano')}\n"
                    f"URL: {n.get('url')}\n"
                    f"---\n{cabeca}\n"
                )
            normas_textos = "\n\n".join(normas_textos_blocos)
        else:
            normas_textos = "(Nenhuma norma foi baixada nesta análise. Você pode ainda assim redigir a prosa apontando o vício de forma argumentativa, sem citação literal de dispositivo, mas isso reduzirá a força da tese.)"

        # Bloco de trechos do edital extraídos — única fonte para o LLM falar do edital
        trechos_edital_extraidos = _formatar_trechos_extraidos(extracao_edital)

        alt_str = "\n".join(f"({a.letra}) {a.texto}" for a in q.alternativas)

        # Seleciona vícios fortes (score >= 5) — multi-tópico se 2+, single se 1
        vicios_fortes = self._selecionar_vicios_fortes(teses, [])
        usa_multi = len(vicios_fortes) >= 2
        self.diagnostico.info(
            "Fase 13",
            f"vícios selecionados para subseções: {len(vicios_fortes)} "
            f"({[t.descricao[:50] for t in vicios_fortes]})",
            q.numero,
        )

        subsecoes_vicios: list[SubsecaoVicio] = []  # popula com base no output do LLM

        if usa_multi:
            # Bloco "vicios_a_desenvolver" — listagem para o prompt MULTI
            vicios_str_blocos = []
            for i, t in enumerate(vicios_fortes, 1):
                eixos = ", ".join(s.value for s in t.sub_eixos_sustentantes) or "—"
                vicios_str_blocos.append(
                    f"### Vício {i} (score declarado {t.score_declarado})\n"
                    f"Descrição: {t.descricao}\n"
                    f"Sub-eixos sustentantes: {eixos}"
                )
            vicios_a_desenvolver = "\n\n".join(vicios_str_blocos)

            prompt = prompts.PHASE_FUNDAMENTACAO_MULTI.format(
                numero=q.numero,
                gabarito=q.gabarito_oficial or "[NÃO IDENTIFICADO]",
                enunciado=q.enunciado,
                alternativas=alt_str,
                vicios_a_desenvolver=vicios_a_desenvolver,
                trechos_edital_extraidos=trechos_edital_extraidos,
                normas_textos=normas_textos,
            )
        else:
            # Single — prompt original
            sub_eixos = ", ".join(s.value for s in tese_principal.sub_eixos_sustentantes) or "—"
            prompt = prompts.PHASE_FUNDAMENTACAO.format(
                numero=q.numero,
                gabarito=q.gabarito_oficial or "[NÃO IDENTIFICADO]",
                enunciado=q.enunciado,
                alternativas=alt_str,
                tese_descricao=tese_principal.descricao,
                sub_eixos=sub_eixos,
                trechos_edital_extraidos=trechos_edital_extraidos,
                normas_textos=normas_textos,
            )

        try:
            # Temperatura 0 também na fundamentação para reduzir variação argumentativa
            # entre rodadas. Antes oscilava em qualidade da citação literal e ângulo do
            # argumento; agora mesmo input → mesma redação.
            resp = self.claude.chamar_json(prompt, temperatura=0.0)
        except Exception as e:
            print(f"  ⚠ fundamentação falhou: {e}")
            self.diagnostico.error(
                "Fase 13", f"chamada do LLM falhou: {e}", q.numero
            )
            return "", []

        # Extração da prosa: no MULTI, monta concatenação a partir de abertura+subsecoes+conclusao;
        # no single, pega o campo analise_tecnica_prosa direto
        if usa_multi and isinstance(resp, dict):
            abertura = (resp.get("abertura") or "").strip()
            conclusao = (resp.get("conclusao") or "").strip()
            subs_raw = resp.get("subsecoes", []) or []
            partes = []
            if abertura:
                partes.append(abertura)
            for s in subs_raw:
                titulo = (s.get("titulo") or "").strip()
                prosa_sub = (s.get("prosa") or "").strip()
                eixos = s.get("sub_eixos") or []
                if not prosa_sub:
                    continue
                # Score do vício isolado: max dos sub-eixos do scorecard correspondente,
                # caso contrário usa score declarado da tese matching pelo título
                score_v = 0
                for t in vicios_fortes:
                    if any(se.value in eixos for se in t.sub_eixos_sustentantes):
                        score_v = max(score_v, t.score_declarado)
                subsecoes_vicios.append(
                    SubsecaoVicio(
                        titulo=titulo or f"Vício {len(subsecoes_vicios) + 1}",
                        prosa=prosa_sub,
                        sub_eixos=list(eixos),
                        score_vicio=score_v,
                    )
                )
                # Concatenar para validação: heading + prosa do vício
                partes.append(f"{titulo}\n\n{prosa_sub}" if titulo else prosa_sub)
            if conclusao:
                partes.append(conclusao)
            prosa = "\n\n".join(p for p in partes if p)
        else:
            prosa = (resp.get("analise_tecnica_prosa") or "").strip() if isinstance(resp, dict) else ""
            # Se single, populamos subsecoes_vicios com 1 item (renderer não mostra heading)
            if prosa:
                eixos_principal = [se.value for se in tese_principal.sub_eixos_sustentantes]
                subsecoes_vicios.append(
                    SubsecaoVicio(
                        titulo="",  # vazio = não mostra heading no docx
                        prosa=prosa,
                        sub_eixos=eixos_principal,
                        score_vicio=tese_principal.score_declarado,
                    )
                )

        # Validação anti-alucinação sobre o edital: detectar frases-bandeira ("o edital
        # menciona X") e checar se X aparece literalmente no edital. Quando há alucinação,
        # tenta reescrever via LLM; se ainda alucinar, faz excisão cirúrgica das sentenças
        # problemáticas. Após correção, revalida a prosa final — se ficou limpa, NÃO
        # rebaixa score nem mostra aviso vermelho (apenas nota leve de auditoria).
        self._aviso_edital_para_questao = []  # type: ignore[attr-defined]
        self._alucinacao_resolvida_questao = False  # type: ignore[attr-defined]
        self._alucinacao_residual_questao = False  # type: ignore[attr-defined]
        if prosa and self.edital and self.edital.texto_completo:
            problemas = _validar_afirmacoes_sobre_edital(prosa, self.edital.texto_completo)
            if problemas:
                for p in problemas:
                    self.diagnostico.warning("Fase 13", f"alucinação sobre edital detectada: {p}", q.numero)
                    self._aviso_edital_para_questao.append(p)
                    self.diagnostico.incrementar("alucinacoes_edital_detectadas")

                # Tentar reescrita via LLM — preserva argumento, elimina alucinação
                self.diagnostico.info(
                    "Fase 13", "tentando reescrita da prosa para eliminar alucinação", q.numero
                )
                prosa_reescrita = self._reescrever_prosa_sem_alucinacao(
                    prosa, problemas, q,
                )
                if prosa_reescrita and prosa_reescrita.strip() != prosa.strip():
                    # Validar reescrita
                    novos_problemas = _validar_afirmacoes_sobre_edital(
                        prosa_reescrita, self.edital.texto_completo
                    )
                    if not novos_problemas:
                        self.diagnostico.info(
                            "Fase 13", "reescrita bem-sucedida (alucinações eliminadas)", q.numero
                        )
                        self.diagnostico.incrementar("reescritas_bem_sucedidas")
                        prosa = prosa_reescrita
                    else:
                        # Reescrita ainda contém alucinação — fazer excisão cirúrgica
                        self.diagnostico.warning(
                            "Fase 13",
                            f"reescrita ainda contém {len(novos_problemas)} alucinação(ões); "
                            "aplicando excisão cirúrgica",
                            q.numero,
                        )
                        self.diagnostico.incrementar("excisoes_cirurgicas_aplicadas")
                        prosa = _excisao_cirurgica_alucinacao(
                            prosa_reescrita, novos_problemas, self.edital.texto_completo
                        )
                else:
                    # Reescrita falhou (LLM não respondeu ou retornou igual) —
                    # excisão cirúrgica direta na prosa original
                    self.diagnostico.warning(
                        "Fase 13",
                        "reescrita falhou; aplicando excisão cirúrgica na prosa original",
                        q.numero,
                    )
                    self.diagnostico.incrementar("excisoes_cirurgicas_aplicadas")
                    prosa = _excisao_cirurgica_alucinacao(
                        prosa, problemas, self.edital.texto_completo
                    )

                # Revalidação final da prosa após reescrita/excisão
                problemas_finais = _validar_afirmacoes_sobre_edital(
                    prosa, self.edital.texto_completo
                )
                if not problemas_finais:
                    self._alucinacao_resolvida_questao = True
                    self.diagnostico.info(
                        "Fase 13",
                        "revalidação final: prosa final limpa de alucinações; cap de score dispensado",
                        q.numero,
                    )
                    self.diagnostico.incrementar("alucinacoes_resolvidas_apos_correcao")
                else:
                    self._alucinacao_residual_questao = True
                    self.diagnostico.warning(
                        "Fase 13",
                        f"revalidação final: {len(problemas_finais)} alucinação(ões) residual(is) na prosa; "
                        "cap de score em 5 mantido",
                        q.numero,
                    )
                    self.diagnostico.incrementar("alucinacoes_residuais_apos_correcao")

        # Guardrail crítico: rejeitar prosa que cita doutrina/livro inverificável online.
        # Padrões assinatura: "Autor (ano)", "(p. NN)", "Cochran", "Neyman", "Kalton", "Kish", "Lohr",
        # "ABNT NBR", aspas em inglês, "literatura especializada estabelece".
        if prosa and _contem_citacao_inverificavel(prosa):
            motivo = _detalhe_citacao_inverificavel(prosa)
            print(f"  ⚠ prosa rejeitada: {motivo}")
            self.diagnostico.warning(
                "Fase 13",
                f"prosa do LLM rejeitada por guardrail (citação inverificável): {motivo}",
                q.numero,
            )
            self.diagnostico.incrementar("prosas_rejeitadas_citacao_inverificavel")
            prosa = ""
            # Zerar também subsecoes — caso contrário a Seção III renderiza prosa
            # antiga enquanto a Seção V (que checa analise_tecnica_prosa) cai no
            # caminho de "fundamentação não construída". Manter consistência.
            subsecoes_vicios = []

        if not prosa:
            self.diagnostico.warning(
                "Fase 13",
                "prosa argumentativa vazia — Seção III sairá com aviso de fundamentação manual necessária",
                q.numero,
            )

        # Coletar citações usadas (para Anexos VI e dedup)
        citacoes = resp.get("citacoes_usadas", []) if isinstance(resp, dict) else []
        self.diagnostico.info(
            "Fase 13", f"{len(citacoes)} citações enviadas pelo LLM", q.numero
        )
        novas_fontes: list[Fonte] = []
        usados: set[tuple[str, str]] = set()
        for c in citacoes:
            trecho = (c.get("trecho_literal") or "").strip()
            disp = (c.get("dispositivo") or "").strip()
            url = (c.get("url") or "").strip()
            if not trecho or not url:
                self.diagnostico.warning(
                    "Fase 13",
                    f"citação descartada: faltam trecho ou URL (disp={disp!r})",
                    q.numero,
                )
                continue
            if _e_cabecalho_planalto(trecho):
                # Tentar podar o cabeçalho e ficar com o dispositivo. Se sobrar conteúdo
                # útil que NÃO é mais cabeçalho, usar o trecho podado.
                trecho_podado = _podar_cabecalho_institucional(trecho)
                if trecho_podado and not _e_cabecalho_planalto(trecho_podado):
                    self.diagnostico.info(
                        "Fase 13",
                        f"citação podada: cabeçalho institucional removido, dispositivo preservado ({disp})",
                        q.numero,
                    )
                    self.diagnostico.incrementar("citacoes_podadas_cabecalho")
                    trecho = trecho_podado
                else:
                    msg = f"citação descartada: trecho é só cabeçalho institucional, sem dispositivo aproveitável ({disp})"
                    print(f"  ⚠ {msg}")
                    self.diagnostico.warning("Fase 13", msg, q.numero)
                    self.diagnostico.incrementar("citacoes_descartadas_cabecalho")
                    continue
            chave = (url, _norm_dispositivo(disp))
            if chave in usados:
                self.diagnostico.info(
                    "Fase 13",
                    f"citação duplicada removida (dedup): {disp}",
                    q.numero,
                )
                continue
            usados.add(chave)
            tier_str = (c.get("tier") or "A1").upper()
            try:
                tier = Tier(tier_str)
            except Exception:
                tier = Tier.A1
            novas_fontes.append(Fonte(
                url=url,
                tier=tier,
                trecho_literal=trecho,
                descricao=c.get("norma_descricao") or "",
                dispositivo=disp,
            ))

        # Reconciliação prosa↔anexo: para CADA norma mencionada na prosa, garantir que
        # ela aparece no Anexo VI. Três cenários:
        #   1. Já está em `novas_fontes` (citada via citacoes_usadas pelo LLM) → nada a fazer.
        #   2. Foi baixada na Fase 9 mas não está em `novas_fontes` (LLM não a citou
        #      explicitamente em citacoes_usadas) → adicionar a partir de `normas`,
        #      sem novo fetch.
        #   3. Não foi baixada nem citada → fetch sob demanda + adicionar.
        # Antes, o código confundia (1) com (2) — se a CF estava baixada (Fase 9) e
        # mencionada na prosa, mas o LLM não a colocara em citacoes_usadas, ela ficava
        # fora do anexo. Resultado: prosa cita "art. 163 VIII da CF" mas anexo só tem
        # LC 200/2023, e o juiz clica e não acha o dispositivo da CF.
        if prosa:
            def _norma_bate(tipo, numero, ano, url):
                u = url.lower()
                if tipo == "constituicao":
                    return "constituicao" in u
                num_clean = numero.replace(".", "")
                return f"l{num_clean}" in u or f"d{num_clean}" in u or f"lcp{num_clean}" in u

            urls_no_anexo = {f.url for f in novas_fontes}
            referencias_prosa = fetch.extrair_referencias_normativas(prosa)
            for tipo, numero, ano in referencias_prosa:
                # Cenário 1: já no anexo
                if any(_norma_bate(tipo, numero, ano, u) for u in urls_no_anexo if u):
                    continue
                # Cenário 2: já baixada na Fase 9 mas fora do anexo — promover sem novo fetch
                norma_baixada = next(
                    (n for n in normas if _norma_bate(tipo, numero, ano, n.get("url", ""))),
                    None,
                )
                if norma_baixada:
                    self.diagnostico.info(
                        "Fase 13",
                        f"reconciliação: norma já baixada promovida ao anexo "
                        f"({tipo} {numero}/{ano}, mencionada na prosa)",
                        q.numero,
                    )
                    fonte = Fonte(
                        url=norma_baixada["url"],
                        tier=norma_baixada.get("tier", fetch.classificar_tier_url(norma_baixada["url"])),
                        trecho_literal="",
                        descricao=(
                            "Constituição Federal de 1988"
                            if tipo == "constituicao"
                            else f"{tipo.title()} nº {numero}/{ano}"
                        ),
                        dispositivo="(referência mencionada na Seção III)",
                    )
                    chave = (fonte.url, "")
                    if chave not in usados:
                        usados.add(chave)
                        novas_fontes.append(fonte)
                        urls_no_anexo.add(fonte.url)
                    continue
                # Cenário 3: nunca baixada — fetch sob demanda
                self.diagnostico.info(
                    "Fase 13",
                    f"fetch sob demanda: {tipo} {numero}/{ano} (mencionada na prosa, não baixada antes)",
                    q.numero,
                )
                norma_nova = fetch.fetch_norma(tipo, numero, ano)
                if norma_nova:
                    fonte = Fonte(
                        url=norma_nova["url"],
                        tier=fetch.classificar_tier_url(norma_nova["url"]),
                        trecho_literal="",
                        descricao=(
                            "Constituição Federal de 1988"
                            if tipo == "constituicao"
                            else f"{tipo.title()} nº {numero}/{ano}"
                        ),
                        dispositivo="(referência mencionada na Seção III)",
                    )
                    chave = (fonte.url, "")
                    if chave not in usados:
                        usados.add(chave)
                        novas_fontes.append(fonte)
                        urls_no_anexo.add(fonte.url)
                else:
                    self.diagnostico.warning(
                        "Fase 13",
                        f"fetch sob demanda falhou: {tipo} {numero}/{ano} (não encontrada no Planalto)",
                        q.numero,
                    )

        if novas_fontes:
            tese_principal.fontes = novas_fontes
            aplicar_teto_tese(tese_principal)
        else:
            # Nenhuma citação válida → zerar fontes E rebaixar score para teto A5 (max 5).
            # Regra 1 do REGRAS_DECIDIDAS: sem fonte verificável online, score deve cair
            # para forçar revisão manual. Score 9-10 sem norma anexada engana o advogado.
            tese_principal.fontes = []
            from .models import TIER_CEILING as _CEIL, Tier as _T
            teto_sem_fonte = _CEIL[_T.A5]
            if tese_principal.score_final > teto_sem_fonte:
                self.diagnostico.warning(
                    "Fase 13",
                    f"score rebaixado de {tese_principal.score_final} para {teto_sem_fonte} (tese sem fonte verificável)",
                    q.numero,
                )
                self.diagnostico.incrementar("teses_rebaixadas_sem_fonte")
                tese_principal.score_final = teto_sem_fonte

        # Cap de score por alucinação: aplica APENAS quando há resíduo na prosa final
        # (revalidação detectou que a correção não deu conta). Se a reescrita/excisão
        # limpou tudo e a prosa final está sustentada por trechos verificáveis do edital,
        # não há motivo para punir a tese.
        if getattr(self, "_alucinacao_residual_questao", False):
            from .models import TIER_CEILING as _CEIL, Tier as _T
            teto_alucinacao = _CEIL[_T.A5]
            if tese_principal.score_final > teto_alucinacao:
                self.diagnostico.warning(
                    "Fase 13",
                    f"score rebaixado de {tese_principal.score_final} para {teto_alucinacao} "
                    "(alucinação residual sobre edital após correção)",
                    q.numero,
                )
                self.diagnostico.incrementar("teses_rebaixadas_alucinacao_edital")
                tese_principal.score_final = teto_alucinacao

        # Score consolidado da tese principal: max dos sub-eixos sustentantes de TODAS
        # as teses fortes ativas (subseções), respeitando cap de fonte/alucinação aplicado.
        # Isso evita que tese principal "fora do edital" com score 5 ofusque um vício
        # paralelo de "múltiplas corretas" com score 9 que aparece como subseção.
        if subsecoes_vicios and not getattr(self, "_alucinacao_residual_questao", False):
            score_max_subsecoes = max(
                (s.score_vicio for s in subsecoes_vicios if s.score_vicio > 0),
                default=0,
            )
            # Aplicar teto de fonte se houver fontes; senão limitar a A5
            if novas_fontes:
                teto = TIER_CEILING[tese_principal.fonte_teto]
            else:
                teto = TIER_CEILING[Tier.A5]
            score_consolidado = min(score_max_subsecoes, teto)
            if score_consolidado > tese_principal.score_final:
                self.diagnostico.info(
                    "Fase 13",
                    f"score consolidado elevado de {tese_principal.score_final} para "
                    f"{score_consolidado} (max entre subseções de vícios fortes)",
                    q.numero,
                )
                tese_principal.score_final = score_consolidado

        return prosa, subsecoes_vicios


def _trecho_aparece_no_edital(trecho: str, edital_texto: str) -> bool:
    """Verifica se um trecho extraído pelo LLM realmente aparece no edital.
    Usado pela Fase de Extração para descartar paráfrases ou invenções.

    Match direto (substring) é o caso ideal. Como fallback, aceita match aproximado
    em que >=70% das palavras-chave do trecho aparecem em proximidade no edital
    (mesma janela de 80 chars usada no validador anti-alucinação)."""
    import re as _re
    if not trecho or not edital_texto:
        return False
    if trecho.strip() in edital_texto:
        return True
    edital_norm = edital_texto.lower()
    palavras = [
        w.lower() for w in _re.findall(r"\b[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]{4,}\b", trecho)
        if w.lower() not in {"como", "para", "sobre", "entre", "ainda", "apenas",
                              "deve", "pode", "esta", "este", "essa", "esse"}
    ]
    if len(palavras) < 2:
        return False
    presentes = sum(1 for p in palavras if p in edital_norm)
    if presentes / len(palavras) < 0.7:
        return False
    # Adicionalmente exigir que pelo menos um par adjacente esteja próximo
    for i in range(len(palavras) - 1):
        p1, p2 = palavras[i], palavras[i + 1]
        patt = _re.compile(
            rf"\b{_re.escape(p1)}\b.{{0,80}}?\b{_re.escape(p2)}\b|"
            rf"\b{_re.escape(p2)}\b.{{0,80}}?\b{_re.escape(p1)}\b",
            _re.IGNORECASE | _re.DOTALL,
        )
        if patt.search(edital_norm):
            return True
    return False


def _formatar_trechos_extraidos(extracao: Optional[dict]) -> str:
    """Formata o resultado da Fase de Extração para inserir no prompt da fundamentação.
    Saída em texto humano-legível, com cabeçalhos por trecho. Se não houver trechos,
    instrui o LLM a tratar como tema ausente."""
    if not extracao or not extracao.get("trechos_extraidos"):
        if extracao and extracao.get("edital_aborda_tema") is False:
            tema = extracao.get("tema_questao", "")
            return (
                f"O EDITAL NÃO COBRE O TEMA '{tema}'. Em nenhum item do edital foi encontrada menção "
                "ao tema da questão. Você pode afirmar com segurança que 'o edital não aborda o tema' — "
                "isso é argumento forte de extrapolação. NÃO atribua nenhum item, eixo ou trecho ao "
                "edital, pois nada relevante foi encontrado."
            )
        return (
            "(Nenhum trecho do edital foi extraído. Não faça afirmações sobre o conteúdo do edital — "
            "limite-se ao argumento normativo.)"
        )
    blocos = []
    for i, t in enumerate(extracao["trechos_extraidos"], 1):
        loc = t.get("localizacao", "") or "(localização não identificada)"
        cob = t.get("cobertura", "") or ""
        com = t.get("comentario", "") or ""
        blocos.append(
            f"### Trecho {i} — cobertura: {cob} — localização: {loc}\n"
            f'"{t.get("trecho_literal", "")}"\n'
            + (f"\nObservação: {com}\n" if com else "")
        )
    cabecalho = (
        f"Tema central da questão (segundo extração): {extracao.get('tema_questao', '')}\n\n"
        f"Edital aborda o tema? {extracao.get('edital_aborda_tema', False)}\n\n"
        "Trechos verbatim do edital relevantes ao tema (use APENAS estes para falar do edital):"
    )
    return cabecalho + "\n\n" + "\n\n".join(blocos)


def _excisao_cirurgica_alucinacao(prosa: str, problemas: list[str], edital_texto: str) -> str:
    """Fallback quando a reescrita via LLM falha. Identifica as sentenças que contêm
    afirmações alucinadas sobre o edital e substitui cada uma por uma marca neutra,
    preservando o restante da prosa argumentativa.

    Estratégia simples: para cada problema, extrai a 'frase culpada' (heurística por
    palavras-chave do problema) e substitui por marca '[trecho removido pelo validador
    anti-alucinação: afirmação sobre o edital sem confirmação literal]'.
    """
    import re as _re
    if not prosa or not problemas:
        return prosa

    # Quebrar prosa em sentenças (heurística simples por '. ', '? ', '! ', '\n')
    sentencas = _re.split(r"(?<=[.!?])\s+|\n+", prosa)
    edital_norm = edital_texto.lower()

    def _e_sentenca_alucinada(s: str) -> bool:
        # Se a sentença menciona "edital" ou "conteúdo programático" e contém citação
        # entre aspas, validar a citação. Ou se contém "item X.Y" não localizado.
        s_lower = s.lower()
        if "edital" not in s_lower and "conteúdo programático" not in s_lower and "conteudo programatico" not in s_lower:
            return False
        # Negações são OK
        if any(neg in s_lower for neg in [" não menciona", " nao menciona", " não prevê", " nao preve",
                                            " não cita", " nao cita", " sem mencionar", " inexistente",
                                            "ausência", "ausencia", " não inclui", " nao inclui"]):
            return False
        # Citação entre aspas próxima de "edital"
        for m in _re.finditer(r"['\"]([^'\"]{10,250})['\"]", s):
            trecho = m.group(1).strip()
            palavras = [
                w.lower() for w in _re.findall(r"\b[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]{5,}\b", trecho)
                if w.lower() not in {"como", "para", "sobre", "entre", "ainda", "apenas",
                                      "deve", "pode", "esta", "este", "essa", "esse", "tema"}
            ]
            if len(palavras) < 2:
                continue
            ausentes = sum(1 for p in palavras if p not in edital_norm)
            if ausentes / len(palavras) > 0.5:
                return True
            # Proximidade
            algum_par = False
            for i in range(len(palavras) - 1):
                p1, p2 = palavras[i], palavras[i + 1]
                patt = _re.compile(
                    rf"\b{_re.escape(p1)}\b.{{0,60}}?\b{_re.escape(p2)}\b|"
                    rf"\b{_re.escape(p2)}\b.{{0,60}}?\b{_re.escape(p1)}\b",
                    _re.IGNORECASE | _re.DOTALL,
                )
                if patt.search(edital_norm):
                    algum_par = True
                    break
            if not algum_par:
                return True
        # Item numérico não localizado
        for m_it in _re.finditer(r"item\s+(\d+(?:\.\d+)*)", s, _re.IGNORECASE):
            num = m_it.group(1)
            if num not in edital_texto:
                return True
        return False

    saida = []
    for s in sentencas:
        if not s.strip():
            continue
        if _e_sentenca_alucinada(s):
            saida.append(
                "[Trecho removido pelo validador anti-alucinação: afirmação sobre o edital "
                "sem confirmação literal — verificar manualmente.]"
            )
        else:
            saida.append(s.strip())
    return " ".join(saida)


def _parsear_referencia_norma(texto: str):
    """Identifica referência a norma federal em uma string. Reconhece:
    - Lei nº X/YYYY, LC X/YYYY, Decreto nº X/YYYY (com ou sem 'nº', '°', etc.)
    - Constituição Federal de 1988 (CF/88, CF, CRFB) — retorna ('constituicao', '', 1988)
    Retorna (tipo, numero, ano) ou None.
    """
    import re
    if not texto:
        return None
    texto_u = texto.upper()

    # CF/88 — constituição federal — URL fixa
    if re.search(
        r"\bCONSTITUI[ÇC][AÃ]O\s+(FEDERAL|DA\s+REP[UÚ]BLICA)\b|\bCF\s*/?\s*88\b|\bCRFB\b|\bCF\s+DE\s+1988\b",
        texto_u,
    ):
        return ("constituicao", "", 1988)

    m = re.search(r"(LEI|DECRETO|LC|LEI COMPLEMENTAR)[^0-9]*(\d[\d\.]*)\s*[\/,]?\s*(\d{4})", texto_u)
    if not m:
        return None
    tipo_raw = m.group(1)
    numero = m.group(2)
    ano = int(m.group(3))
    tipo = "decreto" if "DECRETO" in tipo_raw else "lei"
    return tipo, numero, ano


def _normalizar_nome_sub_eixo(nome: str) -> str:
    """Aceita variações que o LLM pode produzir e devolve o valor canônico do enum SubEixo.
    Tolera: prefixo do eixo ('ambiguidade.comando' → 'ambig_comando'), separador
    diferente ('ambiguidade-comando'), maiúsculas, espaços e algumas variações comuns
    ('ambiguidade.termos_tecnicos' → 'ambig_termos_tecnicos').
    Retorna string vazia se não bate com nenhum sub_eixo conhecido."""
    if not nome:
        return ""
    s = str(nome).strip().lower().replace("-", ".").replace(" ", "_")
    # Se vier com prefixo do eixo, isolar a parte depois do ponto
    if "." in s:
        eixo, sub = s.split(".", 1)
    else:
        eixo, sub = "", s

    # Mapa direto sub → enum value
    diretos = {
        "fora_literal": SubEixo.FORA_LITERAL.value,
        "gap_granularidade": SubEixo.GAP_GRANULARIDADE.value,
        "comando": SubEixo.AMBIG_COMANDO.value,
        "ambig_comando": SubEixo.AMBIG_COMANDO.value,
        "termos_tecnicos": SubEixo.AMBIG_TERMOS_TECNICOS.value,
        "termos_tecnicos_nao_definidos": SubEixo.AMBIG_TERMOS_TECNICOS.value,
        "ambig_termos_tecnicos": SubEixo.AMBIG_TERMOS_TECNICOS.value,
        "criterios_implicitos": SubEixo.AMBIG_CRITERIOS_IMPLICITOS.value,
        "criterios_implicitos_nao_fechados": SubEixo.AMBIG_CRITERIOS_IMPLICITOS.value,
        "ambig_criterios_implicitos": SubEixo.AMBIG_CRITERIOS_IMPLICITOS.value,
        "sintatica": SubEixo.AMBIG_SINTATICA.value,
        "ambig_sintatica": SubEixo.AMBIG_SINTATICA.value,
        "multiplas_corretas": SubEixo.MULTIPLAS_CORRETAS.value,
        "gabarito_incorreto": SubEixo.GABARITO_INCORRETO.value,
        "erro_factual": SubEixo.ERRO_FACTUAL.value,
    }
    if sub in diretos:
        return diretos[sub]
    # Tentativa final: o próprio nome (sem prefixo) já é valor canônico do enum?
    try:
        return SubEixo(sub).value
    except ValueError:
        pass
    # Tentativa adicional: o nome inteiro (com prefixo) já é canônico?
    try:
        return SubEixo(s).value
    except ValueError:
        pass
    # LLM frequentemente inventa subdivisões mais granulares (ex: 'multiplas_corretas.por_abrangencia',
    # 'gabarito_incorreto.por_erro_material', 'erro_factual.em_premissa'). Mapear para o eixo principal
    # equivalente em vez de descartar — preserva o sinal do scorecard.
    if eixo:
        if eixo in diretos:
            return diretos[eixo]
        try:
            return SubEixo(eixo).value
        except ValueError:
            pass
    # Último recurso: substring matching (o LLM usou variação não-prevista do nome canônico)
    canon_values = [se.value for se in SubEixo]
    for canon in canon_values:
        if canon in s or canon in sub:
            return canon
    return ""


def _e_sub_eixo_valido(nome: str) -> bool:
    return bool(_normalizar_nome_sub_eixo(nome))


def _estimar_score_de_tese(analise: dict, adversario: dict, tese_candidata: dict) -> int:
    """Score declarado da tese = max do valor dos sub_eixos sustentantes,
    em todas as nomenclaturas que o LLM possa ter usado (com ou sem prefixo de eixo)."""
    sub_eixos_canon = [
        _normalizar_nome_sub_eixo(s) for s in tese_candidata.get("sub_eixos_sustentantes", [])
    ]
    sub_eixos_canon = [s for s in sub_eixos_canon if s]

    # Indexar scores tanto pelo nome cru quanto pelo canônico
    scores: dict[str, int] = {}
    for s in analise.get("scores_preliminares", []):
        canon = _normalizar_nome_sub_eixo(s.get("sub_eixo", ""))
        valor = s.get("valor", 0)
        if canon:
            scores[canon] = max(scores.get(canon, 0), int(valor or 0))
    for aj in adversario.get("ajustes_de_score", []):
        canon = _normalizar_nome_sub_eixo(aj.get("sub_eixo", ""))
        ajustado = aj.get("score_ajustado")
        if canon and ajustado is not None:
            scores[canon] = int(ajustado)

    valores = [scores.get(se, 0) for se in sub_eixos_canon]
    return max(valores) if valores else 0


def _norm_dispositivo(d: str) -> str:
    """Normaliza referência a dispositivo legal para deduplicação.
    'Art. 1º, inciso I', 'Art. 1°', 'art 1, caput e incisos I a IX' → todos colapsam
    para 'art1' se não houver §/inciso específico discriminante.
    Quando há §X ou inciso Y específico, eles entram na chave."""
    import re as _re
    if not d:
        return ""
    s = d.lower().strip()
    art = _re.search(r"art\.?\s*(\d+)\s*[º°]?\s*(-?\s*[a-z])?", s)
    art_id = (art.group(1) + (art.group(2) or "").replace(" ", "").replace("-", "")) if art else ""
    par = _re.search(r"§+\s*(\d+)", s)
    par_id = par.group(1) if par else ""
    # Inciso específico só se citado isoladamente (não "incisos I a IX" — esse é genérico)
    inc = _re.search(r"inciso\s+([ivx]+)\b(?!\s*a\s+[ivx])", s)
    inc_id = inc.group(1) if inc else ""
    return f"art{art_id}p{par_id}i{inc_id}"


_CABECALHO_MARCADORES = (
    "presidência da república",
    "presidencia da republica",
    "casa civil",
    "secretaria-geral",
    "subchefia para assuntos jurídicos",
    "subchefia para assuntos juridicos",
    "texto compilado",
    "conversão da mpv",
    "conversao da mpv",
)


_AUTORES_LIVRO_PROIBIDOS = (
    "cochran", "neyman", "kish", "kalton", "lohr",
    "drucker", "kaplan", "norton", "deming", "porter",
    "fonseca", "morettin", "bussab",  # estatística br
    "meirelles", "di pietro", "carvalho filho", "bandeira de mello",  # adm br
    "alexandrino", "paulo", "marinela", "matheus carvalho",  # adm concursos
)


def _validar_afirmacoes_sobre_edital(prosa: str, edital_texto: str) -> list[str]:
    """Detecta possível alucinação sobre o conteúdo do edital. Heurística em três passos:

    1. **Strings entre aspas próximas de 'edital'**: se a prosa cita uma string entre
       aspas dentro de uma janela de 200 chars do termo 'edital'/'conteúdo programático',
       essa string deve aparecer (palavras-chave, com tolerância) no edital real.
    2. **Itens numerados do edital**: 'item X.Y do edital' / 'no item 5.3' deve ter o
       número localizado no edital.
    3. **Afirmação direta sem aspas + verbo afirmativo**: 'o edital menciona X', 'o
       conteúdo programático prevê Y' — extrai X/Y depois do verbo e checa palavras-chave.

    Negações ('o edital NÃO menciona X') são ignoradas — negação verifica-se apenas pela
    ausência, e ausência confirmada não é alucinação.

    Retorna lista de problemas (descrição). Vazia = ok.
    """
    import re as _re
    if not prosa or not edital_texto:
        return []

    edital_norm = edital_texto.lower()

    def _palavras_chave(s: str) -> list[str]:
        """Extrai palavras de 5+ chars, ignorando conectores comuns."""
        stopwords = {
            "como", "para", "sobre", "entre", "ainda", "apenas", "somente",
            "deve", "pode", "esta", "este", "essa", "esse", "tema", "forma",
            "geral", "genérica", "generica", "modo", "termos", "questão",
            "questao", "alunos", "candidato", "questões", "questoes",
            "menciona", "mencionar", "prevê", "preve", "prever", "limita",
        }
        return [
            w.lower() for w in _re.findall(r"\b[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]{5,}\b", s)
            if w.lower() not in stopwords
        ]

    def _trecho_alucinado(trecho: str) -> tuple[bool, list[str]]:
        """True se o trecho atribuído ao edital é provavelmente alucinação.
        Estratégia em duas camadas:
        1. Substring isolado: se >50% das palavras-chave estão ausentes, é alucinação.
        2. Proximidade: mesmo que cada palavra apareça em algum lugar, se nenhum par de
           palavras-chave consecutivas aparece junto (dentro de 60 chars) no edital,
           o trecho não bate de fato — palavras estão dispersas em contextos não relacionados.
        """
        palavras = _palavras_chave(trecho)
        if len(palavras) < 2:
            return False, []
        ausentes = [p for p in palavras if p not in edital_norm]
        if len(ausentes) / len(palavras) > 0.5:
            return True, ausentes

        # Camada 2: proximidade. Para cada par adjacente no trecho original,
        # verificar se aparecem dentro de uma janela de 60 chars no edital,
        # em qualquer ordem.
        import re as _re_local
        algum_par_proximo = False
        for i in range(len(palavras) - 1):
            p1, p2 = palavras[i], palavras[i + 1]
            # Padrão: p1 ... p2 (até 60 chars no meio) OU p2 ... p1
            patt = _re_local.compile(
                rf"\b{_re_local.escape(p1)}\b.{{0,60}}?\b{_re_local.escape(p2)}\b|"
                rf"\b{_re_local.escape(p2)}\b.{{0,60}}?\b{_re_local.escape(p1)}\b",
                _re_local.IGNORECASE | _re_local.DOTALL,
            )
            if patt.search(edital_norm):
                algum_par_proximo = True
                break
        if not algum_par_proximo:
            return True, [f"(palavras presentes mas dispersas; nenhum par adjacente está próximo no edital)"]
        return False, []

    problemas: list[str] = []
    vistos: set[str] = set()

    # Passo 1: strings entre aspas próximas de "edital"
    # Procura padrões como: ...edital...['"]TRECHO['"]... (em qualquer ordem dentro de 200 chars)
    rx_aspas = _re.compile(r"['\"]([^'\"]{10,250})['\"]")
    rx_edital = _re.compile(r"(?:edital|conte[uú]do\s+program[aá]tico)", _re.IGNORECASE)
    # Padrão para detectar trecho que cruza fim de sentença (match errado de pares de aspas)
    rx_fim_sentenca = _re.compile(r"\.\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]")
    # Padrão para detectar trecho que está sendo citado de norma (não do edital)
    rx_norma_proxima = _re.compile(
        r"\b(Lei|Decreto|LC|Lei\s+Complementar|art\.?|§|inciso|alínea|caput|portaria|resolução|"
        r"Constituição|CF/?\d*|CDC|CTN|CPC|CC|CP|CLT)\b",
        _re.IGNORECASE,
    )
    for m_quote in rx_aspas.finditer(prosa):
        trecho = m_quote.group(1).strip()
        # Verifica proximidade com 'edital' (até 200 chars antes)
        ini = max(0, m_quote.start() - 200)
        fim = min(len(prosa), m_quote.end() + 50)
        contexto = prosa[ini:fim]
        if not rx_edital.search(contexto):
            continue
        # Filtro 1: se o trecho atravessa fim de sentença (". A"), provavelmente foi
        # match cruzado de pares de aspas (um abre, outro fecha, mas são citações diferentes
        # com prosa no meio). Falso positivo. Pular.
        if rx_fim_sentenca.search(trecho):
            continue
        # Filtro 2: contexto IMEDIATO antes da aspa (até 60 chars) — se tem referência a
        # norma específica (Lei, Decreto, art., §, etc.), é citação da norma, não do edital.
        contexto_curto = prosa[max(0, m_quote.start()-60):m_quote.start()]
        if rx_norma_proxima.search(contexto_curto):
            continue
        # Filtro 3: negação — "edital NÃO menciona X" é verificável pela ausência, OK
        contexto_neg = contexto_curto.lower()
        if any(neg in contexto_neg for neg in [" não ", " nao ", " sem ", " inexistente ", "ausência", "ausencia"]):
            continue
        chave = trecho[:50].lower()
        if chave in vistos:
            continue
        vistos.add(chave)
        alucinou, ausentes = _trecho_alucinado(trecho)
        if alucinou:
            problemas.append(
                f"trecho atribuído ao edital entre aspas — '{trecho[:80]}{'...' if len(trecho)>80 else ''}' — "
                f"não tem confirmação literal. Palavras-chave ausentes: {ausentes[:5]}"
            )

    # Passo 2: "item X.Y do edital" — verifica se o número aparece no edital
    rx_item = _re.compile(r"item\s+(\d+(?:\.\d+)*)\s+(?:do\s+|deste\s+|desse\s+)?(?:edital|conte[uú]do\s+program[aá]tico|programa)?", _re.IGNORECASE)
    for m_it in rx_item.finditer(prosa):
        # Verifica proximidade com "edital" (até 100 chars depois)
        contexto = prosa[m_it.start():min(len(prosa), m_it.end()+100)]
        if not rx_edital.search(contexto):
            continue
        num = m_it.group(1)
        if num not in edital_texto:
            problemas.append(f"referência a item {num} do edital — item não localizado no texto fornecido")

    # Passo 3: "edital menciona/prevê X" sem aspas — verbo afirmativo + complemento
    rx_afirm = _re.compile(
        r"(?:o\s+|esse\s+|este\s+|do\s+|no\s+)?edital\b[^.\n]{0,40}?(?:limita-se\s+a\s+|apenas\s+|somente\s+|t[ãa]o\s+somente\s+)?"
        r"(?:mencion[aoá][r]?|cit[aoá][r]?|prev[êe]r?|disp[ôõo][er]+|inclui[r]?|estabelec[eo][r]?|trat[aoá][r]?|determin[aoá][r]?)"
        r"\s+(?:expressamente\s+|literalmente\s+)?(?!que\s+não\s+)([^\.\n;]{15,200})",
        _re.IGNORECASE,
    )
    for m_af in rx_afirm.finditer(prosa):
        complemento = m_af.group(1).strip().rstrip(",.;:'\"")
        # Tolera negação dentro do complemento ("o edital prevê que NÃO há...")
        comp_lower = complemento.lower()
        if any(comp_lower.startswith(neg) for neg in ["não ", "nao ", "que não", "que nao"]):
            continue
        chave = complemento[:50].lower()
        if chave in vistos:
            continue
        vistos.add(chave)
        alucinou, ausentes = _trecho_alucinado(complemento)
        if alucinou:
            problemas.append(
                f"afirmação sobre o edital — 'edital ... {complemento[:80]}{'...' if len(complemento)>80 else ''}' — "
                f"sem confirmação literal. Palavras-chave ausentes: {ausentes[:5]}"
            )

    return problemas


def _detalhe_citacao_inverificavel(prosa: str) -> str:
    """Diz qual padrão fez o guardrail rejeitar a prosa (para diagnóstico)."""
    import re as _re
    if not prosa:
        return "prosa vazia"
    t = prosa.lower()
    for autor in _AUTORES_LIVRO_PROIBIDOS:
        if _re.search(rf"\b{autor}\b", t):
            return f"autor de livro proibido: {autor!r}"
    if _re.search(r"\(p\.\s*\d+\)", t):
        return "número de página de obra física '(p. NN)'"
    if _re.search(r"abnt\s+nbr\s+\d", t):
        return "norma técnica ABNT (geralmente paga, sem URL)"
    eventos_historicos = (
        "conferência", "conferencia", "declaração", "declaracao",
        "cúpula", "cupula", "convenção", "convencao", "tratado",
        "encontro", "acordo de", "congresso", "carta de", "protocolo de",
        "agenda", "pacto de",
    )
    for m in _re.finditer(r"[A-ZÁÉÍÓÚ][a-záéíóúç]+\s*\(\s*(19|20)\d{2}\s*\)", prosa):
        contexto_antes = prosa[max(0, m.start() - 60):m.start()].lower()
        if any(ev in contexto_antes for ev in eventos_historicos):
            continue
        if _re.search(r"(art\.?|lei|decreto|lc|emenda|ec)\s*$", contexto_antes.strip()):
            continue
        return f"padrão acadêmico 'Autor (ano)' detectado em '{m.group()}'"
    bandeiras = (
        "literatura especializada", "doutrina dominante", "doutrina majoritária",
        "manuais de referência", "tratado clássico", "obra de referência",
        "consolidada desde os trabalhos seminais",
    )
    for b in bandeiras:
        if b in t:
            return f"frase-bandeira de doutrina inverificável: {b!r}"
    return "padrão de citação não-Planalto detectado"


def _contem_citacao_inverificavel(prosa: str) -> bool:
    """Detecta assinatura de citação acadêmica/livro sem URL verificável.
    Esses padrões são vedados pelo MVP — toda fonte precisa ser online (Tier A1-A5).

    Critérios:
    - Padrão "Autor (ano)" com ano entre 1900-2099 (assinatura de citação acadêmica)
    - Menção literal a autor de livro proibido conhecido
    - "(p. NN)" — referência a página de obra física
    - "ABNT NBR" — norma técnica geralmente paga
    - Aspas com texto em inglês (livro estrangeiro)
    - Frases-bandeira: "literatura especializada", "doutrina dominante", "manuais de referência"
    """
    import re as _re
    if not prosa:
        return False
    t = prosa.lower()

    # Autor de livro proibido
    for autor in _AUTORES_LIVRO_PROIBIDOS:
        if _re.search(rf"\b{autor}\b", t):
            return True

    # "(p. NN)" — número de página de obra física
    if _re.search(r"\(p\.\s*\d+\)", t):
        return True

    # ABNT NBR XXXX:YYYY
    if _re.search(r"abnt\s+nbr\s+\d", t):
        return True

    # "Autor (ano)" — capitalize-Word + (4-digit-year). Ex.: "Cochran (1977)"
    # Filtra para evitar pegar "Lei nº X (1990)" — exige nome com letra maiúscula seguida de "(ano)".
    # Mas NÃO flagra quando o contexto imediato indica evento/marco histórico
    # (ex.: "Conferência de Estocolmo (1972)", "Declaração do Rio (1992)") — esses são
    # referências factuais, não citações acadêmicas inverificáveis.
    eventos_historicos = (
        "conferência", "conferencia", "declaração", "declaracao",
        "cúpula", "cupula", "convenção", "convencao", "tratado",
        "encontro", "acordo de", "congresso", "carta de", "protocolo de",
        "agenda", "pacto de", "resolução onu", "resolucao onu",
    )
    for m in _re.finditer(r"[A-ZÁÉÍÓÚ][a-záéíóúç]+\s*\(\s*(19|20)\d{2}\s*\)", prosa):
        contexto_antes = prosa[max(0, m.start() - 60):m.start()].lower()
        if any(ev in contexto_antes for ev in eventos_historicos):
            continue  # referência histórica/factual, não citação acadêmica
        # Também ignora se há "art." ou número de lei imediatamente antes (já tratado, mas reforço)
        if _re.search(r"(art\.?|lei|decreto|lc|emenda|ec)\s*$", contexto_antes.strip()):
            continue
        return True

    # Aspas em inglês (heurística: 6+ palavras inglesas em sequência dentro de aspas)
    aspas_en = _re.findall(r"['\"]([^'\"]{20,})['\"]", prosa)
    palavras_en = {
        "the", "of", "and", "to", "in", "is", "for", "with", "without",
        "samples", "sampling", "estimates", "selection", "probability",
        "valid", "basis", "inference", "statistical", "design", "based",
    }
    for trecho_aspas in aspas_en:
        tokens = _re.findall(r"\b[a-z]+\b", trecho_aspas.lower())
        if sum(1 for tok in tokens if tok in palavras_en) >= 4:
            return True

    # Frases-bandeira de doutrina inverificável
    bandeiras = (
        "literatura especializada estabelece",
        "literatura especializada é",
        "doutrina dominante",
        "doutrina majoritária",
        "manuais de referência",
        "tratado clássico",
        "obra de referência",
        "consolidada desde os trabalhos seminais",
    )
    for b in bandeiras:
        if b in t:
            return True

    return False


def _podar_cabecalho_institucional(trecho: str) -> str:
    """Remove linhas de cabeçalho institucional do início do trecho, devolvendo o
    conteúdo útil (artigo/parágrafo/inciso). Útil quando o LLM envia cabeçalho +
    dispositivo na mesma string — em vez de descartar tudo, ficamos com o dispositivo.

    Estratégia: itera as linhas; descarta linhas iniciais que batem com marcadores
    institucionais OU que são apenas título da norma ("LEI Nº X", "DECRETO Nº Y",
    "DE 19 DE OUTUBRO DE 2006", etc.); para de podar quando encontra a primeira linha
    que parece dispositivo (Art./§/inciso/parágrafo) ou conteúdo substantivo (texto longo).
    """
    if not trecho:
        return ""
    linhas = trecho.split("\n")
    poda_ate = 0
    padroes_titulo = (
        # Linha curta com só "LEI Nº..." ou "DECRETO Nº..." sem texto após
        "lei nº", "decreto nº", "lei complementar nº", "lei n°", "decreto n°",
        "de 19 de", "de 20 de", "de 21 de",  # datas comuns "DE X DE MÊS DE ANO"
    )
    for i, linha in enumerate(linhas):
        l = linha.strip().lower()
        if not l:
            continue
        # Para a poda assim que encontra dispositivo
        if l.startswith(("art.", "art ", "artigo", "§", "parágrafo", "paragrafo")):
            poda_ate = i
            break
        # Bate com marcador institucional ou parece linha de título de norma
        if any(m in l for m in _CABECALHO_MARCADORES):
            poda_ate = i + 1
            continue
        if any(p in l for p in padroes_titulo) and len(l) < 80:
            poda_ate = i + 1
            continue
        # Linha curta com palavras todas em CAIXA ALTA — provável cabeçalho
        if linha.strip() == linha.strip().upper() and len(linha.strip()) < 80 and any(c.isalpha() for c in linha):
            poda_ate = i + 1
            continue
        # Conteúdo substantivo — para a poda
        break
    return "\n".join(linhas[poda_ate:]).strip()


def _e_cabecalho_planalto(trecho: str) -> bool:
    """Detecta se o trecho extraído é apenas cabeçalho institucional da página
    do Planalto (Presidência > Casa Civil > Subchefia...) ao invés do dispositivo.
    Critério: 60%+ das linhas não-vazias batem com marcadores de cabeçalho, OU
    o trecho não contém 'Art.' / 'art.'."""
    if not trecho or len(trecho.strip()) < 20:
        return True
    t = trecho.lower()
    linhas = [l.strip() for l in t.split("\n") if l.strip()]
    if not linhas:
        return True
    bate = sum(1 for l in linhas if any(m in l for m in _CABECALHO_MARCADORES))
    if bate / len(linhas) >= 0.5:
        return True
    # Se não tem marcador de artigo, suspeito (mas pode ser ementa válida — não rejeitar só por isso)
    if "art." not in t and "art " not in t and "artigo" not in t:
        # Apenas rejeitar se também não tem "§" ou "inciso" — aí é mesmo só cabeçalho/ementa
        if "§" not in t and "inciso" not in t and "parágrafo" not in t and "paragrafo" not in t:
            return True
    return False
