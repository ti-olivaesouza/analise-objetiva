import re
from pathlib import Path

import pdfplumber
import fitz  # PyMuPDF

from .models import BoundingBox


def extrair_texto(pdf_path: str) -> str:
    with pdfplumber.open(pdf_path) as pdf:
        paginas = [_extrair_texto_pagina_layout_aware(p) for p in pdf.pages]
    return "\n\n".join(paginas)


def extrair_texto_por_pagina(pdf_path: str) -> list[str]:
    with pdfplumber.open(pdf_path) as pdf:
        return [_extrair_texto_pagina_layout_aware(p) for p in pdf.pages]


def _extrair_texto_pagina_layout_aware(page) -> str:
    """
    Extrai texto da página detectando layout de colunas automaticamente.
    PDFs de prova em duas colunas precisam de extração separada por coluna,
    senão linhas das duas colunas são concatenadas e o conteúdo fica embaralhado.
    """
    palavras = page.extract_words()
    if not palavras:
        return page.extract_text() or ""

    largura = page.width
    meio = largura / 2

    palavras_esq = [w for w in palavras if w["x0"] < meio - 5]
    palavras_dir = [w for w in palavras if w["x0"] >= meio - 5]

    if len(palavras) > 30 and len(palavras_esq) >= 15 and len(palavras_dir) >= 15:
        razao = min(len(palavras_esq), len(palavras_dir)) / max(
            len(palavras_esq), len(palavras_dir)
        )
        if razao >= 0.25:
            return (
                _ordenar_palavras_em_texto(palavras_esq)
                + "\n\n"
                + _ordenar_palavras_em_texto(palavras_dir)
            )

    return page.extract_text() or ""


def _ordenar_palavras_em_texto(palavras: list, tolerancia_linha: float = 3.0) -> str:
    """
    Agrupa palavras em linhas usando posição vertical (top) com tolerância,
    depois ordena cada linha por posição horizontal (x0).
    """
    if not palavras:
        return ""

    linhas: dict[float, list] = {}
    for w in palavras:
        chave = round(w["top"] / tolerancia_linha) * tolerancia_linha
        linhas.setdefault(chave, []).append(w)

    saida = []
    for chave in sorted(linhas.keys()):
        linha_ordenada = sorted(linhas[chave], key=lambda w: w["x0"])
        saida.append(" ".join(w["text"] for w in linha_ordenada))
    return "\n".join(saida)


def e_pdf_escaneado(pdf_path: str, amostra_paginas: int = 3) -> bool:
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:amostra_paginas]:
            texto = page.extract_text() or ""
            if len(texto.strip()) > 50:
                return False
    return True


def detectar_banca(texto_caderno: str) -> str:
    # Janela maior — alguns PDFs colocam a marca da banca apenas no rodapé/final
    texto_upper = texto_caderno[:8000].upper()
    # Tolerância a encoding quebrado (pdfplumber às vezes substitui acento por '?')
    texto_norm = texto_upper.replace("Ç", "C").replace("?", "")
    padroes = {
        "FGV": [
            "FGV CONHECIMENTO", "FGV CONHECIMENTOS", "FUNDACAO GETULIO VARGAS",
            "FUNDAÇÃO GETULIO VARGAS", "FGV.BR", "WWW.FGV",
            # CNU (Concurso Público Nacional Unificado) foi conduzido pela FGV nas duas edições
            "CONCURSO PUBLICO NACIONAL UNIFICADO",
            "CONCURSO NACIONAL UNIFICADO",
        ],
        "CEBRASPE": ["CEBRASPE", "CESPE"],
        "FCC": ["FUNDACAO CARLOS CHAGAS", "FUNDAÇÃO CARLOS CHAGAS", "FCC.ORG"],
        "VUNESP": ["VUNESP"],
        "IBFC": ["IBFC"],
    }
    for banca, keys in padroes.items():
        if any(k in texto_norm for k in keys) or any(k in texto_upper for k in keys):
            return banca
    return "DESCONHECIDA"


def detectar_tipos_prova(texto_caderno: str) -> list[str]:
    padrao = re.compile(r"TIPO\s+\d+\s*[–-]\s*\w+", re.IGNORECASE)
    achados = set(m.group().upper().strip() for m in padrao.finditer(texto_caderno[:5000]))
    return sorted(achados) if achados else ["ÚNICO"]


def localizar_bounding_boxes_questoes(
    pdf_path: str, numeros_esperados: list[int]
) -> dict[int, BoundingBox]:
    """
    Localiza cada questão numerada no PDF e retorna o bounding box aproximado.
    Usa a posição do número da questão como âncora de início e o número seguinte
    (ou fim da página) como fim.
    """
    boxes: dict[int, BoundingBox] = {}
    with pdfplumber.open(pdf_path) as pdf:
        for idx, page in enumerate(pdf.pages):
            palavras = page.extract_words()
            for i, w in enumerate(palavras):
                txt = w["text"].strip().rstrip(".")
                if txt.isdigit():
                    num = int(txt)
                    if num in numeros_esperados and num not in boxes:
                        y_inicio = w["top"]
                        y_fim = page.height
                        for j in range(i + 1, len(palavras)):
                            prox = palavras[j]["text"].strip().rstrip(".")
                            if prox.isdigit() and int(prox) == num + 1:
                                y_fim = palavras[j]["top"]
                                break
                        boxes[num] = BoundingBox(
                            page=idx, x0=0, y0=y_inicio, x1=page.width, y1=y_fim
                        )
    return boxes


def recortar_questao_como_imagem(
    pdf_path: str, bbox: BoundingBox, out_path: str, dpi: int = 200
) -> bool:
    try:
        doc = fitz.open(pdf_path)
        page = doc[bbox.page]
        clip = fitz.Rect(bbox.x0, bbox.y0, bbox.x1, bbox.y1)
        pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), clip=clip)
        pix.save(out_path)
        doc.close()
        return True
    except Exception as e:
        print(f"[pdf_tools] Falha ao recortar questão: {e}")
        return False


def extrair_gabarito_por_tipo(
    gabarito_pdf_path: str, claude_client=None
) -> dict[str, dict[int, str]]:
    """
    Parser do gabarito com quatro estratégias em ordem:
    1. extract_tables() do pdfplumber (layout tabular estruturado)
    2. Parsing por pares de linhas (números alinhados sobre letras)
    3. Parsing por pares inline (número seguido imediatamente de letra)
    4. Vision do Claude (PDF escaneado / sem texto extraível) — requer claude_client

    Retorna {tipo_prova: {numero_questao: letra}}. Questões marcadas com * são anuladas
    e não entram no dict.
    """
    resultado: dict[str, dict[int, str]] = {}

    with pdfplumber.open(gabarito_pdf_path) as pdf:
        tipo_atual = "ÚNICO"
        for page in pdf.pages:
            texto_pagina = page.extract_text() or ""

            tipos_na_pagina = [
                m.group().strip().upper()
                for m in re.finditer(r"TIPO\s+\d+[^\n]*", texto_pagina, re.IGNORECASE)
            ]

            tables = page.extract_tables() or []

            if tables:
                for table_idx, table in enumerate(tables):
                    if table_idx < len(tipos_na_pagina):
                        tipo_atual = tipos_na_pagina[table_idx]
                    elif tipos_na_pagina and tipo_atual == "ÚNICO":
                        tipo_atual = tipos_na_pagina[0]
                    resultado.setdefault(tipo_atual, {})
                    _parsear_tabela_gabarito(table, resultado[tipo_atual])
            else:
                if tipos_na_pagina:
                    tipo_atual = tipos_na_pagina[0]
                resultado.setdefault(tipo_atual, {})
                _parsear_gabarito_texto(texto_pagina, resultado[tipo_atual], tipos_na_pagina)

    # Fallback 1: pares "número letra" no texto inteiro
    if not any(resultado.values()):
        resultado = _parsear_gabarito_texto_fallback(gabarito_pdf_path)

    # Fallback 2: vision do Claude — para PDFs escaneados onde texto vem vazio
    if not any(resultado.values()) and claude_client is not None:
        print("  [gabarito] Texto vazio — caindo para vision do Claude")
        resultado = _extrair_gabarito_via_vision(gabarito_pdf_path, claude_client)

    # Limpa tipos com dicts vazios
    resultado = {k: v for k, v in resultado.items() if v}
    return resultado


def _extrair_gabarito_via_vision(
    gabarito_pdf_path: str, claude_client
) -> dict[str, dict[int, str]]:
    """Renderiza cada página do gabarito como PNG e pede ao Claude que leia o
    layout, retornando {tipo: {numero: letra}}. Usado quando o PDF é escaneado."""
    doc = fitz.open(gabarito_pdf_path)
    imagens: list[bytes] = []
    for page in doc:
        pix = page.get_pixmap(dpi=200)
        imagens.append(pix.tobytes("png"))
    doc.close()

    if not imagens:
        return {}

    prompt = (
        "Analise as imagens acima de um gabarito oficial de prova de concurso.\n\n"
        "Para CADA tipo de prova encontrado (ex: 'TIPO 1 – BRANCA', 'TIPO 2 – AZUL'), "
        "extraia o gabarito completo, par questão→letra. Se houver questões anuladas "
        "(marcadas com *, ANULADA, ou similar), inclua-as com letra '*'.\n\n"
        "Se o gabarito for único (sem múltiplos tipos), use o nome 'ÚNICO'.\n\n"
        "Output JSON:\n"
        "{\n"
        '  "tipos": [\n'
        "    {\n"
        '      "nome": "<TIPO 1 – BRANCA, ou ÚNICO>",\n'
        '      "respostas": {\n'
        '        "1": "A", "2": "B", "3": "*", ...\n'
        "      }\n"
        "    }\n"
        "  ]\n"
        "}\n\n"
        "Não invente: se um número não aparece claramente no gabarito, omita-o. "
        "Se a letra estiver ambígua, omita-a. Confirme as letras pelo desenho exato — "
        "B e D são frequentemente confundidos em escaneamentos."
    )

    try:
        resp = claude_client.chamar_vision_json(prompt, imagens, temperatura=0.0)
    except Exception as e:
        print(f"  [gabarito vision] falhou: {e}")
        return {}

    resultado: dict[str, dict[int, str]] = {}
    for tipo in resp.get("tipos", []):
        nome = (tipo.get("nome") or "ÚNICO").strip().upper()
        mapa: dict[int, str] = {}
        for num_str, letra in (tipo.get("respostas") or {}).items():
            try:
                n = int(num_str)
            except (TypeError, ValueError):
                continue
            letra = (letra or "").strip().upper()
            if letra in ("A", "B", "C", "D", "E"):
                mapa[n] = letra
            elif letra in ("*", "ANULADA", "X"):
                # Questão anulada pela banca — mantemos no mapa com marca especial
                # para que o parser do caderno ainda extraia o enunciado e o usuário
                # possa ver o parecer da questão (ex: Q46 do CNU TIPO 1 BRANCA).
                mapa[n] = "*"
        if mapa:
            resultado[nome] = mapa
    return resultado


def _parsear_tabela_gabarito(table: list, destino: dict[int, str]):
    """
    Parseia tabela de gabarito. Layout FGV: linhas alternam entre números e letras.
    Ex: linha 0 = ['1','2','3',...'10'], linha 1 = ['D','B','A',...'C']
    """
    linhas_numeros = []
    linhas_letras = []
    for linha in table:
        if not linha:
            continue
        celulas = [str(c).strip() if c else "" for c in linha]
        nums_na_linha = [c for c in celulas if c.isdigit() and 1 <= int(c) <= 200]
        letras_na_linha = [c for c in celulas if c.upper() in ("A", "B", "C", "D", "E", "*")]

        # Uma linha "de números" tem muito mais números que letras, e vice-versa
        if len(nums_na_linha) >= len(letras_na_linha) and len(nums_na_linha) >= 3:
            linhas_numeros.append(celulas)
        elif len(letras_na_linha) >= len(nums_na_linha) and len(letras_na_linha) >= 3:
            linhas_letras.append(celulas)

    # Parear linha N com linha N (mesma posição na lista)
    for i in range(min(len(linhas_numeros), len(linhas_letras))):
        lnum = linhas_numeros[i]
        lletra = linhas_letras[i]
        # Alinhar por índice de coluna
        for j in range(min(len(lnum), len(lletra))):
            num_str = lnum[j]
            letra = lletra[j].upper() if lletra[j] else ""
            if num_str.isdigit() and letra in ("A", "B", "C", "D", "E"):
                n = int(num_str)
                if 1 <= n <= 200:
                    destino[n] = letra


def _parsear_gabarito_texto(texto: str, destino: dict[int, str], tipos_na_pagina: list[str]):
    """Parser alternativo por linhas quando extract_tables falha."""
    linhas = texto.split("\n")
    for i in range(len(linhas) - 1):
        l_num = linhas[i].strip()
        l_letra = linhas[i + 1].strip()
        nums = re.findall(r"\b(\d{1,3})\b", l_num)
        letras = re.findall(r"\b([A-E\*])\b", l_letra)
        if len(nums) >= 3 and len(nums) == len(letras):
            for n_str, letra in zip(nums, letras):
                n = int(n_str)
                if 1 <= n <= 200 and letra in ("A", "B", "C", "D", "E"):
                    destino[n] = letra


def _parsear_gabarito_texto_fallback(pdf_path: str) -> dict[str, dict[int, str]]:
    """Último recurso: busca pares 'número letra' no texto inteiro do PDF."""
    texto = extrair_texto(pdf_path)
    resultado: dict[str, dict[int, str]] = {"ÚNICO": {}}
    pares = re.findall(r"\b(\d{1,3})\s+([A-E])\b", texto)
    for n_str, letra in pares:
        n = int(n_str)
        if 1 <= n <= 200:
            resultado["ÚNICO"][n] = letra.upper()
    return resultado
