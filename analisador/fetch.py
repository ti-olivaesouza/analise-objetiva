import hashlib
import re
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .models import Tier


USER_AGENT = "Mozilla/5.0 (Analisador-Questoes/0.1)"
CACHE_DIR_DEFAULT = "./cache"


def _cache_path(url: str, cache_dir: str) -> Path:
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(url.encode()).hexdigest()[:16]
    return Path(cache_dir) / f"{h}.html"


def fetch_url(url: str, cache_dir: str = CACHE_DIR_DEFAULT, force_refresh: bool = False) -> Optional[str]:
    path = _cache_path(url, cache_dir)
    if path.exists() and not force_refresh:
        return path.read_text(encoding="utf-8", errors="ignore")

    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        path.write_text(resp.text, encoding="utf-8")
        return resp.text
    except Exception as e:
        print(f"[fetch] Falha em {url}: {e}")
        return None


def planalto_url_lei(numero: str, ano: int) -> list[str]:
    """Gera URLs candidatas para uma lei federal (ordinária ou complementar)."""
    num_clean = numero.replace(".", "")
    bienios = _bienios_para_ano(ano)
    urls = []
    for bienio in bienios:
        urls.append(
            f"https://www.planalto.gov.br/ccivil_03/_ato{bienio}/{ano}/lei/l{num_clean}.htm"
        )
        urls.append(
            f"https://www.planalto.gov.br/ccivil_03/_ato{bienio}/{ano}/lei/lcp{num_clean}.htm"
        )
    urls.append(f"https://www.planalto.gov.br/ccivil_03/leis/l{num_clean}.htm")
    urls.append(f"https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp{num_clean}.htm")
    return urls


def planalto_url_decreto(numero: str, ano: int) -> list[str]:
    num_clean = numero.replace(".", "")
    bienios = _bienios_para_ano(ano)
    urls = []
    for bienio in bienios:
        urls.append(
            f"https://www.planalto.gov.br/ccivil_03/_ato{bienio}/{ano}/decreto/d{num_clean}.htm"
        )
    return urls


def _bienios_para_ano(ano: int) -> list[str]:
    candidatos = [
        (1995, 1998), (1999, 2002), (2003, 2006), (2004, 2006),
        (2007, 2010), (2011, 2014), (2015, 2018), (2019, 2022), (2023, 2026),
    ]
    resultado = []
    for ini, fim in candidatos:
        if ini <= ano <= fim:
            resultado.append(f"{ini}-{fim}")
    return resultado or [f"{ano}-{ano+3}"]


CONSTITUICAO_URL = "https://www.planalto.gov.br/ccivil_03/constituicao/constituicao.htm"


def fetch_norma(
    tipo: str, numero: str, ano: int, cache_dir: str = CACHE_DIR_DEFAULT
) -> Optional[dict]:
    """
    Busca norma no Planalto. Tenta múltiplas URLs candidatas.
    Retorna dict com 'url', 'html', 'texto', 'ementa' quando bem-sucedido.
    """
    if tipo.lower() in ("constituicao", "constituição", "cf", "cf/88", "cf88"):
        # CF/88 tem URL fixa no Planalto, sem variação por ano
        html = fetch_url(CONSTITUICAO_URL, cache_dir)
        if html and ("<html" in html.lower() or len(html) > 2000):
            texto = _html_para_texto(html)
            return {
                "url": CONSTITUICAO_URL,
                "html": html,
                "texto": texto,
                "ementa": "Constituição da República Federativa do Brasil de 1988",
            }
        return None

    if tipo.lower() in ("lei", "lei ordinária", "lei complementar", "lc"):
        urls = planalto_url_lei(numero, ano)
    elif tipo.lower() in ("decreto", "dec"):
        urls = planalto_url_decreto(numero, ano)
    else:
        return None

    for url in urls:
        html = fetch_url(url, cache_dir)
        if html and ("<html" in html.lower() or len(html) > 2000):
            texto = _html_para_texto(html)
            ementa = _extrair_ementa(texto)
            return {"url": url, "html": html, "texto": texto, "ementa": ementa}
    return None


def _html_para_texto(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    texto = soup.get_text(separator="\n")
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    return texto.strip()


def _extrair_ementa(texto: str) -> str:
    linhas = texto.split("\n")
    inicio = 0
    for i, l in enumerate(linhas[:50]):
        if re.search(r"(LEI|DECRETO)\s+N[º°]\s*[\d\.]+", l, re.IGNORECASE):
            inicio = i + 1
            break
    fim = inicio
    for i in range(inicio, min(len(linhas), inicio + 40)):
        if re.search(r"O\s+PRESIDENTE\s+DA\s+REP[UÚ]BLICA", linhas[i], re.IGNORECASE):
            fim = i
            break
    if fim > inicio:
        return "\n".join(linhas[inicio:fim]).strip()
    return "\n".join(linhas[inicio:inicio + 20]).strip()


def extrair_artigo(texto_norma: str, numero_artigo: str) -> Optional[str]:
    """
    Extrai o texto de um artigo específico da norma.
    Aceita: '7', '7º-A', '5º', '47'.
    """
    num_norm = numero_artigo.replace("º", "").replace("°", "").replace(".", "").strip()
    padrao = re.compile(
        rf"Art\.?\s*{re.escape(num_norm)}\s*[º°]?\s*(-?\s*[A-Z])?[\s\.\-–]",
        re.IGNORECASE,
    )
    match = padrao.search(texto_norma)
    if not match:
        return None

    inicio = match.start()
    prox_padrao = re.compile(r"Art\.?\s*\d+", re.IGNORECASE)
    prox = prox_padrao.search(texto_norma, pos=match.end() + 5)
    fim = prox.start() if prox else min(inicio + 3000, len(texto_norma))
    return texto_norma[inicio:fim].strip()


def extrair_referencias_normativas(texto: str) -> list[tuple[str, str, int]]:
    """Extrai todas as referências a Lei/Decreto/LC mencionadas no texto, retornando
    lista de (tipo, numero, ano) sem duplicatas. Usado para reconciliar o anexo do
    parecer com as normas efetivamente citadas na Seção III.

    Casos cobertos:
    - 'Lei nº 11.357/2006', 'Lei 11357/2006'
    - 'Lei Complementar nº 200/2023', 'LC 200/2023', 'LC nº 200, de 2023'
    - 'Decreto nº 4.887/2003', 'Decreto 7.133/2010'
    """
    referencias = []
    vistas = set()

    # CF/88 — sempre URL fixa, antes dos outros padrões
    if re.search(
        r"\bConstitui[çc][aã]o\s+(?:Federal|da\s+Rep[uú]blica)\b|\bCF\s*/?\s*88\b|\bCRFB\b",
        texto, re.IGNORECASE,
    ):
        chave = ("constituicao", "", 1988)
        if chave not in vistas:
            vistas.add(chave)
            referencias.append(chave)

    # Padrão LC primeiro (mais específico) — antes de Lei genérica para não confundir
    padroes = [
        # Lei Complementar — várias formas
        (
            "lc",
            re.compile(
                r"(?:Lei\s+Complementar|LC|Lei\s+Compl\.?)\s*(?:n[º°.]?\s*)?(\d[\d\.]*)\s*[\/,]?\s*(?:de\s+)?(\d{4})",
                re.IGNORECASE,
            ),
        ),
        # Decreto
        (
            "decreto",
            re.compile(
                r"Decreto\s*(?:n[º°.]?\s*)?(\d[\d\.]*)\s*[\/,]?\s*(?:de\s+)?(\d{4})",
                re.IGNORECASE,
            ),
        ),
        # Lei (ordinária) — última, para não capturar "Lei Complementar"
        (
            "lei",
            re.compile(
                r"(?<!complementar\s)(?<!complementar\s\s)Lei\s*(?:n[º°.]?\s*)?(\d[\d\.]*)\s*[\/,]?\s*(?:de\s+)?(\d{4})",
                re.IGNORECASE,
            ),
        ),
    ]

    for tipo, regex in padroes:
        for m in regex.finditer(texto):
            numero = m.group(1)
            try:
                ano = int(m.group(2))
            except (TypeError, ValueError):
                continue
            chave = (tipo, numero.replace(".", ""), ano)
            if chave in vistas:
                continue
            vistas.add(chave)
            # Normaliza tipo: 'lc' fica como 'lei' no fetch_norma (já trata ambos)
            tipo_fetch = "lei" if tipo == "lc" else tipo
            referencias.append((tipo_fetch, numero, ano))

    return referencias


def classificar_tier_url(url: str) -> Tier:
    url_l = url.lower()
    if "planalto.gov.br" in url_l:
        return Tier.A1
    for dom in ["stf.jus.br", "stj.jus.br", "tcu.gov.br", "trf1.jus.br", "trf2.jus.br",
                "trf3.jus.br", "trf4.jus.br", "trf5.jus.br"]:
        if dom in url_l:
            return Tier.A1
    for dom in ["cgu.gov.br", "agu.gov.br", "enap.gov.br", "mgi.gov.br", "gov.br"]:
        if dom in url_l:
            return Tier.A2
    for dom in ["scielo.br", "bdtd.ibict.br", "revista"]:
        if dom in url_l:
            return Tier.A3
    for dom in ["conjur.com.br", "migalhas.com.br", "jota.info"]:
        if dom in url_l:
            return Tier.A4
    return Tier.A5
