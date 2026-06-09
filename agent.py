import time
import functools
from ollama import Client, ResponseError
from models import DecisionNegociation, Tour, Resultat, Negociation
from json_chat_history import save_negociation
from profils import system_vendeur, system_fermier, PROFILS_VENDEUR, PROFILS_FERMIER
from datetime import datetime
from pydantic import ValidationError

# ---------------------------------------------------------------------------
# Convention de vocabulaire (pour lever le double sens de "tour") :
#   - "tour"  = UNE seule prise de parole.  -> classe Tour, liste `tours`.
#   - "round" = UN aller-retour complet (fermier + vendeur).
#               -> max_rounds, compteur_rounds, nombre_rounds, "max_rounds_atteint".
# ---------------------------------------------------------------------------


def retry(max_tentatives=10, delai_initial=2):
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
                except ValidationError as e:
                    # Le serveur a répondu, mais la sortie ne valide pas le schéma
                    # (JSON malformé, ou contrainte comme gt=0 violée).
                    # Ce n'est pas une surcharge serveur → on réessaie SANS pause.
                    cause = e.errors()[0].get("msg", str(e))
                    print(f"Sortie invalide (tentative {tentative + 1}) : {cause}")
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

        # @retry peut rejouer TOUT le corps de cette fonction.
        # On ne touche donc pas à self.messages avant l'appel faillible :
        # sinon le message utilisateur serait dupliqué à chaque réessai.
        messages_candidats = self.messages + [
            {'role': 'user', 'content': message}
        ]

        response = self.client.chat(
            model=self.model,
            messages=messages_candidats,
            format=DecisionNegociation.model_json_schema(),
            options={'temperature': self.temperature}
        )

        decision = DecisionNegociation.model_validate_json(response.message.content)

        # On n'arrive ici que si l'appel ET la validation ont réussi.
        # C'est seulement maintenant qu'on valide la mutation de l'état partagé.
        self.messages = messages_candidats + [
            {'role': 'assistant', 'content': decision.message}
        ]
        return decision


def jouer_tour(agent, role, message_a_envoyer, tours, un_prix_a_ete_mentionne):
    """Fait parler un agent une fois (= UN tour), enregistre la prise de parole,
    et calcule si la négo s'arrête.

    Factorise ce qui était dupliqué entre le bloc fermier et le bloc vendeur :
    ce qui est IDENTIQUE forme le corps, ce qui DIFFÈRE (l'agent, le rôle, le
    message envoyé) devient des paramètres.

    Renvoie un triplet (ce qu'on réaffecte doit être RENVOYÉ pour remonter à
    l'appelant ; réaffecter un paramètre ici ne le changerait pas dehors) :
      - reponse                 : la DecisionNegociation produite
      - un_prix_a_ete_mentionne : le drapeau MIS À JOUR
      - negociation_terminee    : True si CE tour conclut la négociation
    `tours` est MUTÉ en place (.append) → pas besoin de le renvoyer.
    """
    reponse = agent.chat(message_a_envoyer)
    tours.append(Tour(role=role, decision=reponse))
    print(f"{role.upper()} [statut={reponse.statut}] :", reponse.message)

    if reponse.prix_propose is not None:
        print(f"  → Prix mentionné : {reponse.prix_propose}€/tonne")
        un_prix_a_ete_mentionne = True

    negociation_terminee = (
        (reponse.statut == "accepte" and reponse.prix_propose is not None)
        or (reponse.statut == "refuse" and un_prix_a_ete_mentionne)
    )
    return reponse, un_prix_a_ete_mentionne, negociation_terminee


def negociation(vendeur, fermier, max_rounds):
    horodatage = datetime.now().isoformat()
    tours = []  # liste des PRISES DE PAROLE (un Tour = une seule prise de parole)

    # Étape 1 : initialisation
    compteur_rounds = 0  # nb de ROUNDS complets (fermier + vendeur) écoulés
    negociation_terminee = False
    un_prix_a_ete_mentionne = False
    erreur = None  # message d'erreur si l'échange ne peut pas aboutir (None = pas d'erreur)

    # Tout l'échange (qui appelle le LLM) est sous try : si un appel échoue
    # DÉFINITIVEMENT (retries épuisés → RuntimeError, ou erreur serveur non
    # transitoire → ResponseError), on ne laisse PAS l'exception tout faire
    # planter — on enregistre la négo en "erreur". On capture CES deux cas
    # précis, pas un `except Exception` nu (qui masquerait les vrais bugs).
    try:
        # Étape 2 : amorce — le vendeur parle en premier.
        # On jette le 3e retour avec `_` : à l'ouverture la négo ne peut pas se
        # conclure, donc negociation_terminee reste à False.
        reponse, un_prix_a_ete_mentionne, _ = jouer_tour(
            vendeur,
            "vendeur",
            "Démarre la conversation en abordant un agriculteur pour lui présenter ton produit.",
            tours,
            un_prix_a_ete_mentionne,
        )
        dernier_message = reponse.message

        # Étape 3 : la boucle d'échange
        while compteur_rounds < max_rounds and not negociation_terminee:
            # === Tour du fermier ===
            reponse, un_prix_a_ete_mentionne, negociation_terminee = jouer_tour(
                fermier, "fermier", dernier_message, tours, un_prix_a_ete_mentionne,
            )
            dernier_message = reponse.message
            if negociation_terminee:
                break

            # === Tour du vendeur ===
            reponse, un_prix_a_ete_mentionne, negociation_terminee = jouer_tour(
                vendeur, "vendeur", dernier_message, tours, un_prix_a_ete_mentionne,
            )
            dernier_message = reponse.message
            if negociation_terminee:
                break

            compteur_rounds += 1

    except (RuntimeError, ResponseError) as e:
        # RuntimeError  : @retry a épuisé ses tentatives.
        # ResponseError : erreur serveur NON transitoire, relancée par @retry.
        erreur = str(e)
        print(f"Erreur pendant la négociation : {erreur}")

    # === Bloc résultat ===
    # Trois issues possibles, dans l'ordre de priorité :
    #   1. erreur       → l'échange a planté
    #   2. pas terminée → on a atteint le plafond de rounds
    #   3. terminée     → accord ou refus, on lit le dernier tour
    if erreur is not None:
        statut_final = "erreur"
        prix_final = None
    elif not negociation_terminee:
        statut_final = "max_rounds_atteint"
        prix_final = None
    else:
        dernier_tour = tours[-1]
        statut_final = dernier_tour.decision.statut
        prix_final = dernier_tour.decision.prix_propose if statut_final == "accepte" else None

    resultat = Resultat(
        statut_final=statut_final,
        prix_final=prix_final,
        nombre_rounds=compteur_rounds,
    )

    trace = Negociation(
        horodatage=horodatage,
        modele=vendeur.model,
        temperature=vendeur.temperature,
        tours=tours,
        resultat=resultat,
    )

    # On sauvegarde dans TOUS les cas — y compris en erreur, pour garder la trace.
    save_negociation(trace.model_dump())

    # Étape 4 : résumé (chaque branche est autonome)
    if erreur is not None:
        print(f"Négociation interrompue par une erreur après {compteur_rounds} rounds.")
    elif negociation_terminee:
        if statut_final == "accepte":
            print(f"Accord trouvé après {compteur_rounds} rounds.")
        else:
            print(f"Négociation rompue (refus) après {compteur_rounds} rounds.")
    else:
        print(f"Pas d'accord (max rounds atteint) après {compteur_rounds} rounds.")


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