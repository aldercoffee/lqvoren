# Tailscale (remote access)

Lets your phone and laptop use this computer's API from elsewhere, over your own private
[Tailscale](https://tailscale.com) network. Nothing is opened to the public internet.

## Using it

Open lqvoren's **Remote access** page and press **Set up**. The page walks through it: install Tailscale on this computer,
sign in, open remote access, then connect one device at a time. Install Tailscale on that device too, with the same
account.

## What it runs

- `tailscale`: reads the status; adds and removes one `tailscale serve` forward that points at lqvoren's remote-only entry.
- `tailscale-ipn`: opens Tailscale's own window when you press "Open Tailscale", so you can sign in there.

It never signs in or accepts terms for you, and never turns on Funnel. If the forward is ever found published to the
internet, remote access is closed at once. Without HTTPS certificates in your tailnet, lqvoren listens on this
computer's Tailscale address instead (the traffic is still encrypted by Tailscale).

## Undoing it

"Close remote access" (Remote access page, under Advanced) removes the forward; so does closing lqvoren or turning this
plugin off. You stay signed in to Tailscale.

## Testing

In a lqvoren checkout: `python tests\test_remote.py` (it uses a stand-in for the Tailscale command).
