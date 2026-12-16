from datetime import datetime, timezone
import os
import re
import requests
from flask import Flask, render_template, request, jsonify
from flask_cors import CORS
from duckduckgo_search import DDGS

app = Flask(__name__)
CORS(app)

TIMEFRAME_CONFIG = {
    "1h": {"label": "Past 1 Hour", "seconds": 3600, "ddg": "d"},
    "2h": {"label": "Past 2 Hours", "seconds": 7200, "ddg": "d"},
    "3h": {"label": "Past 3 Hours", "seconds": 10800, "ddg": "d"},
    "6h": {"label": "Past 6 Hours", "seconds": 21600, "ddg": "d"},
    "24h": {"label": "Past 24 Hours", "seconds": 86400, "ddg": "d"},
}

STRONG_INTENT_PHRASES = [
    "looking for a presentation designer",
    "looking for presentation designer",
    "looking for a presentation design agency",
    "looking for presentation design agency",
    "looking for an agency to design presentations",
    "looking for someone who can design presentation",
    "looking for someone to design a presentation",
    "need a presentation designer",
    "need a presentation design agency",
    "hiring a presentation designer",
    "hiring presentation designer",
    "looking for a pitch deck designer",
    "need help designing a presentation",
]

NOISE_TERMS = [
    "dictionary", "thesaurus", "definition of", "meaning of", "grammar",
    "synonyms", "antonyms", "course syllabus", "free powerpoint templates",
]

SEEKER_PHRASES = [
    "i am a presentation designer",
    "i'm a presentation designer",
    "open to work",
    "available for freelance",
    "check out my portfolio",
]


def format_age_label(ts, fallback="Recent"):
    if not ts:
        return fallback
    diff = max(0, int(datetime.now(timezone.utc).timestamp() - ts))
    if diff < 60:
        return f"{diff}s ago"
    mins = diff // 60
    if mins < 60:
        return f"{mins}m ago"
    hours = mins // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


def evaluate_lead(title, snippet, keyword, link):
    """
    Dictionary / random noise-ஐ நீக்கி, சாத்தியமான leads-ஐ எடுத்து score தரும்.
    """
    text = f"{title} {snippet}".lower()
    clean_text = re.sub(r"\s+", " ", text)

    if any(n in clean_text for n in NOISE_TERMS):
        return False, 0
    if any(sk in clean_text for sk in SEEKER_PHRASES):
        return False, 0

    kw = (keyword or "").lower().strip()
    kw_words = [w for w in re.split(r"\W+", kw) if len(w) > 2]

    topic_hit = (
        "presentation" in clean_text
        or "pitch deck" in clean_text
        or "deck" in clean_text
        or "slides" in clean_text
        or (kw and kw in clean_text)
        or (kw_words and all(w in clean_text for w in kw_words))
    )
    if not topic_hit:
        return False, 0

    score = 15

    for phrase in STRONG_INTENT_PHRASES:
        if phrase in clean_text:
            score += 35

    if kw and (f"looking for {kw}" in clean_text or f"looking for a {kw}" in clean_text):
        score += 30

    if any(k in clean_text for k in ["looking for", "need a", "hiring", "freelance", "agency", "someone who can", "someone to", "recommendations", "reach out"]):
        score += 20

    low_link = link.lower()
    if any(dom in low_link for dom in ["linkedin.com", "reddit.com", "x.com", "twitter.com"]):
        score += 10

    return True, score


def detect_platform(link):
    low = link.lower()
    if "linkedin.com" in low:
        return "LinkedIn"
    if "reddit.com" in low:
        return "Reddit"
    if "x.com" in low or "twitter.com" in low:
        return "X (Twitter)"
    return "Web"


def build_queries(keyword, platform):
    kw = (keyword or "presentation designer").strip() or "presentation designer"
    broad_query = f'{kw} ("looking for" OR "need a" OR hiring OR agency)'
    exact_query = f'"{kw}" ("looking for a presentation designer" OR "looking for an agency to design presentations" OR "looking for someone who can design presentation")'

    if platform == "linkedin":
        return [
            f'site:linkedin.com/posts {broad_query}',
            f'site:linkedin.com {exact_query}',
        ]
    if platform == "reddit":
        return [
            f'site:reddit.com {broad_query}',
            f'site:reddit.com {exact_query}',
        ]
    if platform == "twitter":
        return [
            f'(site:x.com OR site:twitter.com) {broad_query}',
            f'(site:x.com OR site:twitter.com) {exact_query}',
        ]
    if platform == "web":
        return [
            f'{broad_query} -site:linkedin.com -site:reddit.com -site:x.com -site:twitter.com',
            f'{exact_query} -site:linkedin.com -site:reddit.com -site:x.com -site:twitter.com',
        ]

    # "all" -> LinkedIn, Reddit, X, Web அனைத்திலும் தேடும்
    return [
        f'site:linkedin.com/posts {broad_query}',
        f'site:reddit.com {broad_query}',
        f'(site:x.com OR site:twitter.com) {broad_query}',
        exact_query,
    ]


def fetch_reddit_recent(keyword, max_age_seconds):
    items = []
    now_ts = datetime.now(timezone.utc).timestamp()
    try:
        url = "https://www.reddit.com/search.json"
        params = {
            "q": f'{keyword} ("looking for" OR "need a" OR hiring OR agency)',
            "sort": "new",
            "t": "day",
            "limit": 20,
        }
        headers = {"User-Agent": "LeadSearchForVS/1.0"}
        res = requests.get(url, params=params, headers=headers, timeout=10)
        if res.ok:
            for child in res.json().get("data", {}).get("children", []):
                d = child.get("data", {})
                created_utc = d.get("created_utc")
                if created_utc is not None and (now_ts - float(created_utc)) > max_age_seconds:
                    continue
                permalink = d.get("permalink", "")
                link = f"https://www.reddit.com{permalink}" if permalink else d.get("url", "")
                if not link:
                    continue
                ts = float(created_utc) if created_utc is not None else None
                items.append({
                    "platform": "Reddit",
                    "title": d.get("title", ""),
                    "snippet": (d.get("selftext") or d.get("title") or "")[:280],
                    "link": link,
                    "timestamp": ts,
                    "posted": format_age_label(ts, "Last 24h"),
                })
    except Exception:
        pass
    return items


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/search", methods=["POST"])
def search_leads():
    data = request.get_json(silent=True) or {}
    keyword = str(data.get("keyword", "presentation designer")).strip() or "presentation designer"
    platform = str(data.get("platform", "all")).strip().lower()
    timeframe = str(data.get("timeframe", "24h")).strip().lower()
    sort_by = str(data.get("sort_by", "newest")).strip().lower()

    tf_cfg = TIMEFRAME_CONFIG.get(timeframe, TIMEFRAME_CONFIG["24h"])
    max_age_sec = tf_cfg["seconds"]
    now_ts = datetime.now(timezone.utc).timestamp()

    queries = build_queries(keyword, platform)
    raw_items = []

    try:
        with DDGS() as ddgs:
            for q in queries:
                try:
                    results = list(ddgs.text(q, timelimit=tf_cfg["ddg"], max_results=15))
                except Exception:
                    results = []
                for item in results:
                    link = item.get("href", "")
                    raw_items.append({
                        "platform": detect_platform(link),
                        "title": item.get("title", ""),
                        "snippet": item.get("body", ""),
                        "link": link,
                        "timestamp": None,
                        "posted": f"Within {tf_cfg['label']}",
                    })

        if platform in ("all", "reddit"):
            raw_items.extend(fetch_reddit_recent(keyword, max_age_sec))

        seen_links = set()
        leads = []

        for item in raw_items:
            link = (item.get("link") or "").strip()
            if not link or link in seen_links:
                continue

            ts = item.get("timestamp")
            if ts is not None and (now_ts - ts) > max_age_sec:
                continue

            is_lead, score = evaluate_lead(item.get("title", ""), item.get("snippet", ""), keyword, link)
            if not is_lead:
                continue

            seen_links.add(link)
            leads.append({
                "id": len(leads) + 1,
                "platform": item["platform"],
                "title": item.get("title", ""),
                "snippet": item.get("snippet", ""),
                "link": link,
                "posted": item.get("posted", f"Within {tf_cfg['label']}"),
                "timestamp": ts or 0,
                "score": score,
            })

        if sort_by == "score":
            leads.sort(key=lambda x: (x["score"], x["timestamp"]), reverse=True)
        else:
            leads.sort(key=lambda x: (x["timestamp"], x["score"]), reverse=True)

        for idx, lead in enumerate(leads, start=1):
            lead["id"] = idx

        return jsonify({
            "leads": leads,
            "total": len(leads),
            "timeframe_label": tf_cfg["label"],
        })

    except Exception as e:
        return jsonify({"error": f"Search Error: {str(e)}"}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", debug=True, port=port)