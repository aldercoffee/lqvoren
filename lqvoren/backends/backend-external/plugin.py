"""External OpenAI-compatible service: no process is started; the gateway forwards to the address in the profile.

A profile that uses this backend has  "backend": "external"  and  "external": {"url": ..., "key": ..., "model": ...}.
url is the service's base address as its own docs give it (http://127.0.0.1:1234/v1); key and model are optional
(model: what the alias "default" means; without it the first model the service lists is used).
"""
import json


def support(ctx, hw):
    return {"level": "best", "reason": "No GPU required: the model runs elsewhere", "alternatives": []}


def capabilities(ctx):
    return {"service": True, "apis": ["chat_completions", "responses", "messages"], "vision": None, "multi_model": True,
            "note": "Which interfaces are available depends on that service; the gateway only forwards, it does "
                    "not convert."}


def model_formats(ctx):
    return {"formats": []}


def launch_spec(ctx, profile):
    ext = profile.get("external") or {}
    url = (ext.get("url") or "").strip()
    if not url:
        raise ValueError("The external service address is not filled in the profile yet (for example "
                         "http://127.0.0.1:1234/v1)")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("The address must start with http:// or https://")
    return {"name": "External service", "upstream": {"url": url, "key": (ext.get("key") or "").strip() or None},
            "model": (ext.get("model") or "").strip() or None}


def env_check(ctx, profile, env):
    """The environment check for an external service: is its address set, and does it answer?"""
    ext = profile.get("external") or {}
    url = (ext.get("url") or "").strip()
    try:
        launch_spec(ctx, profile)
    except ValueError as e:
        return {"items": [{"id": "address", "label": "Service address", "status": "fail", "detail": str(e),
                           "hint": "Fill it in on the Run page."}]}
    items = [{"id": "address", "label": "Service address", "status": "ok", "detail": url}]
    try:
        names = models(ctx, profile)["models"]
        items.append({"id": "reach", "label": "The service answers", "status": "ok",
                      "detail": f"{len(names)} models: " + ", ".join(names[:5]) + (" …" if len(names) > 5 else "") if names
                      else "It answers, but lists no models"})
    except (ValueError, OSError) as e:
        items.append({"id": "reach", "label": "The service answers", "status": "fail", "detail": str(e),
                      "hint": "Start that service, or check the address and key."})
    return {"items": items}


def models(ctx, profile):
    """The model names the service lists (GET <url>/models)."""
    ext = profile.get("external") or {}
    url = (ext.get("url") or "").strip().rstrip("/")
    if not url:
        raise ValueError("Address not filled in yet")
    if not url.endswith("/v1"):
        url += "/v1"
    key = (ext.get("key") or "").strip()
    r = ctx.http("GET", url + "/models", headers={"Authorization": "Bearer " + key} if key else None, timeout=6)
    if r["status"] in (401, 403):
        raise ValueError("The external service rejected the key")
    if r["status"] != 200:
        raise ValueError(f"The external service responded with {r['status']}")
    data = json.loads(r["text"] or "{}")
    return {"models": [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]}
