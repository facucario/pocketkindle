#!/bin/sh
#
# PocketKindle for jailbroken Kindles, run from the KUAL menu.
#
#   pk.sh open       install/refresh the full-screen app and open it
#   pk.sh browser    open PocketKindle in the Kindle's own browser instead
#   pk.sh uninstall  remove the app from the Kindle (keeps this extension)
#
# The app is a Mesquite web app (WAF): a small local page that shows your
# PocketKindle server full-screen in an iframe. It's registered in the
# Kindle's app registry so it can be started with lipc.

EXT_DIR="/mnt/us/extensions/pocketkindle"
APP_ID="com.pocketkindle.app"
APP_DIR="/var/local/mesquite/pocketkindle"
APPREG="/var/local/appreg.db"
LOG="$EXT_DIR/pk.log"

log() {
	echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"
}

# Short message at the bottom of the screen, if eips is available.
say() {
	log "$*"
	if command -v eips >/dev/null 2>&1; then
		eips 0 38 "                                                  " >/dev/null 2>&1
		eips 0 38 "$*" >/dev/null 2>&1
	fi
}

load_server_url() {
	SERVER_URL=""
	if [ -f "$EXT_DIR/pocketkindle.conf" ]; then
		# Read only the SERVER_URL line, without running the file.
		SERVER_URL=$(sed -n 's/^[[:space:]]*SERVER_URL[[:space:]]*=[[:space:]]*"\{0,1\}\([^"]*\)"\{0,1\}[[:space:]]*$/\1/p' \
			"$EXT_DIR/pocketkindle.conf" | tail -n 1 | tr -d '\r')
	fi
	case "$SERVER_URL" in
		http://*|https://*) ;;
		*)
			say "PocketKindle: set SERVER_URL in pocketkindle.conf"
			exit 1
			;;
	esac
	case "$SERVER_URL" in
		*\\*|*\'*|*\"*|*\<*|*\>*|*" "*)
			say "PocketKindle: SERVER_URL has invalid characters"
			exit 1
			;;
	esac
}

install_app() {
	mkdir -p "$APP_DIR" "$APP_DIR/resource/appcache"
	# Copy over the old files rather than deleting the folder: the app's
	# cookies (your sign-in) are stored inside it.
	cp -rf "$EXT_DIR/waf/." "$APP_DIR/"
	printf 'var PK_SERVER = "%s";\n' "$SERVER_URL" > "$APP_DIR/server.js"

	sqlite3 "$APPREG" <<EOF
INSERT OR IGNORE INTO interfaces(interface) VALUES('application');
INSERT OR IGNORE INTO handlerIds(handlerId) VALUES('$APP_ID');
INSERT OR REPLACE INTO properties(handlerId,name,value) VALUES('$APP_ID','lipcId','$APP_ID');
INSERT OR REPLACE INTO properties(handlerId,name,value) VALUES('$APP_ID','command','/usr/bin/mesquite -l $APP_ID -c file://$APP_DIR/');
INSERT OR REPLACE INTO properties(handlerId,name,value) VALUES('$APP_ID','supportedOrientation','U');
INSERT OR REPLACE INTO properties(handlerId,name,value) VALUES('$APP_ID','unloadPolicy','unloadOnPause');
EOF
	if [ $? -ne 0 ]; then
		say "PocketKindle: could not register the app (see pk.log)"
		exit 1
	fi
	log "installed $APP_ID for $SERVER_URL"
}

case "$1" in
	open)
		load_server_url
		install_app
		# Stop a running copy first so refreshed files are picked up.
		lipc-set-prop com.lab126.appmgrd stop "$APP_ID" >/dev/null 2>&1
		sleep 1
		lipc-set-prop com.lab126.appmgrd start "app://$APP_ID" >> "$LOG" 2>&1
		;;
	browser)
		load_server_url
		lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser?view=$SERVER_URL" >> "$LOG" 2>&1
		;;
	uninstall)
		lipc-set-prop com.lab126.appmgrd stop "$APP_ID" >/dev/null 2>&1
		sqlite3 "$APPREG" "DELETE FROM properties WHERE handlerId='$APP_ID'; DELETE FROM handlerIds WHERE handlerId='$APP_ID';"
		rm -rf "$APP_DIR"
		say "PocketKindle app removed"
		;;
	*)
		echo "usage: $0 open|browser|uninstall"
		exit 1
		;;
esac
