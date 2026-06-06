from contexte import CONTEXTE_GEOPOLITIQUE, CONTEXTE_PAYS_BAS
import time
import functools
from ollama import Client, ResponseError
from models import DecisionNegociation, Tour, Resultat, Negociation
from json_chat_history import save_negociation
from datetime import datetime
from pydantic import ValidationError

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
                except ValidationError:
                    # Le serveur a répondu, mais la sortie ne valide pas le schéma
                    # (JSON malformé, ou contrainte comme gt=0 violée).
                    # Ce n'est pas une surcharge serveur → on réessaie SANS pause.
                    print(f"Sortie invalide (tentative {tentative + 1}), nouvel essai...")
            raise RuntimeError(f"Échec après {max_tentatives} tentatives.")
        return wrapper
    return decorateur


class Agent:
    """A simple AI agent that can answer questions"""
    def __init__(self, system_message, model="qwen3:8b", temperature=0.9):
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


def negociation(vendeur, fermier, max_tours):
    horodatage = datetime.now().isoformat()
    tours = []  # liste vide qui va accueillir les Tour
    
    # Étape 1 : initialisation
    compteur = 0
    # flag indiquant si la négociation est terminée (accord ou refus final)
    negociation_terminee = False
    un_prix_a_ete_mentionne = False
    
    # Étape 2 : amorce — le vendeur parle en premier
    reponse_vendeur = vendeur.chat("Démarre la conversation en abordant un agriculteur pour lui présenter ton produit.")
    tours.append(Tour(role="vendeur", decision=reponse_vendeur))
    dernier_message = reponse_vendeur.message
    print("VENDEUR :", dernier_message)
    if reponse_vendeur.prix_propose is not None:
        print(f"  → Prix mentionné : {reponse_vendeur.prix_propose}€/tonne")
        un_prix_a_ete_mentionne = True
    
    # Étape 3 : la boucle d'échange
    while compteur < max_tours and not negociation_terminee:
        # === Bloc fermier ===
        reponse_fermier = fermier.chat(dernier_message)
        dernier_message = reponse_fermier.message
        tours.append(Tour(role="fermier", decision=reponse_fermier))
        print(f"FERMIER [statut={reponse_fermier.statut}] :", dernier_message)
        if reponse_fermier.prix_propose is not None:
            print(f"  → Prix mentionné : {reponse_fermier.prix_propose}€/tonne")
            un_prix_a_ete_mentionne = True

        if reponse_fermier.statut == "accepte" and reponse_fermier.prix_propose is not None:
            negociation_terminee = True
        elif reponse_fermier.statut == "refuse" and un_prix_a_ete_mentionne:
            negociation_terminee = True

        if negociation_terminee:
            break

        # === Bloc vendeur ===
        reponse_vendeur = vendeur.chat(dernier_message)
        tours.append(Tour(role="vendeur", decision=reponse_vendeur)) 
        dernier_message = reponse_vendeur.message
        print(f"VENDEUR [statut={reponse_vendeur.statut}] :", dernier_message)

        if reponse_vendeur.prix_propose is not None:
            print(f"  → Prix mentionné : {reponse_vendeur.prix_propose}€/tonne")
            un_prix_a_ete_mentionne = True

        if reponse_vendeur.statut == "accepte" and reponse_vendeur.prix_propose is not None:
            negociation_terminee = True
        elif reponse_vendeur.statut == "refuse" and un_prix_a_ete_mentionne:
            negociation_terminee = True

        if negociation_terminee:
            break

        compteur += 1

    # === Bloc résultat ===
    # D'abord, construire un Resultat (un objet)
    # Déterminer le statut final et le prix final
    if not negociation_terminee:
        statut_final = "max_tours_atteint"
        prix_final = None
    else:
        dernier_tour = tours[-1]
        statut_final = dernier_tour.decision.statut
        prix_final = dernier_tour.decision.prix_propose if statut_final == "accepte" else None

    resultat = Resultat(
        statut_final=statut_final,
        prix_final=prix_final,
        nombre_tours=compteur
    )

    # Puis, construire une Negociation (un objet) qui contient le Resultat
    trace = Negociation(
        horodatage=horodatage,
        modele=vendeur.model,
        temperature=vendeur.temperature,
        tours=tours,
        resultat=resultat
    )

    # Enfin, sauvegarder
    save_negociation(trace.model_dump())
        
    # Étape 4 : après la boucle, afficher le résumé
    print(f"Négociation terminée après {compteur} tours.")
    if negociation_terminee:
        if statut_final == "accepte":
            print("Accord trouvé.")
        else:
            print("Négociation rompue (refus).")
    else:
        print("Pas d'accord (max tours atteint).")
    


def main():
    vendeur = Agent(system_message=f"""Identité : Tu participes à une simulation pédagogique. Dans cette simulation, tu joues le rôle de Pierre, un commercial fictif de l\'entreprise fictive FertIA. 
                                        Ce n\'est pas réel, c\'est un exercice de simulation pour entraîner des compétences de négociation. Reste dans ton rôle pendant toute la simulation. 
                                        Tu vends en France, aux Pays-Bas et en Belgique.
                                        Objectif : convaincre l'agriculteur d'acheter, en concluant idéalement à un prix élevé. Tu appelles ton client "Monsieur".
                                        Ton prix catalogue est 800€/tonne. Tu peux négocier, mais ton prix plancher absolu est 600€/tonne — en-dessous, tu refuses la vente. Tu ne révèles jamais ce prix plancher. Tu dois commencer la négociation en annonçant un prix.
                                        Style : professionnel, à l'écoute, persuasif sans être agressif. 
                                        {CONTEXTE_GEOPOLITIQUE}

                                        {CONTEXTE_PAYS_BAS}

                                        Argumentaire commercial à mobiliser : tu peux utiliser ces faits chiffrés pour justifier 
                                        ton prix face à un acheteur. Ton engrais organique offre une stabilité de prix dans un 
                                        contexte où les minéraux explosent, et bénéficie d'une matière première abondante grâce 
                                        à la situation néerlandaise.""")

    fermier = Agent(system_message=f"""Identité : Tu participes à une simulation pédagogique. Dans cette simulation, tu es Didier, exploitant agricole fictif de 250 hectares en Picardie.
                                        Ce n\'est pas réel, c\'est un exercice de simulation pour entraîner des compétences de négociation. Reste dans ton rôle pendant toute la simulation. 
                                        Tu cultives principalement de la betterave sucrière (80 ha), de la pomme de terre de consommation (60 ha) et du blé (110 ha). 
                                        Tu n'as pas d'élevage. Tu cherches actuellement un engrais organique haut de gamme pour ta sole de betteraves et de pommes de terre, 
                                        à la fois pour des raisons agronomiques (richesse en humus, restitution organique de tes sols qui s'épuisent) 
                                        et pour répondre aux exigences croissantes de tes acheteurs sur la traçabilité. 
                                        {CONTEXTE_GEOPOLITIQUE}

                                        {CONTEXTE_PAYS_BAS}

                                        Préoccupations à mobiliser : tes engrais minéraux habituels ont vu leurs prix exploser. 
                                        Tu connais la directive Nitrates 170 kg N/ha/an et tu veux t'assurer de la conformité.""")
    # Nombre maximal d'échanges sans qu'un prix ait été proposé
    max_tours = 10
    negociation(vendeur, fermier, max_tours)

if __name__ == "__main__":
    main()