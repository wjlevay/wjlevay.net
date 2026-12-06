<?php
/**
 * Image helpers: default alt text for collection images.
 */

if (!defined('ABSPATH')) {
	exit;
}

/**
 * Alt text for an image of a collection item.
 *
 * Uses the alt text saved on the attachment when there is one. Otherwise builds it from the
 * item's title, plus the view when the filename names one (T-shirt files end in _front, _back,
 * _detail-2 and so on). Returns '' for images that do not belong to a collection item.
 */
function wj_item_image_alt(int $attachment_id): string {
	$alt = trim((string) get_post_meta($attachment_id, '_wp_attachment_image_alt', true));
	if ('' !== $alt) {
		return $alt;
	}

	$parent_id = (int) wp_get_post_parent_id($attachment_id);
	if (!$parent_id || 'collection_item' !== get_post_type($parent_id)) {
		return '';
	}

	$alt = html_entity_decode(get_the_title($parent_id), ENT_QUOTES, 'UTF-8');
	$views = [
		'front'     => __('front', 'twentytwentyfive-child'),
		'back'      => __('back', 'twentytwentyfive-child'),
		'detail'    => __('detail', 'twentytwentyfive-child'),
		'tag'       => __('tag', 'twentytwentyfive-child'),
		'worn'      => __('worn', 'twentytwentyfive-child'),
		'alternate' => __('alternate view', 'twentytwentyfive-child'),
	];
	$name = pathinfo((string) get_post_meta($attachment_id, '_wp_attached_file', true), PATHINFO_FILENAME);
	$name = preg_replace('/-(scaled|\d+x\d+)$/', '', $name);
	// "_detail-2" is the second detail shot. WordPress itself appends "-1", "-2"... to duplicate
	// filenames, so a trailing number only counts as a view number from 2 up, and a further
	// "-N" after it is ignored.
	if (preg_match('/_(front|back|detail|tag|worn|alternate)(?:-(\d+))?(?:-\d+)?$/', $name, $m)) {
		$alt .= ', ' . $views[$m[1]] . (isset($m[2]) && (int) $m[2] >= 2 ? ' ' . $m[2] : '');
	}

	return $alt;
}

function wj_fill_missing_image_alt(array $attr, WP_Post $attachment): array {
	if (empty($attr['alt'])) {
		$alt = wj_item_image_alt((int) $attachment->ID);
		if ('' !== $alt) {
			$attr['alt'] = $alt;
		}
	}
	return $attr;
}
add_filter('wp_get_attachment_image_attributes', 'wj_fill_missing_image_alt', 10, 2);
