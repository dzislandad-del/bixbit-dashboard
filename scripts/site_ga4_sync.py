#!/usr/bin/env python3
"""site_ga4_sync.py — показатели всего сайта из GA4 → дашборд (Supabase), для отчёта Digital.

Для квартала (по умолчанию — текущий) пишет в payload.periods["from|to"].site_ga4:
  total     — весь трафик: сессии, пользователи, просмотры, ключевые события, отказы, ср. длительность
  channels  — по группам каналов (sessionDefaultChannelGroup)
  organic   — органика по поисковикам (google, yandex, bing …): сессии, пользователи, ключевые события
  ai        — переходы из ИИ-ассистентов (ChatGPT, Gemini, Claude, Perplexity, Copilot, DeepSeek):
              сессии, пользователи, просмотры, ключевые события
  sections  — разделы сайта (главная, AMS, прошивки, блог, документация, серверное направление,
              калькулятор, о компании, контакты, ES-версия, главные EN/RU): просмотры (pagePath)
              и сессии / ключевые события (landingPage)
  countries — Россия, Беларусь, Казахстан: сессии, пользователи, ключевые события

Остальные данные дашборда не меняются. Запуск:
  ./scripts/site_ga4_sync.py                     # текущий квартал
  ./scripts/site_ga4_sync.py --quarter 2026-Q3   # прошлый квартал
  ./scripts/site_ga4_sync.py --dry-run           # посчитать и показать, ничего не записывать

Секреты: GOOGLE_APPLICATION_CREDENTIALS, GA4_PROPERTY_ID, SUPABASE_URL, SUPABASE_ANON_KEY.
"""
import argparse, datetime as dt, json, os, re, sys, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seo_common import CTX, ENV_PATH, google_token, load_env  # noqa: E402

TABLE, ROW = "dashboard_state", "bixbit"
LP = r"^/(?:(?:ru|en|es)(?:/|$))?"
SECTIONS = {
    "home": re.compile(r"^/(?:(?:ru|en|es)/?)?$"),
    "ams": re.compile(LP + r"ams(?:/|$)"),
    "firmwares": re.compile(LP + r"firmwares(?:/|$)"),
    "firmwares_hub": re.compile(LP + r"firmwares/?$"),
    "blog": re.compile(LP + r"blog(?:/|$)"),
    "documentation": re.compile(LP + r"documentation(?:/|$)"),
    "server": re.compile(LP + r"(?:products/server|data-centers)(?:/|$)"),
    "calc": re.compile(LP + r"calc(?:/|$)"),
    "about": re.compile(LP + r"about(?:/|$)"),
    "contacts": re.compile(LP + r"contacts?(?:/|$)"),
    "es": re.compile(r"^/es(?:/|$)"),
    "home_en": re.compile(r"^/en/?$"),
    "home_ru": re.compile(r"^/(?:ru/?)?$"),
}
ENGINES = [("google", r"google"), ("yandex", r"yandex|^ya\.ru|^ya$"), ("bing", r"bing"), ("duckduckgo", r"duckduckgo"),
           ("yahoo", r"yahoo"), ("baidu", r"baidu"), ("ecosia", r"ecosia")]
AI = [("chatgpt", r"chatgpt|openai"), ("gemini", r"gemini|bard"), ("claude", r"claude|anthropic"),
      ("perplexity", r"perplexity"), ("copilot", r"copilot"), ("deepseek", r"deepseek")]


def quarter_bounds(spec, today):
    if spec:
        y, q = spec.upper().split("-Q")
        y, q = int(y), int(q)
    else:
        y, q = today.year, (today.month - 1) // 3 + 1
    start = dt.date(y, 3 * (q - 1) + 1, 1)
    end = dt.date(y + (q == 4), (3 * q) % 12 + 1, 1) - dt.timedelta(days=1)
    return start, end


def http_json(req, what):
    try:
        with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
            body = r.read()
            return json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        sys.exit(f"{what} error {e.code}: {e.read().decode(errors='replace')[:300]}")


def ga4(token, prop, start, end, dims, metrics, flt=None, limit=100000):
    body = {"dateRanges": [{"startDate": start, "endDate": end}],
            "dimensions": [{"name": d} for d in dims], "metrics": [{"name": m} for m in metrics], "limit": limit}
    if flt:
        body["dimensionFilter"] = flt
    req = urllib.request.Request(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runReport",
                                 data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    d = http_json(req, "GA4 API") or {}
    out = []
    for r in d.get("rows", []):
        row = {dims[i]: v["value"] for i, v in enumerate(r.get("dimensionValues", []))}
        row.update({metrics[i]: float(v["value"]) for i, v in enumerate(r["metricValues"])})
        out.append(row)
    return out


def add(acc, key, row, fields):
    a = acc.setdefault(key, {f: 0.0 for f in fields})
    for f in fields:
        a[f] += row.get(f, 0.0)


def rnd(d):
    return {k: (round(v, 2) if isinstance(v, float) and not v.is_integer() else int(v)) if isinstance(v, (int, float)) else v
            for k, v in d.items()}


def build(token, prop, start, end):
    s, e = start.isoformat(), end.isoformat()
    tot = ga4(token, prop, s, e, [], ["sessions", "totalUsers", "screenPageViews", "keyEvents", "bounceRate", "averageSessionDuration"])
    t = tot[0] if tot else {}
    total = rnd({"sessions": t.get("sessions", 0), "users": t.get("totalUsers", 0), "views": t.get("screenPageViews", 0),
                 "key_events": t.get("keyEvents", 0), "bounce": round(t.get("bounceRate", 0) * 100, 2),
                 "avg_duration_sec": round(t.get("averageSessionDuration", 0), 1)})

    ch = ga4(token, prop, s, e, ["sessionDefaultChannelGroup"], ["sessions", "totalUsers", "keyEvents"])
    channels = sorted([rnd({"name": r["sessionDefaultChannelGroup"], "sessions": r["sessions"], "users": r["totalUsers"],
                            "key_events": r["keyEvents"]}) for r in ch], key=lambda x: -x["sessions"])

    src = ga4(token, prop, s, e, ["sessionSource", "sessionDefaultChannelGroup"],
              ["sessions", "totalUsers", "screenPageViews", "keyEvents"])
    organic, ai, raw_org = {}, {}, {}
    F = ["sessions", "totalUsers", "screenPageViews", "keyEvents"]
    for r in src:
        source = (r.get("sessionSource") or "").lower()
        if r.get("sessionDefaultChannelGroup") == "Organic Search":
            eng = next((n for n, rx in ENGINES if re.search(rx, source)), "other")
            add(organic, eng, r, F)
            add(raw_org, source, r, F)
        for name, rx in AI:
            if re.search(rx, source):
                add(ai, name, r, F)
                break
    ren = lambda a: rnd({"sessions": a["sessions"], "users": a["totalUsers"], "views": a["screenPageViews"], "key_events": a["keyEvents"]})
    organic = {k: ren(v) for k, v in organic.items()}
    ai = {k: ren(v) for k, v in ai.items()}
    organic_sources = sorted([dict(ren(v), source=k) for k, v in raw_org.items()], key=lambda x: -x["sessions"])[:15]
    ai_total = rnd({f: sum(v[f] for v in ai.values()) for f in ("sessions", "users", "views", "key_events")}) if ai else {}

    sec = {k: {"views": 0.0, "sessions": 0.0, "key_events": 0.0} for k in SECTIONS}
    for r in ga4(token, prop, s, e, ["pagePath"], ["screenPageViews"], limit=250000):
        p = r.get("pagePath") or ""
        for k, rx in SECTIONS.items():
            if rx.search(p):
                sec[k]["views"] += r["screenPageViews"]
    for r in ga4(token, prop, s, e, ["landingPage"], ["sessions", "keyEvents"], limit=250000):
        p = (r.get("landingPage") or "").split("?")[0]
        for k, rx in SECTIONS.items():
            if rx.search(p):
                sec[k]["sessions"] += r["sessions"]
                sec[k]["key_events"] += r["keyEvents"]
    sections = {k: rnd(v) for k, v in sec.items()}
    countries = {}
    for r in ga4(token, prop, s, e, ["country"], ["sessions", "totalUsers", "keyEvents"],
                 flt={"filter": {"fieldName": "country", "inListFilter": {"values": ["Russia", "Belarus", "Kazakhstan"]}}}):
        countries[r["country"].lower()] = rnd({"sessions": r["sessions"], "users": r["totalUsers"], "key_events": r["keyEvents"]})
    return {"range": {"from": s, "to": e}, "total": total, "channels": channels, "organic": organic, "organic_sources": organic_sources,
            "ai": ai, "ai_total": ai_total, "sections": sections, "countries": countries}


def sb_headers(key):
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--env", default=ENV_PATH)
    p.add_argument("--quarter", help="напр. 2026-Q3; по умолчанию текущий")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    env = load_env(a.env) if os.path.exists(a.env) else {}
    env.update({k: v for k, v in os.environ.items() if k.startswith(("GA4_", "GOOGLE_", "SUPABASE_"))})
    need = ["GOOGLE_APPLICATION_CREDENTIALS", "GA4_PROPERTY_ID"] + ([] if a.dry_run else ["SUPABASE_URL", "SUPABASE_ANON_KEY"])
    missing = [k for k in need if not env.get(k)]
    if missing:
        sys.exit("Не заданы: " + ", ".join(missing))

    today = dt.date.today()
    q_start, q_end = quarter_bounds(a.quarter, today)
    ga_end = min(q_end, today - dt.timedelta(days=1))
    if ga_end < q_start:
        print(f"Квартал {q_start}..{q_end}: данных ещё нет — пропуск")
        return
    pkey = f"{q_start.isoformat()}|{q_end.isoformat()}"
    tok = google_token(env["GOOGLE_APPLICATION_CREDENTIALS"], ["https://www.googleapis.com/auth/analytics.readonly"])
    data = build(tok, env["GA4_PROPERTY_ID"], q_start, ga_end)
    data["synced"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    t = data["total"]
    print(f"Период {pkey}: GA4 {q_start}..{ga_end}")
    print(f"  Весь сайт: сессии {t['sessions']}, пользователи {t['users']}, просмотры {t['views']}, "
          f"ключевые события {t['key_events']}, отказы {t['bounce']}%")
    print("  Органика: " + ", ".join(f"{k} {v['sessions']} сес. / {v['key_events']} соб." for k, v in sorted(data['organic'].items(), key=lambda x: -x[1]['sessions'])))
    print("  Органика по источникам: " + ", ".join(f"{x['source']} {x['sessions']}" for x in data["organic_sources"]))
    print("  ИИ: " + (", ".join(f"{k} {v['users']} польз. / {v['views']} просм." for k, v in data['ai'].items()) or "нет переходов"))
    print("  Разделы: " + ", ".join(f"{k} {v['views']} просм. / {v['sessions']} сес." for k, v in data['sections'].items()))
    if a.dry_run:
        print("dry-run: в Supabase ничего не записано")
        return

    req = urllib.request.Request(f"{env['SUPABASE_URL']}/rest/v1/{TABLE}?project=eq.{ROW}&select=payload", headers=sb_headers(env["SUPABASE_ANON_KEY"]))
    rows = http_json(req, "Supabase load") or []
    if not rows or not rows[0].get("payload"):
        sys.exit(f'Supabase: строка "{ROW}" не найдена или пустая — запись отменена')
    payload = rows[0]["payload"]
    payload.setdefault("periods", {}).setdefault(pkey, {})["site_ga4"] = data
    payload["lastUpdated"] = {**(payload.get("lastUpdated") or {}), "site_ga4": data["synced"]}
    body = json.dumps({"payload": payload, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}).encode()
    req = urllib.request.Request(f"{env['SUPABASE_URL']}/rest/v1/{TABLE}?project=eq.{ROW}", data=body, method="PATCH",
                                 headers={**sb_headers(env["SUPABASE_ANON_KEY"]), "Prefer": "return=minimal"})
    http_json(req, "Supabase save")
    print(f"✓ Записано в Supabase: periods[{pkey}].site_ga4")


if __name__ == "__main__":
    main()
