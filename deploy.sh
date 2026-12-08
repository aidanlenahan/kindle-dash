#!/bin/sh
# Deploy this repo: sh deploy.sh [renderer|kindle|all]   (reads deploy.env)
set -e
cd "$(dirname "$0")"
[ -f deploy.env ] || { echo "copy deploy.env.example to deploy.env first"; exit 1; }
. ./deploy.env
what=${1:-all}

if [ "$what" = renderer ] || [ "$what" = all ]; then
    tar -cf - -C renderer kdash.py kdcore.py kdscreens.py config.example.toml systemd bin | ssh "$RENDERER" \
        'cd /opt/kindle-dash && tar -xf - --no-same-owner && chown -R kdash:kdash . &&
         install -m 755 bin/kdash /usr/local/bin/kdash &&
         cp systemd/kindle-dash.service /etc/systemd/system/ && systemctl daemon-reload &&
         systemctl restart kindle-dash'
    echo "renderer updated"
fi

if [ "$what" = kindle ] || [ "$what" = all ]; then
    [ -f kindle/kdash.conf ] || { echo "copy kindle/kdash.conf.example to kindle/kdash.conf first"; exit 1; }
    tar -cf - -C kindle show.sh keys.sh kdash.conf | ssh "$KINDLE" \
        'cd /mnt/us/kdash && tar -xf - &&
         for d in /proc/[0-9]*; do case "$(tr "\0" " " < $d/cmdline 2>/dev/null)" in
             "sh /mnt/us/kdash/keys.sh"*) kill ${d#/proc/};; esac; done 2>/dev/null;
         rm -f /var/tmp/kdash-keys.pid; sh /mnt/us/kdash/show.sh ensure >/dev/null'
    echo "kindle updated (button daemon restarted)"
fi
