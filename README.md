# ContentOps RPA Publisher

Human-in-the-loop editorial validation, multi-CMS blog publishing, post-publish verification, and Google Sheets reporting pipeline in Python.

`contentops-rpa-publisher` runs strictly on explicit operator commands (no background daemons or cron jobs). An operator prepares or reviews an article batch, runs deterministic quality and anti-duplication checks, publishes sequentially through a pluggable CMS adapter, verifies every live URL and required footer link over HTTP, and records rotated rows to Google Sheets.

## Key Capabilities

- **Pluggable multi-CMS adapters**
  - `generic_browser_rpa`: Config-driven Playwright automation for custom or legacy admin panels (Yii, Laravel, CodeIgniter, Django Admin, custom PHP) without public APIs. Supports single-language and tabbed multi-language forms, TinyMCE, CKEditor 4/5, Summernote, Redactor, Quill/`contenteditable`, and plain `<textarea>` fields directly from YAML selectors.
  - `wordpress_rest`: Native WordPress REST API v2 publisher (`/wp-json/wp/v2/media` and `/wp-json/wp/v2/posts`) using Application Passwords or Bearer JWT tokens.
  - `rest_json_api`: Generic JSON REST publisher for headless and custom API platforms (Strapi, Directus, Ghost, or custom endpoints) using dot-path payload and response mapping.
- **Create-only safety guardrails**
  - Blocks navigation or HTTP calls outside the configured site domain and rejects destructive or administrative URL segments (`edit`, `delete`, `remove`, `destroy`, `trash`, `users`, `settings`, `plugins`).
  - Stops immediately when a login or form page presents a CAPTCHA challenge (`g-recaptcha`, `h-captcha`, `cf-turnstile`) rather than attempting to bypass it.
- **Deterministic pre-publish QA**
  - **Character compatibility linter**: Detects superscripts, subscripts, Greek letters, and symbols that break legacy database collations while whitelisting exact SKU or ISO codes.
  - **SHA-256 footer integrity**: Appends optional per-language SEO footers and verifies template integrity against a recorded SHA-256 digest before rendering or publishing.
  - **Image policy verifier**: Enforces maximum file size (default `300 KB`), horizontal or square aspect ratio (`width >= height`), non-transparent backgrounds (rejecting alpha channels), domain allowlists, and per-site AI image restrictions.
  - **SQLite history & similarity deduplication**: Retains drafted, cancelled, published, and reported records in `data/history.db` and flags rephrased titles using combined token Jaccard and sequence similarity.
- **Post-publish live verification & locale-safe Sheets reporting**
  - Verifies `HTTP 200` and exact anchor/URL presence across every published language view.
  - Interleaves rows in configurable site blocks (for example, 3 articles per site in rotation) and supports `RAW_LITERAL` date writes so `en_US` Google Sheets never flip `DD/MM/YYYY` strings into `MM/DD/YYYY` dates.

## Repository Layout

```text
contentops-rpa-publisher/
├── config/
│   ├── cms_char_rules.yaml          # Character lint rules and SKU whitelist regexes
│   ├── credentials.example.json     # External credential file schema (never commit real secrets)
│   ├── sheets_config.example.yaml   # Google Sheets tab, column, and rotation template
│   └── sites.example.yaml           # Multi-CMS site definitions (RPA, WordPress, Headless REST)
├── src/contentops_publisher/
│   ├── cli.py                       # `contentops-pub` command-line entrypoint
│   ├── config.py                    # Config resolution and timezone utilities
│   ├── cms/                         # Adapter base, registry, external auth, and 3 CMS adapters
│   ├── export/                      # Markdown, CMS HTML fragment, and HTML preview exporters
│   ├── history/                     # SQLite store and title similarity deduplicator
│   ├── research/                    # Polite sitemap crawler and Pillow image verifier
│   ├── sheets/                      # Google Sheets API v4 client with RAW_LITERAL date protection
│   └── validation/                  # Structure checker, character linter, footer guard, live verifier
├── templates/
│   ├── seo_footers.example.json     # Sample immutable footer templates
│   └── seo_footers.example.sha256   # SHA-256 checksum for sample footers
└── tests/                           # Offline unit test suite (pytest)
```

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
```

## Security & Credential Isolation

Credentials and live client configurations are kept strictly outside version control:

1. **CMS credentials**: Copy `config/credentials.example.json` to `~/.config/contentops-publisher/credentials.json` and restrict permissions:
   ```bash
   mkdir -p ~/.config/contentops-publisher
   cp config/credentials.example.json ~/.config/contentops-publisher/credentials.json
   chmod 600 ~/.config/contentops-publisher/credentials.json
   ```
   You can also override credentials per site via environment variables (`CONTENTOPS_SITE_<SITEKEY>_USERNAME`, `CONTENTOPS_SITE_<SITEKEY>_PASSWORD`, `CONTENTOPS_SITE_<SITEKEY>_TOKEN`) or point `CONTENTOPS_CREDENTIALS_PATH` to a custom file.
2. **Google Service Account**: Store your Google Sheets Service Account key at `~/.config/contentops-publisher/service_account.json` (or set `CONTENTOPS_GOOGLE_CREDS`).
3. **Live site & sheet configs**: Copy `config/sites.example.yaml` to `config/sites.yaml` and `config/sheets_config.example.yaml` to `config/sheets_config.yaml`. Both live files, along with `data/` and `batches/`, are excluded by `.gitignore`.

## CLI Usage

List registered CMS adapters and configured site profiles:

```bash
.venv/bin/contentops-pub list-sites
```

Run offline preflight checks (local timestamp and SHA-256 footer checksum) or full HTTP footer link checks:

```bash
.venv/bin/contentops-pub preflight --skip-http
.venv/bin/contentops-pub preflight
```

Validate an authored article batch JSON manifest before publishing:

```bash
.venv/bin/contentops-pub validate-batch batches/2026-12-14/batch.json
```

Publish sequentially with incremental progress persistence, verify live URLs, and dry-run or commit Google Sheets rows:

```bash
.venv/bin/contentops-pub publish-batch batches/2026-12-14/batch.json \
  --results-json batches/2026-12-14/cms_results.json \
  --date 2026-12-14

.venv/bin/contentops-pub verify-live batches/2026-12-14/cms_results.json

# Dry-run Google Sheets rotation and target cell span
.venv/bin/contentops-pub report-sheets batches/2026-12-14/cms_results.json

# Write rows to Google Sheets and mark records as 'reported' in data/history.db
.venv/bin/contentops-pub report-sheets batches/2026-12-14/cms_results.json --write
```

## Onboarding Any CMS Model

Add a new entry under `sites:` in `config/sites.yaml` and choose the matching `adapter`:

1. **Custom Admin Panel without an API (`adapter: generic_browser_rpa`)**: Run `.venv/bin/contentops-pub inspect-cms --site <site_key>` after setting `rpa.create_url` to inspect form input IDs and names in read-only mode, then map `title_selector`, `content_selector` (or `multilang`), `extra_fields`, `image_input_selector`, and `submit_selector` in YAML.
2. **WordPress (`adapter: wordpress_rest`)**: Point `wordpress.api_base` to `https://your-domain.com/wp-json/wp/v2` and provide a WordPress Application Password under `auth_type: basic_auth`.
3. **Headless or Custom REST CMS (`adapter: rest_json_api`)**: Set `rest_api.posts_endpoint` (and optional `media_endpoint`), map payload paths under `field_mapping` (such as `data.title`), and specify `response_id_json_path`.
4. **Custom Python Adapter**: Subclass `BaseCMSAdapter` and call `register_adapter("my_cms", MyCMSAdapter)` in `contentops_publisher.cms`.

## Running Tests

```bash
.venv/bin/pytest -v
```

## License

Released under the [MIT License](LICENSE).
