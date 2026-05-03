"""
Script de diagnóstico — testa parsing de caderno e gabarito sem chamar API.

Uso:
    python diagnostico.py <caderno.pdf> <gabarito.pdf>
"""
import sys
from pathlib import Path

from analisador import pdf_tools


def diagnosticar(caderno_path: str, gabarito_path: str):
    print("=" * 70)
    print("DIAGNÓSTICO DO PARSING")
    print("=" * 70)

    print(f"\n[1] Lendo caderno: {caderno_path}")
    if not Path(caderno_path).exists():
        print(f"    ERRO: arquivo não existe")
        return
    texto_cad = pdf_tools.extrair_texto(caderno_path)
    print(f"    {len(texto_cad)} caracteres extraídos")
    banca = pdf_tools.detectar_banca(texto_cad)
    print(f"    Banca detectada: {banca}")
    tipos = pdf_tools.detectar_tipos_prova(texto_cad)
    print(f"    Tipos detectados: {tipos}")

    print("\n[2] Linhas candidatas a marcador de questão (apenas número no range 1-200):")
    linhas = texto_cad.split("\n")
    marcadores = []
    for i, linha in enumerate(linhas):
        s = linha.strip()
        if s.isdigit() and 1 <= int(s) <= 200:
            marcadores.append((i, int(s)))
    print(f"    Total encontrado: {len(marcadores)}")
    if marcadores:
        primeiros = marcadores[:10]
        ultimos = marcadores[-5:] if len(marcadores) > 10 else []
        print(f"    Primeiros 10: {[n for _, n in primeiros]}")
        if ultimos:
            print(f"    Últimos 5:    {[n for _, n in ultimos]}")

    print("\n[3] Prévia do texto extraído (primeiras 30 linhas não-vazias):")
    linhas_uteis = [l for l in linhas if l.strip()][:30]
    for l in linhas_uteis:
        print(f"    | {l[:100]}")

    print(f"\n[4] Lendo gabarito: {gabarito_path}")
    if not Path(gabarito_path).exists():
        print(f"    ERRO: arquivo não existe")
        return

    gab = pdf_tools.extrair_gabarito_por_tipo(gabarito_path)
    print(f"    Tipos encontrados no gabarito: {list(gab.keys())}")
    for tipo, mapa in gab.items():
        print(f"    {tipo}: {len(mapa)} questões mapeadas")
        if mapa:
            sorted_items = sorted(mapa.items())
            print(f"      primeiras 10: {dict(sorted_items[:10])}")
            print(f"      últimas 5:   {dict(sorted_items[-5:])}")

    print("\n[5] Cruzamento caderno × gabarito:")
    if not gab:
        print("    ⚠ gabarito vazio — parser falhou")
        return
    tipo_ativo = tipos[0] if tipos else list(gab.keys())[0]
    if tipo_ativo not in gab:
        print(f"    ⚠ tipo '{tipo_ativo}' não está no gabarito. Usando primeiro disponível.")
        tipo_ativo = list(gab.keys())[0]
    gabarito_tipo = gab.get(tipo_ativo, {})
    marcadores_validos = [(i, n) for i, n in marcadores if n in gabarito_tipo]
    print(f"    Marcadores do caderno que batem com gabarito ({tipo_ativo}): {len(marcadores_validos)}")

    if not marcadores_validos:
        print("\n    ⚠ NENHUMA questão do caderno bate com o gabarito.")
        print("    Possíveis causas:")
        print("    - Tipo de prova detectado no caderno não tem correspondente no gabarito")
        print("    - Parser de gabarito extraiu números errados (verificar seção [4])")
        print("    - Parser de caderno não identificou números corretamente (seção [2])")
        return

    print("\n[6] Testando extração de uma questão (primeira válida):")
    idx_primeira = marcadores_validos[0][0]
    idx_segunda = marcadores_validos[1][0] if len(marcadores_validos) > 1 else len(linhas)
    bloco = "\n".join(linhas[idx_primeira + 1:idx_segunda]).strip()
    print(f"    Bloco da Q{marcadores_validos[0][1]} ({len(bloco)} caracteres):")
    print("    " + "-" * 60)
    for l in bloco.split("\n")[:20]:
        print(f"    | {l[:100]}")
    print("    " + "-" * 60)

    import re
    alt_re = re.compile(r"\(([A-E])\)\s*(.*?)(?=\([A-E]\)|\Z)", re.DOTALL)
    alts = alt_re.findall(bloco)
    print(f"    Alternativas extraídas: {len(alts)}")
    for letra, texto in alts[:2]:
        print(f"      ({letra}) {texto.strip()[:80]}...")

    print("\n[7] RESUMO:")
    print(f"    Caderno: {len(marcadores)} marcadores brutos, {len(marcadores_validos)} válidos contra gabarito")
    print(f"    Gabarito: {len(gabarito_tipo)} questões no tipo '{tipo_ativo}'")
    print(f"    Se marcadores válidos > 0 e alternativas > 0, o pipeline deve rodar.")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Uso: python diagnostico.py <caderno.pdf> <gabarito.pdf>")
        sys.exit(1)
    diagnosticar(sys.argv[1], sys.argv[2])
