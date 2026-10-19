#!/bin/sh
set -eu

template=/etc/nginx/templates/default.conf.template
upstream_entrypoint=/docker-entrypoint.sh

[ -f "$template" ] || {
  echo "EAO: missing WeKnora nginx template: $template" >&2
  exit 1
}

[ -x "$upstream_entrypoint" ] || {
  echo "EAO: missing upstream frontend entrypoint: $upstream_entrypoint" >&2
  exit 1
}

# Upstream v0.8.0 has four backend proxies; v0.8.2 adds four routes,
# including an internal auth_request endpoint with a distinct upstream URI.
# Preserve that URI while making service-name resolution dynamic.
proxy_count=$(grep -c 'proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT}' "$template" || true)
post_count=$(grep -c 'proxy_pass ${APP_SCHEME}://$weknora_backend$request_uri;' "$template" || true)
frame_count=$(grep -c 'proxy_pass ${APP_SCHEME}://$weknora_backend/api/v1/embed-frame-policy;' "$template" || true)
backend_count=$(grep -c 'set $weknora_backend ${APP_HOST}:${APP_PORT};' "$template" || true)

case "$proxy_count:$post_count:$frame_count:$backend_count" in
  4:0:0:0|8:0:0:0)
    server_count=$(grep -c '^[[:space:]]*server_name localhost;' "$template" || true)
    [ "$server_count" -eq 1 ] || {
      echo "EAO: unsupported WeKnora nginx template: expected one localhost server block" >&2
      exit 1
    }
    cp "$template" /tmp/eao-default.conf.template
    sed -i '/^[[:space:]]*server_name localhost;/a\
    # EAO: resolve Docker service names dynamically.\
    resolver 127.0.0.11 valid=10s ipv6=off;\
    set $weknora_backend ${APP_HOST}:${APP_PORT};
' /tmp/eao-default.conf.template
    sed -i \
      -e 's#proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT}/api/v1/embed-frame-policy;#proxy_pass ${APP_SCHEME}://$weknora_backend/api/v1/embed-frame-policy;#g' \
      -e 's#proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT}/files;#proxy_pass ${APP_SCHEME}://$weknora_backend$request_uri;#g' \
      -e 's#proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT}/api/;#proxy_pass ${APP_SCHEME}://$weknora_backend$request_uri;#g' \
      -e 's#proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT};#proxy_pass ${APP_SCHEME}://$weknora_backend$request_uri;#g' \
      /tmp/eao-default.conf.template
    actual_post=$(grep -c 'proxy_pass ${APP_SCHEME}://$weknora_backend$request_uri;' /tmp/eao-default.conf.template || true)
    actual_frame=$(grep -c 'proxy_pass ${APP_SCHEME}://$weknora_backend/api/v1/embed-frame-policy;' /tmp/eao-default.conf.template || true)
    remaining=$(grep -c 'proxy_pass ${APP_SCHEME}://${APP_HOST}:${APP_PORT}' /tmp/eao-default.conf.template || true)
    if [ "$proxy_count" -eq 4 ]; then expected_post=4; expected_frame=0; else expected_post=7; expected_frame=1; fi
    [ "$actual_post" -eq "$expected_post" ] && [ "$actual_frame" -eq "$expected_frame" ] && [ "$remaining" -eq 0 ] || {
      echo "EAO: nginx template patch incomplete: dynamic=$actual_post frame=$actual_frame remaining=$remaining" >&2
      exit 1
    }
    cp /tmp/eao-default.conf.template "$template"
    ;;
  0:4:0:1|0:7:1:1)
    echo "EAO: WeKnora nginx template already patched; continuing"
    ;;
  *)
    echo "EAO: unsupported WeKnora nginx template state: original=$proxy_count dynamic=$post_count frame=$frame_count backend=$backend_count" >&2
    exit 1
    ;;
esac
exec "$upstream_entrypoint"
