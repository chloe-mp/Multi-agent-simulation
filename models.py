from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DecisionNegociation(BaseModel):
    # NB : 'message' est défini EN PREMIER, volontairement. La génération JSON sous
    # contrainte suit l'ordre des champs du schéma : le modèle rédige donc d'abord son
    # message, PUIS en déduit statut/prix_propose en cohérence avec ce qu'il vient
    # d'écrire — au lieu de figer un prix avant même d'avoir formulé sa réponse.
    message: str = Field(
        description=(
            "Contenu textuel de ta réponse, à afficher dans la conversation — c'est ce "
            "que l'autre partie va lire. Rédige-le EN PREMIER ; tu rempliras ensuite "
            "statut et prix_propose en cohérence avec ce que tu écris ici."
        )
    )

    statut: Literal["en_cours", "contre_propose", "accepte", "rompre"] = Field(
        description=(
            "État de cette étape de la négociation commerciale. "
            "'en_cours' : discussions préliminaires — questions, cadrage, aucune "
            "offre chiffrée encore sur la table. "
            "'contre_propose' : tu rejettes l'offre de l'autre partie MAIS la "
            "négociation CONTINUE — c'est le statut normal du marchandage : dès que "
            "tu dis « trop cher », « je préfère X », ou que tu proposes un autre "
            "prix, utilise 'contre_propose'. "
            "'accepte' : à utiliser UNIQUEMENT quand un prix précis (un montant "
            "concret en €/tonne) a été proposé par l'autre partie et que tu donnes "
            "ton accord final définitif à CE prix. Tu DOIS alors aussi remplir le "
            "champ prix_propose avec ce montant. Si aucun prix précis n'a été "
            "échangé, ou si tu renvoies à une réunion ultérieure, ou si tu acceptes "
            "seulement un test/échantillon/visio sans accord commercial sur un "
            "prix, 'accepte' est INTERDIT — utilise 'contre_propose' à la place. "
            "'rompre' : tu quittes DÉFINITIVEMENT la négociation (rupture) — "
            "UNIQUEMENT quand les positions sur le prix sont totalement "
            "irréconciliables après plusieurs tours où des prix concrets ont été "
            "échangés. Ne JAMAIS utiliser 'rompre' pour décliner une offre (c'est "
            "le rôle de 'contre_propose') ni pour clore poliment la conversation."
        )
    )

    prix_propose: float | None = Field(
        default=None,
        description=(
            "Prix en €/tonne que TU PROPOSES ou que TU ACCEPTES dans ce tour. "
            "REMPLIR avec le montant chiffré si : "
            "(a) tu fais une OFFRE active (par exemple 'Je vous propose 700€/tonne'), "
            "(b) tu DONNES TON ACCORD à un prix précis (par exemple 'J'accepte vos 740€'). "
            "Si tu dis 'accepte' dans le champ statut, tu DOIS remplir prix_propose. "
            "NE PAS remplir si : "
            "(a) tu cites simplement un prix mentionné par l'autre partie dans une question "
            "(par exemple 'votre prix de 800€ inclut-il X ?'), "
            "(b) tu mentionnes un prix de marché de référence (par exemple 'l'urée coûte 600-700€/tonne'). "
            "Citer un prix n'est PAS proposer. Mais si tu acceptes ou proposes, "
            "tu DOIS donner le chiffre concret dans ce champ. "
            "IMPORTANT : le montant que tu mets ici DOIT apparaître, écrit en chiffres, dans "
            "ton message ci-dessus. Ne renseigne jamais un prix qui ne figure pas dans le texte "
            "que tu viens d'écrire."
        ),
        gt=0,
    )

    @model_validator(mode="after")
    def prix_obligatoire_si_accepte(self):
        if self.statut == "accepte" and self.prix_propose is None:
            raise ValueError("statut='accepte' exige un prix_propose non nul.")
        return self


class Tour(BaseModel):
    """Un tour de parole dans une négociation : UNE seule prise de parole
    (qui parle, et ce qu'il dit). À distinguer d'un 'round' = un aller-retour
    complet fermier + vendeur (compté par nombre_rounds dans Resultat)."""

    role: Literal["fermier", "vendeur"]
    decision: DecisionNegociation


class Resultat(BaseModel):
    """Issue finale d'une négociation."""

    statut_final: Literal["rompre", "accepte", "max_rounds_atteint", "erreur"]
    prix_final: float | None = Field(default=None, gt=0)
    # nb de ROUNDS complets (aller-retour fermier + vendeur) écoulés.
    # Différent du nombre de prises de parole, qui est len(tours).
    nombre_rounds: int


class Negociation(BaseModel):
    """Trace complète d'une négociation, prête à être sérialisée."""

    horodatage: str  # format ISO 8601, ex: "2026-06-02T08:15:00"
    modele: str
    temperature: float
    tours: list[Tour]  # toutes les prises de parole, dans l'ordre
    resultat: Resultat
