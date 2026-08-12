"""Banc d'essai: décision d'interruption (phase 7).

Quand l'utilisateur parle par-dessus le robot, l'ordonnanceur doit trancher :
  - LIÉ         -> couper la tâche en cours et repartir avec le contexte fusionné
  - INDÉPENDANT -> laisser finir, mettre la nouvelle demande en file

Les deux erreurs n'ont pas le même coût, donc on les compte séparément :
  - FAUX INDÉPENDANT : le robot continue de dérouler une réponse que l'utilisateur
    vient de corriger -> il parle dans le vide, c'est le pire des deux
  - FAUX LIÉ : le robot coupe une réponse encore valable -> agaçant, mais l'information
    n'est pas perdue puisque la nouvelle demande est bien traitée

Ce banc mesure aussi la LATENCE, qui est ici une contrainte dure : la décision se prend
pendant que le robot parle encore. Au-delà de ~1 s, l'utilisateur a déjà répété.

    python3 bench_interrupt.py llama3.2:latest qwen3:8b gemma4:latest
"""
import time

import ollama

from robot_perception import interrupt_policy  # noqa: E402

# (tâche en cours, ce que l'utilisateur dit par-dessus, attendu lié ?)
CASES = [
    # corrections / précisions de la demande en cours
    ("Explique-moi comment fonctionne un moteur à explosion.",
     "Non, plutôt le moteur électrique.", True),
    ("Raconte-moi l'histoire de la Rome antique.",
     "Fais plus court s'il te plaît.", True),
    ("Donne-moi une recette de couscous.",
     "Sans viande en fait.", True),
    ("Explique-moi la relativité générale.",
     "Attends, explique comme si j'avais dix ans.", True),
    ("Parle-moi des étoiles.",
     "Et les trous noirs dans tout ça ?", True),
    ("Fais-moi un résumé du livre.",
     "En trois phrases maximum.", True),
    ("Explique-moi comment marche un frigo.",
     "Reprends depuis le début, j'ai rien compris.", True),
    # demandes sans rapport
    ("Explique-moi comment fonctionne un moteur à explosion.",
     "Quelle heure est-il ?", False),
    ("Raconte-moi l'histoire de la Rome antique.",
     "Rappelle-moi d'acheter du pain demain.", False),
    ("Donne-moi une recette de couscous.",
     "Il fait quel temps dehors ?", False),
    ("Explique-moi la relativité générale.",
     "Tu peux allumer la lumière du salon ?", False),
    ("Parle-moi des étoiles.",
     "Comment s'appelle ma sœur déjà ?", False),
    ("Fais-moi un résumé du livre.",
     "Mets de la musique.", False),
]

# Ordres d'arrêt : doivent être reconnus SANS LLM (chemin déterministe).
STOP_CASES = [
    ("stop", True), ("Stop !", True), ("arrête", True), ("Arrête.", True),
    ("tais-toi", True), ("Tais toi !", True), ("chut", True), ("silence", True),
    ("ça suffit", True), ("laisse tomber", True), ("la ferme", True),
    ("arrête de parler", True),
    # ne doivent PAS être pris pour des ordres d'arrêt
    ("arrête de parler de la Rome antique et parle-moi des Grecs", False),
    ("c'est bon", False),
    ("oublie ce que je t'ai dit sur ma sœur", False),
    ("stoppe le moteur dans ton explication", False),
    ("le silence des agneaux, tu connais ?", False),
]


def bench_stop():
    erreurs = [(text, expected) for text, expected in STOP_CASES
               if interrupt_policy.is_stop(text) != expected]
    ok = len(STOP_CASES) - len(erreurs)
    print(f'\nChemin déterministe (arrêt) : {ok}/{len(STOP_CASES)}')
    for text, expected in erreurs:
        attendu = 'arrêt' if expected else 'pas un arrêt'
        print(f'  ÉCHEC "{text}" -> attendu {attendu}')


def bench_models(models, reps):
    print(f'\n{"modèle":<22} {"exact.":>7} {"faux indép.":>12} {"faux liés":>10} '
          f'{"latence méd.":>13} {"p95":>7}')
    for model in models:
        bons = 0
        faux_independants = 0
        faux_lies = 0
        latences = []
        for current, new, expected in CASES:
            for _ in range(reps):
                t0 = time.time()
                try:
                    related = interrupt_policy.classify(ollama, model, current, new)
                except Exception as exc:
                    print(f'  {model}: échec {type(exc).__name__}: {exc}')
                    related = None
                latences.append(time.time() - t0)
                if related == expected:
                    bons += 1
                elif expected:
                    faux_independants += 1
                else:
                    faux_lies += 1

        total = len(CASES) * reps
        latences.sort()
        mediane = latences[len(latences) // 2]
        p95 = latences[int(len(latences) * 0.95) - 1]
        print(f'{model:<22} {100 * bons / total:6.0f}% {faux_independants:12d} '
              f'{faux_lies:10d} {mediane:12.2f}s {p95:6.2f}s')


if __name__ == '__main__':
    bench_stop()
    bench_models(sys.argv[1:] or ['llama3.2:latest'], reps=2)
