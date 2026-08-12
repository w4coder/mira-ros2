import json
import re
import threading

import ollama
import rclpy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from robot_msgs.srv import (
    ConversationQuery, ConversationRotate, MemoryBrowse, MemoryDelete, MemoryForget,
    MemoryQuery, MemoryWrite,
)
from std_srvs.srv import Trigger

from robot_perception.memory_vault import (
    EPISODE_DIR, ROBOT_DIR, SEMANTIC_DIRS, MemoryVault, parse_note,
)

EXTRACT_PROMPT = """Tu extrais les faits DURABLES à retenir à partir d'un échange.

Ne retiens QUE ce qui restera vrai dans plusieurs semaines : préférences, habitudes,
identité, relations, contraintes, projets. Un fait peut concerner l'UTILISATEUR ou le
ROBOT. Utilise `robot` pour toute identité, préférence ou propriété donnée à l'assistant
par l'utilisateur. Pour les autres types, le sujet est toujours l'utilisateur. Écris
explicitement « L'utilisateur… » ou « Le robot… » afin de ne jamais les confondre.
Ignore le bavardage, les questions ponctuelles, la météo et les blagues.

Réponds UNIQUEMENT en JSON valide :
{"faits": [{"name": "slug-court", "type": "personne|habitude|preference|fait|robot",
            "text": "une phrase à la troisième personne", "links": ["autre-slug"],
            "confidence": 0.0}]}

Exemple : « À partir de maintenant tu t'appelles Allan » devient
{"faits":[{"name":"nom-du-robot","type":"robot","text":"Le robot s'appelle Allan.",
"links":[],"confidence":1.0}]}.

Si rien ne mérite d'être retenu, réponds {"faits": []}."""

ROBOT_NAME_PATTERNS = (
    re.compile(
        r"\btu\s+t['’ ]?appelles?\s+"
        r"([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’-]{1,30})\b",
        re.IGNORECASE),
    re.compile(
        r"\b(?:ton|votre)\s+nom\s+(?:est|sera)\s+"
        r"([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’-]{1,30})\b",
        re.IGNORECASE),
    re.compile(
        r"\b(?:je\s+vais|je\s+veux|on\s+va)\s+t['’ ]?appeler\s+"
        r"([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’-]{1,30})\b",
        re.IGNORECASE),
)


def extract_agent_identity_facts(user_text):
    """Capture les affectations explicites d'identité sans dépendre du LLM."""
    for pattern in ROBOT_NAME_PATTERNS:
        match = pattern.search(user_text or '')
        if not match:
            continue
        name = match.group(1).strip(" .'’-_")
        if name:
            return [{
                'name': 'nom-du-robot',
                'type': ROBOT_DIR,
                'text': f"Le robot s'appelle {name}.",
                'links': [],
                'confidence': 1.0,
            }]
    return []

CONSOLIDATE_PROMPT = """Voici les notes de mémoire d'un assistant personnel.

Repère les problèmes : doublons (deux notes disant la même chose), contradictions
(une note périmée par une autre), et notes sans valeur.

Réponds UNIQUEMENT en JSON valide :
{"fusions": [{"garder": "slug", "supprimer": ["slug"], "text": "texte fusionné"}],
 "supprimer": ["slug-sans-valeur"]}

Si tout est sain, réponds {"fusions": [], "supprimer": []}."""


class MemoryNode(Node):
    def __init__(self):
        super().__init__('memory_node')

        self.declare_parameter('model', 'gemma4:latest')
        self.declare_parameter('top_k', 4)
        self.declare_parameter('episode_retention_days', 30)
        # Mesuré avec bge-m3 : deux formulations du même fait donnent 0.73-0.80 de
        # similarité, deux faits distincts 0.40-0.43. 0.65 sépare proprement.
        self.declare_parameter('duplicate_threshold', 0.65)
        self.declare_parameter('forget_threshold', 0.55)
        self.model = self.get_parameter('model').value
        self.default_top_k = self.get_parameter('top_k').value
        self.episode_retention_days = self.get_parameter('episode_retention_days').value
        self.duplicate_threshold = self.get_parameter('duplicate_threshold').value
        self.forget_threshold = self.get_parameter('forget_threshold').value

        self.vault = MemoryVault(logger=self.get_logger().info)
        added, updated, removed = self.vault.sync_index()
        self.get_logger().info(
            f'Index synchronisé (+{added} ~{updated} -{removed}), '
            f'{self.vault.collection.count()} notes en mémoire.'
        )
        history_added, history_updated, history_removed = (
            self.vault.sync_conversation_index())
        self.get_logger().info(
            f'Historique synchronisé (+{history_added} ~{history_updated} '
            f'-{history_removed}), '
            f'{self.vault.conversation_collection.count()} échange(s) indexé(s).'
        )

        group = ReentrantCallbackGroup()
        self.create_service(MemoryQuery, '/robot/memory/query', self.on_query, callback_group=group)
        self.create_service(MemoryWrite, '/robot/memory/write', self.on_write, callback_group=group)
        self.create_service(MemoryForget, '/robot/memory/forget', self.on_forget, callback_group=group)
        self.create_service(Trigger, '/robot/memory/consolidate', self.on_consolidate, callback_group=group)
        self.create_service(MemoryBrowse, '/robot/memory/browse', self.on_browse, callback_group=group)
        self.create_service(MemoryDelete, '/robot/memory/delete', self.on_delete, callback_group=group)
        self.create_service(
            ConversationQuery, '/robot/memory/conversation/query',
            self.on_conversation_query, callback_group=group)
        self.create_service(
            ConversationRotate, '/robot/memory/conversation/rotate',
            self.on_rotate, callback_group=group)

        self.write_lock = threading.Lock()
        self.get_logger().info('memory_node prêt.')

    # ----------------------------------------------------------------- query

    def on_query(self, request, response):
        top_k = request.top_k if request.top_k > 0 else self.default_top_k
        try:
            hits = self.vault.recall(request.query, top_k=top_k)[:top_k + 2]
            response.names = [h['name'] for h in hits]
            response.texts = [h['text'] for h in hits]
            response.scores = [float(h['score']) for h in hits]
            if hits:
                self.get_logger().info(
                    f'Rappel "{request.query[:40]}" -> ' +
                    ', '.join(f"{h['name']}({h['score']:.2f})" for h in hits)
                )
        except Exception as exc:
            self.get_logger().error(f'Erreur rappel mémoire: {exc}')
        return response

    def on_conversation_query(self, request, response):
        """Recherche sémantique dans le journal brut, séparée des faits durables."""
        top_k = request.top_k if request.top_k > 0 else self.default_top_k
        try:
            hits = self.vault.search_conversations(request.query, top_k=top_k)
            response.names = [hit['name'] for hit in hits]
            response.dates = [hit['date'] for hit in hits]
            response.summaries = [hit['summary'] for hit in hits]
            response.excerpts = [hit['excerpt'] for hit in hits]
            response.scores = [float(hit['score']) for hit in hits]
            if hits:
                self.get_logger().info(
                    f'Historique "{request.query[:40]}" -> ' +
                    ', '.join(f"{hit['name']}({hit['score']:.2f})" for hit in hits)
                )
        except Exception as exc:
            self.get_logger().error(f'Erreur recherche historique: {exc}')
        return response

    # ----------------------------------------------------------------- write

    def on_write(self, request, response):
        """Répond immédiatement : l'écriture (embedding + extraction LLM) part en
        arrière-plan pour ne jamais retarder la boucle conversationnelle."""
        response.ok = True
        threading.Thread(
            target=self._persist,
            args=(request.user_text, request.agent_text, request.speaker_id),
            daemon=True,
        ).start()
        return response

    def _persist(self, user_text, agent_text, speaker_id):
        with self.write_lock:
            try:
                self.vault.append_turn(user_text, agent_text, speaker_id)
            except Exception as exc:
                self.get_logger().error(f'Erreur écriture du tour: {exc}')
                return

            if not user_text.strip():
                return
            try:
                reply = ollama.chat(
                    model=self.model,
                    messages=[
                        {'role': 'system', 'content': EXTRACT_PROMPT},
                        {'role': 'user',
                         'content': f'Utilisateur : {user_text}\nAssistant : {agent_text}'},
                    ],
                    format='json',
                )
                facts = json.loads(reply['message']['content']).get('faits', [])
            except Exception as exc:
                self.get_logger().warning(f'Extraction de faits impossible: {exc}')
                facts = []

            # Une attribution explicite de nom est trop importante pour dépendre de
            # la capacité du modèle à choisir le bon type. Elle remplace l'éventuelle
            # extraction LLM portant sur la même identité.
            identity_facts = extract_agent_identity_facts(user_text)
            if identity_facts:
                facts = [
                    fact for fact in facts
                    if not (
                        fact.get('name') == 'nom-du-robot'
                        or re.search(
                            r"\b(?:s['’ ]?appelle|nom)\b",
                            str(fact.get('text', '')),
                            re.IGNORECASE)
                    )
                ] + identity_facts

            for fact in facts:
                kind = fact.get('type', 'fait')
                if kind not in SEMANTIC_DIRS:
                    kind = 'fait'
                text = (fact.get('text') or '').strip()
                if not text:
                    continue
                # Un même fait reformulé produit un slug différent, donc un doublon.
                # On cherche d'abord une note quasi identique et on réécrit celle-là.
                name = fact.get('name') or text
                try:
                    near = self.vault.recall(
                        text, top_k=1, expand=False, kind=kind)
                    if near and near[0]['similarity'] >= self.duplicate_threshold:
                        name = near[0]['name']
                except Exception:
                    pass

                try:
                    _, was_update = self.vault.write_note(
                        kind=kind,
                        name=name,
                        text=text,
                        links=fact.get('links') or [],
                        source=speaker_id,
                        confidence=fact.get('confidence', 0.7),
                    )
                    verb = 'mise à jour' if was_update else 'créée'
                    self.get_logger().info(f'Note {verb} [{kind}]: {text[:70]}')
                except Exception as exc:
                    self.get_logger().error(f'Erreur écriture note: {exc}')

    # --------------------------------------------------------------- browse

    def on_browse(self, request, response):
        """Lecture directe du vault (pas de recherche sémantique) pour le panneau
        « Mémoire » et l'historique de conversation de l'UI : les faits durables les
        plus récemment mis à jour, ou les derniers échanges bruts."""
        kind = (request.kind or '').strip().lower()
        limit = request.limit if request.limit > 0 else 20
        dirs = (EPISODE_DIR,) if kind == 'episode' else SEMANTIC_DIRS
        try:
            entries = []
            for path in self.vault.note_paths(dirs):
                meta, body, _ = parse_note(path)
                entries.append((
                    meta.get('updated') or meta.get('created') or '',
                    meta.get('name', ''),
                    meta.get('type', kind or 'fait'),
                    body,
                    meta.get('created', ''),
                ))
            # Le nom d'un épisode contient l'heure complète (AAAA-MM-JJ-HHMMSS), alors
            # que son frontmatter `updated` ne contient que le jour. Trier les
            # conversations sur le nom évite donc que celles d'une même journée restent
            # dans l'ordre croissant du parcours des fichiers. Les faits conservent le
            # tri sur leur date de mise à jour ISO.
            sort_index = 1 if kind == 'episode' else 0
            entries.sort(key=lambda e: e[sort_index], reverse=True)
            entries = entries[:limit]
            response.names = [e[1] for e in entries]
            response.kinds = [e[2] for e in entries]
            response.texts = [e[3] for e in entries]
            response.dates = [e[4] for e in entries]
        except Exception as exc:
            self.get_logger().error(f'Erreur parcours mémoire: {exc}')
        return response

    def on_delete(self, request, response):
        """Suppression exacte par nom (pas de seuil de similarité) : c'est l'action
        « supprimer » d'un item précis du panneau mémoire/historique de l'UI."""
        try:
            response.ok = self.vault.delete_note(request.name)
            # Supprimer la conversation EN COURS : sans ça, le tour suivant recréerait
            # un fichier portant le nom qu'on vient d'effacer (le vault pointe encore
            # dessus), et la conversation supprimée réapparaîtrait dans la liste.
            if response.ok and request.name == getattr(self.vault, 'current_conversation', None):
                self.vault.start_conversation()
                self.get_logger().info('Conversation active supprimée : nouveau fil ouvert.')
            self.get_logger().info(
                f'Suppression "{request.name}" -> {"ok" if response.ok else "introuvable"} (via UI).'
            )
        except Exception as exc:
            response.ok = False
            self.get_logger().error(f'Erreur suppression "{request.name}": {exc}')
        return response

    # --------------------------------------------------- rotation de conversation

    def on_rotate(self, request, response):
        """Clôt le fil courant avec son résumé et en ouvre un nouveau. Déclenché par
        cognition_node quand la fenêtre de contexte du modèle est presque pleine
        (voir CONTEXT_ROTATE_RATIO) : sans ça, le fil grossit jusqu'à ce qu'Ollama
        tronque silencieusement le début de la conversation."""
        with self.write_lock:
            try:
                response.name = self.vault.close_conversation(request.summary)
                response.ok = True
                self.get_logger().info(
                    f'Conversation clôturée (résumée) -> nouveau fil {response.name}.')
            except Exception as exc:
                response.ok = False
                self.get_logger().error(f'Erreur rotation de conversation: {exc}')
        return response

    # --------------------------------------------------------------- forget

    def on_forget(self, request, response):
        """Suppression demandée explicitement par l'utilisateur (exigence RGPD :
        il doit pouvoir faire retirer ce qui le concerne).

        Opération destructive, donc conservatrice : on ne supprime que les notes
        dont la similarité dépasse le seuil, et on renvoie la liste exacte pour que
        l'agent puisse dire ce qu'il a réellement oublié plutôt que de l'inventer."""
        deleted = []
        try:
            for hit in self.vault.recall(request.subject, top_k=5, expand=False):
                if hit['similarity'] < self.forget_threshold:
                    continue
                if self.vault.delete_note(hit['name']):
                    deleted.append(hit['name'])
            response.ok = True
            response.deleted = deleted
            self.get_logger().info(
                f'Oubli "{request.subject}" -> {deleted or "aucune note correspondante"}'
            )
        except Exception as exc:
            response.ok = False
            self.get_logger().error(f'Erreur oubli mémoire: {exc}')
        return response

    # ----------------------------------------------------------- consolidate

    def on_consolidate(self, request, response):
        """Passe d'entretien : sans elle la mémoire pourrit par accumulation —
        c'est le vrai mode d'échec des systèmes de mémoire, pas la récupération."""
        try:
            notes = []
            for path in self.vault.note_paths(SEMANTIC_DIRS):
                from robot_perception.memory_vault import parse_note
                meta, body, _ = parse_note(path)
                notes.append(f"- {meta.get('name')}: {body.splitlines()[0] if body else ''}")

            if len(notes) < 2:
                response.success = True
                response.message = 'Rien à consolider.'
                return response

            reply = ollama.chat(
                model=self.model,
                messages=[
                    {'role': 'system', 'content': CONSOLIDATE_PROMPT},
                    {'role': 'user', 'content': '\n'.join(notes)},
                ],
                format='json',
            )
            plan = json.loads(reply['message']['content'])

            merged = dropped = 0
            for merge in plan.get('fusions', []):
                keep = merge.get('garder')
                if not keep:
                    continue
                path = self.vault.find_note(keep)
                if path and merge.get('text'):
                    from robot_perception.memory_vault import parse_note
                    meta, _, links = parse_note(path)
                    self.vault.write_note(
                        kind=meta.get('type', 'fait'), name=keep, text=merge['text'],
                        links=links, source=meta.get('source', ''),
                        confidence=meta.get('confidence', 0.7),
                    )
                for victim in merge.get('supprimer', []):
                    if victim != keep and self.vault.delete_note(victim):
                        merged += 1
            for victim in plan.get('supprimer', []):
                if self.vault.delete_note(victim):
                    dropped += 1

            purged = self.vault.purge_episodes(self.episode_retention_days)
            self.vault.sync_index()
            response.success = True
            response.message = (
                f'{merged} note(s) fusionnée(s), {dropped} supprimée(s), '
                f'{purged} épisode(s) purgé(s).'
            )
            self.get_logger().info(f'Consolidation: {response.message}')
        except Exception as exc:
            response.success = False
            response.message = f'Erreur consolidation: {exc}'
            self.get_logger().error(response.message)
        return response


def main(args=None):
    rclpy.init(args=args)
    node = MemoryNode()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
