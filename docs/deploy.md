# Pulling from and deploying to production

Production is wjlevay.net on SiteGround. Content is edited there, so production is the source of truth for the database and media. This repo is the source of truth for the theme.

Both scripts run from WSL and need the `wjlevay` host in `~/.ssh/config` (SSH on port 18765).

## Refresh the local site

```bash
scripts/pull-prod.sh            # database + new/changed media
scripts/pull-prod.sh --db-only  # database only
```

The script:

1. Takes a DDEV snapshot of the local database first. Restore it with `ddev snapshot restore before-pull-<date>`.
2. Exports the production database over SSH. The dump is kept in `../wjlevay-net-backups`.
3. Rewrites MySQL 8.4 collations, which MariaDB does not have.
4. Imports the dump and rewrites the URLs.
5. Syncs media, skipping BackWPup archives.

Pull before starting local work. A stale local copy must never be pushed to production. Never push the local database to production at all: content changes go through WP-CLI or the importer, run on production.

## Deploy the theme

```bash
scripts/deploy-theme.sh --dry-run   # list the files that would change
scripts/deploy-theme.sh             # deploy (refuses to run with uncommitted changes)
scripts/deploy-theme.sh --rollback  # put the previous release back
```

The script:

1. Backs up the production database to `~/backups` on the server.
2. Copies the theme next to the live one and checks the PHP syntax.
3. Swaps the two folders in one step, so no request ever sees a half-updated theme.
4. Purges the SiteGround cache.
5. Checks that the home page and `/collections/` load. If either check fails, it rolls back automatically.

The last 3 releases are kept in `~/theme-releases` on the server.

## Running an import on production

Copy the import CSV and its images somewhere outside the web root, run the importer there, then delete the copy:

```bash
rsync -a staging/dropbox-review/t-shirts/processed/ wjlevay:tshirt-import/processed/
rsync -a staging/dropbox-review/t-shirts/review/t-shirts-import.csv wjlevay:tshirt-import/review/
ssh wjlevay 'cd www/wjlevay.net/public_html && wp wj import_items ~/tshirt-import/review/t-shirts-import.csv --images-base=$HOME/tshirt-import'
ssh wjlevay 'rm -rf ~/tshirt-import'
```

Rehearse on a fresh pull first. The importer skips items whose identifier or title already exists, and matches terms by name, so check for near-duplicate names before importing.
