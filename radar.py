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
    ("美國即時熱搜", "https://trends.google.com/trending/rss?geo=US", 6, 4),
    ("日本即時熱搜", "https://trends.google.com/trending/rss?geo=JP", 5, 4),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, 2),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 6, 2),
    ("中央社產經", "https://feeds.feedburner.com/rsscna/finance", 4, 2),
    ("中央社科技", "https://feeds.feedburner.com/rsscna/technology", 4, 2),
    ("中央社國際", "https://feeds.feedburner.com/rsscna/intworld", 4, 2),
    ("中央社娛樂", "https://feeds.feedburner.com/rsscna/stars", 4, 2),
    ("CNBC頭條", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", 4, 2),
    ("CNBC市場", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069", 4, 2),
    ("科技文化", "https://www.theverge.com/rss/index.xml", 4, 2),
    ("遊戲外電", "https://feeds.feedburner.com/ign/all", 4, 2),
    ("巴哈GNN", "https://gnn.gamer.com.tw/rss.xml", 4, 2),
    ("日本動漫", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=w", 4, 2),
    ("電影娛樂", "https://variety.com/feed/", 4, 2),
    ("音樂快訊", "https://www.billboard.com/feed/", 4, 2),
    ("PTT股版", "https://www.ptt.cc/atom/Stock.xml", 4, 2),
    ("PTT西洽", "https://www.ptt.cc/atom/C_Chat.xml", 4, 2),
    ("PTT電影", "https://www.ptt.cc/atom/movie.xml", 4, 2),
    ("全球重大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 4, 2),
]


def load_state():
    if not os.path.exists(SEEN_FILE):
        return {"seen_uids": [], "sent_events": []}, True
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    # 相容舊版 list 格式，無痛升級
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
    headers = {"User-Agent": "Mozilla/5.0"}
    for source_name, url, limit, max_hours in FEEDS:
        try:
            resp = requests.get(url, headers=headers, timeout=10)
            feed = feedparser.parse(resp.content)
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
        except Exception as e:
            print(f"[略過來源] {source_name}: {e}")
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

    prompt = f"""你是全知新聞情報總編輯。請從下方「最新消息清單」中，只挑選出「真正火爆、破圈級」的重大事件（評分 8 到 10 分，滿分 10 分）：
- 入選標準：全球或台灣重大突發新聞、金融或科技巨震、一線巨星重大動態、3A 遊戲／動漫／大片重磅發布、重大天災或重大傷亡事故。
- 排除標準：一般例行宣傳、普通影評攻略、小幅股價波動、PTT 閒聊或無實質進展的八卦廢文。
- 跨來源加權：若同一件事同時出現在熱搜與新聞媒體中，可提高評分，並合併成一則最精確的快訊。
- 【嚴格防重複規則】：請務必對照下方「已推播過的近期事件」。只要候選新聞與已推播清單講的是同一件事（即使換了不同媒體或標題字眼不同），一律略過不推播！唯有出現「重大新轉折或災情劇烈升級」時才可推播，且標題開頭必須加上「[後續更新]」。

【已推播過的近期事件（禁止重複）】：
{history_text}

請嚴格回傳 JSON 陣列（如果沒有新的 8 分以上事件，回傳空陣列 []）。
每筆物件格式：
{{"category": "分類如財經/科技/娛樂/遊戲/動漫/災害", "score": 9, "headline": "繁體中文精簡標題", "summary": "兩句話以內的繁體中文重點", "link": "原始網址"}}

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
        print("本次無 2 小時內新消息。")
        save_state(state)
        return

    batch = new_items[:80]
    alerts = filter_with_gemini(batch, state["sent_events"])

    sent_count = 0
    now_ts = int(time.time())
    for alert in alerts:
        if float(alert.get("score", 0)) >= 8:
            cat_raw = str(alert.get("category", "快訊")).strip()
            headline_raw = str(alert.get("headline", "")).strip()
            summary_raw = str(alert.get("summary", "")).strip()
            link_raw = str(alert.get("link", "")).strip()

            cat = html.escape(cat_raw)
            headline = html.escape(headline_raw)
            summary = html.escape(summary_raw)
            link_line = (
                f'\n🔗 <a href="{html.escape(link_raw, quote=True)}">查看原文</a>'
                if link_raw.startswith("http")
                else ""
            )

            msg = f"🚨 <b>[{cat}] {headline}</b>\n{summary}{link_line}"
            send_telegram(msg)
            state["sent_events"].append({
                "ts": now_ts,
                "category": cat_raw,
                "headline": headline_raw,
                "summary": summary_raw,
            })
            sent_count += 1

    if is_first_run and sent_count == 0:
        send_telegram("✅ 全知新聞雷達（升級版）已啟動！目前暫無 8 分以上重大快訊。")

    for item in new_items:
        state["seen_uids"].append(item["uid"])
    save_state(state)
    print(f"掃描 {len(new_items)} 則新消息，已推播 {sent_count} 則重大快訊。")


if __name__ == "__main__":
    main()
