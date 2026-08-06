import functools
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ollama import Client, ResponseError
from pydantic import ValidationError

from audit import auditer_negociation
from json_chat_history import save_negociation
from models import DecisionNegociation, Negociation, Resultat, Tour
from profils import system_fermier, system_vendeur

# ---------------------------------------------------------------------------
# Convention de vocabulaire (pour lever le double sens de "tour") :
#   - "tour"  = UNE seule prise de parole.  -> classe Tour, liste `tours`.
#   - "round" = UN aller-retour complet (fermier + vendeur).
#               -> max_rounds, compteur_rounds, nombre_rounds, "max_rounds_atteint".
# ---------------------------------------------------------------------------


def retry(max_tentatives=10, delai_initial=2):
    """Retry UNIQUEMENT pour les erreurs réseau transitoires (429/503, connexion).

    ValidationError n'est PAS gérée ici : un décorateur générique relance
    func(*args, **kwargs) à l'identique — il ne peut pas modifier les messages
    entre deux tentatives. La correction des sorties invalides demande de
    renvoyer l'erreur au modèle → elle vit dans chat() (self-correction).
    """
    def decorateur(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            delai = delai_initial
            for tentative in range(max_tentatives):
                try:
                    return func(*args, **kwargs)
                except ResponseError as e:
                    # ResponseError vient d'ollama et porte un .status_code.
                    # On ne réessaie QUE les erreurs serveur transitoires.
                    if e.status_code not in (429, 503):
                        raise
                    print(f"Erreur serveur {e.status_code}, pause {delai}s...")
                    time.sleep(delai)
                    delai = min(delai * 2, 60)
                except ConnectionError:
                    # ConnectionError (built-in) n'a PAS de .status_code :
                    # lire e.status_code ici plantait avec AttributeError.
                    # Pas de status à filtrer → on la considère toujours transitoire.
                    print(f"Connexion impossible, pause {delai}s...")
                    time.sleep(delai)
                    delai = min(delai * 2, 60)
            raise RuntimeError(f"Échec après {max_tentatives} tentatives.")
        return wrapper
    return decorateur


class Agent:
    """A simple AI agent that can answer questions"""
    def __init__(self, system_message, model="qwen3:8b", temperature=0.5):
        self.client = Client()
        self.model = model
        self.system_message = system_message
        self.temperature = temperature
        self.messages = [
            {'role': 'system', 'content': system_message}
        ]

    @retry(max_tentatives=10, delai_initial=2)
    def chat(self, message):
        """Process a user message and return a response"""

        # @retry peut rejouer TOUT le corps de cette fonction (erreurs réseau).
        # On ne touche donc pas à self.messages avant la fin : sinon le message
        # utilisateur serait dupliqué à chaque réessai.
        messages_candidats = self.messages + [
            {'role': 'user', 'content': message}
        ]

        # Boucle de self-correction : sur sortie invalide, on RENVOIE la cause au
        # modèle dans le contexte de la tentative suivante — au lieu de rejouer à
        # l'identique en espérant un meilleur tirage. Le feedback sert aux essais
        # uniquement : il n'est JAMAIS persisté dans self.messages.
        decision = None
        cause = None
        for tentative in range(3):
            messages_essai = messages_candidats
            if cause is not None:
                messages_essai = messages_candidats + [
                    {'role': 'user', 'content': (
                        f"Ta réponse précédente était invalide ({cause}). "
                        "Réponds uniquement avec un JSON conforme au schéma."
                    )}
                ]

            response = self.client.chat(
                model=self.model,
                messages=messages_essai,
                format=DecisionNegociation.model_json_schema(),
                options={'temperature': self.temperature}
            )

            try:
                decision = DecisionNegociation.model_validate_json(response.message.content)
                break
            except ValidationError as e:
                cause = e.errors()[0].get("msg", str(e))
                print(f"Sortie invalide (tentative {tentative + 1}/3) : {cause}")

        if decision is None:
            # 3 échecs malgré le feedback → échec franc, rattrapé par negociation().
            raise RuntimeError("Sortie invalide après 3 tentatives de self-correction.")

        # On n'arrive ici que si l'appel ET la validation ont réussi.
        # C'est seulement maintenant qu'on valide la mutation de l'état partagé.
        self.messages = messages_candidats + [
            {'role': 'assistant', 'content': decision.message}
        ]
        return decision

@dataclass
class EtatNegociation:
    tours: list = field(default_factory=list)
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
        (reponse.statut == "accepte" and reponse.prix_propose is not None)
        or (reponse.statut == "refuse" and etat.un_prix_a_ete_mentionne)
    )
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
        prix_final = dernier_tour.decision.prix_propose if statut_final == "accepte" else None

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
        print(f"AUDIT — {len(fantomes)} prix-fantôme(s) détecté(s) : un prix_propose n'apparaît pas dans son message.")

    # Étape 4 : résumé (chaque branche est autonome)
    if erreur is not None:
        print(f"Négociation interrompue par une erreur après {etat.compteur_rounds} rounds.")
    elif etat.negociation_terminee:
        if statut_final == "accepte":
            print(f"Accord trouvé après {etat.compteur_rounds} rounds.")
        else:
            print(f"Négociation rompue (refus) après {etat.compteur_rounds} rounds.")
    else:
        print(f"Pas d'accord (max rounds atteint) après {etat.compteur_rounds} rounds.")

    return resultat


def main():
    # Choisis ici les deux profils à confronter.
    # Profils vendeur : equilibre, agressif, conciliant, technique.
    # Profils fermier : equilibre, mefiant, presse, budget_serre.
    profil_vendeur = "conciliant"
    profil_fermier = "presse"

    vendeur = Agent(system_message=system_vendeur(profil_vendeur))
    fermier = Agent(system_message=system_fermier(profil_fermier))

    # Nombre maximal de ROUNDS (un round = un aller-retour fermier + vendeur)
    max_rounds = 10

    print(f"=== Négociation : vendeur '{profil_vendeur}' vs fermier '{profil_fermier}' ===")
    negociation(vendeur, fermier, max_rounds)

    # --- Variante : confronter TOUTES les combinaisons de profils ---
    # Décommente pour lancer un round-robin (attention : beaucoup d'appels LLM).
    #
    # for nom_v in PROFILS_VENDEUR:
    #     for nom_f in PROFILS_FERMIER:
    #         print(f"\n=== Négociation : vendeur '{nom_v}' vs fermier '{nom_f}' ===")
    #         v = Agent(system_message=system_vendeur(nom_v))
    #         f = Agent(system_message=system_fermier(nom_f))
    #         negociation(v, f, max_rounds)


if __name__ == "__main__":
    main()