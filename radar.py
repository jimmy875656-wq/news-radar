import calendar
import html
import json
import os
import time
import requests
import feedparser

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

SEEN_FILE = "seen.json"
EVENT_MEMORY_HOURS = 36

# 格式：(來源名稱, 網址, 每次最多抓幾則, 超過幾小時算舊聞)
FEEDS = [
    ("台灣即時熱搜", "https://trends.google.com/trending/rss?geo=TW", 6, 4),
    ("日本即時熱搜", "https://trends.google.com/trending/rss?geo=JP", 5, 4),
    ("美國即時熱搜", "https://trends.google.com/trending/rss?geo=US", 5, 4),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, 2),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 5, 2),
    ("ETtoday即時", "https://feeds.feedburner.com/ettoday/realtime", 8, 2),
    ("自由生活", "https://news.ltn.com.tw/rss/life.xml", 5, 2),
    ("自由娛樂", "https://news.ltn.com.tw/rss/entertainment.xml", 5, 2),
    ("中央社生活", "https://feeds.feedburner.com/rsscna/lifehealth", 4, 2),
    ("中央社娛樂", "https://feeds.feedburner.com/rsscna/stars", 4, 2),
    ("中央社科技", "https://feeds.feedburner.com/rsscna/technology", 4, 2),
    ("中央社國際", "https://feeds.feedburner.com/rsscna/intworld", 4, 2),
    ("科技文化Verge", "https://www.theverge.com/rss/index.xml", 4, 2),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 4, 2),
    ("巴哈GNN", "https://news.google.com/rss/search?q=site:gnn.gamer.com.tw+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 4, 2),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 4, 2),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 4, 2),
    ("電影娛樂Variety", "https://variety.com/feed/", 4, 2),
    ("音樂快訊Billboard", "https://www.billboard.com/feed/", 4, 2),
    ("PTT電影", "https://www.ptt.cc/atom/movie.xml", 4, 2),
]

CATEGORY_EMOJI = {
    "話題": "🔥",
    "生活": "🔥",
    "遊戲": "🎮",
    "動漫": "🎮",
    "娛樂": "🎬",
    "影視": "🎬",
    "音樂": "🎵",
    "科技": "📱",
    "突發": "⚡",
    "國際": "🌍",
}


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
    state["seen_uids"] = state["seen_uids"][-2000:]
    state["sent_events"] = [
        e for e in state["sent_events"] if e.get("ts", 0) >= cutoff
    ][-50:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()


def is_recent(entry, max_hours):
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_time:
        return True
    entry_ts = calendar.timegm(parsed_time)
    age_hours = (time.time() - entry_ts) / 3600
    return age_hours <= max_hours


def fetch_new_items(seen_set):
    new_items = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    for source_name, url, limit, max_hours in FEEDS:
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.status_code != 200:
                print(f"[異常] {source_name} -> HTTP {resp.status_code}")
                continue
            feed = feedparser.parse(resp.content)
            total = len(feed.entries)
            if total == 0:
                print(f"[無資料] {source_name} -> 解析不到任何文章")
                continue
            added = 0
            for entry in feed.entries[:limit]:
                if not is_recent(entry, max_hours):
                    continue
                link = entry.get("link", "").strip()
                title = entry.get("title", "").strip()
                uid = f"{title}::{link}"
                if title and uid not in seen_set:
                    new_items.append({
                        "uid": uid,
                        "source": source_name,
                        "title": title,
                        "link": link,
                    })
                    added += 1
            print(f"[正常] {source_name} -> 共 {total} 則，本次收錄 {added} 則時效內新訊")
        except Exception as e:
            print(f"[連線失敗] {source_name}: {e}")
    return new_items


def parse_json_response(resp_json):
    parts = resp_json["candidates"][0]["content"]["parts"]
    text_parts = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
    raw_text = (text_parts[-1] if text_parts else parts[-1].get("text", "")).strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    data = json.loads(raw_text)
    return data if isinstance(data, list) else []


def filter_with_gemini(items, sent_events):
    items_text = "\n".join(
        f"{i}. [{item['source']}] {item['title']} | {item['link']}"
        for i, item in enumerate(items)
    )
    if sent_events:
        history_text = "\n".join(
            f"- [{e.get('category', '')}] {e.get('headline', '')}：{e.get('summary', '')}"
            for e in sent_events[-35:]
        )
    else:
        history_text = "（目前尚無歷史推播）"

    prompt = f"""你是一位專門幫年輕族群掌握「全網最紅話題」的情報雷達總編，目標是讓使用者永遠是朋友圈裡第一個知道大事的人。
請從下方「最新消息清單」中，只挑選出**高記憶點、高討論度、發到朋友群組會立刻引發熱議**的事件（評分 8 到 10 分，滿分 10 分）：

【必選標準（具備高社交話題性）】
1. 貼近日常的全網爆點：台灣社群瘋傳的炎上事件、迷因爆紅、大型民生變動（颱風假、連假、大品牌超商／速食／手搖／串流漲價或超狂聯名與大出包）。
2. 娛樂／影視／音樂核彈：一線巨星或日韓大咖來台開唱、重磅戀情／醜聞／復出、現象級大片或熱門動畫電影定檔與預告、神曲突襲。
3. 遊戲／動漫／科技破圈：3A 大作重大情報／發售／延期、現象級動漫重大消息（動畫化、完結、作者大事）、知名遊戲大炎上或跨界聯動、AI／手機／硬體讓一般人也驚呼的新突破或全球大當機。
4. 歷史級突發大事：真的會震撼全台灣或改變全球局勢的超大事件（例如全台強烈有感大地震、重大海嘯、全球級金融或戰爭巨變）。

【嚴格排除（看了沒記憶點、朋友群組不會聊）】
- 國外偏遠地區地震、無傷亡小天災、一般地方工安意外、普通車禍火災或社會刑案。
- 無聊的例行公事：政治人物口水戰、官員例行發言、普通企業財報或小幅股價漲跌、小咖網紅八卦、一般手遊例行維護或遊戲攻略評測。

【跨來源與防重複規則】
- 若同一件事同時出現在熱搜與多家媒體，優先提高評分並合併成一則最精簡的快訊。
- 請務必對照下方「已推播過的近期事件」：只要講的是同一件事（即使換了媒體或標題不同），一律略過！唯有出現「戲劇性大反轉」才可推播，且標題開頭必須加上「[後續更新]」。

【已推播過的近期事件（禁止重複）】：
{history_text}

請嚴格回傳 JSON 陣列（如果沒有達到 8 分以上、值得分享給朋友的大事，回傳空陣列 []）。
每筆物件格式：
{{"category": "限選其一：話題/生活/遊戲/動漫/娛樂/音樂/科技/突發/國際", "score": 9, "headline": "繁體中文有記憶點的精簡標題", "summary": "兩句話以內、口語好懂的繁體中文重點", "link": "原始網址"}}

【最新消息清單】：
{items_text}
"""
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    base_url = "https://generativelanguage.googleapis.com/v1beta/models"
    models = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

    last_error = ""
    for model in models:
        url = f"{base_url}/{model}:generateContent?key={GEMINI_API_KEY}"
        resp = requests.post(url, json=payload, timeout=45)
        if resp.status_code == 200:
            print(f"[AI 連線成功] {model}")
            return parse_json_response(resp.json())
        last_error = f"{model} -> HTTP {resp.status_code}: {resp.text[:300]}"
        print(f"[嘗試失敗] {last_error}")

    list_resp = requests.get(f"{base_url}?key={GEMINI_API_KEY}", timeout=20)
    if list_resp.status_code == 200:
        for m in list_resp.json().get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "flash" in name.lower() and "generateContent" in methods and name not in models:
                url = f"{base_url}/{name}:generateContent?key={GEMINI_API_KEY}"
                resp = requests.post(url, json=payload, timeout=45)
                if resp.status_code == 200:
                    print(f"[AI 自動匹配成功] {name}")
                    return parse_json_response(resp.json())

    raise RuntimeError(f"Gemini API 連線失敗，詳細原因：{last_error}")


def main():
    state, is_first_run = load_state()
    seen_set = set(state["seen_uids"])

    new_items = fetch_new_items(seen_set)
    if not new_items:
        print("本次無時效內新消息。")
        save_state(state)
        return

    batch = new_items[:100]
    alerts = filter_with_gemini(batch, state["sent_events"])

    sent_count = 0
    now_ts = int(time.time())
    for alert in alerts:
        if float(alert.get("score", 0)) >= 8:
            cat_raw = str(alert.get("category", "話題")).strip()
            headline_raw = str(alert.get("headline", "")).strip()
            summary_raw = str(alert.get("summary", "")).strip()
            link_raw = str(alert.get("link", "")).strip()

            icon = CATEGORY_EMOJI.get(cat_raw, "🔥")
            cat = html.escape(cat_raw)
            headline = html.escape(headline_raw)
            summary = html.escape(summary_raw)
            link_line = (
                f'\n🔗 <a href="{html.escape(link_raw, quote=True)}">查看原文</a>'
                if link_raw.startswith("http")
                else ""
            )

            msg = f"{icon} <b>[{cat}] {headline}</b>\n{summary}{link_line}"
            send_telegram(msg)
            state["sent_events"].append({
                "ts": now_ts,
                "category": cat_raw,
                "headline": headline_raw,
                "summary": summary_raw,
            })
            sent_count += 1

    if is_first_run and sent_count == 0:
        send_telegram("✅ 朋友圈情報雷達已啟動！只推播真正值得聊的破圈大事。")

    for item in new_items:
        state["seen_uids"].append(item["uid"])
    save_state(state)
    print(f"總計掃描 {len(new_items)} 則新消息，已推播 {sent_count} 則話題快訊。")


if __name__ == "__main__":
    main()
