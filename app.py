from datetime import datetime, timezone
import os
import re
from urllib.parse import urlparse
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

# Client / Company buying & hiring phrases
CLIENT_INTENT_PHRASES = [
    "we are looking for a presentation designer",
    "we are looking for presentation designer",
    "we are looking for a presentation design agency",
    "we're looking for a presentation designer",
    "we're looking for a presentation design agency",
    "i am looking for a presentation designer",
    "i'm looking for a presentation designer",
    "i am looking for a presentation design agency",
    "i'm looking for a presentation design agency",
    "looking for a presentation designer",
    "looking for presentation designer",
    "looking for a presentation design agency",
    "looking for presentation design agency",
    "looking for freelance presentation designer",
    "looking for a freelance presentation designer",
    "looking for freelance presentation designers",
    "looking for an agency to design presentations",
    "looking for someone who can design presentation",
    "looking for someone to design a presentation",
    "looking for a pitch deck designer",
    "looking for a pitch deck design agency",
    "need a presentation designer",
    "need a presentation design agency",
    "need a freelance presentation designer",
    "hiring a presentation designer",
    "hiring presentation designer",
    "hiring freelance presentation designer",
    "seeking a presentation designer",
    "seeking a presentation design agency",
    "anyone know a good presentation designer",
    "recommendations for a presentation designer",
    "recommendations for a presentation design agency",
]

# Software help pages, blogs, templates, courses block list
BLOCKED_DOMAINS = [
    "support.microsoft.com",
    "learn.microsoft.com",
    "microsoft.com",
    "canva.com",
    "slidesgo.com",
    "slidebean.com",
    "slidemodel.com",
    "envato.com",
    "coursera.org",
    "udemy.com",
    "youtube.com",
    "wikipedia.org",
    "merriam-webster.com",
    "dictionary.com",
    "indeed.com",
    "glassdoor.com",
    "naukri.com",
]

NOISE_TERMS = [
    "dictionary", "thesaurus", "definition of", "meaning of", "grammar",
    "synonyms", "antonyms", "course syllabus", "free powerpoint templates",
    "how to design a presentation", "powerpoint tips", "design ideas in powerpoint",
    "download template", "tutorial", "step-by-step guide",
]

SEEKER_PHRASES = [
    "i am a presentation designer",
    "i'm a presentation designer",
    "i am a freelance presentation designer",
    "i'm a freelance presentation designer",
    "open to work",
    "available for freelance",
    "check out my portfolio",
    "hire me",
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


def detect_platform(link):
    low = link.lower()
    if "linkedin.com" in low:
        return "LinkedIn"
    if "reddit.com" in low:
        return "Reddit"
    if "x.com" in low or "twitter.com" in low:
        return "X (Twitter)"
    return "Web"


def matches_selected_platform(link, selected_platform):
    """Dropdown-la select panna platform-oda domain-ah strict-ah verify pannum."""
    detected = detect_platform(link)
    if selected_platform == "linkedin":
        return detected == "LinkedIn"
    if selected_platform == "reddit":
        return detected == "Reddit"
    if selected_platform == "twitter":
        return detected == "X (Twitter)"
    if selected_platform == "web":
        return detected == "Web"
    return True


def is_blocked_domain(link):
    try:
        host = urlparse(link).netloc.lower()
        return any(bd in host for bd in BLOCKED_DOMAINS)
    except Exception:
        return False


def evaluate_lead(title, snippet, keyword, link):
    """
    Software help docs / templates / job seekers ellam thalli,
    unmai client / company hiring requests mattum pass pannum.
    """
    if is_blocked_domain(link):
        return False, 0

    text = f"{title} {snippet}".lower()
    clean_text = re.sub(r"\s+", " ", text)

    if any(n in clean_text for n in NOISE_TERMS):
        return False, 0
    if any(sk in clean_text for sk in SEEKER_PHRASES):
        return False, 0

    kw = (keyword or "").lower().strip()
    has_presentation_context = any(
        w in clean_text for w in ["presentation", "pitch deck", "powerpoint", "keynote", "slides", "deck"]
    ) or (kw and kw in clean_text)

    if not has_presentation_context:
        return False, 0

    score = 0
    strong_hit = False

    for phrase in CLIENT_INTENT_PHRASES:
        if phrase in clean_text:
            score += 40
            strong_hit = True

    if kw:
        custom_patterns = [
            f"looking for {kw}",
            f"looking for a {kw}",
            f"looking for freelance {kw}",
            f"looking for a freelance {kw}",
            f"we are looking for {kw}",
            f"we are looking for a {kw}",
            f"need a {kw}",
            f"hiring a {kw}",
            f"hiring {kw}",
        ]
        if any(cp in clean_text for cp in custom_patterns):
            score += 35
            strong_hit = True

    # Client-style intent structure check: ("looking for" / "need" / "hiring" / "seeking") + ("designer" / "agency" / "freelance")
    has_request_verb = any(
        v in clean_text for v in ["looking for", "we need", "i need", "need a", "hiring", "seeking", "anyone know", "recommendations for"]
    )
    has_service_target = any(
        t in clean_text for t in ["designer", "designers", "design agency", "agency", "freelance", "freelancer", "someone who can", "someone to design"]
    )

    if has_request_verb and has_service_target:
        score += 25
        strong_hit = True

    if not strong_hit:
        return False, 0

    low_link = link.lower()
    if "linkedin.com" in low_link:
        score += 15
    elif "reddit.com" in low_link or "x.com" in low_link or "twitter.com" in low_link:
        score += 10

    return True, score


def build_queries(keyword, platform):
    kw = (keyword or "presentation designer").strip() or "presentation designer"

    client_phrases_q = (
        '("looking for a presentation designer" OR '
        '"looking for a presentation design agency" OR '
        '"freelance presentation designer" OR '
        '"freelance presentation designers" OR '
        '"need a presentation designer" OR '
        '"hiring a presentation designer" OR '
        '"pitch deck designer")'
    )

    if kw.lower() not in ("presentation designer", "presentation"):
        client_phrases_q = (
            f'("looking for {kw}" OR "looking for a {kw}" OR "freelance {kw}" OR "need a {kw}" OR "hiring {kw}" OR {client_phrases_q})'
        )

    exclude_sites = "-site:microsoft.com -site:canva.com -site:slidesgo.com -site:coursera.org -site:udemy.com -dictionary"

    if platform == "linkedin":
        return [
            f'site:linkedin.com/posts {client_phrases_q}',
            f'site:linkedin.com/feed/update {client_phrases_q}',
            f'site:linkedin.com "looking for" "{kw}"',
        ]
    if platform == "reddit":
        return [
            f'site:reddit.com {client_phrases_q}',
            f'site:reddit.com "looking for" "{kw}"',
        ]
    if platform == "twitter":
        return [
            f'(site:x.com OR site:twitter.com) {client_phrases_q}',
            f'(site:x.com OR site:twitter.com) "looking for" "{kw}"',
        ]
    if platform == "web":
        return [
            f'{client_phrases_q} -site:linkedin.com -site:reddit.com -site:x.com -site:twitter.com {exclude_sites}',
        ]

    # "all" -> LinkedIn, Reddit, X, and clean Web
    return [
        f'site:linkedin.com/posts {client_phrases_q}',
        f'site:reddit.com {client_phrases_q}',
        f'(site:x.com OR site:twitter.com) {client_phrases_q}',
        f'{client_phrases_q} {exclude_sites}',
    ]


def fetch_reddit_recent(keyword, max_age_seconds):
    items = []
    now_ts = datetime.now(timezone.utc).timestamp()
    try:
        url = "https://www.reddit.com/search.json"
        params = {
            "q": f'"{keyword}" ("looking for" OR "need a" OR hiring OR agency OR freelance)',
            "sort": "new",
            "t": "day",
            "limit": 25,
        }
        headers = {"User-Agent": "LeadSearchForVS/2.0"}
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
                    "snippet": (d.get("selftext") or d.get("title") or "")[:300],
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
                    results = list(ddgs.text(q, timelimit=tf_cfg["ddg"], max_results=20))
                except Exception:
                    results = []
                for item in results:
                    link = (item.get("href") or "").strip()
                    if not link:
                        continue
                    # Strict platform check BEFORE further processing
                    if not matches_selected_platform(link, platform):
                        continue
                    raw_items.append({
                        "platform": detect_platform(link),
                        "title": item.get("title", ""),
                        "snippet": item.get("body", ""),
                        "link": link,
                        "timestamp": None,
                        "posted": f"Within {tf_cfg['label']}",
                    })

        if platform in ("all", "reddit"):
            for r_item in fetch_reddit_recent(keyword, max_age_sec):
                if matches_selected_platform(r_item["link"], platform):
                    raw_items.append(r_item)

        seen_links = set()
        leads = []

        for item in raw_items:
            link = (item.get("link") or "").strip()
            if not link or link in seen_links:
                continue

            if not matches_selected_platform(link, platform):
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
