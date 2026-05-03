from .models import TIER_CEILING, Fonte, Score, SubEixo, Tese, Tier


LIMIAR_TESE_AUTONOMA = 5


def aplicar_teto_tese(tese: Tese) -> Tese:
    teto = TIER_CEILING[tese.fonte_teto]
    tese.score_final = min(tese.score_declarado, teto)
    return tese


def consolidar_scores(scores: list[Score]) -> dict:
    return {s.sub_eixo.value: s.valor for s in scores}


def e_tese_principal_viavel(tese: Tese) -> bool:
    return tese.tipo == "principal" and tese.score_final >= LIMIAR_TESE_AUTONOMA


def identificar_fonte_teto(fontes: list[Fonte]) -> Tier:
    if not fontes:
        return Tier.B
    return max(fontes, key=lambda f: TIER_CEILING[f.tier]).tier


def gap_granularidade(especificidade_edital: str, especificidade_questao: str) -> int:
    tabela = {
        ("tema_amplo", "principio_geral"): 0,
        ("tema_amplo", "lei_nomeada"): 1,
        ("tema_amplo", "artigo_especifico"): 4,
        ("tema_amplo", "sumula_portaria"): 7,
        ("lei_nomeada", "artigo"): 1,
        ("lei_nomeada", "paragrafo_inciso"): 3,
        ("sub_assunto_especifico", "sub_assunto_exato"): 0,
    }
    return tabela.get((especificidade_edital, especificidade_questao), 3)
