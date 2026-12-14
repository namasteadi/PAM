# Security

## Reporting a problem

Please report security issues privately through GitHub: on this repository, open **Security → Report a vulnerability**. Don't open a public issue for them. You'll get a reply within a week.

## How PAM protects your memory

- The server binds to `127.0.0.1` by default and refuses requests whose `Host` is not `127.0.0.1` or `localhost` (this blocks DNS-rebinding attacks from web pages).
- Every API call needs the token in `~/.config/pam/api-token` (file mode `600`), sent as `X-PAM-Token`. `pam token` prints it for pairing the Chrome extension.
- Cross-origin calls are allowed only from Chrome extensions, and they still need the token.
- Secrets that look like API keys, tokens or passwords are redacted before anything is stored.
- Slack and Jev tokens are read from files outside the repo (`*_FILE` settings) and never logged.

If you set `PAM_HOST` to anything other than `127.0.0.1`, your memory is reachable from your network and protected only by the token. The server warns about this at start.
