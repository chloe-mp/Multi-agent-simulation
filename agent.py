from ollama import Client
from pydantic import ValidationError

from models import DecisionNegociation
from negociation import negociation
from profils import system_fermier, system_vendeur
from retry import retry


class Agent:
    """Un des deux participants LLM de la simulation (vendeur ou fermier).

    Encapsule un client Ollama et l'historique de la conversation
    (`self.messages`). Chaque appel à chat() renvoie une DecisionNegociation
    validée par Pydantic.
    """

    def __init__(self, system_message, model="qwen3:8b", temperature=0.5):
        self.client = Client()
        self.model = model
        self.system_message = system_message
        self.temperature = temperature
        self.messages = [{"role": "system", "content": system_message}]

    @retry(max_tentatives=10, delai_initial=2)
    def chat(self, message):
        """Envoie `message` au modèle et renvoie sa décision validée.

        Lève RuntimeError si la sortie reste invalide après 3 tentatives de
        self-correction. Les erreurs réseau transitoires sont, elles, retentées
        par le décorateur @retry (qui peut rejouer TOUT le corps de cette
        fonction).
        """

        # @retry peut rejouer tout le corps de cette fonction (erreurs réseau).
        # On ne touche donc pas à self.messages avant la fin : sinon le message
        # utilisateur serait dupliqué à chaque réessai.
        messages_candidats = self.messages + [{"role": "user", "content": message}]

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
                    {
                        "role": "user",
                        "content": (
                            f"Ta réponse précédente était invalide ({cause}). "
                            "Réponds uniquement avec un JSON conforme au schéma."
                        ),
                    }
                ]

            response = self.client.chat(
                model=self.model,
                messages=messages_essai,
                format=DecisionNegociation.model_json_schema(),
                options={"temperature": self.temperature},
            )

            try:
                decision = DecisionNegociation.model_validate_json(
                    response.message.content
                )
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
            {"role": "assistant", "content": decision.message}
        ]
        return decision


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

    print(
        f"=== Négociation : vendeur '{profil_vendeur}' vs fermier '{profil_fermier}' ==="
    )
    negociation(vendeur, fermier, max_rounds)

    # --- Variante : confronter TOUTES les combinaisons de profils ---
    # Décommente le bloc ci-dessous (import compris) pour lancer un round-robin
    # (attention : beaucoup d'appels LLM).
    #
    # from profils import PROFILS_FERMIER, PROFILS_VENDEUR
    #
    # for nom_v in PROFILS_VENDEUR:
    #     for nom_f in PROFILS_FERMIER:
    #         print(f"\n=== Négociation : vendeur '{nom_v}' vs fermier '{nom_f}' ===")
    #         v = Agent(system_message=system_vendeur(nom_v))
    #         f = Agent(system_message=system_fermier(nom_f))
    #         negociation(v, f, max_rounds)


if __name__ == "__main__":
    main()
