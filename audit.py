import re


def prix_dans_message(prix, message):
    """Vrai si `prix` (sa partie entière, en chiffres) apparaît tel quel dans `message`.

    720.0 -> on cherche '720'. La frontière (?<!\\d)...(?!\\d) évite de matcher
    '720' à l'intérieur de '1720' ou '7203', tout en acceptant '720€',
    '720 €/tonne', '720,00€'. Ne reconnaît PAS les nombres écrits en toutes
    lettres ('sept cent vingt').
    """
    if prix is None:
        return True  # rien à vérifier
    entier = str(int(prix))
    return re.search(rf"(?<!\d){re.escape(entier)}(?!\d)", message) is not None


def auditer_negociation(negociation):
    """Repère les 'prix-fantômes' d'une négociation : un prix_propose renseigné
    dont le montant n'apparaît PAS dans le message du même tour.

    Renvoie la liste des tours fautifs (dicts {index_tour, role, prix_propose,
    message}). Liste vide = aucun prix-fantôme détecté.

    Portée : détecte la HALLUCINATION (champ rempli, chiffre absent du texte).
    NE détecte PAS la sous-déclaration (prix présent dans le texte mais champ à
    None) : distinguer une offre d'une simple citation demande un jugement
    sémantique, hors de portée d'une vérification déterministe.
    """
    fantomes = []
    for index, tour in enumerate(negociation["tours"]):
        decision = tour["decision"]
        prix = decision["prix_propose"]
        if prix is not None and not prix_dans_message(prix, decision["message"]):
            fantomes.append(
                {
                    "index_tour": index,
                    "role": tour["role"],
                    "prix_propose": prix,
                    "message": decision["message"],
                }
            )
    return fantomes
