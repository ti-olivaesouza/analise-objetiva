from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Eixo(str, Enum):
    FORA_EDITAL = "fora_edital"
    AMBIGUIDADE = "ambiguidade"
    MULTIPLAS_CORRETAS = "multiplas_corretas"
    GABARITO_INCORRETO = "gabarito_incorreto"
    ERRO_FACTUAL = "erro_factual"


class SubEixo(str, Enum):
    FORA_LITERAL = "fora_literal"
    GAP_GRANULARIDADE = "gap_granularidade"
    AMBIG_COMANDO = "ambig_comando"
    AMBIG_TERMOS_TECNICOS = "ambig_termos_tecnicos"
    AMBIG_CRITERIOS_IMPLICITOS = "ambig_criterios_implicitos"
    AMBIG_SINTATICA = "ambig_sintatica"
    MULTIPLAS_CORRETAS = "multiplas_corretas"
    GABARITO_INCORRETO = "gabarito_incorreto"
    ERRO_FACTUAL = "erro_factual"


class Tier(str, Enum):
    A1 = "A1"
    A2 = "A2"
    A3 = "A3"
    A4 = "A4"
    A5 = "A5"
    B = "B"


TIER_CEILING = {
    Tier.A1: 10,
    Tier.A2: 9,
    Tier.A3: 7,
    Tier.A4: 6,
    Tier.A5: 5,
    Tier.B: 0,
}


class FormatoQuestao(str, Enum):
    MULTIPLA_ESCOLHA = "multipla_escolha_A-E"
    CERTO_ERRADO = "certo_errado"


@dataclass
class BoundingBox:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class Alternativa:
    letra: str
    texto: str


@dataclass
class Questao:
    numero: int
    enunciado: str
    alternativas: list[Alternativa]
    gabarito_oficial: str
    tipo_prova: Optional[str] = None
    formato: FormatoQuestao = FormatoQuestao.MULTIPLA_ESCOLHA
    tem_imagem: bool = False
    bounding_box: Optional[BoundingBox] = None
    conteudo_logico: Optional[str] = None


@dataclass
class Fonte:
    url: str
    tier: Tier
    trecho_literal: str
    descricao: str
    dispositivo: str = ""           # "Art. 4º, §2º" — específico, não cabeçalho
    topico: str = ""                # afirmação que a subseção sustenta
    premissa_fatica: str = ""       # qual elemento da questão está em discussão
    explicacao_aplicada: str = ""   # 1-3 parágrafos: o que significa, como se aplica, qual a consequência


@dataclass
class Score:
    sub_eixo: SubEixo
    valor: int
    justificativa: str
    fontes: list[Fonte] = field(default_factory=list)

    def __post_init__(self):
        if not 0 <= self.valor <= 10:
            raise ValueError(f"Score deve ser 0-10, recebeu {self.valor}")


@dataclass
class Tese:
    tipo: str  # "principal" ou "acessoria"
    descricao: str
    sub_eixos_sustentantes: list[SubEixo]
    fontes: list[Fonte]
    score_declarado: int
    score_final: int = 0  # preenchido após aplicação do teto

    @property
    def fonte_teto(self) -> Tier:
        if not self.fontes:
            return Tier.B
        return min(self.fontes, key=lambda f: TIER_CEILING[f.tier]).tier


@dataclass
class ClaimAVerificar:
    descricao: str
    tipo_fonte_necessaria: str


@dataclass
class SubsecaoVicio:
    """Uma subseção argumentativa da Seção III, focada em um vício específico (eixo).
    Quando a questão tem múltiplos vícios fortes (ex.: 'fora do edital' + 'múltiplas corretas'),
    cada um vira uma SubsecaoVicio independente. O renderer adiciona heading só quando
    há 2+ subseções; com 1 só, renderiza como prosa direta sem heading interno."""
    titulo: str            # Ex.: "Vício 1 — Extrapolação do conteúdo programático"
    prosa: str             # Argumentação técnica deste vício específico
    sub_eixos: list[str] = field(default_factory=list)  # sub-eixos canônicos (valores do enum)
    score_vicio: int = 0   # Score consolidado deste vício isoladamente


@dataclass
class Parecer:
    questao: Questao
    scores: list[Score]
    teses: list[Tese]
    findings: list[str] = field(default_factory=list)
    claims_nao_verificados: list[ClaimAVerificar] = field(default_factory=list)
    recorte_visual_path: Optional[str] = None
    analise_tecnica_prosa: str = ""  # texto corrido da Seção III, gerado por _fase_fundamentacao (concatenado quando há múltiplas subseções, para validadores)
    subsecoes_vicios: list[SubsecaoVicio] = field(default_factory=list)  # subseções por vício para renderização estruturada da Seção III
    avisos_validacao: list[str] = field(default_factory=list)  # avisos a renderizar em destaque na Seção III (ex: alucinação sobre o edital detectada)
    alucinacao_resolvida: bool = False  # True = primeira passada alucinou mas a correção (reescrita/excisão) limpou; False = sem alucinação OU resíduo persiste

    @property
    def tem_tese_principal(self) -> bool:
        # Toda questão analisada vira parecer — o advogado decide se vale recorrer.
        # A ferramenta indica POR QUE é anulável e o score; não filtra por threshold.
        return any(t.tipo == "principal" for t in self.teses)

    @property
    def score_tese_principal(self) -> int:
        principais = [t for t in self.teses if t.tipo == "principal"]
        if not principais:
            return 0
        return max(t.score_final for t in principais)


@dataclass
class EventoDiagnostico:
    fase: str            # ex: "Fase 5", "Fase 9", "Vision gabarito"
    questao: Optional[int]  # número da questão (None = global da execução)
    severidade: str      # "info", "warning", "error"
    mensagem: str


@dataclass
class DiagnosticoExecucao:
    """Coleta eventos do pipeline (descartes silenciosos, rejeições de guardrail,
    durações de fase) para gerar Apêndice provisório no docx. Permite ao usuário
    e ao desenvolvedor verem por que dados foram filtrados, sem precisar ler o log
    completo."""
    eventos: list[EventoDiagnostico] = field(default_factory=list)
    duracoes_por_fase: dict = field(default_factory=dict)  # {(num_questao, fase): segundos}
    contadores: dict = field(default_factory=dict)         # {nome: int}
    contexto_global: dict = field(default_factory=dict)    # banca, tipos, qtd parseadas, etc.

    def info(self, fase: str, mensagem: str, questao: Optional[int] = None):
        self.eventos.append(EventoDiagnostico(fase, questao, "info", mensagem))

    def warning(self, fase: str, mensagem: str, questao: Optional[int] = None):
        self.eventos.append(EventoDiagnostico(fase, questao, "warning", mensagem))

    def error(self, fase: str, mensagem: str, questao: Optional[int] = None):
        self.eventos.append(EventoDiagnostico(fase, questao, "error", mensagem))

    def incrementar(self, contador: str, n: int = 1):
        self.contadores[contador] = self.contadores.get(contador, 0) + n

    def registrar_duracao(self, fase: str, segundos: float, questao: Optional[int] = None):
        self.duracoes_por_fase[(questao, fase)] = segundos


@dataclass
class Edital:
    texto_completo: str
    conteudo_programatico: list[str] = field(default_factory=list)
    legislacao_por_cargo: dict = field(default_factory=dict)
    concurso: str = ""
    banca: str = ""


@dataclass
class Prova:
    questoes: list[Questao]
    tipos: list[str]
    banca_detectada: str
    concurso: str
    pdf_path: str
    gabarito_path: str
