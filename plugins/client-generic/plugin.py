"""Generic: nothing to sync, no file is written. The page shows copy buttons and setup notes (card.js)."""


def detect(ctx):
    return {"installed": True}


def status(ctx, server):
    return {"state": "info", "message": "No sync needed: just enter the address and model name below into your app"}


def plan(ctx, server):
    return {"files": [], "changes": [], "warnings": []}


def apply(ctx, server, plan):
    return {"written": [], "message": "This plugin does not write any files"}
