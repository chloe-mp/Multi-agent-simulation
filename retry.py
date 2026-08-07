import functools
import time

from ollama import ResponseError


def retry(max_tentatives=10, delai_initial=2):
    """Retry UNIQUEMENT pour les erreurs réseau transitoires (429/503, connexion).

    ValidationError n'est PAS gérée ici : un décorateur générique relance
    func(*args, **kwargs) à l'identique — il ne peut pas modifier les messages
    entre deux tentatives. La correction des sorties invalides demande de
    renvoyer l'erreur au modèle → elle vit dans Agent.chat() (self-correction).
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
