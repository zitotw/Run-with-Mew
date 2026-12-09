#!/bin/sh
# A Finder-launched app may not inherit the runner's interactive PATH.
set -eu
for executable in "$(command -v node || true)" /opt/homebrew/bin/node /usr/local/bin/node; do
    if [ -x "$executable" ]; then
        exec "$executable" "$@"
    fi
done
echo 'Coach Mew requires Node.js 18+ on this Mac.' >&2
exit 1
