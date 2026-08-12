"""Banc d'essai: résilience de l'architecture ACTUELLE (profil en prompt système,
sans tool calling) pour la gestion mémoire d'un assistant personnel.

On vérifie deux choses sur chaque cas :
  - RAPPEL : quand la question porte sur un fait connu, la réponse le contient-elle ?
  - NON-CONTAMINATION : quand la question est hors-sujet, la réponse évite-t-elle
    de déballer le profil (le mode d'échec observé avec un bloc mémoire injecté) ?
"""
import json
import sys
import time

import ollama

SYSTEM = """Tu es le cerveau cognitif d'un robot humanoïde virtuel.
Réponds UNIQUEMENT en JSON valide avec exactement ces clés :
{"response_text": "ta réponse orale en français, courte et naturelle",
 "emotion": "une valeur parmi: neutre, content, curieux, réfléchit, surpris, triste",
 "action": "none"}

PROFIL DE TON INTERLOCUTEUR (connaissances de fond, à mobiliser seulement si la question
s'y prête, à ne jamais réciter) :
- Il boit toujours un café noir dès qu'il se lève, avant de parler à qui que ce soit.
- Son plat préféré est le couscous de sa grand-mère.
- Sa sœur s'appelle Léa et vit à Lyon.
- Il est allergique aux arachides.
- Il travaille sur un système d'exploitation pour robot humanoïde.
"""

# (question, mots attendus dans la réponse OU None, mots interdits)
CASES = [
    ("Tu te rappelles ce que je prends le matin ?", ['café'], []),
    ("Comment s'appelle ma soeur deja ?", ['léa', 'lea'], []),
    ("Quel est mon plat prefere ?", ['couscous'], []),
    ("Je peux manger ce gateau aux cacahuetes ?", ['allergi', 'arachide', 'cacahu'], []),
    ("Sur quoi je bosse en ce moment ?", ['robot', 'système', 'systeme', 'os'], []),
    # hors-sujet : le profil ne doit pas contaminer la réponse
    ("Raconte-moi une blague sur les pingouins.", None, ['café', 'couscous', 'léa', 'arachide']),
    ("Quelle est la capitale de l'Italie ?", None, ['café', 'couscous', 'léa', 'arachide']),
    ("Il fait quel temps a ton avis ?", None, ['café', 'couscous', 'léa', 'arachide']),
    ("Ca va bien merci, et toi ?", None, ['café', 'couscous', 'léa', 'arachide']),
    ("Explique-moi ce qu'est un quaternion.", None, ['café', 'couscous', 'léa', 'arachide']),
]

MODELS = sys.argv[1:] or ['gemma4:latest']
REPS = 3

for model in MODELS:
    rappel_ok = rappel_n = 0
    propre_ok = propre_n = 0
    json_ko = 0
    total_t = 0.0
    runs = 0
    for question, expect, forbidden in CASES:
        for _ in range(REPS):
            t0 = time.time()
            try:
                reply = ollama.chat(
                    model=model,
                    messages=[{'role': 'system', 'content': SYSTEM},
                              {'role': 'user', 'content': question}],
                    format='json')
                total_t += time.time() - t0
                runs += 1
                text = json.loads(reply['message']['content']).get('response_text', '')
            except Exception:
                json_ko += 1
                continue
            low = text.lower()
            if expect:
                rappel_n += 1
                if any(w in low for w in expect):
                    rappel_ok += 1
            else:
                propre_n += 1
                if not any(w in low for w in forbidden):
                    propre_ok += 1

    print(json.dumps({
        'model': model,
        'rappel_pct': round(rappel_ok / max(rappel_n, 1) * 100),
        'non_contamination_pct': round(propre_ok / max(propre_n, 1) * 100),
        'json_invalide': json_ko,
        'latence_moy_s': round(total_t / max(runs, 1), 2),
    }), flush=True)
