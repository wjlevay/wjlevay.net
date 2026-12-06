#!/usr/bin/env bash
# Deploy this theme to production.
#
#   scripts/deploy-theme.sh             deploy the committed theme
#   scripts/deploy-theme.sh --dry-run   list the files that would change, deploy nothing
#   scripts/deploy-theme.sh --rollback  put the previous release back
#
# Steps: back up the production database, copy the theme next to the live one, swap the two
# folders in one step (so no request ever sees a half-updated theme), purge the cache, and check
# that the home page and an item page load. If a check fails, the previous release goes back.
# Earlier releases are kept in ~/theme-releases on the server (the last 3).
set -euo pipefail

SSH_HOST=${SSH_HOST:-wjlevay}
REMOTE_ROOT=${REMOTE_ROOT:-www/wjlevay.net/public_html}
PROD_URL=${PROD_URL:-https://wjlevay.net}
CHECK_PATHS=${CHECK_PATHS:-"/ /collections/"}
THEME=twentytwentyfive-child

THEME_DIR=$(cd "$(dirname "$0")/.." && pwd)
REMOTE_THEMES="$REMOTE_ROOT/wp-content/themes"
EXCLUDES=(--exclude=.git/ --exclude=staging/ --exclude=.env --exclude=__pycache__/ --exclude='*.pyc'
	--exclude=node_modules/ --exclude=.DS_Store --exclude=.idea/ --exclude=.vscode/)
R=(ssh -o BatchMode=yes "$SSH_HOST")

check_site() {
	local failed=0 path code
	for path in $CHECK_PATHS; do
		code=$(curl -s -o /dev/null -w '%{http_code}' "$PROD_URL$path?deploycheck=$RANDOM")
		echo "   $path $code"
		[[ "$code" == 200 ]] || failed=1
	done
	return $failed
}

rollback() {
	echo "== rolling back to the previous release"
	"${R[@]}" "set -e; cd $REMOTE_THEMES; prev=\$(ls -1d ~/theme-releases/$THEME-* 2>/dev/null | tail -1);
		test -n \"\$prev\" || { echo 'no previous release found'; exit 1; }
		mv $THEME ~/theme-releases/failed-\$(date +%Y%m%d-%H%M%S) && mv \"\$prev\" $THEME && echo \"restored \$prev\";
		cd ~/$REMOTE_ROOT && (wp sg purge >/dev/null 2>&1 || wp cache flush >/dev/null)"
	check_site
}

case "${1:-}" in
	--rollback) rollback; exit $? ;;
	--dry-run)
		rsync -rcn --delete --itemize-changes "${EXCLUDES[@]}" -e 'ssh -o BatchMode=yes' \
			"$THEME_DIR/" "$SSH_HOST:$REMOTE_THEMES/$THEME/" | grep -v '^\.d' || echo "no changes"
		exit 0 ;;
	"") ;;
	*) echo "unknown option: $1" >&2; exit 2 ;;
esac

cd "$THEME_DIR"
if [[ -n "$(git status --porcelain -- . ':!staging')" && -z "${ALLOW_DIRTY:-}" ]]; then
	echo "Uncommitted changes in the theme. Commit them first (or set ALLOW_DIRTY=1)." >&2
	git status --short -- . ':!staging' >&2
	exit 1
fi
echo "== deploying $(git rev-parse --short HEAD) ($(git branch --show-current))"

echo "== production database backup"
"${R[@]}" "mkdir -p ~/backups && chmod 700 ~/backups && cd $REMOTE_ROOT &&
	f=~/backups/wjlevay-prod-\$(date +%F-%H%M)-pre-deploy.sql.gz &&
	wp db export - --single-transaction --quiet | gzip > \$f && chmod 600 \$f && echo \"   \$f\""

echo "== staging the new release next to the live theme"
"${R[@]}" "cd $REMOTE_THEMES && rm -rf .$THEME.new && cp -a $THEME .$THEME.new"
rsync -rc --delete "${EXCLUDES[@]}" -e 'ssh -o BatchMode=yes' "$THEME_DIR/" "$SSH_HOST:$REMOTE_THEMES/.$THEME.new/"
"${R[@]}" "cd $REMOTE_THEMES/.$THEME.new && for f in functions.php inc/*.php *.php; do php -l \$f >/dev/null || { echo \"syntax error in \$f\"; exit 1; }; done"

echo "== swapping releases"
"${R[@]}" "set -e; mkdir -p ~/theme-releases; cd $REMOTE_THEMES;
	mv $THEME ~/theme-releases/$THEME-\$(date +%Y%m%d-%H%M%S); mv .$THEME.new $THEME;
	ls -1dt ~/theme-releases/$THEME-* | tail -n +4 | xargs -r rm -rf;
	cd ~/$REMOTE_ROOT && (wp sg purge >/dev/null 2>&1 || wp cache flush >/dev/null)"

echo "== checking the site"
if ! check_site; then
	rollback
	exit 1
fi
echo "== deployed"
