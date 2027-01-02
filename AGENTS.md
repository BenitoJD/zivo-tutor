# AGENTS.md

## One version everywhere

Zivo ships **one version** of every app-owned thing. There are no V1, V2, V3, or V4 families anywhere in the app.

- Never add a version suffix or prefix to app-owned files, directories, components, routes, schemas, payload formats, storage keys, cache names, prompts, or UI labels (for example `foo-v2`, `foo_v3`, `zivo.thing.v1`, `V1`, `LEGACY_FOO_V1`).
- Use the single canonical, unversioned name. When something changes, update that one name in place and update every caller, test, and doc with it.
- Do not add side-by-side V2 implementations, compatibility shims, legacy key migrations, or dual-read/dual-write paths. Replace the old one; do not keep both.
- If you touch a file that still has an app-owned versioned name, remove the version suffix/version family instead of extending it.
- Do not create versioned copies of assets, pages, logos, or docs. One live artifact per thing.
- If a stored browser key needs a fresh unversioned name, pick a descriptive unversioned key; never increment a version number.

### Exemptions (external, not app versioning)

Do not rename or mimic third-party version strings that must keep their form:

- Model/provider IDs and URLs (for example `deepseek-v4.1-flash`, provider `/v1` endpoints, OAuth/vendor URLs).
- Kubernetes `apiVersion`, dependency/package versions and lockfiles, vendor/legal license text.
- Database migration revisions and compatibility schema-version numbers required by Alembic, backups, or shipped database history (`schema_state.version`, `schema_version` columns).

These are external or historical constraints. Never introduce a new app-owned identifier that follows their versioned style.

This rule applies to everyone, human or agent, changing this repository.

## Full-width fluid layouts across all resolutions

Zivo pages occupy the full available viewport width across every aspect ratio and resolution (phones, tablets, laptops, desktops, ultrawides, and TVs).

- Never cap page shells, navbars, footers, section wrappers, grids, callout cards, or tables with narrow centered `max-width` / `width: min(1240px, ...)` containers that leave empty side gutters.
- Use `width: 100%; max-width: none;` on page wrappers (`.wrap`, `.zv-shell`, `.zv-wrap`, `.blog-layout`, `.ab-wrap`, `.fh-wrap`, `.m-wrap`, `.n-wrap`, `.tl-wrap`, `.site-head .wrap`, `.site-foot .wrap`) with `--max: 100%;` / `--wrap: 100%;` and compact responsive edge padding (`clamp(14px, 2vw, 32px)` desktop, `12px` mobile).
- Never use `none` inside CSS `min()` (use `100%` or remove `min()`). Avoid double horizontal padding on nested wrappers.
- Keep `overflow-x: clip` / zero horizontal overflow at every viewport from `320px` phones to `2560px+` ultrawides.
