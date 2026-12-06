<?php
/**
 * Plugin Name: Codesazeh Yoast Meta REST
 * Description: اجازه نوشتن متای Yoast و cs_faq از طریق REST API (برای ایجنت‌ها).
 */
add_action('init', function () {
    foreach (['_yoast_wpseo_title', '_yoast_wpseo_metadesc', '_yoast_wpseo_focuskw', 'cs_faq'] as $key) {
        register_post_meta('post', $key, [
            'show_in_rest'  => true,
            'single'        => true,
            'type'          => 'string',
            'auth_callback' => function () { return current_user_can('edit_posts'); },
        ]);
    }
}, 99);   // 99 = بعد از قالب و افزونه‌های دیگر اجرا می‌شود تا ثبت ما بازنویسی نشود
