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
MAX_AGE_HOURS = 8
EVENT_MEMORY_HOURS = 72
MIN_HYPE_SCORE = 8.4
MAX_ALERTS_PER_RUN = 1
VIP_SEED_VER = 3
TW_TZ = timezone(timedelta(hours=8))

DEFAULT_VIP_WATCHLIST = [
    "GTA 6", "GTA6", "三角洲行動", "Delta Force", "魔物獵人", "艾爾登法環", "黑神話",
    "復仇者聯盟", "Avengers", "蜘蛛人", "Spider-Verse", "威秀特典", "IMAX海報", "首週特典",
    "獵人", "死神", "咒術迴戰", "葬送的芙莉蓮", "一拳超人", "YOASOBI",
    "馬斯克", "Musk", "SpaceX", "Tesla", "輝達", "Nvidia", "OpenAI",
    "POCO", "Nothing Phone", "IShowSpeed", "MrBeast",
]

NOISY_VIP_WORDS = {"海報", "特典"}

LIKE_WORDS = {"讚", "推", "喜歡", "超扯", "神", "有料", "+1", "👍", "🔥", "❤️"}
DISLIKE_WORDS = {"水", "無聊", "爛", "不要", "別推", "太水", "-1", "👎", "🗑️"}

# === 軌道零：PTT 即時爆文直連（台灣社群最速神經） ===
PTT_BOARDS = [
    ("PTT八卦爆文", "Gossiping", 55, 3),
    ("PTT希洽爆文", "C_Chat", 35, 3),
    ("PTT電影爆文", "movie", 25, 2),
]

FEEDS = [
    # === 軌道二：真實熱度與台灣即時焦點 ===
    ("台灣熱搜Trends", "https://trends.google.com/trending/rss?geo=TW", 12, "熱度"),
    ("美國熱搜Trends", "https://trends.google.com/trending/rss?geo=US", 10, "熱度"),
    ("日本熱搜Trends", "https://trends.google.com/trending/rss?geo=JP", 10, "熱度"),
    ("韓國熱搜Trends", "https://trends.google.com/trending/rss?geo=KR", 6, "熱度"),
    ("英國熱搜Trends", "https://trends.google.com/trending/rss?geo=GB", 5, "熱度"),
    ("ETtoday即時", "https://feeds.feedburner.com/ettoday/realtime", 15, "熱度"),
    ("自由時報即時", "https://news.ltn.com.tw/rss/all.xml", 12, "熱度"),
    ("HN科技高分榜(250+讚)", "https://hnrss.org/frontpage?points=250", 8, "熱度"),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 12, "熱度"),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 8, "熱度"),

    # === 軌道一：華爾街商業核彈＆科技巨頭專線 ===
    ("華爾街日報-商業", "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness", 8, "首發"),
    ("華爾街日報-科技", "https://feeds.content.dowjones.io/public/rss/RSSWSJD", 8, "首發"),
    ("CNBC財經頭條", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", 8, "首發"),
    ("科技創投TechCrunch", "https://techcrunch.com/feed/", 10, "首發"),
    ("全球科技巨頭專線", f"https://news.google.com/rss/search?q={quote_plus('(馬斯克 OR Musk OR SpaceX OR Tesla OR 輝達 OR Nvidia OR OpenAI OR Anthropic OR 蘋果) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發"),

    # === 軌道一：日本動漫＆影視美漫一手直連 ===
    ("巴哈GNN直連", "https://gnn.gamer.com.tw/rss.xml", 15, "首發"),
    ("日本ComicNatalie", "https://natalie.mu/comic/feed/news", 15, "首發"),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 8, "首發"),
    ("美漫爆料TheDirect", "https://thedirect.com/rss", 10, "首發"),
    ("美漫電影ComicBook", "https://comicbook.com/feed/", 10, "首發"),
    ("台灣電影重映與特典", f"https://news.google.com/rss/search?q={quote_plus('(威秀 OR IMAX OR 采昌 OR 木棉花 OR 車庫娛樂) (重映 OR 特典 OR 預售票 OR 海報 OR 劇場版) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 10, "首發"),
    ("熱門動漫PV與演唱會", f"https://news.google.com/rss/search?q={quote_plus('(動畫 OR 劇場版 OR PV公開 OR 台灣上映 OR 來台開唱) (定檔 OR 公開 OR 搶票 OR 重映 OR 續篇) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 10, "首發"),

    # === 軌道一：手機耳機＆限免聯名專線 ===
    ("手機耳機3C重磅", f"https://news.google.com/rss/search?q={quote_plus('(POCO OR Nothing Phone OR 旗艦手機 OR 降噪耳機 OR Sony耳機 OR Soundcore) (發表 OR 台灣上市 OR 規格 OR 外洩 OR 跳水) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發"),
    ("3A限免與超狂聯名", f"https://news.google.com/rss/search?q={quote_plus('(Steam 限免 OR Epic 限免 OR 破盤史低 OR 麥當勞 聯名 OR 肯德基 聯名 OR 怪物彈珠 合作 OR 貓咪大戰爭 合作) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發"),

    # === 軌道一：YouTube 官方必爆頻道 ===
    ("YT官方-Marvel", "https://www.youtube.com/feeds/videos.xml?channel_id=UCvC4D8onUfXzvjTOM-dBfEA", 4, "首發"),
    ("YT官方-MrBeast", "https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA", 3, "首發"),
    ("YT官方-IShowSpeed", "https://www.youtube.com/feeds/videos.xml?channel_id=UCWsDFcIhY2DBi3GB5uykGXA", 4, "首發"),

    # === 軌道一：全球遊戲、3C硬體、太空科幻與娛樂一手站 ===
    ("實況網紅Dexerto", "https://www.dexerto.com/feed/", 10, "首發"),
    ("遊戲秘辛InsiderGaming", "https://insider-gaming.com/feed/", 8, "首發"),
    ("遊戲重磅VGC", "https://www.videogameschronicle.com/feed/", 8, "首發"),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 8, "首發"),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 12, "首發"),
    ("旗艦手機GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3", 8, "首發"),
    ("科技文化TheVerge", "https://www.theverge.com/rss/index.xml", 12, "首發"),
    ("黑科技Futurism", "https://futurism.com/feed", 8, "首發"),
    ("太空探索Space", "https://www.space.com/feeds/all", 5, "首發"),
    ("NASA官方發布", "https://www.nasa.gov/news-release/feed/", 4, "首發"),
    ("巨頭八卦TMZ", "https://www.tmz.com/rss.xml", 6, "首發"),
    ("好萊塢快訊Deadline", "https://deadline.com/feed/", 8, "首發"),
    ("電影娛樂Variety", "https://variety.com/feed/", 6, "首發"),
    ("韓娛快訊Soompi", "https://www.soompi.com/feed", 5, "首發"),
    ("音樂快訊Billboard", "https://www.billboard.com/feed/", 5, "首發"),
    ("全球特大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 3, "首發"),
]

TRIVIA_FEEDS = [
    ("泛科學PanSci", "https://pansci.asia/feed", 6, "彩蛋"),
    ("科學奇聞LiveScience", "https://www.livescience.com/feeds/all", 6, "彩蛋"),
    ("科技新知ScienceAlert", "https://www.sciencealert.com/feed", 6, "彩蛋"),
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
PTT_COOKIES = {"over18": "1"}

STOP_BIGRAMS = {
    "報導", "表示", "曝光", "公開", "消息", "最新", "今天", "今日", "美國", "台灣", "日本",
    "官方", "發布", "宣布", "正式", "登場", "引發", "網友", "熱議", "新聞", "快訊", "時間",
}
STOP_EN = {"the", "and", "for", "with", "from", "that", "this", "new", "news", "ptt", "http", "https", "com", "www"}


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


def extract_topic_tokens(text):
    tokens = set()
    for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()):
        if w not in STOP_EN and not w.isdigit():
            tokens.add(w)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in STOP_BIGRAMS:
                tokens.add(bg)
    return tokens


def is_duplicate_topic(cand_text, past_texts):
    cand_toks = extract_topic_tokens(cand_text)
    if len(cand_toks) < 3:
        return False
    for past in past_texts:
        past_toks = extract_topic_tokens(past)
        if len(past_toks) < 3:
            continue
        shared = cand_toks & past_toks
        ratio = len(shared) / min(len(cand_toks), len(past_toks))
        if len(shared) >= 4 or (len(shared) >= 3 and ratio >= 0.30):
            return True
    return False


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


def match_vip(title, vip_list):
    low_t = title.lower()
    for kw in vip_list:
        if kw in NOISY_VIP_WORDS:
            continue
        if kw.lower() in low_t:
            return kw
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


def fetch_ptt_board(cfg, seen_set, vip_list, max_hours=MAX_AGE_HOURS):
    name, board, min_push, pages = cfg
    items = []
    skip_prefix = ("[公告]", "[板務]", "[水桶]", "[協尋]", "[發錢]", "[徵求]", "[贈送]", "[置底]")
    url = f"https://www.ptt.cc/bbs/{board}/index.html"
    seen_links = set()

    try:
        for page_idx in range(pages):
            resp = requests.get(url, headers=HEADERS, cookies=PTT_COOKIES, timeout=12)
            if resp.status_code != 200:
                return items, f"[PTT異常] {name} -> HTTP {resp.status_code}"
            page_html = resp.text
            body_html = page_html.split('<div class="r-list-sep">')[0] if page_idx == 0 else page_html

            for blk in body_html.split('<div class="r-ent">')[1:]:
                nm = re.search(r'<div class="nrec">\s*<span[^>]*>([^<]+)</span>', blk)
                nrec_raw = nm.group(1).strip() if nm else ""
                if nrec_raw == "爆":
                    push_num, push_label = 100, "PTT爆文"
                elif nrec_raw.isdigit():
                    push_num, push_label = int(nrec_raw), f"{nrec_raw}推"
                else:
                    continue
                if push_num < min_push:
                    continue

                tm = re.search(r'<div class="title">\s*<a href="([^"]+)">([^<]+)</a>', blk)
                if not tm:
                    continue
                href = "https://www.ptt.cc" + tm.group(1).strip()
                title = html.unescape(tm.group(2)).strip()
                if href in seen_links:
                    continue
                seen_links.add(href)

                if any(title.startswith(p) for p in skip_prefix):
                    continue
                if title.startswith("Re:") and push_num < 80:
                    continue

                ts_m = re.search(r"M\.(\d+)\.", href)
                if ts_m and ((time.time() - int(ts_m.group(1))) / 3600) > max_hours:
                    continue

                uid = f"ptt::{href}"
                if uid in seen_set:
                    continue
                items.append({
                    "uid": uid,
                    "source": name,
                    "track_hint": "炸鍋",
                    "traffic": push_label,
                    "vip_hit": match_vip(title, vip_list),
                    "title": title,
                    "link": href,
                    "rss_summary": "",
                    "image_url": "",
                    "youtube_url": "",
                    "priority": 1 if push_num >= 80 else 2,
                })

            prev_m = re.search(r'<a class="btn wide" href="(/bbs/[^"]+/index\d+\.html)">&lsaquo; 上頁</a>', page_html)
            if not prev_m:
                break
            url = "https://www.ptt.cc" + prev_m.group(1)

        return items, f"[PTT正常] {name} -> 收錄 {len(items)} 則爆文"
    except Exception as e:
        return items, f"[PTT失敗] {name}: {e}"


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
                traffic = entry.get("ht_approx_traffic") or tmap.get(title) or ("250+讚" if "hnrss.org" in url else "")
                items.append({
                    "uid": uid, "source": name, "track_hint": track,
                    "traffic": str(traffic).strip(), "vip_hit": match_vip(title, vip_list),
                    "title": title, "link": link, "priority": 2 if traffic else 3,
                    **extract_rss_media(entry, link),
                })
                added += 1
        return items, f"[正常] {name} -> 共 {len(feed.entries)} 則，收錄 {added} 則"
    except Exception as e:
        return items, f"[連線失敗] {name}: {e}"


def fetch_feeds_parallel(feeds, seen_set, vip_list, max_hours=MAX_AGE_HOURS, include_ptt=False):
    all_items = []
    with ThreadPoolExecutor(max_workers=14) as ex:
        futs = [ex.submit(fetch_single_feed, cfg, seen_set, vip_list, max_hours) for cfg in feeds]
        if include_ptt:
            futs.extend(ex.submit(fetch_ptt_board, cfg, seen_set, vip_list, max_hours) for cfg in PTT_BOARDS)
        for f in futs:
            items, log = f.result()
            print(log)
            all_items.extend(items)
    all_items.sort(key=lambda x: (0 if x["vip_hit"] else x.get("priority", 3)))
    return all_items


def fetch_extra_coverage(query):
    if not query:
        return ""
    snippets = []
    for hl, gl, ceid in (("zh-TW", "TW", "TW:zh-Hant"), ("en-US", "US", "US:en")):
        try:
            u = f"https://news.google.com/rss/search?q={quote_plus(query)}+when:1d&hl={hl}&gl={gl}&ceid={ceid}"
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


def extract_ptt_context(url):
    ctx = {"full_text": "", "image_url": "", "youtube_url": ""}
    try:
        resp = requests.get(url, headers=HEADERS, cookies=PTT_COOKIES, timeout=10)
        if resp.status_code != 200:
            return ctx
        page = resp.text
        m = re.search(r'<div id="main-content"[^>]*>(.*?)</div>\s*(?:<div id="article-polling"|<script)', page, re.S)
        main_html = m.group(1) if m else page

        parts = main_html.split("※ 發信站:")
        raw_body = re.sub(r'<div class="article-metaline.*?</div>\s*</div>', " ", parts[0], flags=re.S)
        body_text = strip_html(raw_body)[:2200]

        pushes = []
        for pm in re.finditer(r'<span class="f3 push-content">:\s*(.*?)</span>', main_html):
            ptxt = strip_html(pm.group(1))
            if len(ptxt) >= 6:
                pushes.append(ptxt)
            if len(pushes) >= 12:
                break
        if pushes:
            body_text += "\n\n【PTT 熱門推文補充】\n" + "\n".join(f"- {p}" for p in pushes)
        ctx["full_text"] = body_text

        ctx["youtube_url"] = find_youtube_url(main_html)
        for im in re.finditer(r'https?://[^\s"\'<>]+\.(?:jpg|jpeg|png|webp)', parts[0], re.I):
            img_u = im.group(0)
            if is_valid_image(img_u):
                ctx["image_url"] = img_u
                break
    except Exception as e:
        print(f"[PTT抓全文略過] {url}: {e}")
    return ctx


def fetch_article_context(item, search_query=""):
    url = item.get("link", "")
    if "ptt.cc/bbs/" in url:
        ctx = extract_ptt_context(url)
    else:
        ctx = {"full_text": item.get("rss_summary", ""), "image_url": item.get("image_url", ""), "youtube_url": item.get("youtube_url", "")}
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
        data["vip_watchlist"] = [x for x in data["vip_watchlist"] if x not in NOISY_VIP_WORDS]
        existing = {x.lower() for x in data["vip_watchlist"]}
        for kw in DEFAULT_VIP_WATCHLIST:
            if kw.lower() not in existing:
                data["vip_watchlist"].append(kw)
                existing.add(kw.lower())
        data["vip_seed_ver"] = VIP_SEED_VER
    return data, False


def save_state(state):
    cutoff = time.time() - EVENT_MEMORY_HOURS * 3600
    state["seen_uids"] = state["seen_uids"][-5000:]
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
            state["vip_watchlist"] = [x for x in g["vip_watchlist"] if x not in NOISY_VIP_WORDS]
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


def stage1_dual_track_hunt(items, state):
    lines = []
    for i, it in enumerate(items):
        tags = [it["source"]]
        if it.get("vip_hit"):
            tags.append(f"👑VIP加權:{it['vip_hit']}")
        if it.get("traffic"):
            tags.append(f"熱度:{it['traffic']}")
        lines.append(f"{i}. [{' | '.join(tags)}] {it['title']}")

    history = "\n".join(
        f"- [{e.get('category', '')}] {e.get('headline', '')}（原標：{e.get('raw_title', '')[:30]}）"
        for e in state["sent_events"][-50:]
    ) or "（無）"
    likes = "\n".join(f"- {x}" for x in state["taste"]["likes"][-15:]) or "（尚無）"
    dislikes = "\n".join(f"- {x}" for x in state["taste"]["dislikes"][-15:]) or "（尚無）"

    prompt = f"""你是「極簡寧缺勿濫情報獵人」，替台灣關注科技、遊戲、影視動漫與台灣即時大事的用戶篩選真正值得立刻推播的頭條（達 {MIN_HYPE_SCORE}～10 分才放行）。

【第一鐵則：絕不湊數、只取頭條】：
- 本輪全網就算有 300 則新聞，也只挑出**最重磅的 1～2 則**；若全部都很平淡，直接回傳 `[]`！嚴禁為了填滿額度把普通新聞拉高分。

【第二鐵則：同事件嚴格去重（單批＋跨批）】：
- **同批去重**：同一事件（例如同一場黃仁勳聽證會、同一部動畫 PV、同一項產品發表）即使有 10 家媒體與 PTT 同時報導，**整批最多只能選 1 則最具代表性的一手來源**，其餘同事件報導一律給 0 分剔除！
- **跨批去重**：凡是下方【已推播近期事件】已經報過的同一事件，任何其他媒體的補報、不同角度轉述或延遲翻譯，**一律給 5.0 分以下擋掉**，除非出現隔日全新場次或重大突發反轉。

【用戶口味偏好】：
- 高分偏好（同類加分）：
{likes}
- 降分排除（同類降分）：
{dislikes}

【👑 VIP 加權規則】：標記「👑VIP加權」僅代表可酌情 +0.4 分，**絕不無條件保送**，一樣受「同事件去重」與「禁二手舊聞」限制。

【8.4～10 分必搶範圍】：
1. **台灣突發大事與社群爆點**：PTT 八卦／希洽爆文涉及的台灣重大政治社會事件、台灣遊戲圈或實況圈突發大事。
2. **矽谷巨頭與科技變局**：馬斯克/SpaceX/Tesla/輝達/OpenAI/Anthropic/蘋果的重大併購、產品發表、AI 實質突破、監管衝突或黑科技。
3. **動漫、影視與重映特典**：熱門動畫新季 PV／定檔、經典動畫電影台灣重映、漫威／蜘蛛人等大片預告或爆料、台灣影城限量特典開搶、YOASOBI 等日音來台搶票。
4. **遊戲與高 CP 3C**：GTA6、三角洲行動、魔物獵人、艾爾登法環、黑神話等大作外洩或正式消息；Steam/Epic 3A 限免或史低；POCO、Nothing Phone、旗艦機與重磅降噪耳機發表或台灣跳水價。
5. **跨站共振＆熱度暴衝**：Google 熱搜暴衝（台 20,000+／美日韓 100,000+）、HN 高分熱議。

【過濾黑名單（給 7.0 分以下）】：PTT 純發洩廢文／純政治口水罵戰／角色生日賀文／梗圖文、幾天前舊聞的媒體補報、遊戲小修 Bug、普通折價券、藝人花邊、例行財報與小幅股價波動、球賽比分。

【已推播近期事件（嚴禁重複同主題）】：
{history}

回傳嚴格 JSON 陣列（最多回傳 2 筆不同主題；未達 {MIN_HYPE_SCORE} 分回傳 []）：
[{{"index": 編號整數, "score": 8.8, "track": "首發"或"炸鍋", "category": "2~4字分類", "reason": "一句話核心重點", "search_query": "3~5字核心關鍵字"}}]

【候選清單】：
{chr(10).join(lines)}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, list) else []


def stage2_briefing(item, ctx, pick, is_trivia=False):
    src_text = ctx["full_text"] or "（無詳細全文，請僅依標題與確鑿公開背景解析，絕不編造細節或誇大規格）"
    mode_desc = "深夜硬核科學／技術冷知識拆解" if is_trivia else f"「{pick.get('track', '首發')}軌」硬核情報簡報"
    vip_note = f"（👑 VIP 哨兵命中：{item['vip_hit']}，請明確點出跟該追蹤對象的關聯與最新進度）" if item.get("vip_hit") else ""

    prompt = f"""你是極簡硬核的科技、動漫影視與時事情報分析員，使用繁體中文（台灣用語）。
第一句直接切入事件核心，語氣冷靜、客觀、邏輯嚴謹、資訊密度高。

素材資訊（{mode_desc} {vip_note}）：
- 標題：{item['title']}
- 來源：{item['source']}
- 亮點：{pick.get('reason', '')}
- 多方內文與社群脈絡：
{src_text}

【絕對禁令】：
1. 嚴禁農場與情緒字眼：如「太扯、誇張、放大絕、地表最強、震撼、神作、史詩級、全知全能、賈維斯、瘋了」。
2. 嚴禁說書人口癖、打招呼與收尾：如「想像一下、各位、千萬別覺得、科幻電影成真、全面上線啦、掰掰」。
3. 嚴禁腦補或誇大原文沒寫的功能、數字、價格或日期；若來源是社群爆料／PTT 傳聞，務必如實標明「尚未獲官方證實」或「目前各方說法」。
4. 嚴禁使用 Markdown 星號（*）或井字號（#）。

【寫作結構（總計 250～360 字，分成 3 段，段落間空一行）】：
📌 第一段（核心事實與規格／時間點）：講清誰發布／發生了什麼、關鍵日期／地區／對象與核心內容。
⚠️ 第二段（硬限制、爭議點或底層脈絡）：優先抓出原文提到的硬體／系統門檻、使用限制、潛在坑點、消息真實性存疑處或背後商業／輿論關鍵；遇到專有名詞用一句大白話講透，絕不無腦吹捧。
🎯 第三段（實戰判斷／行動建議）：一句話講清對台灣關注者的實質影響，以及現在該做什麼（盯緊哪個時間點、檢查哪項權限、領取／搶票準備、先觀望等官方聲明或避雷）。

嚴格回傳 JSON 物件：
{{"category": "{pick.get('category', '硬核簡報')}", "headline": "26字以內事實型標題（主體＋關鍵動作＋重點，禁用驚嘆號與農場詞）", "story": "完整三段內文（用 \\n\\n 分段，禁用 Markdown 符號）", "youtube_query": "最適合搜 YouTube 官方影片、預告或事件解析的關鍵字"}}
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


def run_late_night_egg(state, seen_set, sent_count_now):
    if sent_count_now > 0:
        return
    tw_now = datetime.now(TW_TZ)
    today_str = tw_now.strftime("%Y-%m-%d")
    if not ((tw_now.hour == 22 and tw_now.minute >= 15) or tw_now.hour == 23):
        return
    if state.get("last_night_egg_date") == today_str:
        return

    today_events = [e for e in state["sent_events"] if e.get("date_tw") == today_str]
    if len(today_events) >= 3:
        bullets = "\n".join(f"• <b>[{html.escape(e['category'])}]</b> {html.escape(e['headline'])}" for e in today_events[-8:])
        reply_tg(f"🌙 <b>今日情報簡報彙整（{today_str}）</b>\n\n{bullets}\n\n💬 回覆任一卡片可直接追問細節，或回「讚／水」調整權重。")
        state["last_night_egg_date"] = today_str
        print("[深夜回顧] 已發送今日彙整。")
        return

    print("[深夜彩蛋] 今日偏安靜，啟動硬核科學／技術知性選題...")
    trivia_items = fetch_feeds_parallel(TRIVIA_FEEDS, seen_set, [], max_hours=72, include_ptt=False)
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
    story = stage2_briefing(item, ctx, pick, is_trivia=True)
    if story.get("story"):
        cat, head, body, mids = send_story_to_telegram(story, item, ctx, "🌙 深夜新知")
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "raw_title": item["title"], "summary": body[:120],
            "context": (body + "\n" + ctx["full_text"][:500])[:900], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        push_event_to_gas(ev)
        state["seen_uids"].append(item["uid"])
        state["last_night_egg_date"] = today_str
        print(f"[深夜新知] 已推播：{head}")


def main():
    state, is_first_run = load_state()
    sync_from_gas(state)

    seen_set = set(state["seen_uids"])
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    new_items = fetch_feeds_parallel(FEEDS, seen_set, state["vip_watchlist"], include_ptt=True)

    recent_texts = [
        f"{e.get('headline', '')} {e.get('raw_title', '')} {e.get('summary', '')}"
        for e in state["sent_events"][-35:]
    ]

    sent_count = 0
    if new_items:
        batch = new_items[:280]
        picks = stage1_dual_track_hunt(batch, state)
        print(f"[海選結果] {json.dumps(picks, ensure_ascii=False)}")

        valid_picks = []
        used = set()
        for pick in picks:
            try:
                idx, score = int(pick.get("index", -1)), float(pick.get("score", 0))
            except (TypeError, ValueError):
                continue
            if score >= MIN_HYPE_SCORE and 0 <= idx < len(batch) and idx not in used:
                used.add(idx)
                valid_picks.append((score, idx, pick))

        valid_picks.sort(key=lambda x: (-x[0], 0 if batch[x[1]]["vip_hit"] else 1))

        for score, idx, pick in valid_picks:
            if sent_count >= MAX_ALERTS_PER_RUN:
                break
            item = batch[idx]
            cand_sig = f"{item['title']} {pick.get('reason', '')}"
            if is_duplicate_topic(cand_sig, recent_texts):
                print(f"[同事件去重擋下] {item['title'][:40]}")
                continue

            ctx = fetch_article_context(item, str(pick.get("search_query", "")).strip())
            story = stage2_briefing(item, ctx, pick)
            if not story.get("story"):
                continue

            badge = "👑 VIP 哨兵" if item.get("vip_hit") else ("⚡ 搶先情報" if pick.get("track") == "首發" else "🔥 全網炸鍋")
            cat, head, body, mids = send_story_to_telegram(story, item, ctx, badge)
            ev = {
                "ts": int(time.time()), "date_tw": today_str, "category": cat,
                "headline": head, "raw_title": item["title"], "summary": body[:120],
                "context": (body + "\n" + ctx["full_text"][:500])[:900], "msg_ids": mids,
            }
            state["sent_events"].append(ev)
            recent_texts.append(f"{head} {item['title']} {body[:120]}")
            push_event_to_gas(ev)
            sent_count += 1
            print(f"[已推播-{badge}] ({score}分) {head}")

        for item in new_items:
            state["seen_uids"].append(item["uid"])

    if is_first_run and sent_count == 0:
        reply_tg("✅ 極速硬核情報雷達已啟動（單則即時推播＋同事件自動去重）。支援回覆「讚／水」調教、回覆卡片追問與 <code>/vip</code> 管理。")

    run_late_night_egg(state, set(state["seen_uids"]), sent_count)
    save_state(state)
    print(f"本次掃描 {len(new_items)} 則新訊，推播 {sent_count} 則簡報。")


if __name__ == "__main__":
    main()
