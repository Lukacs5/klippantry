#!/bin/sh
# Builds the web interface: Mainsail at a fixed version, our changes and our files
# on top. The result goes to web/. Needs git, node 24 and npm.
#   ui/build.sh [folder to work in]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
version=$(cat "$here/MAINSAIL_VERSION")
work=${1:-$here/.work}
if [ ! -d "$work/.git" ]; then
  git clone --quiet --depth 1 --branch "$version" https://github.com/mainsail-crew/mainsail "$work"
fi
cd "$work"
git checkout --quiet --force "$version"
git clean --quiet -fd
git apply "$here/mainsail.patch"
cp -R "$here/src/." src/
cp -R "$here/public/." public/
[ -d node_modules ] || npm ci --no-audit --no-fund --ignore-scripts
npx --no-install vite build
rm -rf "$here/../web.new"
cp -R dist "$here/../web.new"
rm -rf "$here/../web"
mv "$here/../web.new" "$here/../web"
echo "web/ is ready (Mainsail $version)"
