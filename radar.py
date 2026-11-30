import calendar
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import quote_plus
import requests
import feedparser

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

SEEN_FILE = "seen.json"
MAX_AGE_HOURS = 24
EVENT_MEMORY_HOURS = 72
MIN_HYPE_SCORE = 9.0
MAX_ALERTS_PER_RUN = 2

# 格式：(來源名稱, 網址, 每次最多抓幾則, 軌道類型: "熱度" / "首發")
FEEDS = [
    # === 軌道二主力：真實熱度與全網炸鍋網 ===
    ("台灣熱搜Trends", "https://trends.google.com/trending/rss?geo=TW", 8, "熱度"),
    ("美國熱搜Trends", "https://trends.google.com/trending/rss?geo=US", 8, "熱度"),
    ("日本熱搜Trends", "https://trends.google.com/trending/rss?geo=JP", 6, "熱度"),
    ("韓國熱搜Trends", "https://trends.google.com/trending/rss?geo=KR", 5, "熱度"),
    ("英國熱搜Trends", "https://trends.google.com/trending/rss?geo=GB", 5, "熱度"),
    ("HN科技高分榜(250+讚)", "https://hnrss.org/frontpage?points=250", 5, "熱度"),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "熱度"),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 5, "熱度"),

    # === 軌道一主力：YouTube 官方必爆頻道（直接附片） ===
    ("YT官方-Marvel", "https://www.youtube.com/feeds/videos.xml?channel_id=UCvC4D8onUfXzvjTOM-dBfEA", 3, "首發"),
    ("YT官方-MrBeast", "https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA", 2, "首發"),
    ("YT官方-IShowSpeed", "https://www.youtube.com/feeds/videos.xml?channel_id=UCWsDFcIhY2DBi3GB5uykGXA", 3, "首發"),

    # === 軌道一主力：遊戲外洩、實況大瓜、旗艦3C、黑科技與影視猛料 ===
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

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}


class ParagraphExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "header", "footer", "nav", "aside"}

    def __init__(self):
        super().__init__()
        self.skip_depth = 0
        self.in_p = False
        self.current = []
        self.paragraphs = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
        elif t == "p" and self.skip_depth == 0:
            self.in_p = True
            self.current = []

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
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def is_valid_image(url):
    if not url or not url.startswith("http"):
        return False
    lower = url.lower()
    bad_keywords = [
        "googleusercontent.com",
        "news.google.com",
        "gstatic.com",
        ".svg",
        "1x1",
        "pixel",
        "blank.gif",
    ]
    return not any(k in lower for k in bad_keywords)


def find_youtube_url(text):
    if not text:
        return ""
    patterns = [
        r"https?://(?:www\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11})",
        r"https?://youtu\.be/([A-Za-z0-9_-]{11})",
        r"https?://(?:www\.)?youtube\.com/embed/([A-Za-z0-9_-]{11})",
        r"https?://(?:www\.)?youtube\.com/shorts/([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    return ""


def extract_trends_traffic_map(raw_xml):
    traffic_map = {}
    for block in re.findall(r"<item>(.*?)</item>", raw_xml, flags=re.DOTALL):
        t_m = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", block, flags=re.DOTALL)
        tr_m = re.search(r"<ht:approx_traffic>(.*?)</ht:approx_traffic>", block, flags=re.DOTALL)
        if t_m and tr_m:
            traffic_map[html.unescape(t_m.group(1)).strip()] = tr_m.group(1).strip()
    return traffic_map


def extract_rss_media(entry, link):
    raw_html = entry.get("summary", "")
    if entry.get("content"):
        raw_html += " " + " ".join(c.get("value", "") for c in entry.get("content", []))

    image_url = ""
    for media in entry.get("media_content", []) or []:
        u = media.get("url", "")
        if is_valid_image(u):
            image_url = u
            break
    if not image_url:
        for thumb in entry.get("media_thumbnail", []) or []:
            u = thumb.get("url", "")
            if is_valid_image(u):
                image_url = u
                break
    if not image_url:
        for enc in entry.get("enclosures", []) or []:
            u = enc.get("href", "") or enc.get("url", "")
            if "image" in enc.get("type", "") and is_valid_image(u):
                image_url = u
                break
    if not image_url:
        m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
        if m and is_valid_image(m.group(1)):
            image_url = m.group(1)

    yt_url = find_youtube_url(link) or find_youtube_url(raw_html)
    return {
        "rss_summary": strip_html(raw_html)[:800],
        "image_url": image_url,
        "youtube_url": yt_url,
    }


def is_recent(entry):
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_time:
        return True
    entry_ts = calendar.timegm(parsed_time)
    return ((time.time() - entry_ts) / 3600) <= MAX_AGE_HOURS


def fetch_single_feed(feed_cfg, seen_set):
    source_name, url, limit, default_track = feed_cfg
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return items, f"[異常] {source_name} -> HTTP {resp.status_code}"

        traffic_map = extract_trends_traffic_map(resp.text) if "trends.google.com" in url else {}
        feed = feedparser.parse(resp.content)
        total = len(feed.entries)
        if total == 0:
            return items, f"[無資料] {source_name}"

        added = 0
        for entry in feed.entries[:limit]:
            if not is_recent(entry):
                continue
            link = entry.get("link", "").strip()
            title = entry.get("title", "").strip()
            uid = f"{title}::{link}"
            if title and uid not in seen_set:
                media = extract_rss_media(entry, link)
                traffic = (
                    entry.get("ht_approx_traffic")
                    or traffic_map.get(title)
                    or ("250+讚" if "hnrss.org" in url else "")
                )
                items.append({
                    "uid": uid,
                    "source": source_name,
                    "track_hint": default_track,
                    "traffic": str(traffic).strip(),
                    "title": title,
                    "link": link,
                    **media,
                })
                added += 1
        return items, f"[正常] {source_name} -> 共 {total} 則，收錄 {added} 則"
    except Exception as e:
        return items, f"[連線失敗] {source_name}: {e}"


def fetch_all_new_items(seen_set):
    all_items = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(fetch_single_feed, cfg, seen_set) for cfg in FEEDS]
        for f in futures:
            items, log_line = f.result()
            print(log_line)
            all_items.extend(items)
    return all_items


def fetch_extra_coverage(query):
    if not query:
        return ""
    snippets = []
    urls = [
        f"https://news.google.com/rss/search?q={quote_plus(query)}+when:2d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        f"https://news.google.com/rss/search?q={quote_plus(query)}+when:2d&hl=en-US&gl=US&ceid=US:en",
    ]
    for u in urls:
        try:
            resp = requests.get(u, headers=HEADERS, timeout=8)
            if resp.status_code != 200:
                continue
            feed = feedparser.parse(resp.content)
            for entry in feed.entries[:3]:
                title = entry.get("title", "").strip()
                desc = strip_html(entry.get("summary", ""))[:220]
                if title:
                    snippets.append(f"- {title}：{desc}")
            if len(snippets) >= 3:
                break
        except Exception:
            continue
    return "\n".join(snippets[:4])


def fetch_article_context(item, search_query):
    ctx = {
        "full_text": item.get("rss_summary", ""),
        "image_url": item.get("image_url", ""),
        "youtube_url": item.get("youtube_url", ""),
    }
    url = item.get("link", "")
    skip_scrape = any(
        d in url for d in ("news.google.com", "trends.google.com", "youtube.com", "youtu.be")
    )

    if url.startswith("http") and not skip_scrape:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            if resp.status_code == 200:
                page_html = resp.text
                for meta_key in ("og:image", "twitter:image"):
                    m = re.search(
                        rf'<meta[^>]+(?:property|name)=["\']{meta_key}["\'][^>]+content=["\']([^"\']+)["\']',
                        page_html,
                        re.IGNORECASE,
                    ) or re.search(
                        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{meta_key}["\']',
                        page_html,
                        re.IGNORECASE,
                    )
                    if m:
                        candidate = html.unescape(m.group(1).strip())
                        if is_valid_image(candidate):
                            ctx["image_url"] = candidate
                            break

                if not ctx["youtube_url"]:
                    ctx["youtube_url"] = find_youtube_url(page_html)

                parser = ParagraphExtractor()
                parser.feed(page_html)
                body = "\n".join(parser.paragraphs)[:3000]
                if len(body) > len(ctx["full_text"]):
                    ctx["full_text"] = body
        except Exception as e:
            print(f"[抓全文略過] {item['title'][:30]}: {e}")

    extra = fetch_extra_coverage(search_query)
    if extra:
        ctx["full_text"] = (ctx["full_text"] + "\n\n【其他媒體補充報導】\n" + extra).strip()

    return ctx


def load_state():
    if not os.path.exists(SEEN_FILE):
        return {"seen_uids": [], "sent_events": []}, True
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {"seen_uids": data, "sent_events": []}, False
    return {
        "seen_uids": data.get("seen_uids", []),
        "sent_events": data.get("sent_events", []),
    }, False


def save_state(state):
    cutoff = time.time() - EVENT_MEMORY_HOURS * 3600
    state["seen_uids"] = state["seen_uids"][-4000:]
    state["sent_events"] = [
        e for e in state["sent_events"] if e.get("ts", 0) >= cutoff
    ][-80:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def call_gemini_json(prompt):
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    base_url = "https://generativelanguage.googleapis.com/v1beta/models"
    models = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

    def parse_resp(resp_json):
        parts = resp_json["candidates"][0]["content"]["parts"]
        text_parts = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
        raw = (text_parts[-1] if text_parts else parts[-1].get("text", "")).strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(raw)

    last_error = ""
    for model in models:
        url = f"{base_url}/{model}:generateContent?key={GEMINI_API_KEY}"
        resp = requests.post(url, json=payload, timeout=55)
        if resp.status_code == 200:
            print(f"[AI 連線成功] {model}")
            return parse_resp(resp.json())
        last_error = f"{model} -> HTTP {resp.status_code}: {resp.text[:250]}"
        print(f"[嘗試失敗] {last_error}")

    list_resp = requests.get(f"{base_url}?key={GEMINI_API_KEY}", timeout=20)
    if list_resp.status_code == 200:
        for m in list_resp.json().get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "flash" in name.lower() and "generateContent" in methods and name not in models:
                url = f"{base_url}/{name}:generateContent?key={GEMINI_API_KEY}"
                resp = requests.post(url, json=payload, timeout=55)
                if resp.status_code == 200:
                    print(f"[AI 自動匹配成功] {name}")
                    return parse_resp(resp.json())

    raise RuntimeError(f"Gemini API 連線失敗：{last_error}")


def stage1_dual_track_hunt(items, sent_events):
    lines = []
    for i, item in enumerate(items):
        traffic_tag = f" | 真實熱度:{item['traffic']}" if item.get("traffic") else ""
        lines.append(f"{i}. [{item['source']}{traffic_tag}] {item['title']}")
    items_text = "\n".join(lines)

    if sent_events:
        history_text = "\n".join(
            f"- [{e.get('category', '')}] {e.get('headline', '')}"
            for e in sent_events[-50:]
        )
    else:
        history_text = "（尚無歷史紀錄）"

    prompt = f"""你是「雙軌制全網核彈獵人」，替一位熱愛「重大震撼彈、高熱度破圈話題」的年輕觀眾把關。
觀眾的興趣雷達包含：3A 大作與射擊／開放世界遊戲（如 GTA6、三角洲行動、頂級大作外洩）、旗艦手機與顛覆性 3C 黑科技、頂流實況主／網紅狂舉（如 IShowSpeed、MrBeast、大型炎上）、超級大片與神作動漫續集（如復仇者聯盟）、狂人科技／太空壯舉（馬斯克、NASA）、巨頭離譜醜聞、天團解散、台灣歷史級大事。

請運用【雙軌標準】從候選清單中，只挑出真正達到 **9.0～10 分** 的頂級事件（寧缺勿濫，若無夠格大事請果斷回傳 []）：

【軌道一：首發（天生核彈，不等發酵直接秒發）】
- 3A 遊戲史詩外洩、官方重磅預告片（如 Rockstar / Marvel / 大廠直發）、旗艦手機或 AI 劃時代發表／大翻車、巨頭醜聞、太空重大任務、天團解散、頂流創作者破紀錄企劃。

【軌道二：炸鍋（靠客觀熱度數據抓出全網瘋傳的黑馬）】
- 真實搜尋量暴衝（例：台灣熱搜 50,000+、美日韓英熱搜 200,000+，且背後有具體大事件而非單純球賽比分或例行節日）。
- 同一件事同時出現在多個不同來源（跨站共振），或登上 HN 高分科技榜引發全球熱議。

【秒殺黑名單（一律 5 分以下、絕對禁止入選）】：
- 遊戲修 Bug 小更新、單純攻略／打折、例行季賽比分、一般體育賽事結果。
- 藝人單純出席開幕／寫真／凍齡話題、例行財報、分析師喊盤、小幅股價漲跌。
- 平庸中階手機的小改款傳聞、無毀滅性災情的外國地震或外國單一治安個案。
- 多條新聞講同一件事時，只挑資訊最全或附有官方影片的那 1 條。

【嚴格防重複】：比對下方「已推播過的近期事件」，同一件事禁止重複入選（除非出現顛覆性大反轉）：
{history_text}

請嚴格回傳 JSON 陣列（最多 {MAX_ALERTS_PER_RUN} 筆；未達 9 分回傳 []）：
[{{
  "index": 清單編號整數,
  "score": 9.5,
  "track": "首發" 或 "炸鍋",
  "category": "簡短分類如遊戲大瓜/3C黑科技/實況奇聞/影視震撼/宇宙計畫/全網熱議",
  "reason": "一句話說明為何夠炸（若是炸鍋軌，請註明其熱度數字或共振現象）",
  "search_query": "用來在新聞引擎撈取這件事更多報導的 3~5 字核心關鍵字"
}}]

【候選清單】：
{items_text}
"""
    result = call_gemini_json(prompt)
    return result if isinstance(result, list) else []


def stage2_storyteller(item, ctx, pick):
    source_text = ctx["full_text"] if ctx["full_text"] else "（無詳細全文，請僅依標題與已知真實背景切入，切勿編造細節）"
    track = pick.get("track", "首發")
    traffic_note = f"（實測熱度：{item['traffic']}）" if item.get("traffic") else ""

    prompt = f"""你是「老高與小茉」風格的頂級說書人兼科技流行文化評論家，擅長把重磅事件講得像深夜跟朋友聊奇聞一樣讓人停不下來。

請根據以下素材，寫一篇繁體中文（台灣用語）深度說書解讀：
- 事件類型：{track}軌 {traffic_note}
- 原始標題：{item['title']}
- 來源：{item['source']}
- 入選爆點：{pick.get('reason', '')}
- 多方素材內文：
{source_text}

【寫作規範】：
1. 字數控制在 **340～500 字**，節奏緊湊、資訊密度高，零官腔廢話。
2. 分成 3～4 段（段落間空一行，每段開頭可用 1 個精準表情符號帶節奏）：
   - 第一段：一句話核彈鉤子，直接丟出最離譜的核心（若是「炸鍋」軌，順口點出全網到底燒得多誇張）。
   - 第二段：把前因後果、關鍵人物或技術／作品背景講透，讓沒跟到的人秒懂。
   - 第三段：拆解「最扯細節」、「背後算計」或「全網吵翻天的核心爭議」。
   - 第四段：留一個有記憶點的犀利收尾或後續看點。
3. 嚴守事實：絕不杜撰素材中沒提到的假數據或假引語；若素材偏短，可善用真實產業背景與歷史脈絡來加深討論厚度。

請嚴格回傳 JSON 物件：
{{
  "category": "{pick.get('category', '重磅震撼')}",
  "headline": "24字以內、讓人忍不住秒點開的繁體中文標題",
  "story": "完整說書內文（使用 \\n\\n 分段，不要使用 Markdown 星號或井字號）",
  "youtube_query": "最適合在 YouTube 搜出現場影片、實測或深度解析的精準關鍵字"
}}
"""
    result = call_gemini_json(prompt)
    return result if isinstance(result, dict) else {}


def send_telegram_api(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    return requests.post(url, json=payload, timeout=20)


def send_story_to_telegram(story_data, item, ctx, track):
    cat_raw = str(story_data.get("category", "重磅快訊")).strip()
    headline_raw = str(story_data.get("headline", item["title"])).strip()
    story_raw = str(story_data.get("story", "")).strip()
    yt_query = str(story_data.get("youtube_query", headline_raw)).strip()

    badge = "⚡ 核彈首發" if track == "首發" else "🔥 全網炸鍋"
    cat = html.escape(cat_raw)
    headline = html.escape(headline_raw)
    story = html.escape(story_raw)

    yt_url = ctx["youtube_url"] or f"https://www.youtube.com/results?search_query={quote_plus(yt_query)}"
    yt_label = "🎬 直接看現場影片" if ctx["youtube_url"] else "🎬 搜 YouTube 相關影片"

    buttons = [{"text": yt_label, "url": yt_url}]
    if item["link"].startswith("http") and item["link"] != yt_url:
        buttons.append({"text": "🔗 查看原文", "url": item["link"]})
    reply_markup = {"inline_keyboard": [buttons]}

    full_text = f"<b>[{badge}・{cat}] {headline}</b>\n\n{story}"
    image_url = ctx["image_url"]

    if image_url:
        if len(full_text) <= 950:
            resp = send_telegram_api("sendPhoto", {
                "chat_id": TELEGRAM_CHAT_ID,
                "photo": image_url,
                "caption": full_text,
                "parse_mode": "HTML",
                "reply_markup": reply_markup,
            })
            if resp.status_code == 200:
                return cat_raw, headline_raw, story_raw[:120]
            print(f"[圖片直傳失敗，改純文字] {resp.text[:200]}")
        else:
            photo_resp = send_telegram_api("sendPhoto", {
                "chat_id": TELEGRAM_CHAT_ID,
                "photo": image_url,
                "caption": f"<b>[{badge}・{cat}] {headline}</b>\n👇 深度開講看下方",
                "parse_mode": "HTML",
            })
            if photo_resp.status_code == 200:
                msg_resp = send_telegram_api("sendMessage", {
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": story,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                    "reply_markup": reply_markup,
                })
                msg_resp.raise_for_status()
                return cat_raw, headline_raw, story_raw[:120]
            print(f"[封面傳送失敗，改純文字] {photo_resp.text[:200]}")

    msg_resp = send_telegram_api("sendMessage", {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": full_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": not bool(ctx["youtube_url"]),
        "reply_markup": reply_markup,
    })
    msg_resp.raise_for_status()
    return cat_raw, headline_raw, story_raw[:120]


def main():
    state, is_first_run = load_state()
    seen_set = set(state["seen_uids"])

    new_items = fetch_all_new_items(seen_set)
    if not new_items:
        print("本次無 24 小時內新消息。")
        save_state(state)
        return

    batch = new_items[:220]
    picks = stage1_dual_track_hunt(batch, state["sent_events"])
    print(f"[雙軌海選結果] {json.dumps(picks, ensure_ascii=False)}")

    sent_count = 0
    now_ts = int(time.time())
    used_indices = set()

    for pick in picks:
        if sent_count >= MAX_ALERTS_PER_RUN:
            break
        try:
            idx = int(pick.get("index", -1))
            score = float(pick.get("score", 0))
        except (TypeError, ValueError):
            continue
        if score < MIN_HYPE_SCORE or idx < 0 or idx >= len(batch) or idx in used_indices:
            continue
        used_indices.add(idx)

        item = batch[idx]
        track = pick.get("track", item.get("track_hint", "首發"))
        search_query = str(pick.get("search_query", "")).strip()

        ctx = fetch_article_context(item, search_query)
        story_data = stage2_storyteller(item, ctx, pick)
        if not story_data.get("story"):
            continue

        cat_raw, headline_raw, summary_snippet = send_story_to_telegram(story_data, item, ctx, track)
        state["sent_events"].append({
            "ts": now_ts,
            "category": cat_raw,
            "headline": headline_raw,
            "summary": summary_snippet,
        })
        sent_count += 1
        print(f"[已推播-{track}] ({score}分) {headline_raw} | 熱度:{item.get('traffic','-')} | 圖:{bool(ctx['image_url'])} | 影:{bool(ctx['youtube_url'])}")

    if is_first_run and sent_count == 0:
        send_telegram_api("sendMessage", {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": "✅ 雙軌制全知說書雷達已啟動！目前尚無 9 分以上核彈事件，靜音待命中。",
        })

    for item in new_items:
        state["seen_uids"].append(item["uid"])
    save_state(state)
    print(f"總計掃描 {len(new_items)} 則新消息，最終推播 {sent_count} 則雙軌說書。")


if __name__ == "__main__":
    main()
