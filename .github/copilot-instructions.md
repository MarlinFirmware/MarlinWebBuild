# Copilot instructions for MarlinWebBuild

## Build, test, and lint

The project has no dedicated test suite, linter, formatter, or package manifest. Use the repository's focused scripts as checks:

```sh
# Rebuild all picker indexes (requires network access and git)
python3 tools/build_site.py site --repo you/MarlinWebBuild

# Rebuild only selected versions for a faster focused check
python3 tools/build_site.py site --only bugfix-2.1.x 2.1.2.7

# Produce the version-check matrix after indexes exist
python3 tools/matrix.py site bugfix-2.1.x

# Preview the static picker locally
python3 -m http.server -d site
```

The production firmware build runs in `.github/workflows/build.yml`: it installs PlatformIO and invokes `pio run -e "$PIO_ENV"` inside a checkout of Marlin. The `version-check.yml` workflow performs representative builds across platform families. There is no single-unit-test command; for a narrow validation, use `build_site.py --only` for one version and the relevant standalone tool command (`parse_request.py`, `user_config.py`, `marlin_index.py`, `package.py`, `migrate_user.py`, or `prebuilt.py`) with its documented CLI arguments.

## Architecture

MarlinWebBuild is a static configuration picker backed by GitHub Issues and Actions: the picker submits a build request, and the workflows validate it, produce or reuse firmware, and reply with a download link.

- `site/index.html` is the static browser UI. It loads `site/versions.json`, then the per-version `site/index/<version>.json` indexes to let a user select an example configuration and PlatformIO environment, or choose an uploaded configuration. It creates a prefilled GitHub issue rather than building in the browser.
- `tools/versions.py` discovers the offered Marlin and Configurations refs from GitHub. `tools/build_site.py` uses those refs, sparse clones, and `tools/marlin_index.py` to generate the picker JSON. These JSON files are generated artifacts, not hand-maintained source.
- A submitted issue is the build request API. The issue forms under `.github/ISSUE_TEMPLATE/` provide the fields; `tools/parse_request.py` parses and validates them; the `prepare` job in `build.yml` resolves refs, configurations, environments, cache keys, optional README data, and optional prebuilt firmware.
- Example builds use sparse checkouts of Marlin and Configurations. Uploaded builds are fetched and restricted by `tools/user_config.py`, migrated by Marlin's `config-migrate.py` through `tools/migrate_user.py`, then mapped to environments from the target Marlin checkout.
- The build workflow reuses an existing release asset when the key covering Marlin commit, configuration content, environment, SD-card folder, and README is already present. For published releases it may instead use `tools/prebuilt.py` to verify firmware from MarlinBuilds before packaging.
- `tools/package.py` adds board-specific SD-card folder handling and sanitizes example README content before it is posted in an issue comment. `pages.yml` regenerates indexes and deploys `site/` to GitHub Pages; `prune.yml` expires downloads and locks old requests; `version-check.yml` exercises representative platform families.

## Repository-specific conventions

- Treat issue bodies, attachment URLs, configuration paths, environment names, uploaded archives, and README content as untrusted input. Preserve the validation and path-containment checks before passing values to git, shell commands, PlatformIO, or GitHub CLI.
- Uploaded configuration files are intentionally limited to `Configuration.h`, `Configuration_adv.h`, `_Bootscreen.h`, and `_Statusscreen.h`, with size/count limits and a restricted preprocessor language. Keep checks for includes, assembly, token pasting, `_Pragma`, `.incbin`, symlinks, duplicate files, and missing custom-screen files intact.
- Configuration files from an older Marlin release are migrated forward and returned with a migration report; files detected as newer than the requested target must be rejected. Do not silently downgrade or accept an unmatched configuration.
- Version availability is computed from remote refs: `bugfix-2.1.x` plus the newest patch release of maintained `lts-*` series from 2.0.7 onward. Keep Marlin and Configurations refs paired, and preserve the fallback ref order in `versions.py`.
- Environment discovery follows Marlin's `pins.h` `env:` / `lin:` comments rather than maintaining a second board-to-environment table. Exclude transfer-only environments and validate any requested environment against the discovered list.
- Keep generated JSON compact and reproducible in shape. Update it through `tools/build_site.py`; do not manually edit individual index entries to fix source data.
- Build outputs are public GitHub release assets. Preserve SHA-256 verification for prebuilt firmware, the cache-key inputs, the approximately 14-day retention behavior, and the workflow's least-privilege/no-credentials build design.
- README text copied into issue replies must continue to have relative links resolved to the pinned Configurations commit and notification-like mentions/issue references neutralized. Do not post arbitrary fetched Markdown unchanged.
- Changes to the picker or indexing scripts should account for the `pages.yml` six-hour scheduled rebuild and its push path filters. Changes to request parsing, packaging, or build behavior should be checked against the issue forms and `build.yml` together.
