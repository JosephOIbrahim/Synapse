"""The turn ledger's sampling field (no Qt, no hou)."""
from __future__ import annotations

def sampling_record(sent, server_defaults, max_tokens, fit_reply_tokens):
    """The turn ledger's sampling field. The seed of record is the one the
    request sent; with none sent the server chose (its default, which a
    llama.cpp /props reports as 4294967295 = random per request). The /props
    values are kept under ``server_defaults``: they are the server's defaults,
    not what a request that sent its own values ran with (12-12 audit: the
    old ``server`` key read 4294967295 on every row, seeded runs included)."""
    sent_seed = sent.get("seed") if isinstance(sent, dict) else None
    sent_temp = sent.get("temperature") if isinstance(sent, dict) else None
    defaults = server_defaults if isinstance(server_defaults, dict) else {}
    return {
        "seed": sent_seed,
        "seed_source": "sent" if sent_seed is not None else "server_default",
        "temperature": sent_temp if sent_temp is not None else defaults.get("temperature"),
        "temperature_source": ("sent" if sent_temp is not None
                               else "server_default" if "temperature" in defaults else None),
        "sent": sent,
        "server_defaults": server_defaults,
        "max_tokens": max_tokens,
        "fit_reply_tokens": fit_reply_tokens,
    }
