"""
Interface web do Analisador de Anulação de Questões.

Como rodar:
    streamlit run app.py
"""
import io
import os
import re
import sys
import tempfile
import time
import traceback
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from analisador.claude_client import ClaudeClient
from analisador.models import Parecer
from analisador.output import gerar_documento_consolidado
from analisador.pipeline import Pipeline
from analisador.validators import validar_documento_consolidado


def _fmt_dur(s: float) -> str:
    """Formata duração em segundos como '1m 23s' ou '45s'."""
    s = max(0, int(round(s)))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m {s:02d}s"


def _proximo_numero_output(output_root: Path) -> int:
    """Detecta o maior número usado em arquivos anulacoes_N.docx dentro de output/
    e retorna o próximo. Garante numeração sequencial mesmo entre execuções."""
    if not output_root.exists():
        return 1
    maior = 0
    pattern = re.compile(r"anulacoes_?(\d+)\.docx$", re.IGNORECASE)
    for p in output_root.rglob("anulacoes*.docx"):
        m = pattern.search(p.name)
        if m:
            maior = max(maior, int(m.group(1)))
    return maior + 1


load_dotenv()


st.set_page_config(
    page_title="Analisador de Anulação de Questões",
    page_icon="⚖️",
    layout="wide",
    initial_sidebar_state="expanded",
)


def init_session_state():
    defaults = {
        "pareceres": None,
        "prova": None,
        "diagnostico": None,
        "log_execucao": "",
        "doc_path": None,
        "erro": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


init_session_state()


# ---------------------- SIDEBAR ----------------------
with st.sidebar:
    st.markdown("## Configurações")

    default_key = os.environ.get("ANTHROPIC_API_KEY", "")
    mostrar_key = default_key and not default_key.startswith("sk-ant-xxx")
    api_key = st.text_input(
        "Chave da API Anthropic",
        type="password",
        value=default_key if mostrar_key else "",
        help="Obtenha em console.anthropic.com/settings/keys",
    )

    modelo = st.selectbox(
        "Modelo Claude",
        options=["claude-sonnet-4-5", "claude-opus-4-5", "claude-haiku-4-5"],
        index=0,
    )

    st.divider()
    st.markdown("## Sobre")
    st.markdown(
        "Esta ferramenta analisa questões de concurso público para identificar "
        "vícios aptos a fundamentar recurso administrativo ou ação judicial de "
        "anulação.\n\n"
        "Opera sob cinco princípios: **verificabilidade**, **enumeração honesta**, "
        "**separação raciocinar/fundamentar**, **argumento minimamente viável** e "
        "**humano decide, sistema analisa**."
    )


# ---------------------- CABEÇALHO ----------------------
st.title("⚖️ Analisador de Anulação de Questões")
st.caption(
    "CNU, ENEM, concursos públicos federais — identificação automatizada de vícios com fundamentação verificável"
)


# ---------------------- UPLOADS ----------------------
def _slot_pdf(label: str, key_upload: str):
    """Renderiza um file_uploader e retorna (bytes, nome) ou (None, None)."""
    upload = st.file_uploader(label, type=["pdf"], key=key_upload)
    if upload is not None:
        return upload.getvalue(), upload.name
    return None, None


st.markdown("### 1. Envio dos documentos")

col1, col2, col3 = st.columns(3)
with col1:
    bytes_caderno, nome_caderno = _slot_pdf("Caderno de prova", "up_caderno")
with col2:
    bytes_gabarito, nome_gabarito = _slot_pdf("Gabarito oficial", "up_gabarito")
with col3:
    bytes_edital, nome_edital = _slot_pdf("Edital do concurso", "up_edital")


# ---------------------- CONFIGURAÇÃO DA ANÁLISE ----------------------
st.markdown("### 2. Configuração da análise")

col_a, col_b = st.columns([2, 3])
with col_a:
    questoes_input = st.text_input(
        "Questões a analisar",
        placeholder="ex: 31, 46, 85 (vazio = todas)",
        help="Deixe em branco para analisar todas as questões detectadas",
    )
with col_b:
    titulo = st.text_input(
        "Título do concurso (para a capa)",
        placeholder="ex: CNU 2 — Bloco 5 Administração",
    )


# ---------------------- BOTÃO DE AÇÃO ----------------------
st.markdown("### 3. Execução")

pronto = bool(bytes_caderno and bytes_gabarito and bytes_edital and api_key)
if not pronto:
    pendencias = []
    if not bytes_caderno:
        pendencias.append("caderno de prova")
    if not bytes_gabarito:
        pendencias.append("gabarito")
    if not bytes_edital:
        pendencias.append("edital")
    if not api_key:
        pendencias.append("API key da Anthropic (barra lateral)")
    if pendencias:
        st.info("Aguardando: " + ", ".join(pendencias))

executar = st.button("▶ Analisar", type="primary", disabled=not pronto, use_container_width=False)


# ---------------------- EXECUÇÃO ----------------------
if executar:
    st.session_state.erro = None
    st.session_state.pareceres = None

    with tempfile.TemporaryDirectory(prefix="analisador_") as tmpdir:
        tmp = Path(tmpdir)
        caderno_path = tmp / "caderno.pdf"
        gabarito_path = tmp / "gabarito.pdf"
        edital_path = tmp / "edital.pdf"
        caderno_path.write_bytes(bytes_caderno)
        gabarito_path.write_bytes(bytes_gabarito)
        edital_path.write_bytes(bytes_edital)

        numeros = None
        if questoes_input.strip():
            try:
                numeros = [int(x.strip()) for x in questoes_input.split(",") if x.strip().isdigit()]
            except ValueError:
                st.error("Formato inválido em 'Questões a analisar'. Use números separados por vírgula.")
                st.stop()

        output_dir = tmp / "output"
        output_dir.mkdir()

        log_buffer = io.StringIO()
        progress_area = st.empty()
        status = st.status("Iniciando pipeline...", expanded=True)

        try:
            os.environ["ANTHROPIC_API_KEY"] = api_key
            os.environ["ANTHROPIC_MODEL"] = modelo

            with redirect_stdout(log_buffer):
                claude = ClaudeClient(api_key=api_key, model=modelo)
                pipeline = Pipeline(
                    caderno_path=str(caderno_path),
                    gabarito_path=str(gabarito_path),
                    edital_path=str(edital_path),
                    claude=claude,
                    output_dir=str(output_dir),
                )

                status.update(label="[Fase 1-3] Preparação (ingestão, parsing, edital)...")
                texto_caderno, banca = pipeline.fase_1_ingestao()
                prova = pipeline.fase_2_parsing_tipo(texto_caderno, banca, numeros)
                pipeline.fase_3_indexacao_edital()
                progress_area.info(f"Banca detectada: **{banca}** · Tipos: **{', '.join(prova.tipos)}** · Questões parseadas: **{len(prova.questoes)}**")

                if numeros:
                    prova.questoes = [q for q in prova.questoes if q.numero in numeros]

                if not prova.questoes:
                    status.update(label="Nenhuma questão extraída", state="error")
                    st.error("Nenhuma questão foi extraída do caderno. Verifique o PDF.")
                    st.stop()

                pareceres = []
                total = len(prova.questoes)

                # Progress bar + ETA visível ao usuário
                progress_bar = progress_area.progress(0.0, text=f"Analisando questão 1 de {total}...")
                eta_caption = st.empty()
                t_inicio = time.monotonic()

                for i, q in enumerate(prova.questoes, 1):
                    status.update(label=f"[{i}/{total}] Analisando questão {q.numero} ({q.tipo_prova})...")
                    t_q_inicio = time.monotonic()
                    try:
                        parecer = pipeline.analisar_questao(q)
                        pareceres.append(parecer)
                    except Exception as e:
                        # Q falhou: criar stub com aviso visível em vez de silenciar.
                        # Usuário deve ver TODA questão pedida, mesmo as que deram erro.
                        log_buffer.write(f"\n[ERRO Q{q.numero}] {e}\n{traceback.format_exc()}\n")
                        from analisador.models import Tese, SubEixo
                        tese_stub = Tese(
                            tipo="principal",
                            descricao=f"⚠ Erro durante análise automática: {str(e)[:200]}. Verificação manual necessária.",
                            sub_eixos_sustentantes=[],
                            fontes=[],
                            score_declarado=0,
                            score_final=0,
                        )
                        parecer_stub = Parecer(
                            questao=q,
                            scores=[],
                            teses=[tese_stub],
                            analise_tecnica_prosa="",
                        )
                        pareceres.append(parecer_stub)

                    # Atualiza progress + ETA
                    elapsed = time.monotonic() - t_inicio
                    avg_per_q = elapsed / i
                    restantes = total - i
                    eta_seg = avg_per_q * restantes
                    progress_bar.progress(
                        i / total,
                        text=f"Questão {i} de {total} concluída · {q.numero} levou {time.monotonic()-t_q_inicio:.0f}s",
                    )
                    if restantes > 0:
                        eta_caption.caption(
                            f"⏱ Decorrido: {_fmt_dur(elapsed)} · Média por questão: {_fmt_dur(avg_per_q)} · ETA: {_fmt_dur(eta_seg)} restantes"
                        )
                    else:
                        eta_caption.caption(f"⏱ Tempo total: {_fmt_dur(elapsed)} ({total} questões em {_fmt_dur(avg_per_q)} cada em média)")

                status.update(label="Validando e gerando documento consolidado...")
                diagnostico = validar_documento_consolidado(pareceres)

                output_root = Path("./output")
                output_root.mkdir(parents=True, exist_ok=True)
                proximo_n = _proximo_numero_output(output_root)
                persist_dir = output_root / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_n{proximo_n}"
                persist_dir.mkdir(parents=True, exist_ok=True)
                doc_path = persist_dir / f"anulacoes_{proximo_n}.docx"
                # Diagnóstico técnico provisório no docx — controle via env var.
                # Default true enquanto estabilizamos; mude para "false" quando maduro.
                mostrar_diag = os.environ.get("MOSTRAR_DIAGNOSTICO_TECNICO", "true").lower() == "true"
                gerar_documento_consolidado(
                    pareceres, prova, str(doc_path), titulo,
                    diagnostico=pipeline.diagnostico if mostrar_diag else None,
                    incluir_diagnostico=mostrar_diag,
                )

            st.session_state.pareceres = pareceres
            st.session_state.prova = prova
            st.session_state.diagnostico = diagnostico
            st.session_state.log_execucao = log_buffer.getvalue()
            st.session_state.doc_path = str(doc_path)

            status.update(label=f"✓ Concluído — {diagnostico['total_analisadas']} questão(ões) com parecer", state="complete")

        except Exception as e:
            tb = traceback.format_exc()
            st.session_state.erro = f"{e}\n\n{tb}"
            st.session_state.log_execucao = log_buffer.getvalue()
            status.update(label=f"❌ Erro: {e}", state="error")


# ---------------------- RESULTADOS ----------------------
if st.session_state.erro:
    st.error("**Erro na execução:**")
    st.code(st.session_state.erro, language="text")
    if st.session_state.log_execucao:
        with st.expander("Log completo da execução"):
            st.code(st.session_state.log_execucao, language="text")

elif st.session_state.pareceres:
    pareceres = st.session_state.pareceres
    diag = st.session_state.diagnostico

    st.divider()
    st.markdown("## Resultados")

    st.metric("Questões com parecer", diag["total_analisadas"])

    tab1, tab2, tab3 = st.tabs(["📥 Download", "📋 Pareceres", "🔍 Log"])

    with tab1:
        st.markdown("### Documento consolidado")
        st.caption("Inclui todos os pareceres em prosa argumentativa e o scorecard completo no apêndice.")
        if st.session_state.doc_path and Path(st.session_state.doc_path).exists():
            with open(st.session_state.doc_path, "rb") as f:
                st.download_button(
                    "📄 Baixar documento consolidado (DOCX)",
                    f.read(),
                    file_name=Path(st.session_state.doc_path).name,
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                )
        out_dir_persisted = Path(st.session_state.doc_path).parent if st.session_state.doc_path else None
        if out_dir_persisted:
            st.caption(f"Arquivo persistido em: `{out_dir_persisted}`")

    with tab2:
        st.markdown(f"### {len(pareceres)} questão(ões) com parecer")
        st.caption("Toda questão analisada gera parecer. O score indica força do argumento; a triagem é do advogado.")
        for p in sorted(pareceres, key=lambda x: x.questao.numero):
            q = p.questao
            tipo = f" — {q.tipo_prova}" if q.tipo_prova and q.tipo_prova != "ÚNICO" else ""
            with st.expander(f"Questão {q.numero}{tipo} — score {p.score_tese_principal}", expanded=False):
                st.markdown(f"**Gabarito oficial:** `{q.gabarito_oficial or '[NÃO IDENTIFICADO]'}`")

                st.markdown("**Enunciado:**")
                st.markdown(q.enunciado)
                if q.alternativas:
                    st.markdown("**Alternativas:**")
                    for a in q.alternativas:
                        st.markdown(f"- ({a.letra}) {a.texto}")

                tese_principal = next((t for t in p.teses if t.tipo == "principal"), None)
                if tese_principal:
                    st.markdown("**Tese principal:**")
                    st.markdown(tese_principal.descricao)
                    st.markdown(f"Score: **{tese_principal.score_final}**")

                st.markdown("**Análise técnica:**")
                if p.analise_tecnica_prosa:
                    st.markdown(p.analise_tecnica_prosa)
                else:
                    st.warning(
                        "⚠ Análise técnica fundamentada não foi produzida. "
                        "Os scores do scorecard sinalizam o vício; verificação manual é necessária."
                    )

                with st.expander("Scorecard desta questão"):
                    scorecard_data = [
                        {"Sub-eixo": s.sub_eixo.value, "Score": s.valor, "Justificativa": s.justificativa}
                        for s in p.scores
                    ]
                    st.dataframe(pd.DataFrame(scorecard_data), use_container_width=True, hide_index=True)

    with tab3:
        st.markdown("### Log completo da execução")
        st.code(st.session_state.log_execucao or "(vazio)", language="text")

        if diag.get("problemas_detectados"):
            st.markdown("### Problemas detectados pelos guardrails")
            for num, probs in diag["problemas_detectados"].items():
                st.warning(f"**Q{num}:**\n\n" + "\n".join(f"- {p}" for p in probs))

else:
    st.divider()
    st.markdown(
        "_Envie os três PDFs, configure a chave de API na barra lateral "
        "e clique em **Analisar** para iniciar._"
    )
