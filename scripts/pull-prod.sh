#!/usr/bin/env bash
# Pull the production database and media into the local DDEV site.
#
#   scripts/pull-prod.sh            database + media
#   scripts/pull-prod.sh --db-only  database only
#
# Run from WSL (not inside the DDEV container). Needs the "wjlevay" host in ~/.ssh/config.
# Takes a DDEV snapshot first, so local work can be restored with `ddev snapshot restore`.
set -euo pipefail

SSH_HOST=${SSH_HOST:-wjlevay}
REMOTE_ROOT=${REMOTE_ROOT:-www/wjlevay.net/public_html}
PROD_URL=${PROD_URL:-https://wjlevay.net}
LOCAL_URL=${LOCAL_URL:-https://wjlevay.ddev.site}

THEME_DIR=$(cd "$(dirname "$0")/.." && pwd)
PROJECT_DIR=$(cd "$THEME_DIR/../../../.." && pwd)   # theme -> themes -> wp-content -> wp -> project
BACKUP_DIR=${BACKUP_DIR:-$PROJECT_DIR/../wjlevay-net-backups}
STAMP=$(date +%Y-%m-%d-%H%M)

cd "$PROJECT_DIR"
mkdir -p "$BACKUP_DIR"

echo "== snapshot of the local database"
ddev snapshot --name "before-pull-$STAMP" >/dev/null
echo "   restore with: ddev snapshot restore before-pull-$STAMP"

echo "== production database"
DUMP="$BACKUP_DIR/wjlevay-prod-$STAMP.sql.gz"
ssh -o BatchMode=yes "$SSH_HOST" "cd $REMOTE_ROOT && wp db export - --single-transaction --quiet | gzip" > "$DUMP"
zcat "$DUMP" | tail -1 | grep -q 'Dump completed' || { echo "dump looks incomplete: $DUMP" >&2; exit 1; }

# Production runs MySQL 8.4, whose default collation (utf8mb4_0900_*) MariaDB lacks.
SQL="${DUMP%.gz}"
zcat "$DUMP" | sed -E 's/utf8mb4_0900_[a-z_]+/utf8mb4_unicode_520_ci/g' > "$SQL"
ddev import-db --file="$SQL" --no-progress
rm -f "$SQL"
ddev wp search-replace "$PROD_URL" "$LOCAL_URL" --all-tables-with-prefix --skip-columns=guid --format=count
ddev wp search-replace "${PROD_URL/https:/http:}" "$LOCAL_URL" --all-tables-with-prefix --skip-columns=guid --format=count

if [[ "${1:-}" != "--db-only" ]]; then
	echo "== media (new and changed files only; backup archives excluded)"
	rsync -a --stats --exclude=backwpup/ --exclude='*.tar' -e 'ssh -o BatchMode=yes' \
		"$SSH_HOST:$REMOTE_ROOT/wp-content/uploads/" wp/wp-content/uploads/ | grep -E 'files transferred|Total transferred'
fi

ddev wp cache flush >/dev/null
echo "== done: $(ddev wp post list --post_type=collection_item --format=count) collection items locally; dump kept at $DUMP"
