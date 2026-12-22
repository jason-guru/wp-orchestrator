# PHP 8.5 is the default stack; compatibility stacks pass PHP_VERSION=8.4/8.3/8.2 (orchestrator/runtime.py).
ARG PHP_VERSION=8.5
FROM wordpress:cli-php${PHP_VERSION} AS cli
FROM wordpress:php${PHP_VERSION}-fpm
RUN apt-get update && apt-get install -y --no-install-recommends default-mysql-client acl python3 util-linux passwd rsync && rm -rf /var/lib/apt/lists/*
COPY --from=cli /usr/local/bin/wp /usr/local/bin/wp
COPY docker/entrypoint.sh docker/site-admin /usr/local/bin/
COPY docker/site-files.py docker/write-config.php /usr/local/lib/wp-toolkit/
COPY config/php.ini /usr/local/etc/php/conf.d/zz-portfolio.ini
RUN chmod 755 /usr/local/bin/entrypoint.sh /usr/local/bin/site-admin /usr/local/bin/wp
WORKDIR /srv/wp
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["php-fpm", "-F", "-y", "/etc/wp-fpm.conf"]
