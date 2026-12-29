# PocketKindle

A lightweight Kindle-friendly web app to read your Instapaper articles.

## Quick start

1. Create an Instapaper API application and obtain:
   - `INSTAPAPER_CONSUMER_KEY`
   - `INSTAPAPER_CONSUMER_SECRET`
   In the application's settings on Instapaper, add the address people are
   sent back to after signing in as a callback URI. It must match exactly:
   - `https://<your_domain>/login/callback`
   - `http://localhost:8000/login/callback` to run it on your own computer
2. Set environment variables:

   ```bash
   export INSTAPAPER_CONSUMER_KEY=your_key
   export INSTAPAPER_CONSUMER_SECRET=your_secret
   export POCKETKINDLE_SECRET_KEY=$(openssl rand -hex 32)
   ```

   The secret key is required. Keep the same one between restarts, or everyone
   is signed out.

   Sign-in needs HTTPS. To use plain HTTP on your own network, also set
   `POCKETKINDLE_ALLOW_HTTP=1`. Never set it on a public server.

3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Run the server:

   ```bash
   python app.py
   ```

5. Open the app in the Kindle browser (or a normal browser for testing) at:

   `http://<your_host>:8000/`

## Notes

- The app uses Instapaper's API v2. You sign in on Instapaper's own page. A
  password form is there as a backup; it uses API v1, which Instapaper turns
  off for new sign-ins on September 30, 2027.
- Without an Instaparser key, Instapaper only provides article text to the
  account that registered the API application.
- All heavy work happens on the server; pages are simple HTML optimized for Kindle.

## Reading

- **Pages mode** (default): the article fills the whole screen, one page at
  a time, like a Kindle book. Tap the left third to go back and the right
  side to go forward (arrow keys and swipes work too).
- **Toolbar**: tap the top of the page or its centre to show it; tap the
  page again to hide it. It has the way back to the library and an **Aa**
  button with text size, theme (light/dark), typeface, line spacing and
  margins. Changes apply straight away and keep your place. Settings can
  keep the toolbar in place at the top instead.
- **Article details**: author, publication date, word count and reading time
  appear under the title, when Instapaper knows them.
- **Likes and folders**: the library has Liked and Folders tabs. Like an
  article or move it to a folder from its last page, or tap Move in the
  library. New folders are created in Instapaper.
- **Highlights**: passages you've highlighted in Instapaper are marked in
  the article, with your notes beside them. They're view-only here.
- **Progress** is saved to Instapaper, so you pick up where you left off on
  any device. The last page has Archive & next / Archive / Next buttons,
  and archiving can be undone.
- **Scroll mode** shows the whole article on one long page.
