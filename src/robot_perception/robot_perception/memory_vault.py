"""Mémoire de l'agent : un vault de notes markdown atomiques (ouvrable tel quel
dans Obsidian) indexé par embeddings.

Principe directeur : **les fichiers .md sont la source de vérité, l'index vectoriel
est un cache jetable**. Perdre l'index n'est jamais grave — il se reconstruit
depuis le vault. L'inverse serait fragile, et rendrait la mémoire inauditable
(or on veut pouvoir lire, corriger et supprimer ce que le robot croit savoir,
notamment pour les obligations RGPD).

Récupération en trois temps, reprise d'A-Mem :
  1. recherche sémantique (embeddings)
  2. expansion par les liens [[wikilink]] des notes trouvées
  3. score combinant similarité, fraîcheur et confiance
"""

import hashlib
import math
import os
import re
import unicodedata
from datetime import date, datetime

import chromadb
import ollama

DATA_DIR = os.path.abspath(os.path.expanduser(
    os.environ.get('MIRA_DATA_DIR', '~/.local/share/mira')
))
VAULT_DIR = os.environ.get('MIRA_MEMORY_VAULT', os.path.join(DATA_DIR, 'memory_vault'))
INDEX_DIR = os.environ.get('MIRA_MEMORY_INDEX', os.path.join(DATA_DIR, 'memory_index'))
# bge-m3 : multilingue, contrairement à nomic-embed-text qui est anglo-centré et dont
# la discrimination en français est nulle (mesuré : une question hors-sujet y score plus
# haut qu'une question pertinente, donc aucun seuil n'est exploitable).
EMBED_MODEL = 'bge-m3'

# Dossiers de mémoire sémantique (faits durables). Les épisodes bruts vivent à part
# pour ne pas noyer la mémoire utile sous l'historique de conversation.
USER_SEMANTIC_DIRS = ('personne', 'habitude', 'preference', 'fait')
ROBOT_DIR = 'robot'
AGENT_SEMANTIC_DIRS = (ROBOT_DIR,)
SEMANTIC_DIRS = USER_SEMANTIC_DIRS + AGENT_SEMANTIC_DIRS
EPISODE_DIR = 'episode'
ALL_DIRS = SEMANTIC_DIRS + (EPISODE_DIR,)

FRONTMATTER_RE = re.compile(r'^---\s*\n(.*?)\n---\s*\n', re.DOTALL)
LINK_RE = re.compile(r'\[\[([^\]]+)\]\]')
EPISODE_ENTRY_RE = re.compile(
    r'\*\*([^*\n]+)\*\*\s*:\s*(.*?)(?=\n{2,}\*\*[^*\n]+\*\*\s*:|\Z)',
    re.DOTALL,
)
CONVERSATION_OVERVIEW_RE = re.compile(
    r"\bde\s+quoi\s+(?:avons[- ]nous|avez[- ]vous|a[- ]t[- ]on|on\s+a)\s+"
    r"(?:discuté|parlé)\b|"
    r"\b(?:résume|résumer|résumé|récapitulatif)\b.{0,45}"
    r"\bconversation(?:s)?\b|"
    r"\b(?:quels?|liste\s+des)\s+(?:sujets?|thèmes?)\b.{0,45}"
    r"\bconversation(?:s)?\b",
    re.IGNORECASE,
)


def slugify(text, max_len=48):
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    text = re.sub(r'[^a-zA-Z0-9]+', '-', text).strip('-').lower()
    return (text[:max_len].rstrip('-')) or 'note'


def parse_note(path):
    """Retourne (frontmatter: dict, corps: str, liens: list[str])."""
    with open(path, encoding='utf-8') as f:
        raw = f.read()
    meta = {}
    body = raw
    match = FRONTMATTER_RE.match(raw)
    if match:
        for line in match.group(1).splitlines():
            if ':' in line:
                key, _, value = line.partition(':')
                meta[key.strip()] = value.strip()
        body = raw[match.end():]
    return meta, body.strip(), LINK_RE.findall(raw)


def render_note(meta, body):
    lines = ['---']
    for key, value in meta.items():
        lines.append(f'{key}: {value}')
    lines.append('---')
    lines.append('')
    lines.append(body.strip())
    lines.append('')
    return '\n'.join(lines)


def parse_episode_turns(body):
    """Découpe le Markdown d'un épisode en échanges utilisateur/robot.

    Un échange est indexé comme une unité : une recherche peut ainsi retrouver une
    action ou une décision précise sans embarquer toute une longue conversation.
    """
    entries = [
        {'speaker': match.group(1).strip(), 'text': match.group(2).strip()}
        for match in EPISODE_ENTRY_RE.finditer(body or '')
        if match.group(2).strip()
    ]
    turns = []
    pending = None
    for entry in entries:
        if entry['speaker'].lower() == 'robot':
            if pending is not None:
                turns.append({
                    'speaker': pending['speaker'],
                    'user': pending['text'],
                    'agent': entry['text'],
                })
                pending = None
        else:
            if pending is not None:
                turns.append({
                    'speaker': pending['speaker'],
                    'user': pending['text'],
                    'agent': '',
                })
            pending = entry
    if pending is not None:
        turns.append({
            'speaker': pending['speaker'],
            'user': pending['text'],
            'agent': '',
        })
    return turns


def episode_summary(meta, body, max_len=220):
    """Résumé court sans nouvel appel LLM, avec repli sur plusieurs sujets."""
    explicit = (meta.get('summary') or '').strip()
    if explicit:
        return explicit[:max_len]
    turns = parse_episode_turns(body)
    if not turns:
        return 'Conversation sans contenu exploitable.'
    count = int(meta.get('turns', len(turns)) or len(turns))
    subjects = []
    for turn in turns:
        subject = re.sub(r'\s+', ' ', turn['user']).strip()
        if not subject or subject in subjects:
            continue
        subjects.append(subject)
        if len(subjects) == 4:
            break
    prefix = f'{count} échange' + ('s' if count > 1 else '') + ' — '
    overview = ' ; '.join(subjects)
    available = max(0, max_len - len(prefix))
    if len(overview) > available:
        overview = overview[:max(0, available - 1)].rstrip() + '…'
    return prefix + overview


def is_conversation_overview_query(query):
    """Distingue une demande de panorama d'une recherche sur un sujet précis."""
    return bool(CONVERSATION_OVERVIEW_RE.search(query or ''))


def embed(text, mode='document'):
    """Vecteur normalisé pour la distance cosinus (bge-m3 n'attend aucun préfixe).

    Le `mode` est conservé pour rester compatible avec un modèle qui exigerait des
    préfixes de tâche, comme nomic-embed-text.
    """
    vector = ollama.embeddings(model=EMBED_MODEL, prompt=text)['embedding']
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def _read_fact_lines(dirs, vault_dir=VAULT_DIR, max_notes=60):
    facts = []
    for sub in dirs:
        folder = os.path.join(vault_dir, sub)
        if not os.path.isdir(folder):
            continue
        for filename in sorted(os.listdir(folder)):
            if not filename.endswith('.md'):
                continue
            try:
                _, body, _ = parse_note(os.path.join(folder, filename))
            except OSError:
                continue
            first = body.splitlines()[0].strip() if body else ''
            if first:
                facts.append(f'- {first}')
    return '\n'.join(facts[:max_notes])


def read_profile(vault_dir=VAULT_DIR, max_notes=60):
    """Faits durables en clair, lus directement sur disque (aucun accès à l'index, dont
    le client Chroma est mono-processus).

    Ce profil est injecté dans le *prompt système*, jamais dans le tour utilisateur :
    mesuré avec gemma4, un bloc « MÉMOIRE » ajouté à la question déraille complètement
    le modèle quand les souvenirs sont hors-sujet (il répond à côté, ou redemande une
    information qu'on vient de lui donner). En connaissance de fond, le même contenu
    est correctement mobilisé quand il est pertinent et ignoré sinon.
    """
    return _read_fact_lines(USER_SEMANTIC_DIRS, vault_dir, max_notes)


def read_agent_profile(vault_dir=VAULT_DIR, max_notes=30):
    """Identité et propriétés durables du robot, séparées de l'utilisateur."""
    return _read_fact_lines(AGENT_SEMANTIC_DIRS, vault_dir, max_notes)


class MemoryVault:
    def __init__(self, vault_dir=VAULT_DIR, index_dir=INDEX_DIR, logger=None):
        self.vault_dir = vault_dir
        self.log = logger or (lambda *_: None)
        for sub in ALL_DIRS:
            os.makedirs(os.path.join(vault_dir, sub), exist_ok=True)
        os.makedirs(index_dir, exist_ok=True)
        client = chromadb.PersistentClient(path=index_dir)
        self.collection = client.get_or_create_collection(
            'memory', metadata={'hnsw:space': 'cosine'})
        # Un index créé avec une autre métrique donnerait des scores incohérents.
        # Comme l'index n'est qu'un cache, on le jette et on le reconstruit.
        if (self.collection.metadata or {}).get('hnsw:space') != 'cosine':
            client.delete_collection('memory')
            self.collection = client.create_collection(
                'memory', metadata={'hnsw:space': 'cosine'})
        self.conversation_collection = client.get_or_create_collection(
            'conversation_history', metadata={'hnsw:space': 'cosine'})
        if (self.conversation_collection.metadata or {}).get('hnsw:space') != 'cosine':
            client.delete_collection('conversation_history')
            self.conversation_collection = client.create_collection(
                'conversation_history', metadata={'hnsw:space': 'cosine'})
        # Conversation en cours (un fichier par fil, voir append_turn). Un redémarrage
        # ouvre naturellement un nouveau fil : c'est une frontière de conversation.
        self.current_conversation = None

    # ------------------------------------------------------------------ vault

    def note_paths(self, dirs=None):
        for sub in (dirs or ALL_DIRS):
            folder = os.path.join(self.vault_dir, sub)
            if not os.path.isdir(folder):
                continue
            for filename in sorted(os.listdir(folder)):
                if filename.endswith('.md'):
                    yield os.path.join(folder, filename)

    def find_note(self, name):
        for path in self.note_paths():
            if os.path.splitext(os.path.basename(path))[0] == name:
                return path
        return None

    def write_note(self, kind, name, text, links=None, source='', confidence=0.7):
        """Crée ou met à jour une note. Une mise à jour préserve la date de création
        et réécrit le corps : on corrige la connaissance au lieu d'empiler des doublons."""
        name = slugify(name)
        existing = self.find_note(name)
        today = date.today().isoformat()

        if existing:
            meta, _, _ = parse_note(existing)
            path = existing
            created = meta.get('created', today)
        else:
            path = os.path.join(self.vault_dir, kind, f'{name}.md')
            created = today

        meta = {
            'name': name,
            'type': kind,
            'source': source,
            'created': created,
            'updated': today,
            'confidence': f'{float(confidence):.2f}',
        }
        body = text.strip()
        if links:
            refs = ' '.join(f'[[{slugify(link)}]]' for link in links if link)
            if refs:
                body += f'\n\nLié à {refs}.'

        with open(path, 'w', encoding='utf-8') as f:
            f.write(render_note(meta, body))
        self._index_note(path)
        self.rebuild_index_file()
        return path, bool(existing)

    # ---------------------------------------------------------- conversations

    def _conversation_path(self, name):
        return os.path.join(self.vault_dir, EPISODE_DIR, f'{name}.md')

    def start_conversation(self):
        """Ouvre une nouvelle conversation. Le fichier n'est créé qu'au premier tour :
        une conversation sans échange n'a pas à laisser de trace."""
        self.current_conversation = datetime.now().strftime('%Y-%m-%d-%H%M%S')
        return self.current_conversation

    def append_turn(self, user_text, agent_text, speaker_id=''):
        """Ajoute un échange à la conversation EN COURS (un fichier par conversation,
        pas un par message) : c'est ce qui permet de relire un fil complet et de le
        supprimer d'un bloc."""
        if not getattr(self, 'current_conversation', None):
            self.start_conversation()
        name = self.current_conversation
        path = self._conversation_path(name)
        stamp = datetime.now()
        turn = (f'**{speaker_id or "utilisateur"}** : {user_text}\n\n'
                f'**robot** : {agent_text}')

        if os.path.exists(path):
            meta, body, _ = parse_note(path)
            body = f'{body}\n\n{turn}'
            meta['updated'] = stamp.date().isoformat()
            meta['turns'] = str(int(meta.get('turns', '0') or 0) + 1)
        else:
            meta = {
                'name': name,
                'type': EPISODE_DIR,
                'source': speaker_id,
                'created': stamp.date().isoformat(),
                'updated': stamp.date().isoformat(),
                'turns': '1',
                'confidence': '1.00',
            }
            body = turn

        with open(path, 'w', encoding='utf-8') as f:
            f.write(render_note(meta, body))
        turns = parse_episode_turns(body)
        if turns:
            self._index_conversation_turn(path, len(turns) - 1, turns[-1], meta)
        return path

    def close_conversation(self, summary=''):
        """Clôt la conversation courante (résumé écrit dans son frontmatter) et en
        ouvre une nouvelle. Appelé quand le contexte du modèle est presque plein :
        le résumé est ce qui survit au changement de fil."""
        name = getattr(self, 'current_conversation', None)
        if name:
            path = self._conversation_path(name)
            if os.path.exists(path) and summary:
                meta, body, _ = parse_note(path)
                meta['summary'] = summary.replace('\n', ' ').strip()
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(render_note(meta, body))
        return self.start_conversation()

    def delete_note(self, name):
        path = self.find_note(name)
        if not path:
            return False
        meta, _, _ = parse_note(path)
        os.remove(path)
        if meta.get('type') == EPISODE_DIR:
            self.conversation_collection.delete(where={'conversation': name})
        else:
            self.collection.delete(ids=[name])
            self.rebuild_index_file()
        return True

    def purge_episodes(self, keep_days=30):
        """Le journal brut ne doit pas grossir indéfiniment : c'est de la donnée
        personnelle verbatim (enjeu RGPD) et sa valeur décroît vite une fois les
        faits durables distillés."""
        cutoff = date.today().toordinal() - keep_days
        removed = 0
        for path in list(self.note_paths([EPISODE_DIR])):
            meta, _, _ = parse_note(path)
            try:
                if date.fromisoformat(meta.get('created', '')).toordinal() < cutoff:
                    name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
                    os.remove(path)
                    self.conversation_collection.delete(where={'conversation': name})
                    removed += 1
            except ValueError:
                continue
        return removed

    def summary(self):
        """Le contenu de MEMORY.md : injecté dans le prompt à chaque tour pour que le
        modèle sache *ce qu'il sait*, indépendamment de ce que la recherche remonte."""
        path = os.path.join(self.vault_dir, 'MEMORY.md')
        if not os.path.exists(path):
            return ''
        with open(path, encoding='utf-8') as f:
            return f.read().strip()

    def rebuild_index_file(self):
        """MEMORY.md : une ligne par note sémantique, pour avoir une vue d'ensemble
        lisible d'un coup d'œil (dans Obsidian ou en `cat`)."""
        lines = ['# Mémoire du robot', '']
        for sub in SEMANTIC_DIRS:
            paths = list(self.note_paths([sub]))
            if not paths:
                continue
            lines.append(f'## {sub}')
            for path in paths:
                meta, body, _ = parse_note(path)
                hook = body.splitlines()[0] if body else ''
                if len(hook) > 90:
                    hook = hook[:87] + '...'
                rel = os.path.relpath(path, self.vault_dir)
                lines.append(f"- [{meta.get('name')}]({rel}) — {hook}")
            lines.append('')
        with open(os.path.join(self.vault_dir, 'MEMORY.md'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

    # ------------------------------------------------------------------ index

    def _index_note(self, path):
        meta, body, links = parse_note(path)
        name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
        # Les épisodes ne sont PAS indexés : ils croissent d'un par tour et noieraient
        # les quelques faits utiles dans la recherche. Ils restent sur disque comme
        # journal auditable ; le contexte conversationnel court terme est assuré par
        # l'historique de chat de l'orchestrateur, pas par la recherche sémantique.
        if meta.get('type') == EPISODE_DIR:
            return
        digest = hashlib.sha1(body.encode('utf-8')).hexdigest()
        self.collection.upsert(
            ids=[name],
            embeddings=[embed(body)],
            documents=[body],
            metadatas=[{
                'type': meta.get('type', ''),
                'source': meta.get('source', ''),
                'updated': meta.get('updated', ''),
                'confidence': float(meta.get('confidence', 0.7) or 0.7),
                'links': ','.join(links),
                'hash': digest,
                'path': path,
            }],
        )

    def sync_index(self):
        """Réconcilie l'index avec le vault : ré-embarque ce qui a changé, purge ce
        qui a disparu. Coûteux uniquement au premier lancement."""
        existing = self.collection.get(include=['metadatas'])
        known = {
            note_id: (meta or {}).get('hash')
            for note_id, meta in zip(existing['ids'], existing['metadatas'])
        }
        seen = set()
        added = updated = 0
        for path in self.note_paths(SEMANTIC_DIRS):
            meta, body, _ = parse_note(path)
            name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
            seen.add(name)
            digest = hashlib.sha1(body.encode('utf-8')).hexdigest()
            if known.get(name) == digest:
                continue
            self._index_note(path)
            if name in known:
                updated += 1
            else:
                added += 1
        stale = [note_id for note_id in known if note_id not in seen]
        if stale:
            self.collection.delete(ids=stale)
        return added, updated, len(stale)

    def _index_conversation_turn(self, path, turn_index, turn, meta=None):
        meta = meta or parse_note(path)[0]
        name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
        document = f"Utilisateur : {turn['user']}\nRobot : {turn['agent']}".strip()
        digest = hashlib.sha1(document.encode('utf-8')).hexdigest()
        note_id = f'{name}:{turn_index:04d}'
        self.conversation_collection.upsert(
            ids=[note_id],
            embeddings=[embed(document)],
            documents=[document],
            metadatas=[{
                'conversation': name,
                'date': meta.get('created', ''),
                'turn': int(turn_index),
                'hash': digest,
                'path': path,
            }],
        )

    def sync_conversation_index(self):
        """Réconcilie l'index des échanges avec les épisodes Markdown."""
        existing = self.conversation_collection.get(include=['metadatas'])
        known = {
            note_id: (meta or {}).get('hash')
            for note_id, meta in zip(existing['ids'], existing['metadatas'])
        }
        seen = set()
        added = updated = 0
        for path in self.note_paths([EPISODE_DIR]):
            meta, body, _ = parse_note(path)
            name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
            for index, turn in enumerate(parse_episode_turns(body)):
                note_id = f'{name}:{index:04d}'
                document = f"Utilisateur : {turn['user']}\nRobot : {turn['agent']}".strip()
                digest = hashlib.sha1(document.encode('utf-8')).hexdigest()
                seen.add(note_id)
                if known.get(note_id) == digest:
                    continue
                self._index_conversation_turn(path, index, turn, meta)
                if note_id in known:
                    updated += 1
                else:
                    added += 1
        stale = [note_id for note_id in known if note_id not in seen]
        if stale:
            self.conversation_collection.delete(ids=stale)
        return added, updated, len(stale)

    # -------------------------------------------------------------- retrieval

    def recall(self, query, top_k=4, expand=True, kind=None):
        """Recherche sémantique puis expansion par les liens, façon A-Mem."""
        count = self.collection.count()
        if count == 0:
            return []

        query_options = dict(
            query_embeddings=[embed(query, mode='query')],
            n_results=min(top_k, count),
            include=['documents', 'metadatas', 'distances'],
        )
        if kind:
            query_options['where'] = {'type': kind}
        result = self.collection.query(**query_options)
        hits = {}
        for note_id, doc, meta, dist in zip(
            result['ids'][0], result['documents'][0],
            result['metadatas'][0], result['distances'][0]
        ):
            similarity = 1.0 - dist
            hits[note_id] = {
                'name': note_id,
                'text': doc,
                'meta': meta or {},
                # brute (pour la détection de doublons) vs pondérée (pour le classement)
                'similarity': similarity,
                'score': self._score(similarity, meta or {}),
            }

        if expand:
            for hit in list(hits.values()):
                for link in filter(None, (hit['meta'].get('links') or '').split(',')):
                    if link in hits:
                        continue
                    linked = self.collection.get(ids=[link], include=['documents', 'metadatas'])
                    if not linked['ids']:
                        continue
                    meta = linked['metadatas'][0] or {}
                    hits[link] = {
                        'name': link,
                        'text': linked['documents'][0],
                        'meta': meta,
                        'similarity': 0.0,
                        # une note atteinte par lien est pertinente par association,
                        # donc décotée par rapport à un résultat direct
                        'score': hit['score'] * 0.55,
                    }

        return sorted(hits.values(), key=lambda h: -h['score'])

    def search_conversations(self, query, top_k=4, min_similarity=0.50):
        """Recherche les échanges passés et écarte les rapprochements hors sujet."""
        if is_conversation_overview_query(query):
            return self.recent_conversations(top_k=top_k)
        count = self.conversation_collection.count()
        if count == 0 or not (query or '').strip():
            return []
        result = self.conversation_collection.query(
            query_embeddings=[embed(query, mode='query')],
            n_results=min(max(top_k * 3, top_k), count),
            include=['documents', 'metadatas', 'distances'],
        )
        grouped = {}
        for document, metadata, distance in zip(
            result['documents'][0], result['metadatas'][0], result['distances'][0]
        ):
            metadata = metadata or {}
            name = metadata.get('conversation', '')
            if not name:
                continue
            score = 1.0 - float(distance)
            if score < min_similarity:
                continue
            hit = grouped.setdefault(name, {
                'name': name,
                'date': metadata.get('date', ''),
                'score': score,
                'excerpts': [],
            })
            hit['score'] = max(hit['score'], score)
            if document not in hit['excerpts'] and len(hit['excerpts']) < 2:
                hit['excerpts'].append(document)

        hits = sorted(grouped.values(), key=lambda item: -item['score'])[:top_k]
        for hit in hits:
            path = self._conversation_path(hit['name'])
            if os.path.exists(path):
                meta, body, _ = parse_note(path)
                hit['summary'] = episode_summary(meta, body)
            else:
                hit['summary'] = ''
            hit['excerpt'] = '\n\n'.join(hit.pop('excerpts'))[:1200]
        return hits

    def recent_conversations(self, top_k=4):
        """Renvoie les derniers fils avec assez de matière pour un résumé global."""
        paths = sorted(
            self.note_paths([EPISODE_DIR]),
            key=lambda path: os.path.splitext(os.path.basename(path))[0],
            reverse=True,
        )
        hits = []
        for path in paths:
            meta, body, _ = parse_note(path)
            turns = parse_episode_turns(body)
            if not turns:
                continue
            # Une précédente question demandant elle-même un panorama n'est pas un
            # sujet de conversation à résumer. L'inclure créerait une boucle du type
            # « nous avons parlé de la recherche dans l'historique ».
            relevant_turns = [
                turn for turn in turns
                if not is_conversation_overview_query(turn['user'])
            ] or turns
            name = meta.get('name') or os.path.splitext(os.path.basename(path))[0]
            documents = [
                f"Utilisateur : {turn['user']}\nRobot : {turn['agent']}".strip()
                for turn in relevant_turns
            ]
            excerpt = '\n\n'.join(documents)
            if len(excerpt) > 2400:
                excerpt = excerpt[:2399].rstrip() + '…'
            hits.append({
                'name': name,
                'date': meta.get('created', ''),
                'score': 1.0,
                'summary': episode_summary(meta, body),
                'excerpt': excerpt,
            })
            if len(hits) == top_k:
                break
        return hits

    @staticmethod
    def _score(similarity, meta):
        confidence = float(meta.get('confidence', 0.7) or 0.7)
        recency = 1.0
        updated = meta.get('updated')
        if updated:
            try:
                age_days = (date.today() - date.fromisoformat(updated)).days
                recency = 1.0 / (1.0 + age_days / 120.0)
            except ValueError:
                pass
        return similarity * (0.55 + 0.45 * confidence) * (0.7 + 0.3 * recency)
