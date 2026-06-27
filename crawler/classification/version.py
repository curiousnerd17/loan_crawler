"""Version stamps for classification results.

Requirement: *every classification result must be versionable so future rule
updates and model upgrades remain backward compatible.*

Two independent version axes are tracked:

* :data:`SCHEMA_VERSION` — the shape of the serialized :class:`ClassificationResult`
  dictionary. Bump the **major** part only when an existing field changes meaning
  or is removed (a breaking change for consumers); bump the **minor** part when
  fields are added in a backward-compatible way.
* :data:`RULESET_VERSION` — the version of the rule tables / model that produced
  the prediction. Bump whenever the rules in :mod:`crawler.classification.rules`
  (or a future ML model) change, so a stored result can always be traced back to
  the exact logic that produced it and re-classified on upgrade if desired.

Consumers should persist both values alongside each result. A reader encountering
an unknown ``schema_version`` can fall back to the primary single-label fields,
which are guaranteed stable within a major version.
"""

from __future__ import annotations

SCHEMA_VERSION = "1.0"
RULESET_VERSION = "1.0.0"
