<?php
// Run only during provisioning; password enters via stdin, never command arguments.
if ($argc !== 6) exit(2);
[, $slug, $db, $host, $mode, $url] = $argv;
$password = rtrim(stream_get_contents(STDIN), "\r\n");
if (!preg_match('/^[a-f0-9]{48}$/D', $password)) exit(3);
$settings = ['DB_NAME'=>$db, 'DB_USER'=>$db, 'DB_PASSWORD'=>$password, 'DB_HOST'=>$host,
    'DB_CHARSET'=>'utf8mb4', 'DB_COLLATE'=>'', 'WP_HOME'=>$url, 'WP_SITEURL'=>$url,
    'WP_ENVIRONMENT_TYPE'=>$mode === 'production' ? 'production' : 'local',
    'WP_DEBUG'=>false, 'DISALLOW_FILE_EDIT'=>true, 'DISALLOW_FILE_MODS'=>$mode === 'production',
    'FS_CHMOD_DIR'=>02750, 'FS_CHMOD_FILE'=>0640, 'WP_AUTO_UPDATE_CORE'=>false];
foreach (['AUTH_KEY','SECURE_AUTH_KEY','LOGGED_IN_KEY','NONCE_KEY','AUTH_SALT','SECURE_AUTH_SALT','LOGGED_IN_SALT','NONCE_SALT'] as $k) $settings[$k]=bin2hex(random_bytes(48));
$out = "<?php\n";
foreach ($settings as $k=>$v) $out .= 'define(' . var_export($k,true) . ', ' . var_export($v,true) . ");\n";
$out .= '$table_prefix = \'wp_\';' . "\n";
$out .= "if (!defined('ABSPATH')) define('ABSPATH', __DIR__ . '/public/');\nrequire_once ABSPATH . 'wp-settings.php';\n";
$path = "/srv/wp/sites/$slug/wp-config.php";
$f = fopen($path, 'x'); if (!$f) exit(4); chmod($path,0600); fwrite($f,$out); fclose($f);
