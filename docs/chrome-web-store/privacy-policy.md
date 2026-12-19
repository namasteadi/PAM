# PAM capture: privacy policy

_Last updated: December 19, 2026_

PAM capture is the Chrome extension for PAM (Personal Assistant Memory), an open-source program that runs on your own computer. This policy covers what the extension reads, where it sends it and what it never does. For the rest of PAM, see [PRIVACY.md](../../PRIVACY.md).

## The short version

The extension sends page text only to the PAM server running on your own computer (`127.0.0.1`). It has no servers of its own, no analytics and no ads, and the PAM authors never receive any of your data.

## What the extension reads

Nothing until you allow a site. For each site on your allowlist that you have granted access to in Chrome, the extension reads, a few seconds after a page loads:

- the page's address (URL, without the `#fragment`),
- the page's title,
- the page's main text, picked out with Mozilla's Readability library so menus and ads are left out.

It never reads:

- sites that aren't on your allowlist (Chrome blocks the extension from them),
- mail, banking, payment, health, password-manager or sign-in sites, even if you add them,
- incognito windows,
- form fields, passwords, cookies, keystrokes, or screenshots of the page.

## Where it goes

The extension sends the URL, title and text to the PAM server at the address in its settings, which is `http://127.0.0.1:8765` (your own computer) unless you change it. The server stores it in a database on your computer, where PAM's local AI models summarise and search it. Before saving, the server drops very short pages and replaces anything that looks like a password, API key or token with `[REDACTED]`.

The extension does not send your data anywhere else. If you point the server setting at another machine, that machine is yours to choose and to secure.

## What the extension keeps in Chrome

In Chrome's local extension storage, on your computer only: your allowlist, whether capture is paused, the server address, and the pairing token that lets the extension talk to your PAM server. Uninstalling the extension deletes them.

## Sharing and selling

The PAM authors do not collect, sell, rent or share any data from the extension, because none of it reaches them. The extension's use of data is limited to the single feature described above. It is not used for advertising, credit decisions or any purpose unrelated to saving pages to your own memory.

## Deleting your data

Remove a site from the allowlist (from the extension's icon) to stop capturing it. To delete what was saved, use PAM on your computer: raw pages are deleted automatically after 90 days by default, and [PRIVACY.md](../../PRIVACY.md#deleting-your-data) explains how to delete one item or everything.

## Changes and contact

Changes to this policy are published in this file in the PAM repository, with the date above updated. Questions or concerns: open an issue at https://github.com/namasteadi/PAM/issues, or see [SECURITY.md](../../SECURITY.md) to report a security problem privately.
