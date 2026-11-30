import calendar
import html
import json
import os
import re
import time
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

# 格式：(來源名稱, 網址, 每次最多抓幾則)
FEEDS = [
    ("台灣即時熱搜", "https://trends.google.com/trending/rss?geo=TW", 6),
    ("美國即時熱搜", "https://trends.google.com/trending/rss?geo=US", 6),
    ("日本即時熱搜", "https://trends.google.com/trending/rss?geo=JP", 5),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 5),
    ("實況網紅Dexerto", "https://www.dexerto.com/feed/", 5),
    ("遊戲秘辛InsiderGaming", "https://insider-gaming.com/feed/", 5),
    ("黑科技Futurism", "https://futurism.com/feed", 5),
    ("太空探索Space", "https://www.space.com/feeds/all", 4),
    ("NASA官方發布", "https://www.nasa.gov/news-release/feed/", 3),
    ("科技文化TheVerge", "https://www.theverge.com/rss/index.xml", 4),
    ("CNBC頭條", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", 4),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 4),
    ("巴哈GNN", "https://news.google.com/rss/search?q=site:gnn.gamer.com.tw+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 4),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 4),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 4),
    ("電影娛樂Variety", "https://variety.com/feed/", 4),
    ("音樂快訊Billboard", "https://www.billboard.com/feed/", 4),
    ("全球特大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 3),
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


def extract_rss_media(entry):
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

    return {
        "rss_summary": strip_html(raw_html)[:800],
        "image_url": image_url,
        "youtube_url": find_youtube_url(raw_html),
    }


def fetch_article_context(item):
    ctx = {
        "full_text": item.get("rss_summary", ""),
        "image_url": item.get("image_url", ""),
        "youtube_url": item.get("youtube_url", ""),
    }
    url = item.get("link", "")
    if not url.startswith("http") or "news.google.com" in url or "trends.google.com" in url:
        return ctx

    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return ctx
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
        body = "\n".join(parser.paragraphs)[:3500]
        if len(body) > len(ctx["full_text"]):
            ctx["full_text"] = body
    except Exception as e:
        print(f"[抓全文略過] {item['title'][:30]}: {e}")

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
    state["seen_uids"] = state["seen_uids"][-2500:]
    state["sent_events"] = [
        e for e in state["sent_events"] if e.get("ts", 0) >= cutoff
    ][-60:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def is_recent(entry):
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_time:
        return True
    entry_ts = calendar.timegm(parsed_time)
    return ((time.time() - entry_ts) / 3600) <= MAX_AGE_HOURS


def fetch_new_items(seen_set):
    new_items = []
    for source_name, url, limit in FEEDS:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if resp.status_code != 200:
                print(f"[異常] {source_name} -> HTTP {resp.status_code}")
                continue
            feed = feedparser.parse(resp.content)
            total = len(feed.entries)
            if total == 0:
                print(f"[無資料] {source_name}")
                continue
            added = 0
            for entry in feed.entries[:limit]:
                if not is_recent(entry):
                    continue
                link = entry.get("link", "").strip()
                title = entry.get("title", "").strip()
                uid = f"{title}::{link}"
                if title and uid not in seen_set:
                    media = extract_rss_media(entry)
                    new_items.append({
                        "uid": uid,
                        "source": source_name,
                        "title": title,
                        "link": link,
                        **media,
                    })
                    added += 1
            print(f"[正常] {source_name} -> 共 {total} 則，收錄 {added} 則 24 小時內新訊")
        except Exception as e:
            print(f"[連線失敗] {source_name}: {e}")
    return new_items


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
        resp = requests.post(url, json=payload, timeout=50)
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
                resp = requests.post(url, json=payload, timeout=50)
                if resp.status_code == 200:
                    print(f"[AI 自動匹配成功] {name}")
                    return parse_resp(resp.json())

    raise RuntimeError(f"Gemini API 連線失敗：{last_error}")


def stage1_hunt_bombshells(items, sent_events):
    items_text = "\n".join(
        f"{i}. [{item['source']}] {item['title']}"
        for i, item in enumerate(items)
    )
    if sent_events:
        history_text = "\n".join(
            f"- [{e.get('category', '')}] {e.get('headline', '')}"
            for e in sent_events[-40:]
        )
    else:
        history_text = "（尚無歷史紀錄）"

    prompt = f"""你是極度挑剔的「全網核彈級大瓜與奇聞獵人」。你的任務是替一位喜歡「一看到通知就心跳加速、想馬上點開」的年輕觀眾把關。
請從以下清單中，**只挑出真正達到 9.0～10 分（滿分 10 分）的「臥槽級」震撼事件**（寧缺勿濫，如果沒有任何核彈級大事，請果斷回傳空陣列 []，一天只響 1～3 次最理想）。

【9～10 分必搶白名單（符合才放行）】：
1. 巨頭離譜醜聞或震撼彈（例：黃仁勳／馬斯克／頂級名人重大緋聞、退位、驚天發言或世紀官司）。
2. 狂人黑科技與太空壯舉（例：飛天車發表、顛覆人類的 AI 突破、NASA 重大登月／外星／火箭計畫）。
3. 頂級 IP 核彈級消息（例：GTA6 重大外洩、復仇者聯盟等超級大片續集官宣、神作動漫重磅續作或完結）。
4. 頂流網紅／實況主破紀錄狂舉或全網炎上大事件（例：IShowSpeed 連玩 50 小時破關、MrBeast 史詩企劃）。
5. 頂級巨星／天團解散、復合、離世等破圈級震撼。
6. 台灣歷史級大事（總統／直轄市長當選或連任、震撼全台的重大政局或重大傷亡災難），或全球 7.5 級以上毀滅性強震。

【秒殺黑名單（一律給 5 分以下、絕對禁止入選）】：
- 遊戲修 Bug 更新檔、例行改版、平衡調整、打折特賣。
- 藝人／漫畫家單純出席活動、展覽開幕、外貌凍齡、一般宣傳 MV。
- 例行半導體出口管制微調、普通財報、分析師喊盤、小幅股價漲跌。
- 沒造成史詩級毀滅的外國地震（如 6.x 級無重大災情）或外國單一社會治安個案。
- 多條新聞講同一件事時，只保留資訊最豐富的那 1 條。

【嚴格防重複】：比對下方「已推播過的近期事件」，同一件事絕對禁止重複入選（除非出現顛覆性大反轉）。
{history_text}

請嚴格回傳 JSON 陣列（最多回傳 {MAX_ALERTS_PER_RUN} 筆；沒達到 9 分就回傳 []）：
[{{"index": 清單編號整數, "score": 9.5, "category": "簡短分類如遊戲大瓜/科技狂想/實況奇聞/娛樂震撼彈/宇宙計畫/台灣大事", "reason": "一句話說明為何夠扯"}}]

【候選清單】：
{items_text}
"""
    result = call_gemini_json(prompt)
    return result if isinstance(result, list) else []


def stage2_storyteller(item, ctx, pick):
    source_text = ctx["full_text"] if ctx["full_text"] else "（無法抓取全文，請僅依標題與已知真實背景展開解析，切勿杜撰具體細節）"
    prompt = f"""你是「老高與小茉」風格的頂級說書人兼流行文化評論家，擅長把一則重磅大新聞講得像在跟朋友深夜聊奇聞一樣讓人欲罷不能。

請根據以下素材，寫一篇讓人看了大呼過癮的繁體中文（台灣用語）深度解讀：
- 新聞標題：{item['title']}
- 來源：{item['source']}
- 入選爆點：{pick.get('reason', '')}
- 原始內文素材：
{source_text}

【寫作規範】：
1. 長度控制在 **320～480 字**（精煉好滑、一氣呵成，切勿灌水）。
2. 語氣像說書聊天，帶點戲劇感、好奇心與犀利吐槽，**絕對禁止傳統新聞稿官腔**。
3. 結構分成 3～4 段（段落間空一行，每段開頭可用 1 個精準表情符號引導節奏）：
   - 第一段：一句話核彈鉤子，直接把最離譜的核心丟出來。
   - 第二段：把前因後果、人物背景或關鍵細節講清楚，讓沒跟到的人秒懂全貌。
   - 第三段：拆解「最扯亮點」或「背後真正的門道／商業算計／網友炸鍋點」。
   - 第四段：留一個有記憶點的收尾或後續看點。
4. 嚴格遵守事實：不要編造素材中沒出現的虛假數字或假引語；若素材偏短，請用你對該人物／IP／產業的真實背景知識來補足脈絡，並自然帶出討論。

請嚴格回傳 JSON 物件：
{{
  "category": "{pick.get('category', '重磅震撼彈')}",
  "headline": "24字以內、讓人忍不住點開的繁體中文標題",
  "story": "完整說書內文（使用 \\n\\n 分段，不要使用 Markdown 星號或井字號）",
  "youtube_query": "最適合在 YouTube 搜出這件事現場影片或深度解析的精準關鍵字"
}}
"""
    result = call_gemini_json(prompt)
    return result if isinstance(result, dict) else {}


def send_telegram_api(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    return requests.post(url, json=payload, timeout=20)


def send_story_to_telegram(story_data, item, ctx):
    cat_raw = str(story_data.get("category", "重磅快訊")).strip()
    headline_raw = str(story_data.get("headline", item["title"])).strip()
    story_raw = str(story_data.get("story", "")).strip()
    yt_query = str(story_data.get("youtube_query", headline_raw)).strip()

    cat = html.escape(cat_raw)
    headline = html.escape(headline_raw)
    story = html.escape(story_raw)

    yt_url = ctx["youtube_url"] or f"https://www.youtube.com/results?search_query={quote_plus(yt_query)}"
    yt_label = "🎬 直接看現場影片" if ctx["youtube_url"] else "🎬 搜 YouTube 相關影片"

    buttons = [{"text": yt_label, "url": yt_url}]
    if item["link"].startswith("http"):
        buttons.append({"text": "🔗 查看原文", "url": item["link"]})
    reply_markup = {"inline_keyboard": [buttons]}

    full_text = f"🔥 <b>[{cat}] {headline}</b>\n\n{story}"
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
                "caption": f"🔥 <b>[{cat}] {headline}</b>\n👇 深度開講看下方",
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

    new_items = fetch_new_items(seen_set)
    if not new_items:
        print("本次無 24 小時內新消息。")
        save_state(state)
        return

    batch = new_items[:120]
    picks = stage1_hunt_bombshells(batch, state["sent_events"])
    print(f"[第一關海選結果] {json.dumps(picks, ensure_ascii=False)}")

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
        ctx = fetch_article_context(item)
        story_data = stage2_storyteller(item, ctx, pick)
        if not story_data.get("story"):
            continue

        cat_raw, headline_raw, summary_snippet = send_story_to_telegram(story_data, item, ctx)
        state["sent_events"].append({
            "ts": now_ts,
            "category": cat_raw,
            "headline": headline_raw,
            "summary": summary_snippet,
        })
        sent_count += 1
        print(f"[已推播說書] ({score}分) {headline_raw} | 圖:{bool(ctx['image_url'])} | 影:{bool(ctx['youtube_url'])}")

    if is_first_run and sent_count == 0:
        send_telegram_api("sendMessage", {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": "✅ 全知說書雷達已啟動！目前沒有達到 9 分以上的核彈級大事，保持靜音待命中。",
        })

    for item in new_items:
        state["seen_uids"].append(item["uid"])
    save_state(state)
    print(f"總計掃描 {len(new_items)} 則新消息，最終精選推播 {sent_count} 則核彈說書。")


if __name__ == "__main__":
    main()
