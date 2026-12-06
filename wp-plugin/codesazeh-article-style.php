<?php
/**
 * Plugin Name: Codesazeh Article Style
 * Description: ظاهر جذاب برای بلوک‌های کد (رنگ‌بندی، دکمه کپی)، باکس نکته و باکس دعوت به اقدام در مقاله‌ها.
 *
 * نصب: این فایل و پوشه‌ی codesazeh-article-style را کنار هم در wp-content/mu-plugins/ آپلود کنید.
 */
add_action('wp_enqueue_scripts', function () {
    if (!is_singular('post')) {
        return;
    }
    $dir = __DIR__ . '/codesazeh-article-style/';
    $url = plugins_url('codesazeh-article-style/', __FILE__);

    wp_enqueue_style('cs-article', $url . 'style.css', [], filemtime($dir . 'style.css'));
    wp_enqueue_script('cs-prism', $url . 'prism.js', [], filemtime($dir . 'prism.js'), true);
    wp_enqueue_script('cs-code', $url . 'code.js', ['cs-prism'], filemtime($dir . 'code.js'), true);
});
