import json
import os
import requests
import feedparser

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

SEEN_FILE = "seen.json"

FEEDS = [
    ("台灣即時熱搜", "https://trends.google.com/trending/rss?geo=TW"),
    ("全球即時熱搜", "https://trends.google.com/trending/rss?geo=US"),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant"),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
    ("遊戲快訊", "https://feeds.feedburner.com/ign/all"),
    ("電影娛樂", "https://variety.com/feed/"),
    ("音樂快訊", "https://www.billboard.com/feed/"),
    ("全球重大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom"),
]


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return [], True
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return json.load(f), False


def save_seen(seen_list):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen_list[-1000:], f, ensure_ascii=False, indent=2)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "disable_web_page_preview": False,
    }
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()


def fetch_new_items(seen_set):
    new_items = []
    headers = {"User-Agent": "Mozilla/5.0"}
    for source_name, url in FEEDS:
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            feed = feedparser.parse(resp.content)
            for entry in feed.entries[:6]:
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
    raw_text = resp_json["candidates"][0]["content"]["parts"][0]["text"].strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    data = json.loads(raw_text)
    return data if isinstance(data, list) else []


def filter_with_gemini(items):
    items_text = "\n".join(
        f"{i}. [{item['source']}] {item['title']} | {item['link']}"
        for i, item in enumerate(items)
    )
    prompt = f"""你是全知新聞情報總編輯。請從以下最新消息中，只挑選出「真正火爆、破圈級」的重大事件（評分 8 到 10 分，滿分 10 分）：
- 入選標準：全球或台灣重大突發新聞、金融或科技巨震、一線巨星重大動態、3A 遊戲或大片重磅發布、重大天災（如顯著地震、颱風警報）。
- 排除標準：一般例行宣傳、普通影評攻略、小幅股價波動、八卦廢文。
- 若有多條消息在講同一件事，請合併成一則。

請嚴格回傳 JSON 陣列（如果都沒有達到 8 分以上，回傳空陣列 []）。
每筆物件格式：
{{"category": "分類如財經/娛樂/遊戲/災害", "score": 9, "headline": "繁體中文精簡標題", "summary": "兩句話以內的繁體中文重點", "link": "原始網址"}}

消息清單：
{items_text}
"""
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    vertex_ep = ("Vertex AI", "https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent")
    studio_ep = ("AI Studio", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
    endpoints = [vertex_ep, studio_ep] if GEMINI_API_KEY.startswith("AQ.") else [studio_ep, vertex_ep]
    models = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]

    last_error = ""
    for label, template in endpoints:
        for model in models:
            url = f"{template.format(model=model)}?key={GEMINI_API_KEY}"
            resp = requests.post(url, json=payload, timeout=45)
            if resp.status_code == 200:
                print(f"[AI 連線成功] {label} / {model}")
                return parse_json_response(resp.json())
            last_error = f"{label} ({model}) -> HTTP {resp.status_code}: {resp.text[:300]}"
            print(f"[嘗試失敗] {last_error}")

    if not GEMINI_API_KEY.startswith("AQ."):
        list_resp = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}",
            timeout=20,
        )
        if list_resp.status_code == 200:
            for m in list_resp.json().get("models", []):
                name = m.get("name", "").replace("models/", "")
                methods = m.get("supportedGenerationMethods", [])
                if "flash" in name.lower() and "generateContent" in methods:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{name}:generateContent?key={GEMINI_API_KEY}"
                    resp = requests.post(url, json=payload, timeout=45)
                    if resp.status_code == 200:
                        print(f"[AI 自動匹配成功] AI Studio / {name}")
                        return parse_json_response(resp.json())

    raise RuntimeError(f"Gemini API 連線失敗，詳細原因：{last_error}")


def main():
    seen_list, is_first_run = load_seen()
    seen_set = set(seen_list)

    new_items = fetch_new_items(seen_set)
    if not new_items:
        print("本次無新消息。")
        return

    batch = new_items[:40]
    alerts = filter_with_gemini(batch)

    sent_count = 0
    for alert in alerts:
        if alert.get("score", 0) >= 8:
            msg = (
                f"🚨 [{alert.get('category', '快訊')}] {alert.get('headline', '')}\n"
                f"{alert.get('summary', '')}\n"
                f"🔗 {alert.get('link', '')}"
            )
            send_telegram(msg)
            sent_count += 1

    if is_first_run and sent_count == 0:
        send_telegram("✅ 全知新聞雷達已成功啟動！目前暫無 8 分以上重大快訊，系統將持續每 10 分鐘自動掃描。")

    for item in new_items:
        seen_list.append(item["uid"])
    save_seen(seen_list)
    print(f"掃描 {len(new_items)} 則新消息，已推播 {sent_count} 則重大快訊。")


if __name__ == "__main__":
    main()
