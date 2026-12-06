# Security

lqvoren opens network ports: an API gateway on your computer, optionally on your local network, and a separate entry for
remote access through Tailscale. Please report security problems privately, so they can be fixed before they are known.

## Reporting a vulnerability

Use **Report a vulnerability** on the repository's
[Security page](https://github.com/aldercoffee/lqvoren/security/advisories/new) (GitHub private vulnerability reporting).
Please do not open a public issue for it.

Say what an attacker can do, from where (this computer, the local network, a device on the Tailscale network, a web page
open in a browser on this computer), and how to reproduce it. A report gets an answer within a week.

## What counts

- Reaching the gateway, the remote entry or lqvoren's own `/api` without the key or device token they require; a web page
  making the browser call them (CSRF, DNS rebinding).
- Reading or changing someone's keys, device tokens, settings or files through lqvoren.
- A plugin running or writing something it did not declare in its manifest, or being turned on without consent.
- A download (engine, model, update) that is not checked as it should be, or that is unpacked outside its folder.

Plugins are ordinary program code and cannot be truly isolated: a plugin you chose to install can do what any program on
your computer can. That is stated in lqvoren itself and is not a vulnerability; only install plugins you trust.

## Supported versions

lqvoren is in early development: only the newest release gets fixes.
