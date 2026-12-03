# iCloud setup

1. Enable two-factor authentication for your Apple Account.
2. Sign in at [account.apple.com](https://account.apple.com) and generate an app-specific password for Caluna.
3. Set `username` under `[icloud]` in `config.toml` to your Apple Account email.
4. From the Caluna repository directory, run the following command and enter the app-specific password at the prompt. Replace the example email with the exact value of `[icloud].username`.

```powershell
uv run --locked python -m keyring set caluna-icloud "you@example.com"
```

The password is stored in the system keyring. Caluna also accepts an app-specific password from the `ICLOUD_PASSWORD` environment variable, which takes precedence over the keyring.
