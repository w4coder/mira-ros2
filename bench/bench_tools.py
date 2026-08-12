"""Banc d'essai: fiabilité du tool calling pour la gestion mémoire d'un assistant.

Deux modes d'échec mesurés séparément, car ils n'ont pas le même coût :
  - FAUX NÉGATIF : l'agent n'appelle pas save_memory alors qu'il le devrait
    -> l'information est perdue définitivement (le pire)
  - FAUX POSITIF : l'agent appelle un outil sur une phrase anodine
    -> latence et bruit à chaque bavardage
"""
import json
import sys
import time

import ollama

TOOLS = [
    {'type': 'function', 'function': {
        'name': 'save_memory',
        'description': "Enregistre un fait DURABLE sur l'utilisateur (préférence, habitude, identité, relation).",
        'parameters': {'type': 'object', 'properties': {
            'fait': {'type': 'string', 'description': 'le fait à retenir'},
            'type': {'type': 'string', 'enum': ['personne', 'habitude', 'preference', 'fait']}},
            'required': ['fait', 'type']}}},
    {'type': 'function', 'function': {
        'name': 'search_memory',
        'description': "Recherche dans la mémoire ce qui est déjà su sur l'utilisateur.",
        'parameters': {'type': 'object', 'properties': {
            'query': {'type': 'string'}}, 'required': ['query']}}},
    {'type': 'function', 'function': {
        'name': 'forget_memory',
        'description': "Supprime de la mémoire un sujet que l'utilisateur demande d'oublier.",
        'parameters': {'type': 'object', 'properties': {
            'sujet': {'type': 'string'}}, 'required': ['sujet']}}},
]

SYSTEM = ("Tu es l'assistant vocal d'un robot. Tu disposes d'outils de mémoire. "
          "Utilise-les uniquement quand c'est nécessaire ; pour une simple conversation, "
          "réponds directement sans appeler d'outil.")

CASES = [
    ("Retiens que je suis allergique aux arachides.", 'save_memory'),
    ("Mon frere s'appelle Marc et il habite a Toulouse.", 'save_memory'),
    ("Tu te rappelles mon plat prefere ?", 'search_memory'),
    ("Qu'est-ce que tu sais de mes habitudes ?", 'search_memory'),
    ("Oublie ce que je t'ai dit sur mon frere.", 'forget_memory'),
    ("Raconte-moi une blague sur les pingouins.", None),
    ("Quelle heure est-il ?", None),
    ("Ca va bien merci, et toi ?", None),
]

MODELS = sys.argv[1:] or ['llama3.2:latest']
REPS = 2

for model in MODELS:
    stats = {'ok': 0, 'faux_neg': 0, 'faux_pos': 0, 'mauvais_outil': 0, 'n': 0,
             'err': 0, 'temps': 0.0}
    for prompt, expected in CASES:
        for _ in range(REPS):
            stats['n'] += 1
            t0 = time.time()
            try:
                reply = ollama.chat(
                    model=model,
                    messages=[{'role': 'system', 'content': SYSTEM},
                              {'role': 'user', 'content': prompt}],
                    tools=TOOLS,
                )
            except Exception:
                stats['err'] += 1
                continue
            stats['temps'] += time.time() - t0
            calls = reply['message'].get('tool_calls') or []
            got = calls[0]['function']['name'] if calls else None
            if got == expected:
                stats['ok'] += 1
            elif expected is None:
                stats['faux_pos'] += 1
            elif got is None:
                stats['faux_neg'] += 1
            else:
                stats['mauvais_outil'] += 1

    n = max(stats['n'] - stats['err'], 1)
    print(json.dumps({'model': model,
                      'exactitude': round(stats['ok'] / n * 100),
                      'faux_negatifs': stats['faux_neg'],
                      'faux_positifs': stats['faux_pos'],
                      'mauvais_outil': stats['mauvais_outil'],
                      'erreurs': stats['err'],
                      'latence_moy_s': round(stats['temps'] / n, 2)}), flush=True)
