# PocketKindle app for jailbroken Kindles

This folder turns PocketKindle into an app on a jailbroken Kindle. The app is
a KUAL menu entry that opens your PocketKindle server full-screen, without
the Kindle browser's address bar. It is the same website, so everything works
the same in the app and in a browser, and you still need the server running.

## What you need

- A jailbroken Kindle with KUAL and the hotfix installed.
- A PocketKindle server the Kindle can reach, for example
  `https://pocketkindle.example.com`. A plain `http://` address on your Wi-Fi
  also works if the server has `POCKETKINDLE_ALLOW_HTTP=1` set.

## Install

1. Build the package with your server address:

   ```sh
   kindle/build.sh http://192.168.0.10:8000
   ```

2. Connect the Kindle by USB and unzip `kindle/dist/pocketkindle-kual.zip`
   into the Kindle's drive, so you get `extensions/pocketkindle/`.
3. Eject the Kindle, open KUAL, and choose **PocketKindle → Open PocketKindle**.

The first time, it installs the app, then opens it. Sign in to Instapaper
there once; the app keeps you signed in.

## Using it

- **Exit** in the top bar of the library and settings (and in the reader's
  toolbar) closes the app and goes back to the Kindle home screen.
- If the server can't be reached, the app shows a screen with **Try again**
  and **Exit**.
- Links to other sites don't open inside the app, since it has no back
  button.
- **Open in Kindle browser** in the KUAL menu opens the site in the normal
  browser instead, if the app doesn't work on your firmware.

## Changing the server address

Edit `SERVER_URL` in `extensions/pocketkindle/pocketkindle.conf` on the
Kindle, then choose **Open PocketKindle** again.

## Uninstall

Choose **PocketKindle → Uninstall the app** in KUAL. It removes the app and
its saved sign-in. Then delete `extensions/pocketkindle/` over USB.

## How it works

`bin/pk.sh` copies `waf/` to `/var/local/mesquite/pocketkindle`, writes the
server address into `server.js`, registers `com.pocketkindle.app` in
`/var/local/appreg.db`, and starts it with `lipc-set-prop com.lab126.appmgrd
start app://com.pocketkindle.app`. The app is a Mesquite web app: `waf/index.html`
and `waf/app.js` show the site in a full-screen iframe named `pk-app`. Pages
that find themselves in that frame show the Exit button and tell the app each
time they load.

Problems are logged to `extensions/pocketkindle/pk.log`.
