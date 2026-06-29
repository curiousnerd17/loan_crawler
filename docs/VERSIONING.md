# Versioning Strategy

The project uses [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.

- **MAJOR** — incompatible changes to a public interface (API contract, DB schema
  removals/renames, breaking config changes).
- **MINOR** — backward-compatible additions (new endpoints, additive tables/columns,
  new optional config).
- **PATCH** — backward-compatible bug fixes only.

The canonical version lives in the `VERSION` file and is mirrored in `CHANGELOG.md`.

## Source of truth
- `VERSION` — the released version string (e.g. `1.0.0`).
- `CHANGELOG.md` — human-readable history (Keep a Changelog format).
- Git tags — `vMAJOR.MINOR.PATCH` (e.g. `v1.0.0`), created at release time.

## Release flow
1. Land all changes on `master` with CI green.
2. Bump `VERSION`, add a dated `CHANGELOG.md` section.
3. Follow `docs/RELEASE_CHECKLIST.md`.
4. Tag: `git tag -a v1.0.0 -m "v1.0.0" && git push origin v1.0.0`.
5. Build/push images tagged with the same version + digest.

## Database & API compatibility rules
- Schema changes are **additive** within a MAJOR line (new tables/columns/indexes);
  destructive changes require a MAJOR bump and a documented migration + backup.
- Existing API endpoints keep their response shape within a MAJOR line. New
  endpoints and new optional fields are MINOR.
- Migrations are forward-only in normal operation; reversibility is best-effort and
  data-safety is guaranteed by backups, not by downgrades.

## Compatibility note (v1.0.0)
The intelligence risk taxonomy is richer internally (`safe…critical`) but the public
API exposes the legacy `SAFE/CAUTION/RISKY/DANGEROUS` levels for backward
compatibility; the detailed taxonomy is available under each risk's `details`.
