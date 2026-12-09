import calendar
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import quote_plus

import feedparser
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()
GAS_WEBHOOK_URL = os.environ.get(
    "GAS_WEBHOOK_URL",
    "https://script.google.com/macros/s/AKfycbwMfe27gc5-gWK9Y-w7n-fLuoGwLLujlvB3P43bMVcVmeQiW9qjZw0gmAPE5cYbs_ek/exec",
).strip()

SEEN_FILE = "seen.json"
EVENT_MEMORY_HOURS = 72
CATEGORY_COOLDOWN_HOURS = 3
MIN_HYPE_SCORE = 8.2
BREAKING_SCORE = 9.0
MAX_ALERTS_PER_RUN = 1
MAX_BREAKING_ALERTS = 2
VIP_SEED_VER = 4
TW_TZ = timezone(timedelta(hours=8))

# VIP 只留「具體作品 / 型號 / 實質掉落物」，踢除泛用大公司避免企業公關與資安稿洗版
DEFAULT_VIP_WATCHLIST = [
    "GTA 6", "GTA6", "三角洲行動", "Delta Force", "魔物獵人", "艾爾登法環", "黑神話",
    "復仇者聯盟", "Avengers", "蜘蛛人", "Spider-Verse", "威秀特典", "IMAX海報", "首週特典",
    "獵人", "死神", "咒術迴戰", "葬送的芙莉蓮", "一拳超人", "YOASOBI",
    "POCO", "Nothing Phone", "IShowSpeed", "MrBeast",
]

# 自動靜音泛用大公司與雜訊詞的 VIP 保送權（就算 GAS 雲端表還留著也不會觸發保送）
MUTED_VIP_LOWER = {
    "海報", "特典", "openai", "輝達", "nvidia", "馬斯克", "musk", "spacex", "tesla", "anthropic", "蘋果", "apple"
}

# === 軌道零：PTT 即時爆文直連 ===
PTT_BOARDS = [
    ("PTT八卦爆文", "Gossiping", 60, 3, "zh_breaking", 4),
    ("PTT希洽爆文", "C_Chat", 35, 3, "global_geek", 10),
    ("PTT電影爆文", "movie", 25, 2, "global_geek", 10),
]

# 格式：(名稱, URL, 單次上限, 軌道, 分池, 時窗小時)
FEEDS = [
    # === 池一：台灣突發、高純度災難與熱搜（砍掉枯燥政治/兩岸/例行財經） ===
    ("中央社-社會", "https://feeds.feedburner.com/rsscna/social", 10, "首發", "zh_breaking", 4),
    ("中央社-國際", "https://feeds.feedburner.com/rsscna/intworld", 10, "首發", "zh_breaking", 4),
    ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", 8, "首發", "zh_breaking", 6),
    ("ETtoday即時", "https://feeds.feedburner.com/ettoday/realtime", 10, "熱度", "zh_breaking", 4),
    ("台灣熱搜Trends", "https://trends.google.com/trending/rss?geo=TW", 10, "熱度", "zh_breaking", 6),
    ("全球特大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 3, "首發", "zh_breaking", 6),

    # === 池二：酷東西、反直覺奇聞、AI 開源神器與玩家神展開 ===
    ("Reddit反直覺奇聞", "https://www.reddit.com/r/Damnthatsinteresting/top/.rss?t=day", 8, "熱度", "global_geek", 12),
    ("Reddit未來AI突破", "https://www.reddit.com/r/singularity/top/.rss?t=day", 8, "熱度", "global_geek", 12),
    ("Reddit遊戲爆點", "https://www.reddit.com/r/gaming/top/.rss?t=day", 8, "熱度", "global_geek", 12),
    ("HN科技高分榜(250+讚)", "https://hnrss.org/frontpage?points=250", 10, "熱度", "global_geek", 12),
    ("美國熱搜Trends", "https://trends.google.com/trending/rss?geo=US", 6, "熱度", "global_geek", 10),
    ("日本熱搜Trends", "https://trends.google.com/trending/rss?geo=JP", 8, "熱度", "global_geek", 10),
    ("科技文化TheVerge", "https://www.theverge.com/rss/index.xml", 10, "首發", "global_geek", 10),
    ("科技創投TechCrunch", "https://techcrunch.com/feed/", 8, "首發", "global_geek", 10),
    ("黑科技Futurism", "https://futurism.com/feed", 8, "首發", "global_geek", 10),
    ("太空探索Space", "https://www.space.com/feeds/all", 5, "首發", "global_geek", 12),
    ("免費AI神器與開源", f"https://news.google.com/rss/search?q={quote_plus('(開源 AI OR 免費 AI 工具 OR 本地部署 OR AI 新功能) (發布 OR 免費 OR 開放 OR 實測) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發", "global_geek", 10),

    # === 池二：日本動漫、影視美漫與特典 ===
    ("巴哈GNN直連", "https://gnn.gamer.com.tw/rss.xml", 12, "首發", "global_geek", 10),
    ("日本AnimeAnime", "https://animeanime.jp/rss/index.rdf", 10, "首發", "global_geek", 10),
    ("日本ComicNatalie", f"https://news.google.com/rss/search?q={quote_plus('site:natalie.mu/comic when:1d')}&hl=ja&gl=JP&ceid=JP:ja", 8, "首發", "global_geek", 10),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 8, "首發", "global_geek", 10),
    ("美漫爆料TheDirect", "https://thedirect.com/rss", 8, "首發", "global_geek", 10),
    ("美漫電影ComicBook", "https://comicbook.com/feed/", 8, "首發", "global_geek", 10),
    ("台灣電影重映與特典", f"https://news.google.com/rss/search?q={quote_plus('(威秀 OR IMAX OR 采昌 OR 木棉花 OR 車庫娛樂) (重映 OR 特典 OR 預售票 OR 海報 OR 劇場版) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發", "global_geek", 10),
    ("熱門動漫PV與演唱會", f"https://news.google.com/rss/search?q={quote_plus('(動畫 OR 劇場版 OR PV公開 OR 台灣上映 OR 來台開唱) (定檔 OR 公開 OR 搶票 OR 重映 OR 續篇) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發", "global_geek", 10),

    # === 池二：遊戲、3C 跳水與限免好康 ===
    ("3A限免與超狂聯名", f"https://news.google.com/rss/search?q={quote_plus('(Steam 限免 OR Epic 限免 OR 破盤史低 OR 麥當勞 聯名 OR 肯德基 聯名 OR 怪物彈珠 合作 OR 貓咪大戰爭 合作) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發", "global_geek", 10),
    ("手機耳機3C重磅", f"https://news.google.com/rss/search?q={quote_plus('(POCO OR Nothing Phone OR 旗艦手機 OR 降噪耳機 OR Sony耳機 OR Soundcore) (發表 OR 台灣上市 OR 規格 OR 外洩 OR 跳水) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發", "global_geek", 10),
    ("旗艦手機GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3", 6, "首發", "global_geek", 10),
    ("實況網紅Dexerto", "https://www.dexerto.com/feed/", 8, "首發", "global_geek", 10),
    ("遊戲秘辛InsiderGaming", "https://insider-gaming.com/feed/", 8, "首發", "global_geek", 10),
    ("遊戲重磅VGC", "https://www.videogameschronicle.com/feed/", 8, "首發", "global_geek", 10),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 6, "首發", "global_geek", 10),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 10, "首發", "global_geek", 10),

    # === 池二：YouTube 官方必爆頻道 ===
    ("YT官方-Marvel", "https://www.youtube.com/feeds/videos.xml?channel_id=UCvC4D8onUfXzvjTOM-dBfEA", 4, "首發", "global_geek", 12),
    ("YT官方-MrBeast", "https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA", 3, "首發", "global_geek", 12),
    ("YT官方-IShowSpeed", "https://www.youtube.com/feeds/videos.xml?channel_id=UCWsDFcIhY2DBi3GB5uykGXA", 4, "首發", "global_geek", 12),
]

TRIVIA_FEEDS = [
    ("泛科學PanSci", "https://pansci.asia/feed", 6, "彩蛋", "trivia", 72),
    ("科學奇聞LiveScience", "https://www.livescience.com/feeds/all", 6, "彩蛋", "trivia", 72),
    ("科技新知ScienceAlert", "https://www.sciencealert.com/feed", 6, "彩蛋", "trivia", 72),
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
REDDIT_HEADERS = {"User-Agent": "python:personal-news-radar:v4.0 (by /u/radar_bot)"}
PTT_COOKIES = {"over18": "1"}

STOP_BIGRAMS = {
    "報導", "表示", "曝光", "公開", "消息", "最新", "今天", "今日", "美國", "台灣", "日本",
    "官方", "發布", "宣布", "正式", "登場", "引發", "網友", "熱議", "新聞", "快訊", "時間",
    "動畫", "電影", "劇場", "場版", "預告", "上映", "人工", "工智", "智慧", "模型", "遊戲",
    "手機", "推出", "發表", "系統", "平台", "公司", "市場", "確定", "預計", "全新", "後續",
    "巨頭", "技術", "服務", "功能", "全球", "目前", "將推", "聯手",
}
STOP_EN = {"the", "and", "for", "with", "from", "that", "this", "new", "news", "ptt", "http", "https", "com", "www", "will", "says", "after", "over", "into", "about", "what", "when"}
GENERIC_IMG_HINTS = ("logo", "default", "placeholder", "og-image", "og_image", "share", "avatar", "icon", "banner", "brand")

TW_TERM_MAP = [
    ("萬億美元", "兆美元"),
    ("萬億元", "兆元"),
    ("萬億", "兆"),
    ("人工智能", "AI"),
    ("數據防護", "資料防護"),
    ("數據庫", "資料庫"),
    ("數據", "資料"),
    ("視頻", "影片"),
    ("軟件", "軟體"),
    ("硬件", "硬體"),
    ("網絡", "網路"),
    ("信息", "資訊"),
    ("質量", "品質"),
    ("項目", "專案"),
    ("用戶", "使用者"),
    ("優化", "最佳化"),
]

_FONT_CACHE = {}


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


def normalize_tw_terms(text):
    s = str(text or "")
    for src, dst in TW_TERM_MAP:
        s = s.replace(src, dst)
    return s


def clean_card_text(text):
    s = normalize_tw_terms(text)
    s = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def auto_bold_numbers(text):
    """若 AI 偷懶沒加粗體，自動幫關鍵數字、日期、金額與倍率加上粗體"""
    if "**" in text:
        return text
    pat = r"(\d{4}[./年]\d{1,2}(?:[./月]\d{1,2}日?)?|\d{1,2}月\d{1,2}日|\d+(?:\.\d+)?\s*(?:%|倍|折|元|美元|兆|億|萬|死|傷|小時|天|週|個月|年|GB|TB|fps|Hz))"
    return re.sub(pat, r"**\1**", text, count=2)


def md_bold_to_html(text):
    t = auto_bold_numbers(normalize_tw_terms(str(text or "").strip()))
    esc = html.escape(t)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)


def strip_md_stars(text):
    return re.sub(r"\*\*(.+?)\*\*", r"\1", normalize_tw_terms(str(text or ""))).strip()


def format_age(age_mins):
    if age_mins is None:
        return "剛收錄"
    if age_mins < 60:
        return f"{max(1, age_mins)}分前"
    return f"{age_mins / 60:.1f}小時前"


def extract_topic_tokens(text):
    en_toks, zh_toks = set(), set()
    for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()):
        if w not in STOP_EN and not w.isdigit():
            en_toks.add(w)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in STOP_BIGRAMS:
                zh_toks.add(bg)
    return en_toks, zh_toks


def is_duplicate_topic(cand_text, past_texts):
    cand_en, cand_zh = extract_topic_tokens(cand_text)
    cand_all = cand_en | cand_zh
    if len(cand_all) < 2:
        return False
    for past in past_texts:
        past_en, past_zh = extract_topic_tokens(past)
        past_all = past_en | past_zh
        if len(past_all) < 2:
            continue
        shared_en = cand_en & past_en
        shared_all = cand_all & past_all
        ratio = len(shared_all) / min(len(cand_all), len(past_all))
        # 雙實體同撞（例如 openai + anthropic）再加任意 1 個共同詞就直接攔截
        if len(shared_en) >= 2 and len(shared_all) >= 3:
            return True
        if len(shared_all) >= 4 or (len(shared_all) >= 3 and ratio >= 0.25):
            return True
    return False


def is_valid_image(url):
    if not url or not url.startswith("http"):
        return False
    low = url.lower()
    return not any(k in low for k in ("googleusercontent.com", "news.google.com", "gstatic.com", ".svg", "1x1", "pixel", "blank.gif", "redd.it/award"))


def normalize_image_url(url):
    if not url or not is_valid_image(url):
        return ""
    base = url.split("?", 1)[0].split("#", 1)[0].strip().lower()
    if any(k in base for k in GENERIC_IMG_HINTS):
        return ""
    return re.sub(r"[-_]\d{3,4}x\d{3,4}(?=\.[a-z]+$)", "", base)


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
        if kw.strip().lower() in MUTED_VIP_LOWER:
            continue
        if kw.lower() in low_t:
            return kw
    return ""


# ==========================================
# 自動字卡繪製模組（支援 | 黃金斷行＋無圖 4:3 大字卡）
# ==========================================

def find_cjk_font_spec(bold=True):
    key = "bold" if bold else "reg"
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    candidates = []
    for root_dir in ("/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts")):
        if not os.path.isdir(root_dir):
            continue
        for cur, _, files in os.walk(root_dir):
            for fn in files:
                low = fn.lower()
                if not low.endswith((".ttc", ".otf", ".ttf")):
                    continue
                if any(k in low for k in ("notosanscjk", "notosanstc", "sourcehansans", "pingfang", "msjh", "wqy")):
                    score = 0
                    if "sans" in low:
                        score += 20
                    if "tc" in low:
                        score += 15
                    if bold and any(w in low for w in ("bold", "heavy", "black", "medium")):
                        score += 12
                    if (not bold) and any(w in low for w in ("regular", "medium")):
                        score += 12
                    candidates.append((score, os.path.join(cur, fn)))

    candidates.sort(key=lambda x: -x[0])
    for _, path in candidates:
        if path.lower().endswith(".ttc"):
            best_idx = 0
            for idx in range(6):
                try:
                    f = ImageFont.truetype(path, 36, index=idx)
                    if "TC" in " ".join(f.getname()).upper():
                        best_idx = idx
                        break
                except Exception:
                    break
            _FONT_CACHE[key] = (path, best_idx)
            return _FONT_CACHE[key]
        try:
            ImageFont.truetype(path, 36)
            _FONT_CACHE[key] = (path, 0)
            return _FONT_CACHE[key]
        except Exception:
            continue

    _FONT_CACHE[key] = (None, 0)
    return _FONT_CACHE[key]


def load_font(size, bold=True):
    path, idx = find_cjk_font_spec(bold=bold)
    if path:
        try:
            return ImageFont.truetype(path, size, index=idx)
        except Exception:
            pass
    return ImageFont.load_default()


def pick_theme_color(badge, category):
    mix = f"{badge} {category}"
    if "VIP" in mix:
        return (245, 158, 11), (18, 18, 22)      # 金色＋黑字
    if any(k in mix for k in ("炸鍋", "PTT", "台灣", "突發", "社會", "地震", "災難", "好康", "限免")):
        return (239, 68, 68), (255, 255, 255)    # 紅色＋白字
    if any(k in mix for k in ("動漫", "遊戲", "影視", "電影", "實況", "音樂", "娛樂", "漫威")):
        return (168, 85, 247), (255, 255, 255)   # 紫色＋白字
    if any(k in mix for k in ("AI", "科技", "黑科技", "3C", "手機", "耳機", "開源", "太空", "新知")):
        return (59, 130, 246), (255, 255, 255)   # 科技藍＋白字
    return (16, 185, 129), (255, 255, 255)       # 翡翠綠＋白字


def wrap_segment_px(draw, text, font, max_w):
    tokens = re.findall(r"[A-Za-z0-9_.\-%+:/]+|\s+|.", text)
    lines, cur = [], ""
    for tok in tokens:
        test = cur + tok
        if draw.textlength(test, font=font) <= max_w:
            cur = test
        else:
            if cur.strip():
                lines.append(cur.strip())
                cur = tok.lstrip()
            else:
                lines.append(tok[:18])
                cur = ""
    if cur.strip():
        lines.append(cur.strip())
    return lines


def wrap_card_title(draw, text, font, max_w, max_lines=2):
    """優先尊重 AI 提供的 | 黃金換行點，避免把詞彙硬切開"""
    segments = [s.strip() for s in text.split("|") if s.strip()]
    lines = []
    for seg in segments:
        lines.extend(wrap_segment_px(draw, seg, font, max_w))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def fetch_source_photo(img_url):
    if not img_url or not is_valid_image(img_url):
        return None
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=10)
        if r.status_code != 200 or len(r.content) < 4000:
            return None
        im = Image.open(BytesIO(r.content)).convert("RGBA")
        if im.width < 260 or im.height < 150:
            return None
        return im
    except Exception as e:
        print(f"[原圖下載略過] {e}")
        return None


def draw_pill(draw, x, y, text, font, fill, text_color, pad_x=24, pad_y=12, outline=None):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w, h = int(tw + pad_x * 2), int(th + pad_y * 2)
    draw.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=fill, outline=outline, width=2 if outline else 0)
    tx = x + pad_x - bbox[0]
    ty = y + (h - th) / 2 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=text_color)
    return w, h


def build_visual_card(story_data, item, ctx, badge):
    try:
        font_path, _ = find_cjk_font_spec(bold=True)
        if not font_path:
            return None

        cat_clean = clean_card_text(story_data.get("category") or "重磅快訊")[:8]
        cred_clean = clean_card_text(story_data.get("credibility") or "一手快訊")[:8]
        title_clean = clean_card_text(story_data.get("card_title") or story_data.get("headline") or item["title"])
        stat_clean = clean_card_text(story_data.get("card_stat") or "")[:16]
        source_clean = clean_card_text(item.get("source", ""))[:18]
        accent_rgb, accent_txt = pick_theme_color(badge, cat_clean)

        src_im = fetch_source_photo(ctx.get("image_url", ""))
        has_photo = src_im is not None

        # 有圖用 1280x760 寬幅，無圖改 1200x840 大字海報比例（手機閱讀更醒目）
        W, H = (1280, 760) if has_photo else (1200, 840)

        if has_photo:
            canvas = ImageOps.fit(src_im, (W, H), method=Image.Resampling.LANCZOS)
            grad = Image.new("RGBA", (1, H), (0, 0, 0, 0))
            for y in range(H):
                p = y / H
                if p < 0.22:
                    a = int(130 * (1 - p / 0.22))
                elif p < 0.40:
                    a = 15
                else:
                    t = (p - 0.40) / 0.60
                    a = int(15 + 232 * (t ** 1.25))
                grad.putpixel((0, y), (8, 12, 20, min(248, a)))
            canvas = Image.alpha_composite(canvas, grad.resize((W, H), Image.Resampling.BILINEAR))
        else:
            bg_grad = Image.new("RGBA", (1, H), (0, 0, 0, 0))
            for y in range(H):
                t = y / H
                bg_grad.putpixel((0, y), (int(12 + 12 * t), int(16 + 14 * t), int(26 + 18 * t), 255))
            canvas = bg_grad.resize((W, H), Image.Resampling.BILINEAR)

            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.ellipse([W - 440, -180, W + 180, 440], fill=(*accent_rgb, 42))
            od.rectangle([0, 0, 18, H], fill=(*accent_rgb, 255))
            canvas = Image.alpha_composite(canvas, overlay)

        draw = ImageDraw.Draw(canvas)
        pad_x = 68
        max_text_w = W - pad_x * 2

        f_pill = load_font(30 if has_photo else 34, bold=True)
        f_stat = load_font(34 if has_photo else 38, bold=True)
        f_title = load_font(66 if has_photo else 84, bold=True)
        f_foot = load_font(25, bold=False)

        badge_prefix = "VIP · " if "VIP" in badge else ("炸鍋 · " if "炸鍋" in badge else "")
        w1, _ = draw_pill(
            draw, pad_x, 48, f"{badge_prefix}{cat_clean}", f_pill,
            fill=(*accent_rgb, 245), text_color=(*accent_txt, 255),
        )
        draw_pill(
            draw, pad_x + w1 + 18, 48, cred_clean, f_pill,
            fill=(15, 23, 42, 205), text_color=(226, 232, 240, 255),
            outline=(148, 163, 184, 170),
        )

        max_lines = 2 if has_photo else 3
        lines = wrap_card_title(draw, title_clean, f_title, max_text_w, max_lines=max_lines)
        line_h = 88 if has_photo else 112
        total_title_h = len(lines) * line_h

        footer_y = H - 62
        title_start_y = (footer_y - 36 - total_title_h) if has_photo else (int((H - total_title_h) / 2) + 28)

        if stat_clean:
            stat_y = title_start_y - (78 if has_photo else 88)
            draw_pill(
                draw, pad_x, stat_y, stat_clean, f_stat,
                fill=(*accent_rgb, 245), text_color=(*accent_txt, 255),
                pad_x=24, pad_y=10,
            )

        y_cur = title_start_y
        for line in lines:
            draw.text((pad_x + 3, y_cur + 4), line, font=f_title, fill=(0, 0, 0, 210))
            draw.text((pad_x, y_cur), line, font=f_title, fill=(255, 255, 255, 255))
            y_cur += line_h

        tw_time = datetime.now(TW_TZ).strftime("%m/%d %H:%M")
        foot_left = f"來源：{source_clean}" if source_clean else "全知情報雷達"
        foot_right = f"RADAR · {tw_time}"
        draw.text((pad_x, footer_y), foot_left, font=f_foot, fill=(203, 213, 225, 225))
        rw = draw.textlength(foot_right, font=f_foot)
        draw.text((W - pad_x - rw, footer_y), foot_right, font=f_foot, fill=(148, 163, 184, 215))

        draw.rectangle([0, H - 6, W, H], fill=(*accent_rgb, 255))

        buf = BytesIO()
        canvas.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
        return buf.getvalue()
    except Exception as e:
        print(f"[字卡生成異常] {e}")
        return None


# ==========================================
# RSS / PTT 爬蟲與內容擷取模組
# ==========================================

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
        for m in re.finditer(r'(?:src|href)=["\'](https?://[^"\']+\.(?:jpg|jpeg|png|webp)[^"\']*)["\']', raw_html, re.I):
            u = html.unescape(m.group(1))
            if is_valid_image(u):
                img = u
                break
    return {
        "rss_summary": strip_html(raw_html)[:800],
        "image_url": img,
        "youtube_url": find_youtube_url(link) or find_youtube_url(raw_html),
    }


def fetch_ptt_board(cfg, seen_set, vip_list):
    name, board, min_push, pages, pool, max_hours = cfg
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
                age_mins = None
                if ts_m:
                    age_mins = max(0, int((time.time() - int(ts_m.group(1))) / 60))
                    if age_mins > max_hours * 60:
                        continue

                uid = f"ptt::{href}"
                if uid in seen_set:
                    continue
                items.append({
                    "uid": uid, "source": name, "track_hint": "炸鍋", "pool": pool,
                    "age_mins": age_mins, "traffic": push_label,
                    "vip_hit": match_vip(title, vip_list), "title": title,
                    "link": href, "rss_summary": "", "image_url": "", "youtube_url": "",
                    "priority": 1 if push_num >= 80 else 2,
                })

            prev_m = re.search(r'<a class="btn wide" href="(/bbs/[^"]+/index\d+\.html)">&lsaquo; 上頁</a>', page_html)
            if not prev_m:
                break
            url = "https://www.ptt.cc" + prev_m.group(1)

        return items, f"[PTT正常] {name} -> 收錄 {len(items)} 則爆文"
    except Exception as e:
        return items, f"[PTT失敗] {name}: {e}"


def fetch_single_feed(cfg, seen_set, vip_list, override_hours=None):
    name, url, limit, track, pool, feed_hours = cfg
    max_hours = override_hours if override_hours is not None else feed_hours
    items = []
    req_headers = REDDIT_HEADERS if "reddit.com" in url else HEADERS
    try:
        resp = requests.get(url, headers=req_headers, timeout=12)
        if resp.status_code != 200:
            return items, f"[異常] {name} -> HTTP {resp.status_code}"
        tmap = extract_trends_traffic_map(resp.text) if "trends.google.com" in url else {}
        feed = feedparser.parse(resp.content)
        if not feed.entries:
            return items, f"[無資料] {name}"
        added = 0
        for entry in feed.entries[:limit]:
            pt = entry.get("published_parsed") or entry.get("updated_parsed")
            if pt:
                age_mins = max(0, int((time.time() - calendar.timegm(pt)) / 60))
                if age_mins > max_hours * 60:
                    continue
            else:
                age_mins = None

            link, title = entry.get("link", "").strip(), entry.get("title", "").strip()
            uid = f"{title}::{link}"
            if title and uid not in seen_set:
                traffic = entry.get("ht_approx_traffic") or tmap.get(title) or ("Reddit熱榜" if "reddit.com" in url else ("250+讚" if "hnrss.org" in url else ""))
                is_wire = any(k in name for k in ("中央社", "BBC", "Reddit"))
                prio = 1 if is_wire else (2 if traffic else 3)
                items.append({
                    "uid": uid, "source": name, "track_hint": track, "pool": pool,
                    "age_mins": age_mins, "traffic": str(traffic).strip(),
                    "vip_hit": match_vip(title, vip_list), "title": title,
                    "link": link, "priority": prio,
                    **extract_rss_media(entry, link),
                })
                added += 1
        return items, f"[正常] {name} -> 共 {len(feed.entries)} 則，收錄 {added} 則"
    except Exception as e:
        return items, f"[連線失敗] {name}: {e}"


def fetch_feeds_parallel(feeds, seen_set, vip_list, override_hours=None, include_ptt=False):
    all_items = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(fetch_single_feed, cfg, seen_set, vip_list, override_hours) for cfg in feeds]
        if include_ptt:
            futs.extend(ex.submit(fetch_ptt_board, cfg, seen_set, vip_list) for cfg in PTT_BOARDS)
        for f in futs:
            items, log = f.result()
            print(log)
            all_items.extend(items)
    all_items.sort(key=lambda x: (0 if x["vip_hit"] else x.get("priority", 3), x.get("age_mins") if x.get("age_mins") is not None else 999))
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
        if url.startswith("http") and not any(d in url for d in ("news.google.com", "trends.google.com", "youtube.com", "youtu.be", "reddit.com")):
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


# ==========================================
# 狀態存取、GAS 同步與 Gemini 呼叫
# ==========================================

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
        data["vip_watchlist"] = [x for x in data["vip_watchlist"] if x.strip().lower() not in MUTED_VIP_LOWER]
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
            state["vip_watchlist"] = [x for x in g["vip_watchlist"] if x.strip().lower() not in MUTED_VIP_LOWER]
        for k in ("likes", "dislikes"):
            for item in g.get(k) or []:
                if item not in state["taste"][k]:
                    state["taste"][k].append(item)
        print(f"[GAS 同步成功] 有效VIP {len(state['vip_watchlist'])} 組 / 偏好 {len(state['taste']['likes'])}+{len(state['taste']['dislikes'])}")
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
        ("gemini-3.8-flash", 75),
        ("gemini-3.7-flash", 60),
        ("gemini-3.5-flash", 60),
        ("gemini-3.5-flash-lite", 60),
        ("gemini-flash-latest", 60),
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


# ==========================================
# 「眼冒金星」雙池海選 ＋ 全文終極安檢閃卡
# ==========================================

def build_history_text(state, limit=30):
    return "\n".join(
        f"- [{e.get('category', '')}] {e.get('headline', '')}（原標：{e.get('raw_title', '')[:32]}）"
        for e in state["sent_events"][-limit:]
    ) or "（無）"


def stage1_pool_hunt(items, state, pool_type):
    if not items:
        return []
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M")
    lines = []
    for i, it in enumerate(items):
        tags = [it["source"], format_age(it.get("age_mins"))]
        if it.get("vip_hit"):
            tags.append(f"👑VIP:{it['vip_hit']}")
        if it.get("traffic"):
            tags.append(f"熱度:{it['traffic']}")
        lines.append(f"{i}. [{' | '.join(tags)}] {it['title']}")

    history = build_history_text(state, 35)
    likes = "\n".join(f"- {x}" for x in state["taste"]["likes"][-15:]) or "（尚無）"
    dislikes = "\n".join(f"- {x}" for x in state["taste"]["dislikes"][-15:]) or "（尚無）"

    if pool_type == "zh_breaking":
        role_focus = """本池為【中文即時突發專線】。
只給高分的對象：真正會讓全台炸鍋的突發事件（強震／重大天災、全台大停電／網斷、極具反轉的荒謬社會奇案、PTT 爆文神展開）。
【嚴格封殺（給 5.5 分以下）】：一般火災車禍、沒有新意的悲慘事故、昨日舊案的媒體整理、政客口水戰、聽證會與企業安全宣示。"""
    else:
        role_focus = """本池為【眼冒金星・酷東西與娛樂專線】。
評分核心不是「嚴肅重要」，而是「**看了會不會眼睛一亮、想立刻截圖傳給朋友或點進去玩**」！
只給 8.2+ 高分的對象：
1. **立刻能玩的黑科技／開源 AI 神器**：家用電腦就能免費跑的逆天工具、讓人愣住的 AI 實測或新功能（非企業公關稿）。
2. **神作娛樂＆實質爽感好康**：GTA/大作/熱門動漫重磅 PV 或定檔、台灣影城限量特典、Steam/Epic 3A 限免或史低、高 CP 手機耳機跳水。
3. **反直覺奇聞與玩家神展開**：Reddit/HN 爆紅的硬核冷知識、超扯實況事件、讓人嘴角失守的真實神展開。
【嚴格封殺（給 5.5 分以下）】：企業資安防護宣示、B2B 合作、高層談判內幕、股市交易時間微調、例行財報、無聊政治官話、遊戲小修 Bug。"""

    prompt = f"""現在是台灣時間 {now_tw}。你是「多巴胺情報獵人」，幫 20 歲台灣大學生挑出真正會讓他眼睛發亮的消息。請從清單選出前 2 則不同事件並嚴格按下方尺標打分（平淡請誠實打 5～7 分，絕不灌水硬湊 8 分）。

{role_focus}

【絕對評分尺標（嚴禁灌水）】：
- **9.0～10.0 分（響鈴核彈）**：剛發生的全台重大突發、頂流遊戲/動漫無預警首播、超神免費工具/3A限免開搶。
- **8.2～8.9 分（靜音好料）**：看了真的會覺得「酷喔／超扯／想點開看」的一手新訊、反直覺奇聞或硬核突破。
- **6.0～8.1 分（不推）**：普通例行新聞、雖然大公司但很枯燥的消息（如資安警告、政策談判、財報）。
- **1.0～5.9 分（封殺）**：任何與下方【已推播近期事件】同主題的別家媒體報導、幾天前舊聞補報、或符合下方「使用者嫌水」同類型的無聊題材。

【使用者口味回饋（極高權重）】：
- 按讚偏好：{likes}
- 嫌水封殺（同類一律打 5 分以下）：{dislikes}

【已推播近期事件（嚴禁重複同主題）】：
{history}

回傳嚴格 JSON 陣列（固定 2 筆不同主題，依分數高到低排序）：
[{{"index": 編號整數, "score": 7.4, "track": "首發"或"炸鍋", "category": "2~4字分類", "reason": "一句話點出為什麼酷或反差在哪", "search_query": "3~5字核心關鍵字"}}]

【候選清單】：
{chr(10).join(lines)}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, list) else []


def stage2_briefing(item, ctx, pick, state, is_trivia=False):
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M")
    src_text = ctx["full_text"] or "（無詳細全文，請僅依標題與確鑿公開背景解析，絕不編造細節）"
    history = build_history_text(state, 25)
    dislikes = "\n".join(f"- {x}" for x in state["taste"]["dislikes"][-10:]) or "（尚無）"
    mode_desc = "深夜反直覺硬核冷知識閃卡" if is_trivia else "3 秒極速閃卡"
    vip_note = f"（VIP 命中：{item['vip_hit']}）" if item.get("vip_hit") else ""

    prompt = f"""現在是台灣時間 {now_tw}。你是專為台灣年輕人寫「3 秒看懂＋有反差感」情報卡的編輯，全程使用繁體中文（台灣慣用語：兆、資料、影片、軟體、網路）。

【步驟一：發送前終極安檢（先檢查，符合任一條就直接回傳 skip=true 攔截！）】：
對照完整內文與下方【已推播近期事件】，只要符合以下任一項，立刻設 `"skip": true`：
1. **跨媒體重複**：這篇報導的是【已推播近期事件】裡已經推過的同一件事（即使換了媒體、換了標題角度，沒有全新重大轉折就一律攔截）。
2. **舊聞晚報**：內文的核心事件其實發生在 2 天前以上（例如現在 12/6 卻在報 12/2 發生的警告或事故），只是媒體今天才發中文整理稿。
3. **無聊企業公關／嫌水同類**：讀完全文發現只是枯燥的企業資安宣示、政商談判、財報或符合嫌水清單的題材。

【已推播近期事件】：
{history}

【使用者嫌水清單】：
{dislikes}

【素材資訊（{mode_desc} {vip_note}）】：
- 標題：{item['title']}
- 來源：{item['source']}（收錄時效：{format_age(item.get('age_mins'))}）
- 亮點：{pick.get('reason', '')}
- 完整內文與社群脈絡：
{src_text}

【步驟二：若通過安檢（skip=false），產出零重複 3 秒閃卡】：
1. **嚴禁圖文重複三次**：字卡大標已經講完「發生什麼事」，下方文字區**禁止再寫一次新聞標題或「現況」**！文字區只放 **2 條增量資訊**，讓讀者 2 秒掃完就有驚喜感。
2. **用 `|` 指定字卡黃金換行**：`card_title` 用 1 個 `|` 切成 2 行自然語意（每行 6～10 字），絕不把專有名詞從中間硬切斷（例如 `免費開源 AI 新神器|家用顯卡秒生電影畫面`）。
3. **嚴禁農場誇大詞與廢話建議**：禁用「太扯、史詩級、震撼、暫無須購票、密切追蹤」。

【欄位規格】：
- `skip`：布林值（true 代表攔截不發，false 代表放行）
- `skip_reason`：若 skip 為 true，一句話寫出攔截原因
- `category`：2～4 字分類（如 黑科技、開源神器、遊戲重磅、動漫新訊、超狂奇聞、限免好康、台灣突發）
- `credibility`：僅限三選一：`官宣一手`、`媒體報導`、`社群熱議`
- `card_title`：壓在圖片上的大字標，**10～18 字，含 1 個 `|` 斷行**，直擊最吸睛的反差核心，無 Emoji 與驚嘆號
- `card_stat`：壓在主標上方的短亮點標籤，**4～10 字**（如 `免費開源`、`史低 1 折`、`只要 10 秒`、`PTT 爆文`），無 Emoji
- `headline`：文字區極短引子（16 字以內，補充字卡沒寫到的主體或角度，不可照抄 `card_title`）
- `bullets`：固定 **2 條增量重點**（每條 16～26 字，關鍵數字／重點用 `**粗體**` 標出）：
  - 第 1 條：`icon` 用 `⚡`，`label` 用 `亮點`（講出最反直覺的規格、機制、好康或反轉細節，絕不重複標題）
  - 第 2 條：若有明確能玩／能領的動作則 `icon` 用 `🎯`、`label` 用 `必看`；否則 `icon` 用 `💡`、`label` 用 `關鍵`（講出實際門檻、網友神評或對一般人的實質爽點／坑點）
- `plain_talk`：**25～40 字大白話翻譯**（用最直白的一句話解釋這東西到底在幹嘛、為什麼酷或干我們屁事）
- `detail`：**110～170 字**完整背景與原文細節（純文字，禁用星號與井字號）
- `has_video_appeal`：布林值（此新聞是否真的值得看影片，如預告片、實機演示、奇聞現場、遊戲畫面則 true；純文字財經/政策/文字聲明則 false）
- `youtube_query`：最適合搜 YouTube 影片的關鍵字

嚴格回傳 JSON 物件：
{{"skip": false, "skip_reason": "", "category": "分類", "credibility": "官宣一手", "card_title": "第一行|第二行", "card_stat": "關鍵亮點", "headline": "16字以內短標", "bullets": [{{"icon": "⚡", "label": "亮點", "text": "..."}}, {{"icon": "💡", "label": "關鍵", "text": "..."}}], "plain_talk": "一句話白話翻譯", "detail": "完整細節", "has_video_appeal": true, "youtube_query": "搜尋詞"}}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, dict) else {}


def format_flashcard_caption(story_data, item, badge):
    cat_raw = normalize_tw_terms(str(story_data.get("category", "酷東西")).strip())
    head_raw = normalize_tw_terms(str(story_data.get("headline", item["title"])).strip())
    plain_talk = strip_md_stars(story_data.get("plain_talk") or "")
    detail_raw = strip_md_stars(story_data.get("detail") or story_data.get("story") or "")

    bullet_html_lines, bullet_plain_lines = [], []
    bullets = story_data.get("bullets")
    if isinstance(bullets, list) and bullets:
        for b in bullets[:2]:
            if isinstance(b, dict):
                icon = str(b.get("icon", "⚡")).strip() or "⚡"
                label = html.escape(normalize_tw_terms(str(b.get("label", "亮點")).strip()))
                txt_raw = str(b.get("text", "")).strip()
                if txt_raw:
                    bullet_html_lines.append(f"{icon} <b>{label}</b>：{md_bold_to_html(txt_raw)}")
                    bullet_plain_lines.append(f"{label}：{strip_md_stars(txt_raw)}")
            elif isinstance(b, str) and b.strip():
                bullet_html_lines.append(f"⚡ {md_bold_to_html(b.strip())}")
                bullet_plain_lines.append(strip_md_stars(b.strip()))

    if not bullet_html_lines and detail_raw:
        bullet_html_lines.append(html.escape(detail_raw[:140]))
        bullet_plain_lines.append(detail_raw[:140])

    header_line = f"<b>[{badge}・{html.escape(cat_raw)}] {html.escape(head_raw)}</b>"
    core_block = "\n".join(bullet_html_lines)
    caption = f"{header_line}\n\n{core_block}"

    expand_body = ""
    if plain_talk:
        expand_body += f"💬 白話講：{plain_talk}\n\n"
    if detail_raw:
        expand_body += detail_raw

    if expand_body.strip():
        max_detail_len = max(0, 920 - len(caption))
        if max_detail_len >= 40:
            trimmed = expand_body.strip()[:max_detail_len].rstrip()
            if len(expand_body.strip()) > max_detail_len:
                trimmed += "…"
            caption += f"\n\n<blockquote expandable>📖 展開白話翻譯與完整細節\n{html.escape(trimmed)}</blockquote>"

    plain_summary = " / ".join(bullet_plain_lines)
    plain_full = (plain_summary + "\n" + expand_body).strip()
    return cat_raw, head_raw, caption, plain_summary, plain_full


def send_story_to_telegram(story_data, item, ctx, badge, silent=False):
    cat_raw, head_raw, caption, plain_summary, plain_full = format_flashcard_caption(story_data, item, badge)
    yt_q = str(story_data.get("youtube_query", head_raw)).strip()

    btns = []
    # 情境觸發按鈕：有真實影片或具畫面看點才放 YouTube 按鈕，避免純文字新聞掛無效按鍵
    if ctx["youtube_url"]:
        btns.append({"text": "🎬 直接看現場影片", "url": ctx["youtube_url"]})
    elif story_data.get("has_video_appeal", False):
        btns.append({"text": "🎬 搜 YouTube 畫面", "url": f"https://www.youtube.com/results?search_query={quote_plus(yt_q)}"})
    if item["link"].startswith("http") and item["link"] != ctx["youtube_url"]:
        btns.append({"text": "🔗 直達原文", "url": item["link"]})
    markup = {"inline_keyboard": [btns]} if btns else {}

    msg_ids = []
    card_bytes = build_visual_card(story_data, item, ctx, badge)

    if card_bytes:
        form_data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption,
            "parse_mode": "HTML",
            "disable_notification": "true" if silent else "false",
        }
        if markup:
            form_data["reply_markup"] = json.dumps(markup, ensure_ascii=False)
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto",
            data=form_data,
            files={"photo": ("radar_card.jpg", card_bytes, "image/jpeg")},
            timeout=25,
        )
        if r.status_code == 200:
            msg_ids.append(r.json()["result"]["message_id"])
            print(f"[發送成功] 自動字卡＋2行極簡閃卡（{'靜音' if silent else '響鈴'}）")
            return cat_raw, head_raw, plain_summary, plain_full, msg_ids
        print(f"[字卡上傳失敗，改用備援] HTTP {r.status_code}: {r.text[:160]}")

    img = ctx.get("image_url", "")
    if img:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID, "photo": img, "caption": caption[:1000],
            "parse_mode": "HTML", "disable_notification": silent,
        }
        if markup:
            payload["reply_markup"] = markup
        r = send_tg("sendPhoto", payload)
        if r.status_code == 200:
            msg_ids.append(r.json()["result"]["message_id"])
            return cat_raw, head_raw, plain_summary, plain_full, msg_ids

    payload = {
        "chat_id": TELEGRAM_CHAT_ID, "text": caption, "parse_mode": "HTML",
        "disable_web_page_preview": not bool(ctx["youtube_url"]),
        "disable_notification": silent,
    }
    if markup:
        payload["reply_markup"] = markup
    mr = send_tg("sendMessage", payload)
    mr.raise_for_status()
    msg_ids.append(mr.json()["result"]["message_id"])
    return cat_raw, head_raw, plain_summary, plain_full, msg_ids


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
        reply_tg(f"🌙 <b>今日酷東西彙整（{today_str}）</b>\n\n{bullets}\n\n💬 回覆任一卡片可追問，或回「讚／水」調教口味。")
        state["last_night_egg_date"] = today_str
        save_state(state)
        return

    print("[深夜彩蛋] 啟動反直覺硬核冷知識閃卡...")
    trivia_items = fetch_feeds_parallel(TRIVIA_FEEDS, seen_set, [], override_hours=72, include_ptt=False)
    if not trivia_items:
        return
    listing = "\n".join(f"{i}. [{it['source']}] {it['title']}" for i, it in enumerate(trivia_items[:20]))
    pick = call_gemini(
        f"從以下文章中，挑出最反直覺、看完會想分享給朋友的 1 篇硬核科學／技術冷知識，回傳JSON物件：{{\"index\":整數,\"category\":\"反直覺新知\",\"reason\":\"最反直覺的點\"}}\n\n{listing}",
        expect_json=True,
    )
    if not isinstance(pick, dict):
        return
    idx = int(pick.get("index", -1))
    if not (0 <= idx < len(trivia_items)):
        return
    item = trivia_items[idx]
    ctx = fetch_article_context(item)
    img_key = normalize_image_url(ctx.get("image_url", ""))
    story = stage2_briefing(item, ctx, pick, state, is_trivia=True)
    if story.get("skip"):
        print(f"[深夜彩蛋攔截] {story.get('skip_reason')}")
        return
    if story.get("bullets") or story.get("detail"):
        cat, head, summary, body, mids = send_story_to_telegram(story, item, ctx, "🌙 深夜新知", silent=True)
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "raw_title": item["title"], "image_key": img_key,
            "summary": summary[:160], "context": (body + "\n" + ctx["full_text"][:500])[:950], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        if item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])
        state["last_night_egg_date"] = today_str
        save_state(state)
        push_event_to_gas(ev)


def main():
    state, is_first_run = load_state()
    sync_from_gas(state)

    seen_set = set(state["seen_uids"])
    now_ts = time.time()
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    new_items = fetch_feeds_parallel(FEEDS, seen_set, state["vip_watchlist"], include_ptt=True)

    zh_batch = [it for it in new_items if it.get("pool") == "zh_breaking"][:70]
    geek_batch = [it for it in new_items if it.get("pool") == "global_geek"][:120]

    recent_texts = [
        f"{e.get('headline', '')} {e.get('raw_title', '')} {e.get('summary', '')}"
        for e in state["sent_events"][-40:]
    ]
    recent_images = {
        e.get("image_key")
        for e in state["sent_events"][-40:]
        if e.get("image_key")
    }
    cooldown_cats = {
        e.get("category", "")
        for e in state["sent_events"]
        if (now_ts - e.get("ts", 0)) <= CATEGORY_COOLDOWN_HOURS * 3600 and e.get("category")
    }

    combined_picks = []
    seen_pick_uids = set()
    for pool_name, pool_batch in (("zh_breaking", zh_batch), ("global_geek", geek_batch)):
        if not pool_batch:
            continue
        picks = stage1_pool_hunt(pool_batch, state, pool_name)
        print(f"[分池海選-{pool_name}] {json.dumps(picks, ensure_ascii=False)}")
        for pick in picks:
            try:
                idx, score = int(pick.get("index", -1)), float(pick.get("score", 0))
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(pool_batch):
                item = pool_batch[idx]
                if item["uid"] in seen_pick_uids:
                    continue
                seen_pick_uids.add(item["uid"])
                print(f"  - [{pool_name}] {score:.1f}分 | {format_age(item.get('age_mins'))} | [{item['source']}] {item['title'][:40]}")
                if score >= MIN_HYPE_SCORE:
                    combined_picks.append((score, item, pick))

    combined_picks.sort(
        key=lambda x: (-x[0], x[1].get("age_mins") if x[1].get("age_mins") is not None else 999, 0 if x[1]["vip_hit"] else 1)
    )

    sent_count = 0
    deferred_uids = set()
    for score, item, pick in combined_picks:
        cand_sig = f"{item['title']} {pick.get('reason', '')} {item.get('rss_summary', '')[:120]}"
        if is_duplicate_topic(cand_sig, recent_texts):
            print(f"[Python實體去重擋下] {item['title'][:42]}")
            continue

        pick_cat = str(pick.get("category", "")).strip()
        if pick_cat in cooldown_cats and score < 9.3:
            print(f"[同分類冷卻擋下] ({pick_cat} 3小時內已發) {item['title'][:40]}")
            continue

        can_send = (sent_count < MAX_ALERTS_PER_RUN) or (sent_count < MAX_BREAKING_ALERTS and score >= BREAKING_SCORE)
        if not can_send:
            age = item.get("age_mins")
            if len(deferred_uids) < 1 and score >= 8.6 and (age is None or age <= 180):
                deferred_uids.add(item["uid"])
                print(f"[保留下輪補發] ({score:.1f}分) {item['title'][:38]}")
            continue

        ctx = fetch_article_context(item, str(pick.get("search_query", "")).strip())
        img_key = normalize_image_url(ctx.get("image_url", ""))
        if img_key and img_key in recent_images:
            print(f"[同配圖去重擋下] {item['title'][:40]}")
            continue

        # 補跑一次含內文前段的去重比對（專門攔截標題改寫但內文一模一樣的跨媒體稿）
        if is_duplicate_topic(f"{item['title']} {ctx['full_text'][:220]}", recent_texts):
            print(f"[內文去重擋下] {item['title'][:42]}")
            continue

        story = stage2_briefing(item, ctx, pick, state)
        if story.get("skip"):
            print(f"[AI終極安檢攔截] {story.get('skip_reason', '重複/舊聞/無聊')} -> {item['title'][:38]}")
            continue
        if not (story.get("bullets") or story.get("detail")):
            continue

        final_cat = normalize_tw_terms(str(story.get("category", pick_cat)).strip())
        if final_cat in cooldown_cats and score < 9.3:
            print(f"[同分類冷卻擋下-終審] ({final_cat}) {item['title'][:40]}")
            continue

        badge = "👑 VIP 哨兵" if item.get("vip_hit") else ("⚡ 酷東西" if pick.get("track") == "首發" else "🔥 全網炸鍋")
        silent = not (score >= BREAKING_SCORE or bool(item.get("vip_hit")))
        cat, head, summary, body, mids = send_story_to_telegram(story, item, ctx, badge, silent=silent)
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "raw_title": item["title"], "image_key": img_key,
            "summary": summary[:160], "context": (body + "\n" + ctx["full_text"][:500])[:950], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        if item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])
        save_state(state)

        recent_texts.append(f"{head} {item['title']} {summary}")
        if img_key:
            recent_images.add(img_key)
        if cat:
            cooldown_cats.add(cat)
        push_event_to_gas(ev)
        sent_count += 1
        print(f"[已推播並存檔-{badge}] ({score:.1f}分/{'靜音' if silent else '響鈴'}) {head}")

    for item in new_items:
        if item["uid"] not in deferred_uids and item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])

    if is_first_run and sent_count == 0:
        reply_tg("✅ 多巴胺極速視覺雷達已啟動（全文防重防舊聞安檢＋靜音分級＋2 行零重複閃卡）。")

    run_late_night_egg(state, seen_set, sent_count)
    save_state(state)
    print(f"本次掃描 {len(new_items)} 則新訊（中文池 {len(zh_batch)} / 全球池 {len(geek_batch)}），推播 {sent_count} 則，保留 {len(deferred_uids)} 則下輪補發。")


if __name__ == "__main__":
    main()
