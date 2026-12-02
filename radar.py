import calendar
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import quote_plus
import requests
import feedparser

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()
GAS_WEBHOOK_URL = os.environ.get(
    "GAS_WEBHOOK_URL",
    "https://script.google.com/macros/s/AKfycbwMfe27gc5-gWK9Y-w7n-fLuoGwLLujlvB3P43bMVcVmeQiW9qjZw0gmAPE5cYbs_ek/exec",
).strip()

SEEN_FILE = "seen.json"
MAX_AGE_HOURS = 24
EVENT_MEMORY_HOURS = 72
MIN_HYPE_SCORE = 8.0
MAX_ALERTS_PER_RUN = 2
VIP_SEED_VER = 2
TW_TZ = timezone(timedelta(hours=8))

DEFAULT_VIP_WATCHLIST = [
    "GTA 6", "GTA6", "三角洲行動", "Delta Force", "魔物獵人", "艾爾登法環", "黑神話",
    "復仇者聯盟", "Avengers", "威秀", "IMAX", "海報", "特典",
    "獵人", "死神", "咒術迴戰", "葬送的芙莉蓮", "YOASOBI",
    "馬斯克", "Musk", "SpaceX", "Tesla", "輝達", "Nvidia", "OpenAI",
    "POCO", "Nothing Phone", "IShowSpeed", "MrBeast",
]

LIKE_WORDS = {"讚", "推", "喜歡", "超扯", "神", "有料", "+1", "👍", "🔥", "❤️"}
DISLIKE_WORDS = {"水", "無聊", "爛", "不要", "別推", "太水", "-1", "👎", "🗑️"}

FEEDS = [
    # === 軌道二：真實熱度與台日韓全網炸鍋 ===
    ("台灣熱搜Trends", "https://trends.google.com/trending/rss?geo=TW", 8, "熱度"),
    ("美國熱搜Trends", "https://trends.google.com/trending/rss?geo=US", 8, "熱度"),
    ("日本熱搜Trends", "https://trends.google.com/trending/rss?geo=JP", 6, "熱度"),
    ("韓國熱搜Trends", "https://trends.google.com/trending/rss?geo=KR", 5, "熱度"),
    ("英國熱搜Trends", "https://trends.google.com/trending/rss?geo=GB", 5, "熱度"),
    ("台日韓社群炎上", f"https://news.google.com/rss/search?q={quote_plus('(日本 OR 韓國 OR 台灣) (炎上 OR 震驚 OR 瘋傳 OR 傻眼 OR 隨機) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "熱度"),
    ("HN科技高分榜(250+讚)", "https://hnrss.org/frontpage?points=250", 5, "熱度"),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "熱度"),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 5, "熱度"),

    # === 軌道一：華爾街商業核彈＆科技巨頭專線 ===
    ("華爾街日報-商業", "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness", 6, "首發"),
    ("華爾街日報-科技", "https://feeds.content.dowjones.io/public/rss/RSSWSJD", 6, "首發"),
    ("CNBC財經頭條", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", 6, "首發"),
    ("科技創投TechCrunch", "https://techcrunch.com/feed/", 5, "首發"),
    ("全球科技巨頭專線", f"https://news.google.com/rss/search?q={quote_plus('(馬斯克 OR Musk OR SpaceX OR Tesla OR 輝達 OR Nvidia OR OpenAI OR 蘋果) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發"),

    # === 軌道一：個人化客製專線（影城特典／手機耳機／動漫日音／神級聯名限免） ===
    ("台灣電影特典情報", f"https://news.google.com/rss/search?q={quote_plus('(電影海報 OR 影城特典 OR 威秀 OR IMAX OR 預售票 OR 復仇者聯盟 OR 劇場版) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發"),
    ("手機耳機3C重磅", f"https://news.google.com/rss/search?q={quote_plus('(POCO OR Nothing Phone OR 旗艦手機 OR 降噪耳機 OR Sony耳機 OR Soundcore) (發表 OR 台灣上市 OR 規格 OR 外洩 OR 跳水) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 5, "首發"),
    ("神作動漫與日音來台", f"https://news.google.com/rss/search?q={quote_plus('(獵人 OR 死神BLEACH OR 咒術迴戰 OR 葬送的芙莉蓮 OR 無職轉生 OR 刀劍神域 OR YOASOBI) (動畫 OR 復刊 OR 劇場版 OR 演唱會 OR 搶票) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 5, "首發"),
    ("3A限免與超狂聯名", f"https://news.google.com/rss/search?q={quote_plus('(Steam 限免 OR Epic 限免 OR 破盤史低 OR 麥當勞 聯名 OR 肯德基 聯名 OR 怪物彈珠 合作 OR 貓咪大戰爭 合作) when:2d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 5, "首發"),

    # === 軌道一：YouTube 官方必爆頻道 ===
    ("YT官方-Marvel", "https://www.youtube.com/feeds/videos.xml?channel_id=UCvC4D8onUfXzvjTOM-dBfEA", 3, "首發"),
    ("YT官方-MrBeast", "https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA", 2, "首發"),
    ("YT官方-IShowSpeed", "https://www.youtube.com/feeds/videos.xml?channel_id=UCWsDFcIhY2DBi3GB5uykGXA", 3, "首發"),

    # === 軌道一：全球遊戲、3C硬體、太空科幻與娛樂一手站 ===
    ("實況網紅Dexerto", "https://www.dexerto.com/feed/", 6, "首發"),
    ("遊戲秘辛InsiderGaming", "https://insider-gaming.com/feed/", 5, "首發"),
    ("遊戲重磅VGC", "https://www.videogameschronicle.com/feed/", 5, "首發"),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 4, "首發"),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 5, "首發"),
    ("巴哈GNN", "https://news.google.com/rss/search?q=site:gnn.gamer.com.tw+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 5, "首發"),
    ("旗艦手機GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3", 5, "首發"),
    ("科技文化TheVerge", "https://www.theverge.com/rss/index.xml", 5, "首發"),
    ("黑科技Futurism", "https://futurism.com/feed", 5, "首發"),
    ("太空探索Space", "https://www.space.com/feeds/all", 4, "首發"),
    ("NASA官方發布", "https://www.nasa.gov/news-release/feed/", 3, "首發"),
    ("巨頭八卦TMZ", "https://www.tmz.com/rss.xml", 5, "首發"),
    ("好萊塢快訊Deadline", "https://deadline.com/feed/", 5, "首發"),
    ("電影娛樂Variety", "https://variety.com/feed/", 4, "首發"),
    ("韓娛快訊Soompi", "https://www.soompi.com/feed", 4, "首發"),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 4, "首發"),
    ("音樂快訊Billboard", "https://www.billboard.com/feed/", 4, "首發"),
    ("全球特大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 3, "首發"),
]

TRIVIA_FEEDS = [
    ("泛科學PanSci", "https://pansci.asia/feed", 6, "彩蛋"),
    ("科學奇聞LiveScience", "https://www.livescience.com/feeds/all", 6, "彩蛋"),
    ("科技新知ScienceAlert", "https://www.sciencealert.com/feed", 6, "彩蛋"),
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


class ParagraphExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "header", "footer", "nav", "aside"}

    def __init__(self):
        super().__init__()
        self.skip_depth, self.in_p, self.current, self.paragraphs = 0, False, [], []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
        elif t == "p" and self.skip_depth == 0:
            self.in_p, self.current = True, []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
        elif t == "p" and self.in_p:
            text = re.sub(r"\s+", " ", "".join(self.current)).strip()
            if len(text) >= 25:
                self.paragraphs.append(text)
            self.in_p = False

    def handle_data(self, data):
        if self.in_p and self.skip_depth == 0:
            self.current.append(data)


def strip_html(raw):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))).strip()


def is_valid_image(url):
    if not url or not url.startswith("http"):
        return False
    low = url.lower()
    return not any(k in low for k in ("googleusercontent.com", "news.google.com", "gstatic.com", ".svg", "1x1", "pixel", "blank.gif"))


def find_youtube_url(text):
    for pat in (
        r"https?://(?:www\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11})",
        r"https?://youtu\.be/([A-Za-z0-9_-]{11})",
        r"https?://(?:www\.)?youtube\.com/embed/([A-Za-z0-9_-]{11})",
        r"https?://(?:www\.)?youtube\.com/shorts/([A-Za-z0-9_-]{11})",
    ):
        m = re.search(pat, text or "")
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    return ""


def extract_trends_traffic_map(raw_xml):
    tmap = {}
    for block in re.findall(r"<item>(.*?)</item>", raw_xml, flags=re.DOTALL):
        tm = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", block, flags=re.DOTALL)
        tr = re.search(r"<ht:approx_traffic>(.*?)</ht:approx_traffic>", block, flags=re.DOTALL)
        if tm and tr:
            tmap[html.unescape(tm.group(1)).strip()] = tr.group(1).strip()
    return tmap


def extract_rss_media(entry, link):
    raw_html = entry.get("summary", "") + " " + " ".join(c.get("value", "") for c in entry.get("content", []) or [])
    img = ""
    for src in (entry.get("media_content", []) or []) + (entry.get("media_thumbnail", []) or []):
        if is_valid_image(src.get("url", "")):
            img = src["url"]
            break
    if not img:
        for enc in entry.get("enclosures", []) or []:
            u = enc.get("href", "") or enc.get("url", "")
            if "image" in enc.get("type", "") and is_valid_image(u):
                img = u
                break
    if not img:
        m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
        if m and is_valid_image(m.group(1)):
            img = m.group(1)
    return {
        "rss_summary": strip_html(raw_html)[:800],
        "image_url": img,
        "youtube_url": find_youtube_url(link) or find_youtube_url(raw_html),
    }


def is_recent(entry, max_hours=MAX_AGE_HOURS):
    pt = entry.get("published_parsed") or entry.get("updated_parsed")
    return True if not pt else ((time.time() - calendar.timegm(pt)) / 3600) <= max_hours


def fetch_single_feed(cfg, seen_set, vip_list, max_hours=MAX_AGE_HOURS):
    name, url, limit, track = cfg
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return items, f"[異常] {name} -> HTTP {resp.status_code}"
        tmap = extract_trends_traffic_map(resp.text) if "trends.google.com" in url else {}
        feed = feedparser.parse(resp.content)
        if not feed.entries:
            return items, f"[無資料] {name}"
        added = 0
        for entry in feed.entries[:limit]:
            if not is_recent(entry, max_hours):
                continue
            link, title = entry.get("link", "").strip(), entry.get("title", "").strip()
            uid = f"{title}::{link}"
            if title and uid not in seen_set:
                low_t = title.lower()
                vip_hit = next((kw for kw in vip_list if kw.lower() in low_t), "")
                traffic = entry.get("ht_approx_traffic") or tmap.get(title) or ("250+讚" if "hnrss.org" in url else "")
                items.append({
                    "uid": uid, "source": name, "track_hint": track,
                    "traffic": str(traffic).strip(), "vip_hit": vip_hit,
                    "title": title, "link": link, **extract_rss_media(entry, link),
                })
                added += 1
        return items, f"[正常] {name} -> 共 {len(feed.entries)} 則，收錄 {added} 則"
    except Exception as e:
        return items, f"[連線失敗] {name}: {e}"


def fetch_feeds_parallel(feeds, seen_set, vip_list, max_hours=MAX_AGE_HOURS):
    all_items = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        for f in [ex.submit(fetch_single_feed, cfg, seen_set, vip_list, max_hours) for cfg in feeds]:
            items, log = f.result()
            print(log)
            all_items.extend(items)
    all_items.sort(key=lambda x: not bool(x["vip_hit"]))
    return all_items


def fetch_extra_coverage(query):
    if not query:
        return ""
    snippets = []
    for hl, gl, ceid in (("zh-TW", "TW", "TW:zh-Hant"), ("en-US", "US", "US:en")):
        try:
            u = f"https://news.google.com/rss/search?q={quote_plus(query)}+when:2d&hl={hl}&gl={gl}&ceid={ceid}"
            resp = requests.get(u, headers=HEADERS, timeout=8)
            if resp.status_code != 200:
                continue
            for e in feedparser.parse(resp.content).entries[:3]:
                if e.get("title"):
                    snippets.append(f"- {e['title'].strip()}：{strip_html(e.get('summary', ''))[:220]}")
            if len(snippets) >= 3:
                break
        except Exception:
            continue
    return "\n".join(snippets[:4])


def fetch_article_context(item, search_query=""):
    ctx = {"full_text": item.get("rss_summary", ""), "image_url": item.get("image_url", ""), "youtube_url": item.get("youtube_url", "")}
    url = item.get("link", "")
    if url.startswith("http") and not any(d in url for d in ("news.google.com", "trends.google.com", "youtube.com", "youtu.be")):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            if resp.status_code == 200:
                page = resp.text
                for mk in ("og:image", "twitter:image"):
                    m = re.search(rf'<meta[^>]+(?:property|name)=["\']{mk}["\'][^>]+content=["\']([^"\']+)["\']', page, re.I) or \
                        re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{mk}["\']', page, re.I)
                    if m and is_valid_image(html.unescape(m.group(1).strip())):
                        ctx["image_url"] = html.unescape(m.group(1).strip())
                        break
                if not ctx["youtube_url"]:
                    ctx["youtube_url"] = find_youtube_url(page)
                p = ParagraphExtractor()
                p.feed(page)
                body = "\n".join(p.paragraphs)[:3500]
                if len(body) > len(ctx["full_text"]):
                    ctx["full_text"] = body
        except Exception as e:
            print(f"[抓全文略過] {item['title'][:25]}: {e}")
    extra = fetch_extra_coverage(search_query)
    if extra:
        ctx["full_text"] = (ctx["full_text"] + "\n\n【其他媒體補充報導】\n" + extra).strip()
    return ctx


def load_state():
    default = {
        "seen_uids": [], "sent_events": [],
        "taste": {"likes": [], "dislikes": []},
        "vip_watchlist": list(DEFAULT_VIP_WATCHLIST),
        "vip_seed_ver": VIP_SEED_VER,
        "last_update_id": 0, "last_night_egg_date": "",
    }
    if not os.path.exists(SEEN_FILE):
        return default, True
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        default["seen_uids"] = data
        return default, False
    for k, v in default.items():
        data.setdefault(k, v)
    data["taste"].setdefault("likes", [])
    data["taste"].setdefault("dislikes", [])
    if data.get("vip_seed_ver", 0) < VIP_SEED_VER:
        existing = {x.lower() for x in data["vip_watchlist"]}
        for kw in DEFAULT_VIP_WATCHLIST:
            if kw.lower() not in existing:
                data["vip_watchlist"].append(kw)
                existing.add(kw.lower())
        data["vip_seed_ver"] = VIP_SEED_VER
    return data, False


def save_state(state):
    cutoff = time.time() - EVENT_MEMORY_HOURS * 3600
    state["seen_uids"] = state["seen_uids"][-4500:]
    state["sent_events"] = [e for e in state["sent_events"] if e.get("ts", 0) >= cutoff][-80:]
    state["taste"]["likes"] = state["taste"]["likes"][-25:]
    state["taste"]["dislikes"] = state["taste"]["dislikes"][-25:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def sync_from_gas(state):
    if not GAS_WEBHOOK_URL:
        return
    try:
        r = requests.post(
            GAS_WEBHOOK_URL,
            json={"action": "pull_state", "secret": TELEGRAM_TOKEN[:16]},
            timeout=15,
        )
        if r.status_code != 200:
            print(f"[GAS 同步略過] HTTP {r.status_code}")
            return
        g = r.json()
        if isinstance(g.get("vip_watchlist"), list) and g["vip_watchlist"]:
            state["vip_watchlist"] = g["vip_watchlist"]
        for k in ("likes", "dislikes"):
            for item in g.get(k) or []:
                if item not in state["taste"][k]:
                    state["taste"][k].append(item)
        print(f"[GAS 同步成功] VIP {len(state['vip_watchlist'])} 組 / 偏好 {len(state['taste']['likes'])}+{len(state['taste']['dislikes'])}")
    except Exception as e:
        print(f"[GAS 同步略過] {e}")


def push_event_to_gas(event_obj):
    if not GAS_WEBHOOK_URL:
        return
    try:
        requests.post(
            GAS_WEBHOOK_URL,
            json={"action": "push_event", "secret": TELEGRAM_TOKEN[:16], "event": event_obj},
            timeout=15,
        )
    except Exception as e:
        print(f"[GAS 回寫事件略過] {e}")


def call_gemini(prompt, expect_json=True):
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    if expect_json:
        payload["generationConfig"] = {"responseMimeType": "application/json"}
    base_url = "https://generativelanguage.googleapis.com/v1beta/models"
    models = [
        ("gemini-3.8-flash", 45),
        ("gemini-3.7-flash", 45),
        ("gemini-3.5-flash", 45),
        ("gemini-3.5-flash-lite", 60),
        ("gemini-3-flash", 60),
    ]

    def extract(rj):
        parts = rj["candidates"][0]["content"]["parts"]
        texts = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
        raw = (texts[-1] if texts else parts[-1].get("text", "")).strip()
        if expect_json:
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            return json.loads(raw)
        return raw

    last_err = ""
    for model, wait_sec in models:
        try:
            r = requests.post(f"{base_url}/{model}:generateContent?key={GEMINI_API_KEY}", json=payload, timeout=wait_sec)
            if r.status_code == 200:
                print(f"[AI 連線成功] {model}")
                return extract(r.json())
            last_err = f"{model} -> HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            last_err = f"{model} -> 逾時/異常: {e}"
        print(f"[嘗試失敗] {last_err}")

    try:
        lr = requests.get(f"{base_url}?key={GEMINI_API_KEY}", timeout=20)
        if lr.status_code == 200:
            tried = {m for m, _ in models}
            cands = [
                m.get("name", "").replace("models/", "")
                for m in lr.json().get("models", [])
                if "flash" in m.get("name", "").lower() and "generateContent" in m.get("supportedGenerationMethods", [])
            ]
            cands.sort(key=lambda n: not n.startswith("gemini-3"))
            for name in cands:
                if name not in tried:
                    r = requests.post(f"{base_url}/{name}:generateContent?key={GEMINI_API_KEY}", json=payload, timeout=60)
                    if r.status_code == 200:
                        print(f"[AI 自動匹配成功] {name}")
                        return extract(r.json())
    except Exception as e:
        last_err = f"自動匹配失敗: {e}"
    raise RuntimeError(f"Gemini API 連線失敗：{last_err}")


def send_tg(method, payload):
    return requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}", json=payload, timeout=20)


def reply_tg(text, reply_to_id=None):
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text[:3900], "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_to_id:
        payload["reply_to_message_id"] = reply_to_id
    send_tg("sendMessage", payload)


def answer_followup(question, context_text):
    prompt = f"""你是極簡硬核的私人情報與知識分析員。
【絕對禁令】：嚴禁打招呼、自稱（如老高、顧問、AI）、收播道別或農場浮誇詞。第一句直接切入問題核心。
【輸出要求】：繁體中文（台灣用語），320～500字，邏輯嚴謹、資訊密度高。遇到專有名詞或底層機制用精準大白話講透；最後一段務必給出「實際可執行的建議或提前準備方向」。不要使用 Markdown 星號或井字號。

【原本的新聞／卡片脈絡】：
{context_text or "（用戶直接發問，未指定特定新聞）"}

【用戶提問】：
{question}
"""
    return call_gemini(prompt, expect_json=False)


def process_telegram_interactions(state):
    if GAS_WEBHOOK_URL:
        sync_from_gas(state)
        return
    try:
        resp = send_tg("getUpdates", {"offset": state.get("last_update_id", 0) + 1, "timeout": 1, "allowed_updates": ["message"]})
        if resp.status_code != 200:
            return
        updates = resp.json().get("result", [])
    except Exception as e:
        print(f"[讀取訊息略過] {e}")
        return

    for upd in updates:
        state["last_update_id"] = max(state.get("last_update_id", 0), upd.get("update_id", 0))
        msg = upd.get("message") or {}
        if str(msg.get("chat", {}).get("id", "")) != TELEGRAM_CHAT_ID:
            continue
        text, msg_id = (msg.get("text") or "").strip(), msg.get("message_id")
        if not text:
            continue

        if text == "/vip":
            vips = "、".join(state["vip_watchlist"]) or "（目前空白）"
            reply_tg(f"👑 <b>目前 VIP 哨兵（{len(state['vip_watchlist'])} 組）：</b>\n{html.escape(vips)}\n\n新增：<code>/vip +關鍵字</code>｜移除：<code>/vip -關鍵字</code>", msg_id)
            continue
        if text.startswith("/vip +") or text.startswith("追蹤 "):
            kw = text.split("+", 1)[1].strip() if text.startswith("/vip +") else text[3:].strip()
            if kw and kw.lower() not in {x.lower() for x in state["vip_watchlist"]}:
                state["vip_watchlist"].append(kw)
                reply_tg(f"👑 已加入 VIP：<b>{html.escape(kw)}</b>", msg_id)
            continue
        if text.startswith("/vip -") or text.startswith("取消追蹤 "):
            kw = text.split("-", 1)[1].strip() if text.startswith("/vip -") else text[5:].strip()
            state["vip_watchlist"] = [x for x in state["vip_watchlist"] if x.lower() != kw.lower()]
            reply_tg(f"🗑️ 已移除 VIP：<b>{html.escape(kw)}</b>", msg_id)
            continue
        if text == "/taste":
            likes = "\n".join(f"👍 {x}" for x in state["taste"]["likes"][-10:]) or "（尚無）"
            dislikes = "\n".join(f"👎 {x}" for x in state["taste"]["dislikes"][-10:]) or "（尚無）"
            reply_tg(f"🧠 <b>口味紀錄：</b>\n\n<b>高分偏好：</b>\n{html.escape(likes)}\n\n<b>降分排除：</b>\n{html.escape(dislikes)}", msg_id)
            continue

        rep = msg.get("reply_to_message")
        if rep:
            rep_id = rep.get("message_id")
            matched = next((e for e in reversed(state["sent_events"]) if rep_id in e.get("msg_ids", [])), None)
            title_tag = f"[{matched['category']}] {matched['headline']}" if matched else (rep.get("text") or rep.get("caption") or "")[:40]
            if text in LIKE_WORDS:
                if title_tag not in state["taste"]["likes"]:
                    state["taste"]["likes"].append(title_tag)
                reply_tg(f"👍 已調高同類權重：<b>{html.escape(title_tag)}</b>", msg_id)
                continue
            if text in DISLIKE_WORDS:
                if title_tag not in state["taste"]["dislikes"]:
                    state["taste"]["dislikes"].append(title_tag)
                reply_tg(f"🗑️ 已調低同類權重：<b>{html.escape(title_tag)}</b>", msg_id)
                continue
            ctx_text = f"{title_tag}\n{matched.get('context', '')}" if matched else (rep.get("text") or rep.get("caption") or "")
            reply_tg(html.escape(answer_followup(text, ctx_text)), msg_id)
            continue

        if not text.startswith("/"):
            reply_tg(html.escape(answer_followup(text, "")), msg_id)


def stage1_dual_track_hunt(items, state):
    lines = []
    for i, it in enumerate(items):
        tags = [it["source"]]
        if it.get("vip_hit"):
            tags.append(f"👑VIP命中:{it['vip_hit']}")
        if it.get("traffic"):
            tags.append(f"熱度:{it['traffic']}")
        lines.append(f"{i}. [{' | '.join(tags)}] {it['title']}")
    history = "\n".join(f"- [{e.get('category', '')}] {e.get('headline', '')}" for e in state["sent_events"][-50:]) or "（無）"
    likes = "\n".join(f"- {x}" for x in state["taste"]["likes"][-15:]) or "（尚無）"
    dislikes = "\n".join(f"- {x}" for x in state["taste"]["dislikes"][-15:]) or "（尚無）"

    prompt = f"""你是「雙軌制全網重磅情報獵人」，替台灣關注科技、遊戲、影視與國際大事的用戶篩選高訊噪比事件（達 8.0～10 分才放行，若全都很平淡回傳 []）。

【用戶調教的真實口味（最高優先權）】：
- 高分偏好（同類加分）：
{likes}
- 降分排除（同類降分）：
{dislikes}

【👑 VIP 哨兵規則】：凡標記「👑VIP命中」的新聞，只要有實質新進展、重磅併購/爆料、預告、開賣、搶票或合作（非純水文或小修Bug），優先給 8.5 分以上放行。

【8.0～10 分必搶白名單】：
1. **矽谷巨頭與商業變局**：馬斯克/SpaceX/Tesla/輝達/OpenAI/Anthropic/蘋果的重大併購、產品發表、AI 實質突破、監管衝突、黑科技或 NASA 太空任務。
2. **遊戲與實況重磅**：GTA6、三角洲行動、魔物獵人、艾爾登法環、黑神話等大作外洩或正式消息；Steam/Epic **3A 限免或史低價**；頂流實況主（IShowSpeed、MrBeast 等）重大事件。
3. **影視動漫與搶票情報**：復仇者聯盟/漫威/大片續集預告、台灣影城限量海報/IMAX 特典開搶；《獵人/死神/咒術/芙莉蓮/無職/刀劍》等重大進度；YOASOBI 等日系頂流來台開唱；麥當勞/肯德基/熱門手遊的大型聯名或限量周邊。
4. **高 CP 手機與耳機**：POCO、Nothing Phone、旗艦手機、Sony/Soundcore 等重磅降噪或發燒耳機的正式發表、規格確認或台灣跳水價。
5. **台日韓高影響事件＆熱度暴衝**：台日韓重大社會／科技事件；Google 熱搜暴衝（台 20,000+／美日韓 100,000+）、跨站共振、HN 高分熱議。

【過濾黑名單（給 7.5 分以下）】：遊戲小修 Bug 更新、普通折價券、無依據中階機謠言、藝人日常花邊、例行財報與小幅股價波動、球賽比分、無共鳴歐美地方小案。

【已推播近期事件（嚴禁重複，除非出現重大反轉或新進展）】：
{history}

回傳嚴格 JSON 陣列（單次最多 {MAX_ALERTS_PER_RUN} 筆；未達 8.0 分回傳 []）：
[{{"index": 編號整數, "score": 8.5, "track": "首發"或"炸鍋", "category": "2~4字分類", "reason": "一句話核心重點", "search_query": "3~5字核心關鍵字"}}]

【候選清單】：
{chr(10).join(lines)}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, list) else []


def stage2_storyteller(item, ctx, pick, is_trivia=False):
    src_text = ctx["full_text"] or "（無詳細全文，請僅依標題與確鑿公開背景解析，絕不編造細節或誇大規格）"
    mode_desc = "深夜硬核科學／技術冷知識拆解" if is_trivia else f"「{pick.get('track', '首發')}軌」硬核情報簡報"
    vip_note = f"（👑 VIP 哨兵命中：{item['vip_hit']}，請明確點出跟該追蹤對象的關聯與最新進度）" if item.get("vip_hit") else ""

    prompt = f"""你是極簡硬核的科技與國際情報分析員，使用繁體中文（台灣用語）。
第一句直接切入事件核心，語氣冷靜、客觀、邏輯嚴謹、資訊密度高。

素材資訊（{mode_desc} {vip_note}）：
- 標題：{item['title']}
- 來源：{item['source']}
- 亮點：{pick.get('reason', '')}
- 多方內文：
{src_text}

【絕對禁令】：
1. 嚴禁農場與情緒字眼：如「太扯、誇張、放大絕、地表最強、震撼、神作、史詩級、全知全能、賈維斯、瘋了」。
2. 嚴禁說書人口癖、打招呼與收尾：如「想像一下、各位、千萬別覺得、科幻電影成真、全面上線啦、掰掰」。
3. 嚴禁腦補或誇大原文沒寫的功能（例如把需手動授權的功能寫成「偷偷連動」，把需定期回連手機的功能吹成「完全不用帶手機」）。
4. 嚴守事實，絕不杜撰假數字、假價格或假規格；原文沒提到的細節就不要亂補。
5. 嚴禁使用 Markdown 星號（*）或井字號（#）。

【寫作結構（總計 260～380 字，分成 3 段，段落間空一行）】：
📌 第一段（核心事實與規格）：講清誰發布／發生了什麼、適用對象（免費／付費／地區／時間）、核心功能或關鍵數據，以及產業脈絡（如是否搶先競爭對手）。
⚠️ 第二段（硬限制、門檻與底層機制）：優先抓出原文提到的系統門檻、硬體需求、使用限制、唯讀／權限前提或潛在坑點；若原文未提限制，則冷靜拆解背後的技術瓶頸、商業動機或競爭現況。遇到專有名詞用一句大白話或精準生活類比講透，絕不無腦吹捧。
🎯 第三段（實戰判斷／行動建議）：一句話講清對台灣一般用戶或關注者的實質影響，並給出明確動作（例如：該更新什麼、先檢查哪項權限、搶票／領取截止點、繼續觀望或避雷）。

嚴格回傳 JSON 物件：
{{"category": "{pick.get('category', '硬核簡報')}", "headline": "26字以內事實型標題（主體＋關鍵動作＋重點，禁用驚嘆號與農場詞）", "story": "完整三段內文（用 \\n\\n 分段，禁用 Markdown 符號）", "youtube_query": "最適合搜 YouTube 官方影片或深度解析的關鍵字"}}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, dict) else {}


def send_story_to_telegram(story_data, item, ctx, badge):
    cat_raw = str(story_data.get("category", "重磅快訊")).strip()
    head_raw = str(story_data.get("headline", item["title"])).strip()
    story_raw = str(story_data.get("story", "")).strip()
    yt_q = str(story_data.get("youtube_query", head_raw)).strip()

    yt_url = ctx["youtube_url"] or f"https://www.youtube.com/results?search_query={quote_plus(yt_q)}"
    yt_label = "🎬 直接看現場影片" if ctx["youtube_url"] else "🎬 搜 YouTube 相關影片"
    btns = [{"text": yt_label, "url": yt_url}]
    if item["link"].startswith("http") and item["link"] != yt_url:
        btns.append({"text": "🔗 查看原文", "url": item["link"]})
    markup = {"inline_keyboard": [btns]}

    full_text = f"<b>[{badge}・{html.escape(cat_raw)}] {html.escape(head_raw)}</b>\n\n{html.escape(story_raw)}"
    img, msg_ids = ctx["image_url"], []

    if img:
        if len(full_text) <= 950:
            r = send_tg("sendPhoto", {"chat_id": TELEGRAM_CHAT_ID, "photo": img, "caption": full_text, "parse_mode": "HTML", "reply_markup": markup})
            if r.status_code == 200:
                msg_ids.append(r.json()["result"]["message_id"])
                return cat_raw, head_raw, story_raw, msg_ids
        else:
            pr = send_tg("sendPhoto", {"chat_id": TELEGRAM_CHAT_ID, "photo": img, "caption": f"<b>[{badge}・{html.escape(cat_raw)}] {html.escape(head_raw)}</b>\n👇 完整拆解見下方", "parse_mode": "HTML"})
            if pr.status_code == 200:
                msg_ids.append(pr.json()["result"]["message_id"])
                mr = send_tg("sendMessage", {"chat_id": TELEGRAM_CHAT_ID, "text": html.escape(story_raw), "parse_mode": "HTML", "disable_web_page_preview": True, "reply_markup": markup})
                mr.raise_for_status()
                msg_ids.append(mr.json()["result"]["message_id"])
                return cat_raw, head_raw, story_raw, msg_ids

    mr = send_tg("sendMessage", {"chat_id": TELEGRAM_CHAT_ID, "text": full_text, "parse_mode": "HTML", "disable_web_page_preview": not bool(ctx["youtube_url"]), "reply_markup": markup})
    mr.raise_for_status()
    msg_ids.append(mr.json()["result"]["message_id"])
    return cat_raw, head_raw, story_raw, msg_ids


def run_late_night_egg(state, seen_set):
    tw_now = datetime.now(TW_TZ)
    today_str = tw_now.strftime("%Y-%m-%d")
    if not ((tw_now.hour == 22 and tw_now.minute >= 15) or tw_now.hour == 23):
        return
    if state.get("last_night_egg_date") == today_str:
        return

    today_events = [e for e in state["sent_events"] if e.get("date_tw") == today_str]
    if len(today_events) >= 2:
        bullets = "\n".join(f"• <b>[{html.escape(e['category'])}]</b> {html.escape(e['headline'])}" for e in today_events[-8:])
        reply_tg(f"🌙 <b>今日情報簡報彙整（{today_str}）</b>\n\n{bullets}\n\n💬 回覆任一卡片可直接追問細節，或回「讚／水」調整權重。")
        state["last_night_egg_date"] = today_str
        print("[深夜回顧] 已發送今日彙整。")
        return

    print("[深夜彩蛋] 今日偏安靜，啟動硬核科學／技術知性選題...")
    trivia_items = fetch_feeds_parallel(TRIVIA_FEEDS, seen_set, [], max_hours=72)
    if not trivia_items:
        return
    listing = "\n".join(f"{i}. [{it['source']}] {it['title']}" for i, it in enumerate(trivia_items[:20]))
    pick = call_gemini(
        f"從以下科學／技術文章中，挑出最具反直覺機制、實質研究突破或硬核知識價值的 1 篇（避開無營養標題黨），回傳JSON物件：{{\"index\":整數,\"category\":\"硬核新知\",\"reason\":\"核心機制或突破點\"}}\n\n{listing}",
        expect_json=True,
    )
    if not isinstance(pick, dict):
        return
    idx = int(pick.get("index", -1))
    if not (0 <= idx < len(trivia_items)):
        return
    item = trivia_items[idx]
    ctx = fetch_article_context(item)
    story = stage2_storyteller(item, ctx, pick, is_trivia=True)
    if story.get("story"):
        cat, head, body, mids = send_story_to_telegram(story, item, ctx, "🌙 深夜新知")
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "summary": body[:120], "context": (body + "\n" + ctx["full_text"][:500])[:900], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        push_event_to_gas(ev)
        state["seen_uids"].append(item["uid"])
        state["last_night_egg_date"] = today_str
        print(f"[深夜新知] 已推播：{head}")


def main():
    state, is_first_run = load_state()
    process_telegram_interactions(state)

    seen_set = set(state["seen_uids"])
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    new_items = fetch_feeds_parallel(FEEDS, seen_set, state["vip_watchlist"])

    sent_count = 0
    if new_items:
        batch = new_items[:260]
        picks = stage1_dual_track_hunt(batch, state)
        print(f"[雙軌海選結果] {json.dumps(picks, ensure_ascii=False)}")
        used = set()
        for pick in picks:
            if sent_count >= MAX_ALERTS_PER_RUN:
                break
            try:
                idx, score = int(pick.get("index", -1)), float(pick.get("score", 0))
            except (TypeError, ValueError):
                continue
            if score < MIN_HYPE_SCORE or not (0 <= idx < len(batch)) or idx in used:
                continue
            used.add(idx)
            item = batch[idx]
            ctx = fetch_article_context(item, str(pick.get("search_query", "")).strip())
            story = stage2_storyteller(item, ctx, pick)
            if not story.get("story"):
                continue
            badge = "👑 VIP 哨兵" if item.get("vip_hit") else ("⚡ 搶先情報" if pick.get("track") == "首發" else "🔥 全網炸鍋")
            cat, head, body, mids = send_story_to_telegram(story, item, ctx, badge)
            ev = {
                "ts": int(time.time()), "date_tw": today_str, "category": cat,
                "headline": head, "summary": body[:120], "context": (body + "\n" + ctx["full_text"][:500])[:900], "msg_ids": mids,
            }
            state["sent_events"].append(ev)
            push_event_to_gas(ev)
            sent_count += 1
            print(f"[已推播-{badge}] ({score}分) {head}")

        for item in new_items:
            state["seen_uids"].append(item["uid"])

    if is_first_run and sent_count == 0:
        reply_tg("✅ 39 站硬核情報雷達已啟動。支援回覆「讚／水」調教權重、回覆卡片追問，以及 <code>/vip</code> 管理。")

    run_late_night_egg(state, set(state["seen_uids"]))
    save_state(state)
    print(f"本次掃描 {len(new_items)} 則新訊，推播 {sent_count} 則簡報。")


if __name__ == "__main__":
    main()
