"""
CLI de entrada do Analisador de Anulação de Questões.

Uso:
    python -m analisador.main \
        --caderno caminho/prova.pdf \
        --gabarito caminho/gabarito.pdf \
        --edital caminho/edital.pdf \
        [--questoes 31,46,85] \
        [--output ./output] \
        [--titulo "CNU 2 - Bloco 5"]
"""
import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from .output import gerar_documento_consolidado
from .pipeline import Pipeline
from .validators import validar_documento_consolidado


def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="Analisador de anulação de questões de concurso")
    parser.add_argument("--caderno", required=True, help="PDF do caderno de prova")
    parser.add_argument("--gabarito", required=True, help="PDF do gabarito oficial")
    parser.add_argument("--edital", required=True, help="PDF do edital do concurso")
    parser.add_argument("--questoes", default="", help="Números de questões (ex: 31,46,85). Vazio = todas.")
    parser.add_argument("--output", default="./output", help="Pasta de saída")
    parser.add_argument("--titulo", default="", help="Título do concurso (opcional, para capa)")
    args = parser.parse_args()

    for p in [args.caderno, args.gabarito, args.edital]:
        if not Path(p).exists():
            print(f"Arquivo não encontrado: {p}", file=sys.stderr)
            sys.exit(1)

    numeros = None
    if args.questoes.strip():
        numeros = [int(x.strip()) for x in args.questoes.split(",") if x.strip().isdigit()]

    print("=" * 70)
    print("ANALISADOR DE ANULAÇÃO DE QUESTÕES — v0.1 (MVP)")
    print("=" * 70)

    pipeline = Pipeline(
        caderno_path=args.caderno,
        gabarito_path=args.gabarito,
        edital_path=args.edital,
        output_dir=args.output,
    )

    texto_caderno, banca = pipeline.fase_1_ingestao()
    prova = pipeline.fase_2_parsing_tipo(texto_caderno, banca, numeros)
    pipeline.fase_3_indexacao_edital()

    if not prova.questoes:
        print("\nNenhuma questão extraída. Verifique o parsing do caderno.", file=sys.stderr)
        sys.exit(2)

    if numeros:
        prova.questoes = [q for q in prova.questoes if q.numero in numeros]
        print(f"\nAnálise restrita às questões: {[q.numero for q in prova.questoes]}")

    pareceres = []
    for q in prova.questoes:
        try:
            parecer = pipeline.analisar_questao(q)
            pareceres.append(parecer)
        except Exception as e:
            print(f"  ⚠ erro analisando Q{q.numero}: {e}")

    if not pareceres:
        print("\nNenhum parecer gerado.", file=sys.stderr)
        sys.exit(3)

    print("\n" + "=" * 70)
    print("Validando pareceres...")
    diagnostico = validar_documento_consolidado(pareceres)
    print(f"Total analisadas: {diagnostico['total_analisadas']}")
    print(f"Anuláveis (score tese principal >= 5): {diagnostico['anulaveis']}")
    print(f"Não-anuláveis: {diagnostico['nao_anulaveis']}")
    if diagnostico["problemas_detectados"]:
        print("\n⚠ Problemas de validação:")
        for num, probs in diagnostico["problemas_detectados"].items():
            for p in probs:
                print(f"  Q{num}: {p}")

    print("\nGerando documento consolidado...")
    out_dir = Path(args.output)
    doc_path = out_dir / "anulacoes.docx"
    gerar_documento_consolidado(pareceres, prova, str(doc_path), args.titulo)
    print(f"\n✓ Documento consolidado: {doc_path}")


if __name__ == "__main__":
    main()
