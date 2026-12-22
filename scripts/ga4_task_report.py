#!/usr/bin/env python3
"""ga4_task_report.py — разовая сводка GA4 по задачам «Сайт» план-отчёта (Q4 против Q3).

Печатает агрегированный JSON (без персональных данных): страницы/разделы, события,
Россия, страницы входа, итоги по сайту. Ничего не записывает.
Секреты: GOOGLE_APPLICATION_CREDENTIALS, GA4_PROPERTY_ID.
"""
import datetime as dt, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seo_common import google_token  # noqa: E402
from site_ga4_sync import ga4  # noqa: E402

PROP = os.environ.get("GA4_PROPERTY_ID") or "320129421"
LP = r"^/(?:(?:ru|en|es)(?:/|$))?"
PAGES = {
    "server": LP + r"(?:products/server|data-centers)(?:/|$)",
    "documentation": LP + r"documentation(?:/|$)",
    "calc": LP + r"calc(?:/|$)",
    "blog": LP + r"blog(?:/|$)",
    "about": LP + r"about(?:/|$)",
    "contacts": LP + r"contacts?(?:/|$)",
    "ams": LP + r"ams(?:/|$)",
    "firmwares_hub_en": r"^/en/firmwares/?$",
    "firmwares_all": LP + r"firmwares(?:/|$)",
    "home_en": r"^/en/?$",
    "home_ru": r"^/(?:ru/?)?$",
    "es_all": r"^/es(?:/|$)",
    "zh": r"^/zh(?:/|$)",
    "pt": r"^/pt(?:-br)?(?:/|$)",
    "proxy": r"proxy",
    "rack": r"rack",
    "container": r"container",
}
PM = ["screenPageViews", "activeUsers", "userEngagementDuration", "keyEvents"]


def rng(q, today):
    if q == "Q4":
        return "2026-10-01", (today - dt.timedelta(days=1)).isoformat()
    return "2026-07-01", "2026-09-30"


def main():
    tok = google_token(os.environ["GOOGLE_APPLICATION_CREDENTIALS"], ["https://www.googleapis.com/auth/analytics.readonly"])
    today = dt.date.today()
    out = {}
    for q in ("Q4", "Q3"):
        s, e = rng(q, today)
        r = {"range": [s, e]}
        rows = ga4(tok, PROP, s, e, ["pagePath"], PM)
        pg = {}
        for k, pat in PAGES.items():
            rx = re.compile(pat)
            a = {m: 0.0 for m in PM}
            for row in rows:
                if rx.search(row["pagePath"]):
                    for m in PM:
                        a[m] += row[m]
            a["eng_per_user_sec"] = round(a["userEngagementDuration"] / a["activeUsers"], 1) if a["activeUsers"] else None
            pg[k] = {m: round(v) for m, v in a.items() if m != "userEngagementDuration" and v is not None} | {"eng_per_user_sec": a["eng_per_user_sec"]}
        r["pages"] = pg
        r["top_paths"] = [[x["pagePath"][:80], round(x["screenPageViews"])] for x in sorted(rows, key=lambda x: -x["screenPageViews"])[:30]]
        ev = ga4(tok, PROP, s, e, ["eventName"], ["eventCount"])
        r["events"] = {x["eventName"]: round(x["eventCount"]) for x in sorted(ev, key=lambda x: -x["eventCount"])[:70]}
        tot = ga4(tok, PROP, s, e, [], ["sessions", "activeUsers", "screenPageViews", "engagementRate", "bounceRate",
                                         "averageSessionDuration", "userEngagementDuration", "keyEvents", "sessionKeyEventRate"])
        t = tot[0] if tot else {}
        if t:
            t["eng_per_session_sec"] = round(t["userEngagementDuration"] / t["sessions"], 1)
            t["eng_per_user_sec"] = round(t["userEngagementDuration"] / t["activeUsers"], 1)
            t["views_per_user"] = round(t["screenPageViews"] / t["activeUsers"], 2)
        r["total"] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in t.items()}
        ru = ga4(tok, PROP, s, e, ["country"], ["activeUsers", "keyEvents", "engagementRate", "userEngagementDuration", "sessions"],
                 flt={"filter": {"fieldName": "country", "stringFilter": {"value": "Russia"}}})
        r["russia"] = {k: round(v, 3) for k, v in ru[0].items() if k != "country"} if ru else {}
        lp = ga4(tok, PROP, s, e, ["landingPage"], ["sessions", "sessionKeyEventRate", "keyEvents"])
        lpo = {}
        for name, pat in {"en_home": r"^/en/?$", "en_ams": r"^/en/ams/?$", "en_firmwares": r"^/en/firmwares/?$"}.items():
            rx = re.compile(pat)
            ss = sum(x["sessions"] for x in lp if rx.search(x["landingPage"]))
            ke = sum(x["sessions"] * x["sessionKeyEventRate"] for x in lp if rx.search(x["landingPage"]))
            lpo[name] = {"sessions": round(ss), "key_rate": round(ke / ss * 100, 1) if ss else None}
        r["landing"] = lpo
        t404 = ga4(tok, PROP, s, e, ["pageTitle"], ["screenPageViews"],
                   flt={"filter": {"fieldName": "pageTitle", "stringFilter": {"matchType": "CONTAINS", "value": "404"}}})
        r["title_404_views"] = round(sum(x["screenPageViews"] for x in t404))
        out[q] = r
    import base64
    b = base64.b64encode(json.dumps(out, ensure_ascii=False).encode()).decode()
    for i in range(0, len(b), 600):
        print(f"GA4B64 {i // 600:04d} {b[i:i + 600]}")


if __name__ == "__main__":
    main()
