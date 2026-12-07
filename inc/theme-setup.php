<?php
/**
 * Theme setup and asset loading.
 */

if (!defined('ABSPATH')) {
	exit;
}

function wj_theme_enqueue_assets(): void {
	$theme = wp_get_theme();
	$version = $theme->get('Version');
	$style_path = get_stylesheet_directory() . '/assets/css/site.css';
	$script_path = get_stylesheet_directory() . '/assets/js/app.js';
	$style_version = file_exists($style_path) ? (string) filemtime($style_path) : $version;
	$script_version = file_exists($script_path) ? (string) filemtime($script_path) : $version;

	wp_enqueue_style(
		'twentytwentyfive-parent-style',
		get_template_directory_uri() . '/style.css',
		[],
		wp_get_theme(get_template())->get('Version')
	);

	wp_enqueue_style(
		'wj-theme-style',
		get_stylesheet_directory_uri() . '/assets/css/site.css',
		['twentytwentyfive-parent-style'],
		$style_version
	);

	// The deep-zoom viewer is only used on item pages (or where the [item_viewer] shortcode appears);
	// app.js skips viewer setup when OpenSeadragon is absent.
	$needs_viewer = is_singular('collection_item')
		|| (is_singular() && has_shortcode((string) get_post_field('post_content', get_queried_object_id()), 'item_viewer'));
	$app_deps = [];
	if ($needs_viewer) {
		wp_enqueue_script(
			'open-seadragon',
			'https://cdn.jsdelivr.net/npm/openseadragon@5.0.1/build/openseadragon/openseadragon.min.js',
			[],
			'5.0.1',
			true
		);
		$app_deps[] = 'open-seadragon';
	}

	wp_enqueue_script(
		'wj-theme-app',
		get_stylesheet_directory_uri() . '/assets/js/app.js',
		$app_deps,
		$script_version,
		true
	);

	wp_localize_script(
		'wj-theme-app',
		'wjTheme',
		[
			'archiveUrl' => get_post_type_archive_link('collection_item'),
			'viewerTileSource' => [
				'type' => 'image',
			],
		]
	);
}
add_action('wp_enqueue_scripts', 'wj_theme_enqueue_assets');

/**
 * Light (Paper & Rust) is the default; a visitor who picks dark mode gets it back on every page.
 * This runs first in <head> so the stored choice applies before anything paints.
 */
function wj_output_color_scheme_preference(): void {
	echo "<script data-no-optimize=\"1\">try{if(localStorage.getItem('wj-theme')==='dark'){document.documentElement.dataset.wjTheme='dark';}}catch(e){}</script>\n";
}
add_action('wp_head', 'wj_output_color_scheme_preference', 1);

function wj_render_theme_toggle(): string {
	$label = esc_html__('Dark mode', 'twentytwentyfive-child');
	$moon = '<svg class="wj-theme-toggle__moon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M20.5 14.6A8.5 8.5 0 0 1 9.4 3.5a8.5 8.5 0 1 0 11.1 11.1Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>';
	$sun = '<svg class="wj-theme-toggle__sun" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M5.3 18.7l1.6-1.6M17.1 6.9l1.6-1.6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';

	return sprintf(
		'<button type="button" class="wj-theme-toggle" data-wj-theme-toggle aria-pressed="false" title="%1$s"><span class="screen-reader-text">%1$s</span>%2$s%3$s</button>',
		$label,
		$moon,
		$sun
	);
}

/**
 * Puts the dark-mode toggle at the end of the header row, after the menu.
 */
function wj_add_theme_toggle_to_header(string $content, array $block): string {
	if ('core/group' !== ($block['blockName'] ?? '')) {
		return $content;
	}

	$classes = preg_split('/\s+/', (string) ($block['attrs']['className'] ?? ''));
	if (!in_array('wj-site-header__inner', $classes, true)) {
		return $content;
	}

	$close = strrpos($content, '</div>');
	if (false === $close) {
		return $content;
	}

	return substr_replace($content, wj_render_theme_toggle(), $close, 0);
}
add_filter('render_block', 'wj_add_theme_toggle_to_header', 10, 2);

function wj_theme_setup(): void {
	add_theme_support('post-thumbnails');
	add_image_size('wj-card', 960, 960, false);
	add_image_size('wj-thumb', 320, 320, true);
}
add_action('after_setup_theme', 'wj_theme_setup');

function wj_flush_rewrite_rules_on_switch(): void {
	wj_register_content_model();
	flush_rewrite_rules();
}
add_action('after_switch_theme', 'wj_flush_rewrite_rules_on_switch');

function wj_ensure_collections_page(): void {
	$page = get_page_by_path('collections', OBJECT, 'page');
	if ($page instanceof WP_Post) {
		if ('' === trim((string) $page->post_content)) {
			wp_update_post(
				[
					'ID'           => $page->ID,
					'post_content' => wj_get_default_collections_page_content(),
				]
			);
		}

		if ('publish' !== $page->post_status) {
			wp_update_post(
				[
					'ID'          => $page->ID,
					'post_status' => 'publish',
				]
			);
		}
		return;
	}

	wp_insert_post(
		[
			'post_type'   => 'page',
			'post_status' => 'publish',
			'post_title'  => __('Collections', 'twentytwentyfive-child'),
			'post_name'   => 'collections',
			'post_content'=> wj_get_default_collections_page_content(),
		]
	);
}
add_action('init', 'wj_ensure_collections_page', 30);

function wj_get_default_collections_page_content(): string {
	return <<<HTML
<!-- wp:group {"className":"wj-page-intro wj-page-intro--collections","layout":{"type":"constrained"}} -->
<div class="wp-block-group wj-page-intro wj-page-intro--collections">
<!-- wp:heading {"level":1} -->
<h1 class="wp-block-heading">Collections</h1>
<!-- /wp:heading -->

<!-- wp:group {"className":"wj-page-intro-copy","layout":{"type":"constrained"}} -->
<div class="wp-block-group wj-page-intro-copy">
<!-- wp:paragraph -->
<p>Material culture from concerts, tours, and fandom. Browse top-level collections and enter each one to explore items and shared access points.</p>
<!-- /wp:paragraph -->
</div>
<!-- /wp:group -->
</div>
<!-- /wp:group -->

<!-- wp:shortcode -->
[collections_index]
<!-- /wp:shortcode -->
HTML;
}
