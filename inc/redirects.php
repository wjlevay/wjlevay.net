<?php
/**
 * Redirects for URLs from earlier versions of the site.
 */

if (!defined('ABSPATH')) {
	exit;
}

/**
 * Sends old /artist/<slug>/ links to the matching agent page.
 *
 * The artist taxonomy was replaced by agent; its terms kept their slugs, so bookmarks and search
 * results that still point at /artist/ land on the right page.
 */
function wj_redirect_legacy_artist_urls(): void {
	if (is_admin()) {
		return;
	}

	$request_uri = isset($_SERVER['REQUEST_URI']) ? (string) $_SERVER['REQUEST_URI'] : '';
	$path = trim((string) wp_parse_url($request_uri, PHP_URL_PATH), '/');
	if (!preg_match('#^artist/([^/]+)/?$#', $path, $matches)) {
		return;
	}

	$term = get_term_by('slug', sanitize_title($matches[1]), 'agent');
	if (!$term instanceof WP_Term) {
		return;
	}

	$link = get_term_link($term);
	if (is_wp_error($link)) {
		return;
	}

	wp_safe_redirect($link, 301);
	exit;
}
add_action('template_redirect', 'wj_redirect_legacy_artist_urls', 1);
