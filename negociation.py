from dataclasses import dataclass, field
from datetime import UTC, datetime

from ollama import ResponseError

from audit import auditer_negociation
from models import Negociation, Resultat, Tour
from persistence import save_negociation

# ---------------------------------------------------------------------------
# Convention de vocabulaire (pour lever le double sens de "tour") :
#   - "tour"  = UNE seule prise de parole.  -> classe Tour, liste `tours`.
#   - "round" = UN aller-retour complet (fermier + vendeur).
#               -> max_rounds, compteur_rounds, nombre_rounds, "max_rounds_atteint".
# ---------------------------------------------------------------------------


@dataclass
class EtatNegociation:
    """État mutable partagé de la boucle de négociation (voir la convention
    tour/round ci-dessus). Créé neuf par negociation() à chaque appel."""

    tours: list[Tour] = field(default_factory=list)
    un_prix_a_ete_mentionne: bool = False
    compteur_rounds: int = 0
    negociation_terminee: bool = False


def jouer_tour(etat, agent, role, message_a_envoyer):
    """Fait parler un agent une fois (= UN tour) et met à jour l'état partagé.

    Tous les effets portent sur `etat` : enregistrement du tour, affichage,
    drapeau de prix, calcul d'arrêt. Retourne uniquement la décision produite.
    """
    reponse = agent.chat(message_a_envoyer)
    etat.tours.append(Tour(role=role, decision=reponse))
    print(f"{role.upper()} [statut={reponse.statut}] :", reponse.message)

    if reponse.prix_propose is not None:
        print(f"  → Prix mentionné : {reponse.prix_propose}€/tonne")
        etat.un_prix_a_ete_mentionne = True

    etat.negociation_terminee = (
        reponse.statut == "accepte" and reponse.prix_propose is not None
    ) or (reponse.statut == "refuse" and etat.un_prix_a_ete_mentionne)
    return reponse


def negociation(vendeur, fermier, max_rounds):
    horodatage = datetime.now(UTC).isoformat()

    # L'état est créé ICI, neuf à chaque appel : s'il était passé en paramètre,
    # un appelant qui le réutiliserait (ex. le round-robin) mélangerait les
    # négociations entre elles — même piège que la liste partagée, un niveau
    # au-dessus.
    etat = EtatNegociation()
    erreur = None  # reste LOCAL : jouer_tour n'y touche pas

    # Tout l'échange est sous try : échec définitif (retries épuisés → RuntimeError,
    # ou erreur serveur non transitoire → ResponseError) → négo enregistrée en
    # "erreur", pas de crash.
    try:
        # Étape 2 : amorce — le vendeur parle en premier.
        reponse = jouer_tour(
            etat,
            vendeur,
            "vendeur",
            "Démarre la conversation en abordant un agriculteur pour lui présenter ton produit.",
        )
        dernier_message = reponse.message

        # Étape 3 : la boucle d'échange — fermier puis vendeur, factorisés :
        # le corps est identique, seuls l'agent et le rôle changent.
        while etat.compteur_rounds < max_rounds and not etat.negociation_terminee:
            for agent, role in ((fermier, "fermier"), (vendeur, "vendeur")):
                reponse = jouer_tour(etat, agent, role, dernier_message)
                dernier_message = reponse.message
                if etat.negociation_terminee:
                    break
            else:
                # for/else : le else ne s'exécute QUE si le for n'a PAS été
                # interrompu par break → les DEUX tours ont eu lieu,
                # donc un round complet de plus.
                etat.compteur_rounds += 1

    except (RuntimeError, ResponseError) as e:
        erreur = str(e)
        print(f"Erreur pendant la négociation : {erreur}")

    # === Bloc résultat : 1. erreur  2. plafond de rounds  3. accord/refus ===
    if erreur is not None:
        statut_final = "erreur"
        prix_final = None
    elif not etat.negociation_terminee:
        statut_final = "max_rounds_atteint"
        prix_final = None
    else:
        dernier_tour = etat.tours[-1]
        statut_final = dernier_tour.decision.statut
        prix_final = (
            dernier_tour.decision.prix_propose if statut_final == "accepte" else None
        )

    resultat = Resultat(
        statut_final=statut_final,
        prix_final=prix_final,
        nombre_rounds=etat.compteur_rounds,
    )

    trace = Negociation(
        horodatage=horodatage,
        modele=vendeur.model,
        temperature=vendeur.temperature,
        tours=etat.tours,
        resultat=resultat,
    )

    # On sauvegarde dans TOUS les cas — y compris en erreur, pour garder la trace.
    donnees_trace = trace.model_dump()
    save_negociation(donnees_trace)

    # Audit a posteriori des prix-fantômes.
    fantomes = auditer_negociation(donnees_trace)
    if fantomes:
        print(
            f"AUDIT — {len(fantomes)} prix-fantôme(s) détecté(s) : un prix_propose n'apparaît pas dans son message."
        )

    # Étape 4 : résumé (chaque branche est autonome)
    if erreur is not None:
        print(
            f"Négociation interrompue par une erreur après {etat.compteur_rounds} rounds."
        )
    elif etat.negociation_terminee:
        if statut_final == "accepte":
            print(f"Accord trouvé après {etat.compteur_rounds} rounds.")
        else:
            print(f"Négociation rompue (refus) après {etat.compteur_rounds} rounds.")
    else:
        print(f"Pas d'accord (max rounds atteint) après {etat.compteur_rounds} rounds.")

    return resultat
