#!/bin/sh
#
# Package the KUAL extension, with your server address filled in.
#
#   kindle/build.sh http://192.168.0.10:8000
#
# Makes kindle/dist/pocketkindle-kual.zip. Unzip it into the Kindle's
# USB drive root so it lands in extensions/pocketkindle/.
set -e

URL="$1"
case "$URL" in
	http://*|https://*) ;;
	*) echo "usage: $0 http://<server-address>:<port>" >&2; exit 1 ;;
esac

HERE=$(cd "$(dirname "$0")" && pwd)
OUT="$HERE/dist"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/extensions" "$OUT"
cp -R "$HERE/extensions/pocketkindle" "$STAGE/extensions/"
rm -f "$STAGE/extensions/pocketkindle/pk.log"
sed "s|^SERVER_URL=.*|SERVER_URL=\"$URL\"|" "$HERE/extensions/pocketkindle/pocketkindle.conf" \
	> "$STAGE/extensions/pocketkindle/pocketkindle.conf"

rm -f "$OUT/pocketkindle-kual.zip"
(cd "$STAGE" && zip -qrX "$OUT/pocketkindle-kual.zip" extensions -x '*.DS_Store')
echo "Built $OUT/pocketkindle-kual.zip for $URL"
