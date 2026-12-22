#!/usr/bin/env bash
set -euo pipefail
umask 027
install -d -o root -g root -m 0755 /srv/wp/sites /srv/wp/pools /srv/wp/run
for meta in /srv/wp/pools/*.meta; do
  [ -f "$meta" ] || continue
  IFS=' ' read -r slug uid < "$meta"
  site-admin ensure-user "$slug" "$uid"
done
[[ ${FPM_MAX_PROCESSES:-3} =~ ^[1-9][0-9]?$ ]] || exit 1
cat > /etc/wp-fpm.conf <<CONF
[global]
error_log = /proc/self/fd/2
log_level = notice
daemonize = no
process.max = ${FPM_MAX_PROCESSES:-3}
include = /srv/wp/pools/*.conf
CONF
# Keep one valid pool even before any website exists. Socket is not exposed by nginx.
cat > /srv/wp/pools/00-bootstrap.conf <<'CONF'
[bootstrap]
user = www-data
group = www-data
listen = /srv/wp/run/bootstrap.sock
listen.owner = root
listen.group = root
listen.mode = 0600
pm = ondemand
pm.max_children = 1
pm.process_idle_timeout = 10s
CONF
exec "$@"
