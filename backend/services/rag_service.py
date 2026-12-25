#!/usr/bin/env python3
"""
ShadowRealms AI - RAG Service
Comprehensive memory system for campaign continuity and context awareness
"""

import os
import json
import logging
import queue
import threading
import time
import uuid
from typing import Dict, Any, List, Optional
from datetime import datetime
import chromadb
import requests

from services.embedding_service import EmbeddingError, embedding_timeout
from services.log_safety import safe_log_value

try:
    from httpx import TransportError  # chromadb's HTTP client: timeouts and refused connections
except ImportError:  # only where chromadb isn't installed (unit tests)
    TransportError = ConnectionError

logger = logging.getLogger(__name__)


class MemoryUnavailableError(RuntimeError):
    """ChromaDB or the embedder doesn't answer (not: nothing was found)."""


# Every further call of the same request would wait for the same timeout.
_UNREACHABLE = (TransportError, TimeoutError, ConnectionError, requests.RequestException, EmbeddingError)


def _memory_json(data: Any) -> str:
    """Memory entries are read by the model and embedded as they are, so Greek stays Greek (not
    \\u03a6). Half a surrogate pair can't be sent as UTF-8: it becomes '?'."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    return text.encode('utf-8', 'replace').decode('utf-8')


def _readable_entry(doc: Any, metadata: Optional[Dict[str, Any]]) -> Any:
    """
    Entries stored up to 0.35.0 have \\uXXXX codes for every letter outside ASCII: the same entry
    in readable text. Only a text those versions wrote themselves is changed (one of our JSON
    entries that json.dumps would write again exactly like that); a backslash-u someone typed
    is escaped inside the JSON and stays as it is.
    """
    if not isinstance(doc, str) or '\\u' not in doc or not (metadata or {}).get('data_type'):
        return doc
    try:
        data = json.loads(doc)
        return _memory_json(data) if json.dumps(data, indent=2) == doc else doc
    except (ValueError, RecursionError):
        return doc


# Rule-book share of the RAG budget when the message is about rules (placed first, so the
# memory sections are cut before the books are).
DEFAULT_RULE_BOOK_BUDGET_TOKENS = 1200


def rule_book_budget_tokens() -> int:
    """RULE_BOOK_BUDGET_TOKENS env, default 1,200."""
    try:
        return max(0, int(os.environ.get('RULE_BOOK_BUDGET_TOKENS', '') or DEFAULT_RULE_BOOK_BUDGET_TOKENS))
    except ValueError:
        return DEFAULT_RULE_BOOK_BUDGET_TOKENS


# A query is embedded while a player waits for the reply (behind a 90 s proxy limit), so a busy
# embedder costs the retrieved context, not the reply. Imports and re-embeds keep the long timeout.
QUERY_EMBED_TIMEOUT_SEC = 5


def embed_query(text: str) -> Optional[List[float]]:
    """
    The message's embedding with the app's embedder, or None when it is unavailable.
    One reply embeds the player's message once and passes it to every collection query
    (query_embeddings), instead of each query embedding the same text again.
    """
    from services.vector_store import embedding_function

    try:
        # Chroma's embedding-function wrapper hands back numpy float32 arrays, which
        # query_embeddings refuses: plain floats.
        with embedding_timeout(QUERY_EMBED_TIMEOUT_SEC):
            return [float(x) for x in embedding_function()([str(text or '')])[0]]
    except Exception as e:  # noqa: BLE001 - retrieval must never break a reply
        logger.warning(f"Could not embed the query: {e}")
        return None


def _query_args(query: str, query_embedding: Optional[List[float]]) -> Dict[str, Any]:
    if query_embedding is not None:
        return {'query_embeddings': [query_embedding]}
    return {'query_texts': [query]}


CHROMA_TIMEOUT_S = 20
CHROMA_CONNECT_TIMEOUT_S = 5


def connect_chroma(config: Dict[str, Any]):
    """ChromaDB HTTP client from config/env (CHROMADB_HOST / CHROMADB_PORT)."""
    host = config.get('CHROMADB_HOST') or os.environ.get('CHROMADB_HOST') or 'localhost'
    port = int(config.get('CHROMADB_PORT') or os.environ.get('CHROMADB_PORT') or 8000)
    # HttpClient already asks the server while it is built, without a timeout: a hung ChromaDB
    # must fail here instead.
    requests.get(f"http://{host}:{port}/api/v2/heartbeat", timeout=CHROMA_CONNECT_TIMEOUT_S)
    client = chromadb.HttpClient(host=host, port=port)
    # The library sets no timeout, so a hung ChromaDB would hold a request until the proxy gives up.
    session = getattr(getattr(client, '_server', None), '_session', None)
    if session is not None:
        session.timeout = CHROMA_TIMEOUT_S
    return client


class RAGService:
    """Retrieval-Augmented Generation service for campaign memory"""
    
    # The Chroma client holds a keep-alive connection. A forked gunicorn worker must not use
    # the one opened before the fork (two processes on one socket read each other's answers),
    # so `client` reconnects when the process id changed.
    _client = None
    _client_pid = None
    _client_lock = threading.Lock()

    @property
    def client(self):
        if self._client is not None and self._client_pid != os.getpid():
            with self._client_lock:
                if self._client_pid != os.getpid():
                    self.client = connect_chroma(self.config)
        return self._client

    @client.setter
    def client(self, value):
        self._client = value
        self._client_pid = os.getpid()

    def __init__(self, config: Dict[str, Any], retries: int = 10):
        """retries: connection attempts, 2 s apart (startup waits for Chroma; a request must not)."""
        self.config = config
        self.chroma_host = config.get('CHROMADB_HOST', 'localhost')
        self.chroma_port = config.get('CHROMADB_PORT', 8000)
        
        # Initialize ChromaDB client with retry logic
        max_retries = max(1, int(retries))
        retry_delay = 2
        last_error = None
        
        for attempt in range(max_retries):
            try:
                self.client = connect_chroma(config)
                logger.info(f"✅ Connected to ChromaDB at {self.chroma_host}:{self.chroma_port}")
                break
            except Exception as e:
                last_error = e
                if attempt < max_retries - 1:
                    logger.warning(f"ChromaDB connection attempt {attempt + 1}/{max_retries} failed: {e}. Retrying in {retry_delay}s...")
                    time.sleep(retry_delay)
                else:
                    logger.error(f"Failed to connect to ChromaDB after {max_retries} attempts: {e}")
                    raise MemoryUnavailableError(f"Could not connect to ChromaDB at {self.chroma_host}:{self.chroma_port}") from last_error
        
        # Collection names for different types of memory
        self.collections = {
            'campaigns': 'campaign_memory',
            'characters': 'character_memory', 
            'world': 'world_memory',
            'sessions': 'session_memory',
            'rules': 'rules_memory',
            'messages': 'message_memory',
        }
        
        # Initialize collections
        self._initialize_collections()
        
        logger.info("RAG Service initialized with ChromaDB")
    
    def _initialize_collections(self):
        """Get or create every collection with the shared embedder (services/vector_store.py)."""
        from services.vector_store import get_rag_collection

        for collection_name in self.collections.values():
            try:
                get_rag_collection(self.client, collection_name)
            except ValueError as e:
                # Built with another embedder: the startup / admin re-embed rebuilds it.
                logger.warning(f"Collection {collection_name} needs re-embedding: {e}")
            except _UNREACHABLE as e:  # the first use of each collection opens it too
                logger.error(f"Could not open the memory collections: {e}")
                break
            except Exception as e:
                logger.error(f"Could not open collection {collection_name}: {e}")
    
    def _get_collection(self, memory_type: str):
        """Get collection by memory type (shared embedder; ValueError if it needs re-embedding)."""
        from services.vector_store import get_rag_collection

        collection_name = self.collections.get(memory_type, 'campaign_memory')
        return get_rag_collection(self.client, collection_name)
    
    def _generate_id(self, content: str, context: Dict[str, Any]) -> str:
        """Generate unique ID for memory entry"""
        return uuid.uuid4().hex
    
    def store_memory(self, content: str, memory_type: str, context: Dict[str, Any], metadata: Dict[str, Any] = None) -> str:
        """Store memory in appropriate collection"""
        try:
            collection = self._get_collection(memory_type)
            
            # Generate unique ID
            memory_id = self._generate_id(content, context)
            
            # Prepare metadata
            full_metadata = {
                'campaign_id': context.get('campaign_id', 0),  # Use 0 for global/system-wide
                'user_id': context.get('user_id', 0),         # Use 0 for system content
                'memory_type': memory_type,
                'timestamp': datetime.now().isoformat(),
                'content_length': len(content)
            }
            
            if metadata:
                full_metadata.update(metadata)
            
            # Filter out None values to prevent ChromaDB validation errors
            full_metadata = {k: v for k, v in full_metadata.items() if v is not None}
            
            # Store in ChromaDB
            collection.add(
                documents=[content],
                metadatas=[full_metadata],
                ids=[memory_id]
            )
            
            logger.info(f"Stored memory: {memory_type} - {memory_id}")
            return memory_id
            
        except Exception as e:
            logger.error(f"Error storing memory: {e}")
            return None
    
    def retrieve_memories(self, query: str, memory_type: str, campaign_id: int, limit: int = 5,
                          query_embedding: Optional[List[float]] = None,
                          strict: bool = False) -> List[Dict[str, Any]]:
        """Retrieve relevant memories for a query (query_embedding: the query already embedded).
        strict: MemoryUnavailableError when ChromaDB or the embedder doesn't answer, not []."""
        try:
            collection = self._get_collection(memory_type)
            
            # Query with campaign filter
            with embedding_timeout(QUERY_EMBED_TIMEOUT_SEC):
                results = collection.query(
                    **_query_args(query, query_embedding),
                    n_results=limit,
                    where={"campaign_id": campaign_id}
                )
            
            memories = []
            if results['documents'] and results['documents'][0]:
                for i, doc in enumerate(results['documents'][0]):
                    metadata = results['metadatas'][0][i] if results['metadatas'] else {}
                    memory = {
                        'content': _readable_entry(doc, metadata),
                        'metadata': metadata,
                        'distance': results['distances'][0][i] if results['distances'] else 0.0
                    }
                    memories.append(memory)
            
            logger.info(f"Retrieved {len(memories)} memories for query: {query[:50]}...")
            return memories
            
        except Exception as e:
            logger.error(f"Error retrieving memories: {e}")
            if strict and isinstance(e, _UNREACHABLE):
                raise MemoryUnavailableError(str(e)) from e
            return []
    
    def store_campaign_data(self, campaign_id: int, data: Dict[str, Any]) -> str:
        """Store campaign-specific data"""
        content = _memory_json(data)
        context = {'campaign_id': campaign_id, 'user_id': 'system'}
        metadata = {'data_type': 'campaign_config'}
        
        return self.store_memory(content, 'campaigns', context, metadata)
    
    def store_character_data(self, character_id: int, campaign_id: int, character_data: Dict[str, Any]) -> str:
        """Store character-specific data"""
        content = _memory_json(character_data)
        context = {'campaign_id': campaign_id, 'character_id': character_id}
        metadata = {'data_type': 'character_sheet'}
        
        return self.store_memory(content, 'characters', context, metadata)
    
    def store_world_data(self, campaign_id: int, world_data: Dict[str, Any]) -> str:
        """Store world-building data"""
        content = _memory_json(world_data)
        context = {'campaign_id': campaign_id, 'user_id': 'system'}
        metadata = {'data_type': 'world_building'}
        
        return self.store_memory(content, 'world', context, metadata)
    
    def store_message_embedding(self, message_id: int, campaign_id: int, location_id: int, 
                                  user_id: int, content: str, role: str, character_name: str = None) -> str:
        """Store a chat message embedding for semantic search"""
        try:
            if 'messages' not in self.collections:
                self.collections['messages'] = 'message_memory'
            
            # Build metadata
            metadata = {
                'campaign_id': campaign_id,
                'location_id': location_id,
                'user_id': user_id,
                'message_id': message_id,
                'role': role,
                'timestamp': datetime.now().isoformat()
            }
            
            if character_name:
                metadata['character_name'] = character_name
            
            # Store in ChromaDB
            collection = self._get_collection('messages')
            doc_id = f"msg_{message_id}_{campaign_id}"
            
            collection.add(
                documents=[content],
                metadatas=[metadata],
                ids=[doc_id]
            )
            
            logger.info(f"Stored message embedding for message {message_id}")
            return doc_id
            
        except Exception as e:
            logger.error(f"Error storing message embedding: {e}")
            return None

    def delete_message_embeddings(self, message_ids: List[int], campaign_id: int) -> None:
        """Drop the embeddings of deleted chat messages (ids as store_message_embedding made them)."""
        if not message_ids:
            return
        try:
            if 'messages' not in self.collections:
                self.collections['messages'] = 'message_memory'
            collection = self._get_collection('messages')
            collection.delete(ids=[f"msg_{int(mid)}_{int(campaign_id)}" for mid in message_ids])
        except Exception as e:
            logger.warning(f"Could not delete message embeddings: {e}")

    def delete_campaign_memory(self, campaign_id: int) -> bool:
        """Drop everything stored for a deleted chronicle: every memory collection and the
        books attached to it. True only when every collection was cleaned."""
        from services.rules_edition import CHRONICLE_BOOKS_COLLECTION

        where = {"campaign_id": int(campaign_id)}
        clean = True
        for memory_type in self.collections:
            try:
                self._get_collection(memory_type).delete(where=where)
            except Exception as e:
                clean = False
                logger.warning(f"Could not delete {memory_type} memory of campaign {int(campaign_id)}: {e}")
        books = self._rule_book_collection(CHRONICLE_BOOKS_COLLECTION)
        if books is not None:  # None: no book was ever attached to a chronicle
            try:
                books.delete(where=where)
            except Exception as e:
                clean = False
                logger.warning(f"Could not delete the attached books of campaign {int(campaign_id)}: {e}")
        return clean

    def retrieve_relevant_messages(self, query: str, campaign_id: int, location_id: int = None, 
                                     limit: int = 5, min_relevance: float = 0.7,
                                     query_embedding: Optional[List[float]] = None) -> List[Dict[str, Any]]:
        """Retrieve semantically relevant messages from conversation history"""
        try:
            # Ensure messages collection exists
            if 'messages' not in self.collections:
                self.collections['messages'] = 'message_memory'
            
            collection = self._get_collection('messages')
            
            # Build where clause
            # Chroma wants one operator per where: several fields go under $and.
            where_clause = {"campaign_id": campaign_id}
            if location_id:
                where_clause = {"$and": [{"campaign_id": campaign_id}, {"location_id": location_id}]}
            
            # Query for relevant messages
            with embedding_timeout(QUERY_EMBED_TIMEOUT_SEC):
                results = collection.query(
                    **_query_args(query, query_embedding),
                    n_results=limit * 2,  # Get extra results to filter by relevance
                    where=where_clause
                )
            
            relevant_messages = []
            if results['documents'] and results['documents'][0]:
                for i, doc in enumerate(results['documents'][0]):
                    distance = results['distances'][0][i] if results['distances'] else 1.0
                    relevance = 1.0 - distance  # Convert distance to relevance score
                    
                    # Only include if above relevance threshold
                    if relevance >= min_relevance:
                        message = {
                            'content': doc,
                            'metadata': results['metadatas'][0][i] if results['metadatas'] else {},
                            'relevance': relevance
                        }
                        relevant_messages.append(message)
                
                # Limit to requested number of results
                relevant_messages = relevant_messages[:limit]
            
            logger.info(f"Retrieved {len(relevant_messages)} relevant messages (threshold: {min_relevance})")
            return relevant_messages
            
        except Exception as e:
            logger.error(f"Error retrieving relevant messages: {e}")
            return []
    
    def store_session_data(self, session_id: int, campaign_id: int, session_data: Dict[str, Any]) -> str:
        """Store session-specific data"""
        content = _memory_json(session_data)
        context = {'campaign_id': campaign_id, 'session_id': session_id}
        metadata = {'data_type': 'session_log'}
        
        return self.store_memory(content, 'sessions', context, metadata)
    
    def store_rules_data(self, campaign_id: int, rules_data: Dict[str, Any]) -> str:
        """Store game rules and system data"""
        content = _memory_json(rules_data)
        context = {'campaign_id': campaign_id, 'user_id': 'system'}
        metadata = {'data_type': 'game_rules'}
        
        return self.store_memory(content, 'rules', context, metadata)
    
    def get_campaign_context(self, campaign_id: int, query: str = None,
                             query_embedding: Optional[List[float]] = None,
                             strict: bool = False) -> Dict[str, Any]:
        """Get comprehensive campaign context (query_embedding: `query` already embedded).
        When ChromaDB or the embedder doesn't answer it stops asking: what was found so far, or
        MemoryUnavailableError with strict."""
        context = {
            'campaign_data': [],
            'characters': [],
            'world_data': [],
            'recent_sessions': [],
            'rules': []
        }
        
        emb = query_embedding if query else None
        try:
            # Get campaign data
            if query:
                context['campaign_data'] = self.retrieve_memories(query, 'campaigns', campaign_id, 3, emb, strict=True)
            else:
                context['campaign_data'] = self._all_campaign_data(campaign_id)

            for key, memory_type, default_query, limit in (
                    ('characters', 'characters', 'character', 5), ('world_data', 'world', 'world', 3),
                    ('recent_sessions', 'sessions', 'session', 3), ('rules', 'rules', 'rules', 2)):
                context[key] = self.retrieve_memories(query or default_query, memory_type, campaign_id, limit,
                                                      emb, strict=True)
        except MemoryUnavailableError as e:
            if strict:
                raise
            logger.warning(f"Campaign context is incomplete, the memory doesn't answer: {e}")

        return context
    
    def _all_campaign_data(self, campaign_id: int) -> List[Dict[str, Any]]:
        """Every campaign entry, without a search."""
        entries = []
        try:
            collection = self._get_collection('campaigns')
            results = collection.get(where={"campaign_id": campaign_id})
            for i, doc in enumerate(results['documents'] or []):
                metadata = results['metadatas'][i] if results['metadatas'] else {}
                entries.append({'content': _readable_entry(doc, metadata), 'metadata': metadata})
        except Exception as e:
            logger.error(f"Error getting campaign data: {e}")
            if isinstance(e, _UNREACHABLE):
                raise MemoryUnavailableError(str(e)) from e
        return entries

    def _rule_book_collection(self, name: str):
        """A rule book collection (written by books/import_books.py), or None when missing."""
        from services.vector_store import embedding_function

        try:
            return self.client.get_collection(name, embedding_function=embedding_function())
        except Exception as e:  # noqa: BLE001 - not imported yet, or Chroma down
            # Not imported yet is normal; anything else (e.g. an embedding function conflict
            # after a bad import) would hide the books silently, so say it out loud.
            if 'does not exist' in str(e).lower() or 'not found' in str(e).lower():
                logger.debug("Rule book collection %s not imported yet", name)
            else:
                logger.warning("Rule book collection %s unavailable: %s", name, safe_log_value(e, 300))
            return None

    def get_rule_book_context(
        self,
        query: str,
        campaign_id: int,
        rules_edition: Optional[str] = None,
        game_system: Optional[str] = None,
        intent: Optional[Dict[str, Any]] = None,
        query_embedding: Optional[List[float]] = None,
        plan: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Rule book chunks for one message (docs/rules/RULE_BOOKS_RAG.md).

        Laya's intent picks the kinds and how many (services.rules_edition.rule_book_plan;
        general → nothing, no query at all). Searches the edition's global books, filtered
        to the chronicle's game line or 'all', plus the books attached to this chronicle;
        drops chunks farther than the plan's cosine distance; best first, at most k.
        """
        from services.rules_edition import rule_book_plan, rule_book_queries

        plan = plan if plan is not None else rule_book_plan(intent)
        if not plan:
            return []
        targets = []
        for name, where in rule_book_queries(campaign_id, rules_edition, game_system, plan['kinds']):
            col = self._rule_book_collection(name)
            if col is not None:
                targets.append((name, col, where))
        if not targets:
            return []
        if query_embedding is None:
            query_embedding = embed_query(query)
            if query_embedding is None:
                return []

        chunks = []
        for name, col, where in targets:
            try:
                res = col.query(
                    query_embeddings=[query_embedding], n_results=plan['k'], where=where,
                    include=['documents', 'metadatas', 'distances'],
                )
            except Exception as e:  # noqa: BLE001
                logger.error(f"Error querying {name}: {e}")
                continue
            docs = (res.get('documents') or [[]])[0] or []
            metas = (res.get('metadatas') or [[]])[0] or []
            dists = (res.get('distances') or [[]])[0] or []
            for i, doc in enumerate(docs):
                dist = float(dists[i]) if i < len(dists) and dists[i] is not None else 1.0
                if dist > plan['max_distance']:
                    continue
                meta = (metas[i] if i < len(metas) else None) or {}
                chunks.append({'content': doc, 'metadata': meta, 'distance': dist,
                               'relevance': 1 - dist, 'collection': name})
        # Near-equal matches (within 0.05) go to the more authoritative book (lower precedence).
        chunks.sort(key=lambda c: (round(c['distance'] / 0.05), c['metadata'].get('precedence', 99),
                                   c['distance']))
        chunks = chunks[:plan['k']]
        logger.info(
            "Rule books: %d chunks (kinds %s, cutoff %.2f) for: %s",
            len(chunks), ",".join(plan['kinds']), plan['max_distance'], (query or '')[:50],
        )
        return chunks

    @staticmethod
    def format_rule_book_chunks(chunks: List[Dict[str, Any]]) -> List[str]:
        """Prompt lines for rule book chunks: '[Title › heading_path, p. N]' then the text."""
        from services.rules_edition import rule_book_citation, rule_book_text

        return [f"[{rule_book_citation(c['metadata'])}]\n{rule_book_text(c['content'], c['metadata'])}"
                for c in chunks]

    @staticmethod
    def _fit(parts: List[str], max_tokens: Optional[int]) -> List[str]:
        """Keep whole parts in order while they fit; cut the last one; no dangling header."""
        if max_tokens is None or not parts:
            return parts
        from services.storyteller_prompt import estimate_tokens, truncate_to_tokens

        kept, used = [], 0
        for part in parts:
            cost = estimate_tokens(part) + 1
            if used + cost > max_tokens:
                room = max_tokens - used
                if room > 80 and not part.startswith("==="):
                    kept.append(truncate_to_tokens(part, room))
                break
            kept.append(part)
            used += cost
        while kept and kept[-1].startswith("==="):
            kept.pop()
        return kept

    def augment_prompt(self, prompt: str, campaign_id: int, user_id: int = None, include_rule_books: bool = True,
                       rules_edition: Optional[str] = None, max_tokens: Optional[int] = None,
                       game_system: Optional[str] = None, intent: Optional[Dict[str, Any]] = None,
                       query_embedding: Optional[List[float]] = None,
                       context: Optional[Dict[str, Any]] = None) -> str:
        """
        Augment prompt with relevant context from memory.

        The campaign record itself is not added: callers put the campaign header in the
        system prompt already. max_tokens caps the added sections (whole sections/chunks are
        dropped from the end, the last one is cut); the request itself is always kept.

        The prompt is embedded once (or query_embedding is used) for every query here.
        Rule books follow Laya's intent (services.rules_edition.rule_book_plan). For a rules
        message they come first with their own budget (RULE_BOOK_BUDGET_TOKENS, within
        max_tokens), so the memory sections are cut before them; lore chunks go last.
        context: get_campaign_context's answer for this prompt, when the caller already has it.
        """
        from services.rules_edition import rule_book_plan

        if query_embedding is None:
            query_embedding = embed_query(prompt)
        if query_embedding is None:
            # The embedder is down: every search below would try it again (each with a long
            # timeout), so answer without retrieved context instead of stalling the reply.
            return prompt
        if context is None:
            try:
                context = self.get_campaign_context(campaign_id, prompt, query_embedding=query_embedding,
                                                    strict=True)
            except MemoryUnavailableError:
                # Same for a hung ChromaDB: the rule books are in it too.
                logger.warning("The memory doesn't answer: prompt without retrieved context")
                return prompt

        memory_parts = []
        for key, header in (('characters', 'CHARACTERS'), ('world_data', 'WORLD SETTING'),
                            ('recent_sessions', 'RECENT SESSIONS'), ('rules', 'GAME RULES')):
            if context[key]:
                memory_parts.append(f"=== {header} ===")
                memory_parts.extend(m['content'] for m in context[key])

        book_parts = []
        plan = rule_book_plan(intent) if include_rule_books else None
        if plan:
            chunks = self.get_rule_book_context(
                prompt, campaign_id, rules_edition=rules_edition, game_system=game_system,
                query_embedding=query_embedding, plan=plan,
            )
            if chunks:
                book_parts = ["=== OFFICIAL RULE BOOKS ==="] + self.format_rule_book_chunks(chunks)

        if plan and plan['rules'] and book_parts:
            book_budget = rule_book_budget_tokens()
            if max_tokens is not None:
                book_budget = min(book_budget, max_tokens)
            book_parts = self._fit(book_parts, book_budget)
            if max_tokens is not None:
                from services.storyteller_prompt import estimate_tokens

                left = max_tokens - sum(estimate_tokens(p) + 1 for p in book_parts)
                memory_parts = self._fit(memory_parts, max(0, left))
            context_parts = book_parts + memory_parts
        else:
            context_parts = self._fit(memory_parts + book_parts, max_tokens)

        if context_parts:
            context_string = "\n\n".join(context_parts)
            return f"{context_string}\n\n=== CURRENT REQUEST ===\n{prompt}"
        return prompt
    
    def store_interaction(self, prompt: str, response: str, campaign_id: int, user_id: int, interaction_type: str = "general") -> str:
        """Store AI interaction for future reference"""
        interaction_data = {
            'prompt': prompt,
            'response': response,
            'interaction_type': interaction_type,
            'timestamp': datetime.now().isoformat()
        }
        
        content = _memory_json(interaction_data)
        context = {'campaign_id': campaign_id, 'user_id': user_id}
        metadata = {'data_type': 'ai_interaction', 'interaction_type': interaction_type}
        
        return self.store_memory(content, 'sessions', context, metadata)
    
    def get_system_status(self) -> Dict[str, Any]:
        """Get RAG system status"""
        from services.embedding_service import configured_embedding_model

        status = {
            'chromadb_connected': False,
            'embedding_model': configured_embedding_model(),
            'collections': {},
            'total_memories': 0
        }
        
        try:
            # Test ChromaDB connection
            self.client.heartbeat()
            status['chromadb_connected'] = True
            
            # Get collection info
            from services.rules_edition import ALL_RULE_BOOK_COLLECTIONS

            names = list(self.collections.items()) + [(n, n) for n in ALL_RULE_BOOK_COLLECTIONS]
            for memory_type, collection_name in names:
                try:
                    collection = self.client.get_collection(collection_name)  # count only: any embedder
                    count = collection.count()
                    status['collections'][memory_type] = {
                        'name': collection_name,
                        'count': count
                    }
                    status['total_memories'] += count
                except Exception as e:
                    status['collections'][memory_type] = {
                        'name': collection_name,
                        'error': str(e)
                    }
            
        except Exception as e:
            status['error'] = str(e)
        
        return status

def create_rag_service(config: Dict[str, Any], retries: int = 10) -> RAGService:
    """Create and initialize RAG service"""
    return RAGService(config, retries=retries)


_shared_rag_service: Optional[RAGService] = None
_shared_rag_lock = threading.Lock()
_shared_rag_failed_at: Optional[float] = None
# After a failed connection, requests don't try Chroma again for this long.
RAG_RETRY_AFTER_SEC = 20


def get_rag_service(config: Optional[Dict[str, Any]] = None) -> RAGService:
    """
    Shared RAG service built from the Flask app config (message memory, location cleanup).

    Built inside a request, so one connection attempt and no waiting; while Chroma is down
    it raises at once for RAG_RETRY_AFTER_SEC instead of making every request try again.
    config: for code outside an app context.
    """
    global _shared_rag_service, _shared_rag_failed_at
    if _shared_rag_service is None:
        if config is None:
            from flask import current_app
            config = current_app.config
        with _shared_rag_lock:
            if _shared_rag_service is None:
                if (_shared_rag_failed_at is not None
                        and time.monotonic() - _shared_rag_failed_at < RAG_RETRY_AFTER_SEC):
                    raise MemoryUnavailableError("ChromaDB was unreachable a moment ago; not trying again yet")
                try:
                    _shared_rag_service = create_rag_service(config, retries=1)
                except Exception:
                    _shared_rag_failed_at = time.monotonic()
                    raise
                _shared_rag_failed_at = None
    return _shared_rag_service


# Chat lines that never go into the message memory: hidden rolls (the Storyteller's reply is
# public) and /ai command lines with their output.
_UNEMBEDDED_KINDS = ('slash_user', 'slash_assistant')
MESSAGE_EMBED_QUEUE_MAX = 500
_embed_queue: Optional["queue.Queue"] = None
_embed_queue_pid: Optional[int] = None
_embed_queue_lock = threading.Lock()


def _message_exists(message_id: int) -> bool:
    from database import get_db

    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute(f"SELECT 1 FROM messages WHERE id = {int(message_id)}")
        return cursor.fetchone() is not None
    finally:
        conn.close()


def _embed_if_still_there(rag: RAGService, fields: Dict[str, Any]) -> None:
    """The line can be deleted while it waits here or while it is being embedded. The deletes
    clean the memory after their commit, so a row still there after storing is theirs to clean."""
    message_id = fields['message_id']
    if not _message_exists(message_id):
        return
    keep = False
    try:
        rag.store_message_embedding(**fields)
        keep = _message_exists(message_id)
    finally:
        if not keep:
            rag.delete_message_embeddings([message_id], fields['campaign_id'])


def _message_embed_loop(q: "queue.Queue") -> None:
    while True:
        config, fields = q.get()
        try:
            _embed_if_still_there(get_rag_service(config), fields)
        except Exception as e:  # noqa: BLE001 - best effort, like the callers before it
            logger.warning("Failed to embed message %s: %s", fields.get('message_id'), safe_log_value(e))
        finally:
            q.task_done()


def _message_embed_queue() -> "queue.Queue":
    global _embed_queue, _embed_queue_pid
    with _embed_queue_lock:
        if _embed_queue is None or _embed_queue_pid != os.getpid():  # threads don't survive a fork
            _embed_queue = queue.Queue(maxsize=MESSAGE_EMBED_QUEUE_MAX)
            _embed_queue_pid = os.getpid()
            threading.Thread(target=_message_embed_loop, args=(_embed_queue,),
                             name="message-embed", daemon=True).start()
        return _embed_queue


def queue_message_embedding(message_id: int, campaign_id: int, location_id: int, user_id: int,
                            content: str, role: str, character_name: Optional[str] = None,
                            kind: Optional[str] = None) -> bool:
    """
    Put a saved chat line into the message memory without making the request wait: a busy
    embedder can take minutes, and the line is already committed. One background thread per
    process works through the queue. False when the line is not embedded (its kind, or a full queue).
    """
    from flask import current_app
    from services.message_actions import is_hidden_kind

    k = str(kind or '').strip().lower()
    if is_hidden_kind(k) or k in _UNEMBEDDED_KINDS:
        return False
    fields = {
        'message_id': message_id, 'campaign_id': campaign_id, 'location_id': location_id,
        'user_id': user_id, 'content': content, 'role': role, 'character_name': character_name,
    }
    try:
        _message_embed_queue().put_nowait((current_app.config, fields))
    except queue.Full:
        logger.warning("Message embedding queue is full; message %s is not embedded", message_id)
        return False
    return True


def wait_for_message_embeddings(timeout: float = 10.0) -> bool:
    """True once every queued line was handled (tests, maintenance scripts)."""
    q = _embed_queue
    deadline = time.monotonic() + timeout
    while q is not None and q.unfinished_tasks:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True
