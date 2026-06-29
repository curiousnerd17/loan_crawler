"""Deterministic, content-addressed identifiers (requirement 1).

The same document always produces identical graph IDs because every ID is a stable
SHA-1 over the *normalised identity* of the thing it names — never a counter, a
``uuid4`` or anything tied to wall-clock or process state. Two documents that name
the same institution therefore mint the **same** ``Institution`` node ID, which is
exactly what makes cross-document linking (requirement 9) and entity resolution
(requirement 2) fall out for free: identical entities collide on ID; different
entities (different normalised identity) never do.

Nothing here holds mutable state, so the helpers are safe to call concurrently from
many workers (requirement 5).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

from .taxonomy import RelationshipType

# Stable identity *scopes*. A node's ID namespace is its scope — deliberately
# decoupled from its (possibly specialised) display ``NodeType`` so the builder and
# the resolver always compute the same ID for, say, a financial field whether it is
# displayed as ``InterestRate`` or the generic ``FinancialField``. Scopes never
# change once shipped (changing one would change every derived ID).
SCOPE_INSTITUTION = "institution"
SCOPE_DOCUMENT = "document"
SCOPE_VERSION = "version"
SCOPE_PRODUCT = "product"
SCOPE_CLAUSE = "clause"
SCOPE_FINANCIAL = "financial"
SCOPE_RISK = "risk"
SCOPE_REGULATION = "regulation"
SCOPE_ENTITY = "entity"

# A unit-separator that cannot occur in normalised text, so identity parts can never
# bleed into one another ("ab","c" and "a","bc" must hash differently).
_SEP = "␟"
_HASH_LEN = 16

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WS = re.compile(r"\s+")

# Corporate suffixes stripped from an institution's *identity key* so "HDFC Bank
# Ltd." and "HDFC Bank" resolve to one node. This only affects identity hashing —
# the human-readable label keeps the original wording.
_INSTITUTION_SUFFIXES = (
    "private limited", "pvt ltd", "pvt limited", "limited", "ltd", "llp", "plc",
    "incorporated", "inc", "corporation", "corp", "co",
)


def normalize_key(text: object) -> str:
    """Lower-cased, accent-folded, punctuation-collapsed identity key.

    Deterministic and idempotent. ``None``/empty yields ``""``. Used for every
    identity part so trivial formatting differences (case, spacing, punctuation)
    never split one entity into two nodes.
    """
    if text is None:
        return ""
    folded = unicodedata.normalize("NFKD", str(text))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    lowered = folded.lower().strip()
    collapsed = _NON_ALNUM.sub(" ", lowered)
    return _WS.sub(" ", collapsed).strip()


def canonical_institution(name: object, *, aliases: "dict[str, str] | None" = None) -> str:
    """Canonical identity key for an institution (drives cross-doc merge, req 2/9).

    Applies an optional config alias map first (e.g. ``"hdfc" → "HDFC Bank"``), then
    strips trailing corporate suffixes. Returns ``""`` when there is no usable name,
    so callers can decide not to mint an anonymous node.
    """
    key = normalize_key(name)
    if not key:
        return ""
    if aliases:
        # Alias keys are matched on their own normalised form for robustness.
        for raw_alias, canonical in aliases.items():
            if normalize_key(raw_alias) == key:
                return normalize_key(canonical)
    tokens = key.split(" ")
    changed = True
    while changed and len(tokens) > 1:
        changed = False
        for suffix in _INSTITUTION_SUFFIXES:
            parts = suffix.split(" ")
            if len(tokens) > len(parts) and tokens[-len(parts):] == parts:
                tokens = tokens[: -len(parts)]
                changed = True
                break
    return " ".join(tokens).strip() or key


def stable_hash(*parts: object) -> str:
    """A stable 16-hex-char digest over the normalised *parts* (order-significant)."""
    payload = _SEP.join(normalize_key(p) for p in parts)
    return hashlib.sha1(payload.encode("utf-8", "ignore")).hexdigest()[:_HASH_LEN]


def node_id(scope: str, *identity: object) -> str:
    """Deterministic node ID, e.g. ``institution:6c1f…``.

    The ``scope`` is part of the hashed identity so a clause and a financial field
    that happen to share a local id never collide. Identity parts that *include* the
    document reference make the node **document-scoped** (clauses, fields, risks);
    identity parts that omit it make the node **global** (institutions, regulations,
    named entities) so those link across documents (requirement 9).
    """
    return f"{scope}:{stable_hash(scope, *identity)}"


# -- typed convenience helpers (shared by builder + resolver for agreement) ---- #

def institution_node_id(canonical_key: str) -> str:
    return node_id(SCOPE_INSTITUTION, canonical_key)


def document_node_id(reference: object) -> str:
    return node_id(SCOPE_DOCUMENT, reference)


def version_node_id(reference: object, version: object) -> str:
    return node_id(SCOPE_VERSION, reference, version)


def product_node_id(canonical_key: str) -> str:
    return node_id(SCOPE_PRODUCT, canonical_key)


def clause_node_id(reference: object, clause_local_id: object) -> str:
    return node_id(SCOPE_CLAUSE, reference, clause_local_id)


def financial_node_id(reference: object, field_local_id: object) -> str:
    return node_id(SCOPE_FINANCIAL, reference, field_local_id)


def risk_node_id(reference: object, risk_local_id: object) -> str:
    return node_id(SCOPE_RISK, reference, risk_local_id)


def regulation_node_id(canonical_key: str) -> str:
    return node_id(SCOPE_REGULATION, canonical_key)


def entity_node_id(entity_type: str, name: object) -> str:
    """Global ID for a named structured entity (Person/Address/Date/Reference)."""
    return node_id(SCOPE_ENTITY, entity_type, name)


def relationship_id(rel_type: RelationshipType, source_id: str, target_id: str) -> str:
    """Deterministic edge ID over (type, source, target).

    Two builds of the same graph produce the same edge IDs, and an edge asserted
    twice (e.g. from two evidence sources) collapses to one — the resolver merges
    their evidence rather than duplicating the edge.
    """
    return f"rel:{stable_hash(rel_type.value, source_id, target_id)}"
