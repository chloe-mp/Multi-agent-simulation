# Simulateur de négociation B2B multi-agents

Simulation pédagogique d'une négociation commerciale entre deux agents LLM (commercial et agriculteur) sur la vente d'engrais organique premium. Projet exploratoire dans la lignée de mes travaux sur les SMA traditionnels et l'IA agentique (article ECAI 2025).

## Contexte

Le projet simule une négociation entre Pierre (commercial fictif de FertIA) et Didier (agriculteur fictif en Picardie) sur un engrais organique premium issu de surplus de digestats néerlandais. Le contexte sectoriel intègre des faits chiffrés réels sur la crise des engrais (détroit d'Ormuz, MACF européen, directive Nitrates).

## Architecture

- `agent.py` — Classe `Agent` et point d'entrée (`main`)
- `negociation.py` — Boucle de négociation (`jouer_tour`, `negociation`, `EtatNegociation`)
- `retry.py` — Décorateur retry (erreurs réseau transitoires uniquement)
- `models.py` — Modèles Pydantic (`DecisionNegociation`, `Tour`, `Resultat`, `Negociation`)
- `profils.py` — Profils de personnalité des agents (assemblage BASE + PROFIL + CONTEXTE)
- `contexte.py` — Contextes sectoriels (géopolitique, filière néerlandaise)
- `persistence.py` — Persistance JSON atomique
- `audit.py` — Audit a posteriori (détection des prix-fantômes)
- `test_negociation.py` — Tests unitaires (pytest)

## Architecture défensive

Le système combine plusieurs couches de défense contre les défaillances LLM :

1. **Prompts riches** avec contexte sectoriel injecté par f-strings
2. **Schéma JSON Pydantic** avec ordre des champs optimisé (`message` en premier pour forcer le raisonnement avant la décision)
3. **Validation Pydantic** via `@model_validator` (rejet de `statut=accepte` sans `prix_propose`)
4. **Décorateur retry** pour les erreurs réseau transitoires (`ResponseError` 429/503, `ConnectionError`), et **boucle de self-correction** sur `ValidationError` : la cause est renvoyée au modèle (3 tentatives)
5. **Pattern transactionnel** sur `self.messages` (mutation seulement après succès)
6. **Écriture atomique** des fichiers JSON (préservation des fichiers corrompus avec suffixe `.corrupt`)
7. **Audit a posteriori** des hallucinations de prix (`auditer_negociation`, exécuté automatiquement à la fin de chaque négociation)

## Installation

Prérequis : [uv](https://docs.astral.sh/uv/) (installe Python ≥ 3.13 tout seul), [Ollama](https://ollama.com) avec le modèle `qwen3:8b`.

```bash
git clone <url-du-repo>
cd <nom-du-dossier>
uv sync
ollama pull qwen3:8b
```

## Usage

Lancer une simulation :

```bash
python agent.py
```

Les négociations sont sauvegardées dans `negociations.json`, **à la racine du projet** — le chemin est ancré sur le dossier du code (`persistence.py`), pas sur le répertoire de lancement.

## Tests

```bash
uv run pytest test_negociation.py -v
```
