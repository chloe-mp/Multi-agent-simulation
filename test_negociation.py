# test_negociation.py

import pytest
from pydantic import ValidationError

import negociation as module_negociation
from audit import (
    auditer_negociation,
    prix_dans_message,
)
from models import DecisionNegociation, Negociation
from persistence import (
    load_historique_negociations,
    save_negociation,
)


def test_prix_present_simple():
    """720 doit être trouvé dans un message qui le contient explicitement."""
    assert prix_dans_message(720, "Je propose 720€/tonne") is True


def test_prix_absent():
    """720 ne doit pas être trouvé dans un message qui ne le contient pas."""
    assert prix_dans_message(720, "Je propose un bon prix") is False


def test_prix_dans_nombre_plus_grand():
    """720 ne doit PAS être trouvé dans '1720' (pas de match partiel)."""
    assert prix_dans_message(720, "Le prix de 1720€") is False


def test_prix_none():
    """Si prix=None, la fonction retourne True (rien à vérifier)."""
    assert prix_dans_message(None, "n'importe quel texte") is True


def test_prix_avec_decimales_dans_le_montant():
    """720.0 (entrée float) doit être cherché comme '720' dans le texte."""
    assert prix_dans_message(720.0, "Le prix est de 720€") is True


def test_audit_pas_de_fantome():
    """Une négo où chaque prix_propose apparaît bien dans le message → liste vide."""
    nego = {
        "tours": [
            {
                "role": "vendeur",
                "decision": {
                    "message": "Je propose 720€",
                    "prix_propose": 720,
                    "statut": "en_cours",
                },
            }
        ]
    }
    assert auditer_negociation(nego) == []


def test_audit_un_fantome():
    """Un tour avec prix_propose=720 mais le chiffre 720 absent du message → 1 fantôme détecté."""
    nego = {
        "tours": [
            {
                "role": "vendeur",
                "decision": {
                    "message": "Je propose un bon prix",
                    "prix_propose": 720,
                    "statut": "en_cours",
                },
            }
        ]
    }
    fantomes = auditer_negociation(nego)
    assert len(fantomes) == 1
    assert fantomes[0]["prix_propose"] == 720


def test_decision_valide_en_cours():
    """Un statut 'en_cours' sans prix doit être accepté."""
    decision = DecisionNegociation(
        message="Bonjour", statut="en_cours", prix_propose=None
    )
    assert decision.statut == "en_cours"
    assert decision.prix_propose is None


def test_decision_accepte_sans_prix_rejete():
    """Un statut 'accepte' sans prix_propose doit lever ValidationError."""
    with pytest.raises(ValidationError):
        DecisionNegociation(message="J'accepte", statut="accepte", prix_propose=None)


def test_decision_accepte_avec_prix_valide():
    """Un statut 'accepte' avec prix_propose doit être accepté."""
    decision = DecisionNegociation(
        message="J'accepte 720€", statut="accepte", prix_propose=720.0
    )
    assert decision.prix_propose == 720.0


def test_decision_prix_negatif_rejete():
    """Un prix_propose ≤ 0 doit lever ValidationError (contrainte gt=0)."""
    with pytest.raises(ValidationError):
        DecisionNegociation(message="Bizarre", statut="en_cours", prix_propose=-100)


def test_save_load_round_trip(tmp_path):
    """Ce qu'on sauvegarde doit être lisible avec load_historique_negociations."""
    fichier = tmp_path / "test_nego.json"
    nego_fictive = {
        "horodatage": "2026-06-05T12:00:00",
        "modele": "qwen3:8b",
        "temperature": 0.9,
        "tours": [],
        "resultat": {
            "statut_final": "accepte",
            "prix_final": 700.0,
            "nombre_rounds": 5,
        },
    }
    save_negociation(nego_fictive, filename=str(fichier))
    historique = load_historique_negociations(filename=str(fichier))
    assert len(historique) == 1
    # Validation du contrat complet APRES rechargement : c'est ce qui ressort du
    # fichier (la sortie réelle de save/load) qu'on prouve conforme, pas le dict
    # d'entrée. Lève ValidationError si une clé dévie (ex. l'ancienne coquille).
    Negociation.model_validate(historique[0])
    assert historique[0]["resultat"]["prix_final"] == 700.0


def test_load_fichier_inexistant(tmp_path):
    """Charger un fichier qui n'existe pas doit retourner une liste vide."""
    fichier = tmp_path / "n_existe_pas.json"
    historique = load_historique_negociations(filename=str(fichier))
    assert historique == []


def test_load_fichier_corrompu_leve_une_erreur(tmp_path):
    """Un fichier illisible doit lever ValueError (échec franc), pas renvoyer []."""
    fichier = tmp_path / "corrompu.json"
    fichier.write_text("{ ceci n'est pas du json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_historique_negociations(filename=str(fichier))


# --- Boucle de négociation (faux agents scriptés, aucun appel LLM) -----------


class FauxAgent:
    """Agent scripté : joue des décisions pré-enregistrées dans l'ordre."""

    model = "faux-modele"
    temperature = 0.0

    def __init__(self, decisions):
        self.decisions = list(decisions)

    def chat(self, message):
        if not self.decisions:
            # La boucle ne devrait jamais demander plus de répliques que prévu
            # par le scénario du test — échec franc sinon.
            raise AssertionError("FauxAgent à court de répliques scriptées")
        return self.decisions.pop(0)


def _decision(message, statut="en_cours", prix=None):
    return DecisionNegociation(message=message, statut=statut, prix_propose=prix)


@pytest.fixture
def sauvegardes(monkeypatch):
    """Capture les traces sauvegardées au lieu d'écrire negociations.json."""
    capture = []
    monkeypatch.setattr(module_negociation, "save_negociation", capture.append)
    return capture


def test_boucle_accord(sauvegardes):
    """Le fermier accepte dès sa 1re réponse → accord au prix accepté."""
    vendeur = FauxAgent([_decision("Je propose 800€/tonne.", prix=800.0)])
    fermier = FauxAgent(
        [_decision("J'accepte vos 800€.", statut="accepte", prix=800.0)]
    )
    resultat = module_negociation.negociation(vendeur, fermier, max_rounds=10)
    assert resultat.statut_final == "accepte"
    assert resultat.prix_final == 800.0
    # Acceptation avant la fin du 1er aller-retour → 0 round complet écoulé.
    assert resultat.nombre_rounds == 0
    assert len(sauvegardes) == 1
    Negociation.model_validate(sauvegardes[0])  # la trace respecte le contrat


def test_boucle_rompre(sauvegardes):
    """Rupture explicite → statut 'rompre', pas de prix final, arrêt immédiat."""
    vendeur = FauxAgent([_decision("Je propose 800€/tonne.", prix=800.0)])
    fermier = FauxAgent([_decision("Trop cher, j'arrête.", statut="rompre")])
    resultat = module_negociation.negociation(vendeur, fermier, max_rounds=10)
    assert resultat.statut_final == "rompre"
    assert resultat.prix_final is None


def test_boucle_contre_propose_ne_termine_pas(sauvegardes):
    """'contre_propose' = rejet de l'offre MAIS la négo CONTINUE.

    Test de régression : avant, le modèle utilisait 'refuse' pour « offre
    rejetée » alors que la machine d'état l'entendait « rupture » — une négo
    pouvait se terminer sur un simple désaccord de prix.
    """
    vendeur = FauxAgent(
        [
            _decision("Je propose 800€/tonne.", prix=800.0),
            _decision("Je propose 700€/tonne.", prix=700.0),
        ]
    )
    fermier = FauxAgent(
        [
            _decision("Trop cher, je dis 650€.", statut="contre_propose", prix=650.0),
            _decision("J'accepte vos 700€.", statut="accepte", prix=700.0),
        ]
    )
    resultat = module_negociation.negociation(vendeur, fermier, max_rounds=10)
    assert resultat.statut_final == "accepte"
    assert resultat.prix_final == 700.0
    # amorce + 1 round complet + l'acceptation = 4 tours : la négo a continué
    # après la contre-proposition.
    assert len(sauvegardes[0]["tours"]) == 4


def test_boucle_max_rounds(sauvegardes):
    """Personne ne conclut → plafond atteint, tous les tours enregistrés."""
    # 1 amorce vendeur + 2 rounds × (fermier + vendeur) = 5 répliques attendues.
    vendeur = FauxAgent(
        [_decision("Je propose 800€/tonne.", prix=800.0)]
        + [_decision("Je maintiens ma proposition.") for _ in range(2)]
    )
    fermier = FauxAgent([_decision("Laissez-moi réfléchir.") for _ in range(2)])
    resultat = module_negociation.negociation(vendeur, fermier, max_rounds=2)
    assert resultat.statut_final == "max_rounds_atteint"
    assert resultat.nombre_rounds == 2
    assert len(sauvegardes[0]["tours"]) == 5


def test_boucle_erreur_sauvegarde_quand_meme(sauvegardes):
    """Un agent en panne définitive → statut 'erreur', MAIS trace conservée."""

    class AgentEnPanne(FauxAgent):
        def chat(self, message):
            raise RuntimeError("Sortie invalide après 3 tentatives.")

    vendeur = FauxAgent([_decision("Je propose 800€/tonne.", prix=800.0)])
    fermier = AgentEnPanne([])
    resultat = module_negociation.negociation(vendeur, fermier, max_rounds=10)
    assert resultat.statut_final == "erreur"
    assert resultat.prix_final is None
    assert len(sauvegardes) == 1
    Negociation.model_validate(sauvegardes[0])
