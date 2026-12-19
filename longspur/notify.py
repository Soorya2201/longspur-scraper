"""Discord alerts for newly found jobs.

Set the webhook as a repository secret (never commit it):
    gh secret set DISCORD_WEBHOOK_URL --repo Soorya2201/longspur-scraper
Optional second webhook just for 🟢 top matches / 🎯 priority companies:
    gh secret set DISCORD_PRIORITY_WEBHOOK_URL --repo Soorya2201/longspur-scraper

Order of alerts: 🎓 Master's grad → 🌱 new grad → 🆓 no-YOE; within each, 🎯 priority companies and
higher scores first. Filters live under `notify:` in config/profile.yaml.
"""
from __future__ import annotations

import logging
import os
import time

import requests

from . import locations as loc

log = logging.getLogger("longspur")

BUCKET_ORDER = {"masters": 0, "grad": 1, "no_yoe": 2, "intern": 3}
BUCKET_LABEL = {"masters": "🎓 Master's / Grad", "grad": "🌱 New Grad", "no_yoe": "🆓 No YOE", "intern": "💼 Internship"}
COLOR = {"top": 0x2EA043, "good": 0xD4A72C, "ok": 0x8B949E}


def _tier(score, profile):
    sc = profile.get("scoring", {})
    return "top" if score >= sc.get("top_threshold", 70) else ("good" if score >= sc.get("good_threshold", 55) else "ok")


def _rank(j, profile):   # ❓ (score unknown, no description) ranks as a top match so it is never filtered out
    return profile.get("scoring", {}).get("top_threshold", 70) if j.get("score_unknown") else j["score"]


def _embed(j, profile):
    t = _tier(_rank(j, profile), profile)
    dot = "❓" if j.get("score_unknown") else {"top": "🟢", "good": "🟡", "ok": "⚪"}[t]
    flags = " ".join(x for x in ["🎯" if j.get("priority") else "", "🎓" if j.get("masters") else "",
                                 "🔁" if j.get("via_simplify") else ""] if x)
    yoe = "not stated" if j.get("yoe_min") is None else f"{j['yoe_min']:g}"
    fields = [
        {"name": "Match", "value": f"{dot} unknown (no description)" if j.get("score_unknown") else f"{dot} {j['score']}", "inline": True},
        {"name": "Section", "value": BUCKET_LABEL.get(j["bucket"], j["bucket"]), "inline": True},
        {"name": "YOE", "value": yoe, "inline": True},
        {"name": "Location", "value": ("🌇 " if j.get("loc_tier") == "ca" and loc.is_la(j.get("locations")) else {"bay": "📍 ", "ca": "🌴 ", "tx": "🤠 ", "us_pay": "💵 ", "us_grad": "🗽 "}.get(j.get("loc_tier"), "🌐 ")) + ", ".join(j.get("locations", [])[:2])[:200] or "—",
         "inline": False},
    ]
    if j.get("matched_skills"):
        fields.append({"name": "Your skills it asks for", "value": ", ".join(j["matched_skills"][:8])[:1000], "inline": False})
    from .render import AUTH_LABEL, auth_flag
    auth = auth_flag(j)
    if auth:
        name = f"🛑 {AUTH_LABEL.get(auth[1], auth[1]).upper()}" if auth[0] == "block" else "❗ Mentions sponsorship / citizenship"
        fields.append({"name": name, "value": auth[2][:500], "inline": False})
    if j.get("warnings"):
        fields.append({"name": "⚠️ Check", "value": "; ".join(j["warnings"])[:500], "inline": False})
    if j.get("salary"):
        fields.append({"name": "Pay", "value": j["salary"][:200], "inline": True})
    embed = {"title": f"{j['company']} — {j['title']}"[:256], "url": j["url"], "color": COLOR[t], "fields": fields}
    if flags:
        embed["description"] = flags
    return embed


def _post(url, payload):
    for _ in range(4):
        r = requests.post(url, json=payload, timeout=20)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 2)))
            continue
        r.raise_for_status()
        return
    raise RuntimeError("Discord kept rate-limiting the webhook")


def notify_discord(new_jobs, profile) -> int:
    cfg = profile.get("notify", {})
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    pri_url = os.environ.get("DISCORD_PRIORITY_WEBHOOK_URL")
    if not (url or pri_url) or not new_jobs:
        return 0
    jobs = [j for j in new_jobs
            if j["bucket"] in cfg.get("buckets", ["masters", "grad", "no_yoe"])
            and _rank(j, profile) >= cfg.get("min_score", 0)
            and (j.get("priority") or not cfg.get("priority_only", False))]
    jobs.sort(key=lambda j: (BUCKET_ORDER.get(j["bucket"], 9), not j.get("priority"), -_rank(j, profile)))
    cap = int(cfg.get("max_per_run", 40))
    sent = 0
    try:
        if url and jobs:
            shown = jobs[:cap]
            header = f"**Longspur:** {len(jobs)} new role{'s' if len(jobs) != 1 else ''}"
            if len(jobs) > cap:
                header += f" (showing the top {cap}; the rest are in the README)"
            for i in range(0, len(shown), 10):
                payload = {"username": "Longspur", "embeds": [_embed(j, profile) for j in shown[i:i + 10]]}
                if i == 0:
                    payload["content"] = header
                _post(url, payload)
                sent += len(shown[i:i + 10])
        if pri_url:
            hot = [j for j in jobs if j.get("priority") or _tier(_rank(j, profile), profile) == "top"][:cap]
            for i in range(0, len(hot), 10):
                _post(pri_url, {"username": "Longspur 🎯", "embeds": [_embed(j, profile) for j in hot[i:i + 10]]})
    except Exception as exc:  # alerts must never break the scan or the README commit
        log.warning("Discord notification failed: %s", exc)
    log.info("discord: sent %d alerts", sent)
    return sent
