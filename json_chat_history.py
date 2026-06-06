import json
import os   # ← nécessaire pour os.replace
import re   # ← pour repérer un prix (en chiffres) dans un message (audit)

def save_negociation(negociation, filename='negociations.json'):
    try:
        with open(filename, 'r', encoding='utf-8') as file:
            historique = json.load(file)
    except FileNotFoundError:
        historique = {"negociations": []}
    except json.JSONDecodeError:
        # Le fichier existe mais est illisible. On NE réinitialise PAS en silence :
        # on met le fichier suspect de côté (récupérable à la main), puis on repart à vide.
        os.replace(filename, filename + '.corrupt')
        historique = {"negociations": []}

    historique["negociations"].append(negociation)

    # Écriture atomique : écrire dans un .tmp, puis remplacer l'original d'un seul coup.
    # os.replace est atomique sur un même système de fichiers ET cross-platform → l'original
    # n'est jamais laissé à moitié écrit. Le .tmp doit être sur le MÊME dossier que la cible
    # (même FS), d'où le nom dérivé de filename plutôt qu'un dossier temp système.
    fichier_temp = filename + '.tmp'
    with open(fichier_temp, 'w', encoding='utf-8') as file:
        json.dump(historique, file, indent=4, ensure_ascii=False)
    os.replace(fichier_temp, filename)


def load_historique_negociations(filename='negociations.json'):
    try:
        with open(filename, 'r', encoding='utf-8') as file:
            return json.load(file)["negociations"]
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, KeyError):
        # Fichier illisible OU structure inattendue (pas de clé "negociations").
        # Read-only → renvoyer [] est sûr, mais ça masque la corruption en silence.
        return []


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
            fantomes.append({
                "index_tour": index,
                "role": tour["role"],
                "prix_propose": prix,
                "message": decision["message"],
            })
    return fantomes