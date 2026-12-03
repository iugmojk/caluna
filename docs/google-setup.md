# Google Calendar setup

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/) and enable the **Google Calendar API**.
2. Configure the OAuth consent screen. If the OAuth app is in testing, add the Google account you intend to use as a test user.
3. Create an OAuth client ID of type **Desktop app**. Download its JSON file and save it as `client_secret.json` in the Caluna repository directory. You can use a different name or an absolute path via `[google].client_secrets_file`. Relative paths are resolved from the directory where you run Caluna.
4. After setting up iCloud and your calendar mapping, run `uv run --locked caluna sync --dry-run --config config.toml` from an interactive terminal. Sign in with the intended Google account and approve the Calendar access request in your browser.

By default, Caluna saves the OAuth token in the system keyring. If you set `CALUNA_GOOGLE_TOKEN_FILE`, it reads and writes the token at that path. Use a directory restricted to your account. On Windows, file access is controlled by the directory and file permissions. Keep both the OAuth client JSON and any token file out of Git.
