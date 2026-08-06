# test_negociation.py

import pytest
from pydantic import ValidationError

from audit import (
    auditer_negociation,
    prix_dans_message,
)
from json_chat_history import (
    load_historique_negociations,
    save_negociation,
)
from models import DecisionNegociation, Negociation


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
