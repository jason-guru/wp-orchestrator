# Projects: portfolio and private client work

| | Portfolio | Private client |
|---|---|---|
| Folder | `projects/<site-slug>/` | `clients/<site-slug>/` (mode 0700) |
| Git | Tracked by this repository | **Ignored.** Use a separate private repository if you want version control |
| GitHub CI | Takes part (when it follows the CI contract) | Never: CI scripts and workflows refuse `clients/` |
| Bundle classification | `portfolio` | `private-staging` (password protected, noindex, no email, payments or outbound HTTP) |
| Created with | `./wpctl create <site-slug>` | `./wpctl create <site-slug> --private` |

`./wpctl list` (or `--json list`) is the registry. It lists both workspaces with classification, PHP runtime and whether a local site exists. A slug can exist in only one workspace. Creating a duplicate fails, and a slug found in both stops every command until a human resolves it.

## Site slugs

3–24 characters: lowercase letters and digits in hyphen-separated words, starting with a letter (`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`). Names reserved by the toolkit or common hosting setups (for example `admin`, `www`, `default`) are refused. A site keeps its slug from local development through going live. Database names, users and PHP pools are derived from it by each environment and never configured by hand.

## project.json

```json
{
  "schema": 1,
  "slug": "harbor-dental",
  "classification": "private",
  "title": "Harbor Dental",
  "created_at": "…",
  "local": {"php": "8.3"},
  "requirements": {"php": ">=8.3", "mysql": ">=8.0", "php_extensions": ["mysqli"]},
  "components": {"themes": ["harbor-child"], "plugins": [], "mu_plugins": false},
  "dependencies": [{"type": "theme", "slug": "Divi", "source": "commercial", "version": "…", "sha256": "…",
                    "license": "see vendor licence", "redistributable": false}],
  "builder": "divi",
  "deploy": {"contains_personal_data": true}
}
```

- `classification` must agree with the folder. If they disagree, every command stops with `classification_mismatch`. Moving a project between workspaces is a deliberate human act: move the folder **and** edit `classification`, then review what Git now tracks.
- Imports, backups, `--from-backup` and packages carry `project.json` along but never change the classification of the project they are imported into.
- `components` lists the folders of custom code, which `sync-*`, code-only migrations and bundles ship. They are detected automatically when empty.
- `dependencies` is filled by `create --theme/--plugin/--theme-zip/--plugin-zip` and `install-package`. Commercial packages are recorded by checksum and version, never stored.
- A portfolio folder from v0.2 without `project.json` is treated as portfolio. Add the file when convenient.

Each new project also gets `brief.md` and `handoff.md`. The handoff has fixed sections that any agent or person picking up the work must update.

## One coordinator per site

```sh
WPCTL_OWNER=claude ./wpctl claim <site-slug> --note "building theme"
./wpctl release <site-slug>
```

Mutating commands refuse to run when another owner holds the claim. Locks under `state/locks/` stop two commands from changing the same site at once.

## What never goes into Git

`.gitignore` covers `clients/`, `private/`, `bundles/`, `backups/`, `state/`, `generated/`, `commercial-assets/`, `.env*` (except the `*.example` files), SQL dumps, archives, keys, `wp-config.php`, and test outputs. Check before every commit:

```sh
./wpctl audit-secrets            # tracked files
./wpctl audit-secrets --staged   # what you are about to commit
git status --ignored             # review; never `git add .` blindly
```

The audit checks paths (client folders, env files, dumps, keys, archives, licence files) and contents (private keys, database passwords, AWS/GitHub/Stripe live keys). CI runs it as well.

## If something sensitive was committed

The toolkit never rewrites history on its own. A human decides:

1. **Rotate first.** Treat any committed password, key or token as exposed: change it at the source (hosting panel, MySQL user, SSH key, vendor licence portal).
2. Stop tracking the file without deleting your copy: `git rm --cached <path>`, then commit.
3. If the commit was pushed, or the data is personal or client data, decide with the repository owner whether to rewrite history (`git filter-repo`) and force-push. Every clone and fork keeps the old data, so rotation still matters.
4. If client or personal data was exposed, follow your contractual and legal notification duties.
