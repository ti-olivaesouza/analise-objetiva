"""
Gera PDF do manual do sistema a partir do SKILL.md.

Uso:
    python gerar_manual_pdf.py [caminho_saida.pdf]
"""
import re
import sys
from pathlib import Path

from markdown_pdf import MarkdownPdf, Section


SKILL_PATH = Path.home() / ".claude" / "skills" / "analise-de-questao" / "SKILL.md"


CSS_STYLE = """
body {
    font-family: Helvetica, Arial, sans-serif;
    font-size: 11pt;
    line-height: 1.5;
    color: #222;
}

h1 {
    font-size: 22pt;
    color: #1a3d5c;
    border-bottom: 3px solid #1a3d5c;
    padding-bottom: 8px;
    margin-top: 24pt;
    margin-bottom: 12pt;
}

h2 {
    font-size: 16pt;
    color: #2c5f8a;
    margin-top: 18pt;
    margin-bottom: 8pt;
    border-bottom: 1px solid #ccc;
    padding-bottom: 4px;
}

h3 {
    font-size: 13pt;
    color: #2c5f8a;
    margin-top: 14pt;
    margin-bottom: 6pt;
}

h4 {
    font-size: 11.5pt;
    color: #2c5f8a;
    margin-top: 10pt;
    margin-bottom: 4pt;
}

p {
    margin: 6pt 0;
    text-align: justify;
}

ul, ol {
    margin: 6pt 0 6pt 20pt;
}

li {
    margin: 2pt 0;
}

code {
    font-family: Courier, monospace;
    background-color: #f3f3f3;
    padding: 1px 4px;
    font-size: 10pt;
}

pre {
    background-color: #f8f8f8;
    border-left: 3px solid #1a3d5c;
    padding: 10px;
    font-size: 9.5pt;
    font-family: Courier, monospace;
}

blockquote {
    border-left: 3px solid #999;
    background-color: #f9f9f9;
    padding: 8px 14px;
    margin: 10pt 0;
    color: #555;
    font-style: italic;
}

table {
    border-collapse: collapse;
    margin: 10pt 0;
    font-size: 10pt;
    width: 100%;
}

th {
    background-color: #1a3d5c;
    color: white;
    padding: 6px 10px;
    text-align: left;
    border: 1px solid #1a3d5c;
}

td {
    padding: 5px 10px;
    border: 1px solid #ddd;
    vertical-align: top;
}

strong {
    color: #1a3d5c;
}

hr {
    border: none;
    border-top: 2px solid #ddd;
    margin: 16pt 0;
}
"""


CAPA_MD = """# Manual do Sistema

## Analisador de Anulação de Questões de Concurso Público

---

**Versão 2.0** — Documento conceitual consolidado

Ferramenta de análise automatizada de questões de concurso público brasileiro para identificação de vícios que justifiquem recurso administrativo ou ação judicial de anulação.

---

Opera sob cinco princípios fundamentais:

1. **Verificabilidade** — só fontes públicas online como sustentação principal
2. **Enumeração honesta** — todo vício é registrado, mesmo fraco
3. **Separação raciocinar/fundamentar** — nunca citar de memória
4. **Argumento minimamente viável** — uma tese forte vale mais que cinco fracas
5. **Humano decide, sistema analisa** — revisão humana antes do protocolo
"""


def limpar_frontmatter(md_text: str) -> str:
    if md_text.startswith("---"):
        fim = md_text.find("---", 3)
        if fim > 0:
            md_text = md_text[fim + 3:].lstrip()
    return md_text


def limpar_conteudo_skill(md_text: str) -> str:
    """Remove seções específicas da skill (protocolo de invocação, título 'Skill')."""
    md_text = re.sub(r"^# Análise de Questão — Skill\s*\n", "", md_text)
    md_text = re.sub(
        r"## Protocolo de invoca[cç][aã]o.*?(?=^# )",
        "",
        md_text,
        flags=re.DOTALL | re.MULTILINE,
    )
    return md_text


def gerar_pdf(md_path: Path, pdf_path: Path):
    md_raw = md_path.read_text(encoding="utf-8")
    md_content = limpar_frontmatter(md_raw)
    md_content = limpar_conteudo_skill(md_content)

    pdf = MarkdownPdf(toc_level=2, optimize=True)
    pdf.meta["title"] = "Manual do Analisador de Anulação de Questões"
    pdf.meta["author"] = "Sistema de Análise Jurídica"
    pdf.meta["subject"] = "Análise de questões de concurso público para anulação"

    pdf.add_section(Section(CAPA_MD, toc=False), user_css=CSS_STYLE)
    pdf.add_section(Section(md_content, toc=True), user_css=CSS_STYLE)

    pdf.save(str(pdf_path))
    print(f"[OK] PDF gerado: {pdf_path}")
    print(f"     Tamanho: {pdf_path.stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("Manual_Analisador_Anulacao_Questoes.pdf")
    if not SKILL_PATH.exists():
        print(f"[ERRO] SKILL.md nao encontrado em {SKILL_PATH}", file=sys.stderr)
        sys.exit(1)
    gerar_pdf(SKILL_PATH, destino.resolve())
