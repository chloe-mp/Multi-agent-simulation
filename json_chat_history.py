import json
import os  # ← nécessaire pour os.replace


def save_negociation(negociation, filename="negociations.json"):
    try:
        with open(filename, "r", encoding="utf-8") as file:
            historique = json.load(file)
    except FileNotFoundError:
        historique = {"negociations": []}
    except json.JSONDecodeError:
        # Le fichier existe mais est illisible. On NE réinitialise PAS en silence :
        # on met le fichier suspect de côté (récupérable à la main), puis on repart à vide.
        os.replace(filename, filename + ".corrupt")
        historique = {"negociations": []}

    historique["negociations"].append(negociation)

    # Écriture atomique : écrire dans un .tmp, puis remplacer l'original d'un seul coup.
    # os.replace est atomique sur un même système de fichiers ET cross-platform → l'original
    # n'est jamais laissé à moitié écrit. Le .tmp doit être sur le MÊME dossier que la cible
    # (même FS), d'où le nom dérivé de filename plutôt qu'un dossier temp système.
    fichier_temp = filename + ".tmp"
    with open(fichier_temp, "w", encoding="utf-8") as file:
        json.dump(historique, file, indent=4, ensure_ascii=False)
    os.replace(fichier_temp, filename)


def load_historique_negociations(filename="negociations.json"):
    try:
        with open(filename, "r", encoding="utf-8") as file:
            return json.load(file)["negociations"]
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, KeyError) as e:
        # Fichier illisible OU structure inattendue (pas de clé "negociations").
        # On échoue franchement (même philosophie que _assembler dans profils.py) :
        # renvoyer [] ici masquerait la corruption en silence — le fichier existe,
        # ce n'est PAS la même situation que FileNotFoundError (rien à lire = liste vide).
        raise ValueError(
            f"Historique {filename!r} corrompu ou structure inattendue : {e}"
        ) from e