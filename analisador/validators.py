from .models import Parecer, Score, TIER_CEILING, Tese, Tier


class ValidationError(Exception):
    pass


def validar_score(score: Score) -> None:
    if not 0 <= score.valor <= 10:
        raise ValidationError(f"Score fora de 0-10: {score.valor}")
    if score.valor <= 2 and not score.justificativa.strip():
        raise ValidationError(
            f"Score <= 2 ({score.sub_eixo.value}={score.valor}) sem justificativa"
        )
    if score.valor >= 3 and not score.fontes:
        raise ValidationError(
            f"Score >= 3 ({score.sub_eixo.value}={score.valor}) sem fontes"
        )


def validar_tese(tese: Tese) -> None:
    if tese.fonte_teto == Tier.B:
        raise ValidationError(
            f"Tese sustentada apenas por fonte Nível B: {tese.descricao[:80]}"
        )
    teto = TIER_CEILING[tese.fonte_teto]
    if tese.score_final > teto:
        raise ValidationError(
            f"Tese com score {tese.score_final} excede teto {teto} da fonte-teto {tese.fonte_teto.value}"
        )


def validar_parecer(parecer: Parecer) -> list[str]:
    """Retorna lista de problemas (vazia = OK)."""
    problemas = []
    for score in parecer.scores:
        try:
            validar_score(score)
        except ValidationError as e:
            problemas.append(str(e))
    for tese in parecer.teses:
        try:
            validar_tese(tese)
        except ValidationError as e:
            problemas.append(str(e))
    return problemas


def validar_documento_consolidado(pareceres: list[Parecer]) -> dict:
    anulaveis = [p for p in pareceres if p.tem_tese_principal]
    nao_anulaveis = [p for p in pareceres if not p.tem_tese_principal]
    problemas_por_parecer = {
        p.questao.numero: validar_parecer(p) for p in pareceres
    }
    com_problemas = {n: probs for n, probs in problemas_por_parecer.items() if probs}
    return {
        "total_analisadas": len(pareceres),
        "anulaveis": len(anulaveis),
        "nao_anulaveis": len(nao_anulaveis),
        "problemas_detectados": com_problemas,
    }
