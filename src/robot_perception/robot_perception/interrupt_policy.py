"""Décider, quand l'utilisateur parle par-dessus le robot, s'il *modifie* la tâche en
cours ou s'il en lance une *nouvelle*.

Deux chemins volontairement séparés :

1. **Arrêt** — déterministe, sans LLM. « stop », « tais-toi », « arrête » doivent
   couper la parole en quelques millisecondes. Faire dépendre un ordre d'arrêt d'une
   inférence, c'est accepter qu'il échoue quand le modèle est chargé ou absent : c'est
   exactement le chemin de contrôle prioritaire que l'architecture réserve à SAFETY.
2. **Bruit vs parole** — filtre déterministe fondé sur les mots utiles et la similarité
   avec ce que le robot vient réellement de prononcer.
3. **Lié vs indépendant** — indices de correction explicites et vocabulaire partagé.
   Les cas ambigus vont en file plutôt que de couper une réponse encore valable.

Ce module est sans dépendance ROS pour que le banc d'essai (`bench/bench_interrupt.py`)
mesure exactement le code qui tourne en production.
"""
import re
import unicodedata
from difflib import SequenceMatcher

# Ordres d'arrêt : formulations courtes et sans ambiguïté uniquement. Ajouter ici une
# tournure vague ferait couper le robot au milieu d'une phrase anodine.
STOP_PATTERNS = re.compile(
    r'^\W*(?:'
    r'stop|stoppe|silence|chut|'
    r'(?:tu peux |peux-tu |)?(?:t[’\']|te )?(?:tais|taire)(?:-| )?(?:toi)?|'
    r'arr[êe]te[sz]?(?: toi| de parler| tout)?|'
    r'ferme[- ]la|la ferme|'
    r'laisse tomber|[çc]a suffit'
    # Volontairement absents : « c'est bon » (souvent un simple acquiescement) et
    # « oublie ça » (qui appartient à l'outil mémoire `oublier_memoire`).
    r')\W*$',
    re.IGNORECASE,
)

_FILLERS = {'euh', 'heu', 'hum', 'hmm', 'mh', 'ben', 'bah'}
_FUNCTION_WORDS = {
    'a', 'au', 'aux', 'ce', 'ces', 'comment', 'de', 'des', 'du', 'en', 'est',
    'et', 'il', 'je', 'la', 'le', 'les', 'mais', 'me', 'moi', 'on', 'ou',
    'peux', 'que', 'qui', 'se', 'te', 'tu', 'un', 'une',
}
_RELATED_CUES = re.compile(
    r'^\s*(?:non\b|mais\b|attends?\b|en fait\b|plut[oô]t\b|sans\b|avec\b)|'
    r'\b(?:plus court|plus long|moins long|depuis le d[eé]but|dans tout [çc]a|'
    r'reprends?|continue|reformule|r[eé]sume|d[eé]taille|autrement|maximum|'
    r'j[’\']ai (?:pas|rien) compris|comme si j[’\']avais)\b|'
    r'\ben\s+(?:une|deux|trois|quatre|cinq|\d+)\s+phrases?\b',
    re.IGNORECASE,
)


def _normalised_words(text: str) -> list[str]:
    plain = unicodedata.normalize('NFKD', (text or '').lower())
    plain = ''.join(char for char in plain if not unicodedata.combining(char))
    return re.findall(r'[a-z]+', plain)


def is_probable_noise(text: str, spoken: str = '') -> bool:
    """Filtre déterministe des fragments vides et de l'écho du robot.

    Les phrases courtes mais porteuses de sens (``stop``, ``oui``, ``continue``) sont
    conservées. L'écho est comparé au texte réellement prononcé, pas à la réponse
    complète prévue, afin de ne pas rejeter une correction qui reprend le sujet.
    """
    words = _normalised_words(text)
    if not words:
        return True

    meaningful = [
        word for word in words
        if word not in _FILLERS and word not in _FUNCTION_WORDS
    ]
    if not meaningful and len(words) <= 6:
        return True

    spoken_words = _normalised_words(spoken)
    if not spoken_words:
        return False

    normalised = ' '.join(words)
    spoken_normalised = ' '.join(spoken_words)
    if len(normalised) >= 8 and normalised in spoken_normalised:
        return True

    if len(normalised) >= 12:
        similarity = SequenceMatcher(None, normalised, spoken_normalised).ratio()
        if similarity >= 0.78:
            return True

    spoken_content = {
        word for word in spoken_words
        if word not in _FILLERS and word not in _FUNCTION_WORDS
    }
    if len(meaningful) >= 2:
        echoed = sum(word in spoken_content for word in meaningful) / len(meaningful)
        if echoed >= 0.80:
            return True

    return False


def is_stop(text: str) -> bool:
    """Ordre d'arrêt pur : couper la parole, ne rien générer en retour."""
    return bool(STOP_PATTERNS.match(text.strip()))


def classify(client, model: str, current: str, new: str) -> bool:
    """True = correction liée ; False = demande autonome à mettre en file.

    ``client`` et ``model`` restent dans la signature pour la compatibilité du banc,
    mais la décision ne dépend plus d'un LLM instable.
    """
    del client, model
    if _RELATED_CUES.search(new or ''):
        return True

    current_content = {
        word for word in _normalised_words(current)
        if word not in _FUNCTION_WORDS and word not in _FILLERS and len(word) >= 3
    }
    new_content = {
        word for word in _normalised_words(new)
        if word not in _FUNCTION_WORDS and word not in _FILLERS and len(word) >= 3
    }
    return bool(current_content & new_content)


def route(client, model: str, current: str, new: str, spoken: str = '') -> str:
    """Renvoie ``related``, ``independent`` ou ``ignore`` après le STT."""
    if is_probable_noise(new, spoken):
        return 'ignore'
    return 'related' if classify(client, model, current, new) else 'independent'
