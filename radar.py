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
MIN_HYPE_SCORE = 8.0
BREAKING_SCORE = 9.0
MAX_ALERTS_PER_RUN = 1
MAX_BREAKING_ALERTS = 2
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

# === 軌道零：PTT 即時爆文直連 ===
PTT_BOARDS = [
    ("PTT八卦爆文", "Gossiping", 55, 3, "zh_breaking", 4),
    ("PTT希洽爆文", "C_Chat", 35, 3, "global_geek", 10),
    ("PTT電影爆文", "movie", 25, 2, "global_geek", 10),
]

FEEDS = [
    # === 池一：中文即時與高純度突發通訊社（嚴格 4～6 小時時窗） ===
    ("中央社-社會", "https://feeds.feedburner.com/rsscna/social", 10, "首發", "zh_breaking", 4),
    ("中央社-國際", "https://feeds.feedburner.com/rsscna/intworld", 10, "首發", "zh_breaking", 4),
    ("中央社-兩岸", "https://feeds.feedburner.com/rsscna/mainland", 8, "首發", "zh_breaking", 4),
    ("中央社-政治", "https://feeds.feedburner.com/rsscna/politics", 8, "首發", "zh_breaking", 4),
    ("UDN聯合要聞", "https://udn.com/rssfeed/news/2/6638?ch=news", 12, "首發", "zh_breaking", 4),
    ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", 10, "首發", "zh_breaking", 6),
    ("ETtoday即時", "https://feeds.feedburner.com/ettoday/realtime", 12, "熱度", "zh_breaking", 4),
    ("自由時報即時", "https://news.ltn.com.tw/rss/all.xml", 10, "熱度", "zh_breaking", 4),
    ("台灣熱搜Trends", "https://trends.google.com/trending/rss?geo=TW", 10, "熱度", "zh_breaking", 6),
    ("台灣頭條", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 10, "熱度", "zh_breaking", 4),
    ("全球特大地震", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.atom", 3, "首發", "zh_breaking", 6),

    # === 池二：全球科技／商業／熱度榜 ===
    ("美國熱搜Trends", "https://trends.google.com/trending/rss?geo=US", 8, "熱度", "global_geek", 10),
    ("日本熱搜Trends", "https://trends.google.com/trending/rss?geo=JP", 8, "熱度", "global_geek", 10),
    ("韓國熱搜Trends", "https://trends.google.com/trending/rss?geo=KR", 5, "熱度", "global_geek", 10),
    ("英國熱搜Trends", "https://trends.google.com/trending/rss?geo=GB", 4, "熱度", "global_geek", 10),
    ("HN科技高分榜(250+讚)", "https://hnrss.org/frontpage?points=250", 8, "熱度", "global_geek", 12),
    ("國際頭條", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en", 8, "熱度", "global_geek", 6),
    ("華爾街日報-商業", "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness", 8, "首發", "global_geek", 10),
    ("華爾街日報-科技", "https://feeds.content.dowjones.io/public/rss/RSSWSJD", 8, "首發", "global_geek", 10),
    ("CNBC財經頭條", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", 8, "首發", "global_geek", 10),
    ("科技創投TechCrunch", "https://techcrunch.com/feed/", 10, "首發", "global_geek", 10),
    ("全球科技巨頭專線", f"https://news.google.com/rss/search?q={quote_plus('(馬斯克 OR Musk OR SpaceX OR Tesla OR 輝達 OR Nvidia OR OpenAI OR Anthropic OR 蘋果) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發", "global_geek", 8),

    # === 池二：日本動漫＆影視美漫一手直連 ===
    ("巴哈GNN直連", "https://gnn.gamer.com.tw/rss.xml", 12, "首發", "global_geek", 10),
    ("日本AnimeAnime", "https://animeanime.jp/rss/index.rdf", 10, "首發", "global_geek", 10),
    ("日本ComicNatalie", f"https://news.google.com/rss/search?q={quote_plus('site:natalie.mu/comic when:1d')}&hl=ja&gl=JP&ceid=JP:ja", 8, "首發", "global_geek", 10),
    ("日本動漫ANN", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", 8, "首發", "global_geek", 10),
    ("美漫爆料TheDirect", "https://thedirect.com/rss", 8, "首發", "global_geek", 10),
    ("美漫電影ComicBook", "https://comicbook.com/feed/", 8, "首發", "global_geek", 10),
    ("台灣電影重映與特典", f"https://news.google.com/rss/search?q={quote_plus('(威秀 OR IMAX OR 采昌 OR 木棉花 OR 車庫娛樂) (重映 OR 特典 OR 預售票 OR 海報 OR 劇場版) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發", "global_geek", 10),
    ("熱門動漫PV與演唱會", f"https://news.google.com/rss/search?q={quote_plus('(動畫 OR 劇場版 OR PV公開 OR 台灣上映 OR 來台開唱) (定檔 OR 公開 OR 搶票 OR 重映 OR 續篇) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 8, "首發", "global_geek", 10),

    # === 池二：手機耳機＆限免聯名 ===
    ("手機耳機3C重磅", f"https://news.google.com/rss/search?q={quote_plus('(POCO OR Nothing Phone OR 旗艦手機 OR 降噪耳機 OR Sony耳機 OR Soundcore) (發表 OR 台灣上市 OR 規格 OR 外洩 OR 跳水) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發", "global_geek", 10),
    ("3A限免與超狂聯名", f"https://news.google.com/rss/search?q={quote_plus('(Steam 限免 OR Epic 限免 OR 破盤史低 OR 麥當勞 聯名 OR 肯德基 聯名 OR 怪物彈珠 合作 OR 貓咪大戰爭 合作) when:1d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 6, "首發", "global_geek", 10),

    # === 池二：YouTube 官方頻道 ===
    ("YT官方-Marvel", "https://www.youtube.com/feeds/videos.xml?channel_id=UCvC4D8onUfXzvjTOM-dBfEA", 4, "首發", "global_geek", 12),
    ("YT官方-MrBeast", "https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA", 3, "首發", "global_geek", 12),
    ("YT官方-IShowSpeed", "https://www.youtube.com/feeds/videos.xml?channel_id=UCWsDFcIhY2DBi3GB5uykGXA", 4, "首發", "global_geek", 12),

    # === 池二：全球遊戲、3C硬體、太空科幻與娛樂一手站 ===
    ("實況網紅Dexerto", "https://www.dexerto.com/feed/", 8, "首發", "global_geek", 10),
    ("遊戲秘辛InsiderGaming", "https://insider-gaming.com/feed/", 8, "首發", "global_geek", 10),
    ("遊戲重磅VGC", "https://www.videogameschronicle.com/feed/", 8, "首發", "global_geek", 10),
    ("IGN遊戲新聞", "https://feeds.feedburner.com/ign/news", 6, "首發", "global_geek", 10),
    ("4Gamers電玩", "https://www.4gamers.com.tw/rss/latest-news", 10, "首發", "global_geek", 10),
    ("旗艦手機GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3", 6, "首發", "global_geek", 10),
    ("科技文化TheVerge", "https://www.theverge.com/rss/index.xml", 10, "首發", "global_geek", 10),
    ("黑科技Futurism", "https://futurism.com/feed", 6, "首發", "global_geek", 10),
    ("太空探索Space", "https://www.space.com/feeds/all", 5, "首發", "global_geek", 12),
    ("NASA官方發布", "https://www.nasa.gov/news-release/feed/", 4, "首發", "global_geek", 12),
    ("巨頭八卦TMZ", "https://www.tmz.com/rss.xml", 5, "首發", "global_geek", 10),
    ("好萊塢快訊Deadline", "https://deadline.com/feed/", 6, "首發", "global_geek", 10),
    ("電影娛樂Variety", "https://variety.com/feed/", 5, "首發", "global_geek", 10),
    ("韓娛快訊Soompi", "https://www.soompi.com/feed", 4, "首發", "global_geek", 10),
    ("音樂快訊Billboard", "https://www.billboard.com/feed/", 4, "首發", "global_geek", 10),
]

TRIVIA_FEEDS = [
    ("泛科學PanSci", "https://pansci.asia/feed", 6, "彩蛋", "trivia", 72),
    ("科學奇聞LiveScience", "https://www.livescience.com/feeds/all", 6, "彩蛋", "trivia", 72),
    ("科技新知ScienceAlert", "https://www.sciencealert.com/feed", 6, "彩蛋", "trivia", 72),
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
PTT_COOKIES = {"over18": "1"}

STOP_BIGRAMS = {
    "報導", "表示", "曝光", "公開", "消息", "最新", "今天", "今日", "美國", "台灣", "日本",
    "官方", "發布", "宣布", "正式", "登場", "引發", "網友", "熱議", "新聞", "快訊", "時間",
    "動畫", "電影", "劇場", "場版", "預告", "上映", "人工", "工智", "智慧", "模型", "遊戲",
    "手機", "推出", "發表", "系統", "平台", "公司", "市場", "確定", "預計", "全新", "後續",
}
STOP_EN = {"the", "and", "for", "with", "from", "that", "this", "new", "news", "ptt", "http", "https", "com", "www"}
GENERIC_IMG_HINTS = ("logo", "default", "placeholder", "og-image", "og_image", "share", "avatar", "icon", "banner", "brand")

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


def clean_card_text(text):
    s = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]", "", str(text or ""))
    return re.sub(r"\s+", " ", s).strip()


def md_bold_to_html(text):
    esc = html.escape(str(text or "").strip())
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)


def strip_md_stars(text):
    return re.sub(r"\*\*(.+?)\*\*", r"\1", str(text or "")).strip()


def format_age(age_mins):
    if age_mins is None:
        return "剛收錄"
    if age_mins < 60:
        return f"{max(1, age_mins)}分前"
    return f"{age_mins / 60:.1f}小時前"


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
        if len(shared) >= 5 or (len(shared) >= 3 and ratio >= 0.40):
            return True
    return False


def is_valid_image(url):
    if not url or not url.startswith("http"):
        return False
    low = url.lower()
    return not any(k in low for k in ("googleusercontent.com", "news.google.com", "gstatic.com", ".svg", "1x1", "pixel", "blank.gif"))


def normalize_image_url(url):
    """提取用於比對重複配圖的標準化網址（排除網站預設 Logo）"""
    if not url or not is_valid_image(url):
        return ""
    base = url.split("?", 1)[0].split("#", 1)[0].strip().lower()
    if any(k in base for k in GENERIC_IMG_HINTS):
        return ""
    base = re.sub(r"[-_]\d{3,4}x\d{3,4}(?=\.[a-z]+$)", "", base)
    return base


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


# ==========================================
# 自動字卡繪製模組（16:9 高清繁中情報字卡）
# ==========================================

def find_cjk_font_spec(bold=True):
    key = "bold" if bold else "reg"
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    candidates = []
    search_roots = ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts")]
    for root_dir in search_roots:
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
                    if bold and ("bold" in low or "heavy" in low or "black" in low or "medium" in low):
                        score += 12
                    if (not bold) and ("regular" in low or "medium" in low):
                        score += 12
                    candidates.append((score, os.path.join(cur, fn)))

    candidates.sort(key=lambda x: -x[0])
    for _, path in candidates:
        if path.lower().endswith(".ttc"):
            best_idx = 0
            for idx in range(6):
                try:
                    f = ImageFont.truetype(path, 36, index=idx)
                    fam = " ".join(f.getname()).upper()
                    if "TC" in fam:
                        best_idx = idx
                        break
                except Exception:
                    break
            _FONT_CACHE[key] = (path, best_idx)
            return _FONT_CACHE[key]
        else:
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
    if any(k in mix for k in ("炸鍋", "PTT", "台灣", "突發", "社會", "地震", "政治", "國際", "災難")):
        return (239, 68, 68), (255, 255, 255)    # 紅色＋白字
    if any(k in mix for k in ("動漫", "遊戲", "影視", "電影", "實況", "音樂", "娛樂", "漫威")):
        return (168, 85, 247), (255, 255, 255)   # 紫色＋白字
    if any(k in mix for k in ("AI", "科技", "黑科技", "3C", "手機", "耳機", "資安", "太空", "硬核", "新知")):
        return (59, 130, 246), (255, 255, 255)   # 科技藍＋白字
    return (16, 185, 129), (255, 255, 255)       # 翡翠綠＋白字


def wrap_text_px(draw, text, font, max_w, max_lines=2):
    tokens = re.findall(r"[A-Za-z0-9_.\-%+:/]+|\s+|.", text)
    lines, cur = [], ""
    truncated = False
    for tok in tokens:
        test = cur + tok
        if draw.textlength(test, font=font) <= max_w:
            cur = test
        else:
            if cur.strip():
                lines.append(cur.strip())
                if len(lines) >= max_lines:
                    truncated = True
                    cur = ""
                    break
                cur = tok.lstrip()
            else:
                lines.append(tok[:18])
                if len(lines) >= max_lines:
                    truncated = True
                    cur = ""
                    break
                cur = ""
    if cur.strip() and len(lines) < max_lines:
        lines.append(cur.strip())
    if truncated and lines:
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
        if im.width < 240 or im.height < 140:
            return None
        return im
    except Exception as e:
        print(f"[原圖下載略過] {e}")
        return None


def draw_pill(draw, x, y, text, font, fill, text_color, pad_x=22, pad_y=11, outline=None):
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
            print("[字卡略過] 找不到系統 CJK 字型，改用原圖／純文字")
            return None

        W, H = 1280, 720
        cat_clean = clean_card_text(story_data.get("category") or "重磅快訊")[:8]
        cred_clean = clean_card_text(story_data.get("credibility") or "一手快訊")[:8]
        title_clean = clean_card_text(story_data.get("card_title") or story_data.get("headline") or item["title"])
        stat_clean = clean_card_text(story_data.get("card_stat") or "")[:18]
        source_clean = clean_card_text(item.get("source", ""))[:18]
        accent_rgb, accent_txt = pick_theme_color(badge, cat_clean)

        src_im = fetch_source_photo(ctx.get("image_url", ""))
        has_photo = src_im is not None

        if has_photo:
            canvas = ImageOps.fit(src_im, (W, H), method=Image.Resampling.LANCZOS)
            grad = Image.new("RGBA", (1, H), (0, 0, 0, 0))
            for y in range(H):
                p = y / H
                if p < 0.22:
                    a = int(125 * (1 - p / 0.22))
                elif p < 0.42:
                    a = 15
                else:
                    t = (p - 0.42) / 0.58
                    a = int(15 + 230 * (t ** 1.25))
                grad.putpixel((0, y), (8, 12, 20, min(246, a)))
            canvas = Image.alpha_composite(canvas, grad.resize((W, H), Image.Resampling.BILINEAR))
        else:
            bg_grad = Image.new("RGBA", (1, H), (0, 0, 0, 0))
            for y in range(H):
                t = y / H
                bg_grad.putpixel((0, y), (int(13 + 12 * t), int(18 + 14 * t), int(30 + 18 * t), 255))
            canvas = bg_grad.resize((W, H), Image.Resampling.BILINEAR)

            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            for gx in range(80, W, 80):
                od.line([(gx, 0), (gx, H)], fill=(255, 255, 255, 10), width=1)
            for gy in range(80, H, 80):
                od.line([(0, gy), (W, gy)], fill=(255, 255, 255, 10), width=1)
            od.ellipse([W - 420, -180, W + 180, 420], fill=(*accent_rgb, 36))
            od.rectangle([0, 0, 14, H], fill=(*accent_rgb, 255))
            canvas = Image.alpha_composite(canvas, overlay)

        draw = ImageDraw.Draw(canvas)
        pad_x = 64
        max_text_w = W - pad_x * 2

        f_pill = load_font(26, bold=True)
        f_stat = load_font(30, bold=True)
        f_title = load_font(64 if has_photo else 74, bold=True)
        f_foot = load_font(23, bold=False)

        badge_prefix = "VIP · " if "VIP" in badge else ("炸鍋 · " if "炸鍋" in badge else "")
        w1, _ = draw_pill(
            draw, pad_x, 46, f"{badge_prefix}{cat_clean}", f_pill,
            fill=(*accent_rgb, 245), text_color=(*accent_txt, 255),
        )
        draw_pill(
            draw, pad_x + w1 + 16, 46, cred_clean, f_pill,
            fill=(15, 23, 42, 200), text_color=(226, 232, 240, 255),
            outline=(148, 163, 184, 160),
        )

        max_lines = 2 if has_photo else 3
        lines = wrap_text_px(draw, title_clean, f_title, max_text_w, max_lines=max_lines)
        line_h = 84 if has_photo else 98
        total_title_h = len(lines) * line_h

        footer_y = H - 56
        title_start_y = (footer_y - 34 - total_title_h) if has_photo else (int((H - total_title_h) / 2) + 18)

        if stat_clean:
            stat_y = title_start_y - 68
            draw_pill(
                draw, pad_x, stat_y, stat_clean, f_stat,
                fill=(*accent_rgb, 242), text_color=(*accent_txt, 255),
                pad_x=22, pad_y=9,
            )

        y_cur = title_start_y
        for line in lines:
            draw.text((pad_x + 3, y_cur + 4), line, font=f_title, fill=(0, 0, 0, 205))
            draw.text((pad_x, y_cur), line, font=f_title, fill=(255, 255, 255, 255))
            y_cur += line_h

        tw_time = datetime.now(TW_TZ).strftime("%m/%d %H:%M")
        foot_left = f"來源：{source_clean}" if source_clean else "全知情報雷達"
        foot_right = f"RADAR · {tw_time}"
        draw.text((pad_x, footer_y), foot_left, font=f_foot, fill=(203, 213, 225, 225))
        rw = draw.textlength(foot_right, font=f_foot)
        draw.text((W - pad_x - rw, footer_y), foot_right, font=f_foot, fill=(148, 163, 184, 215))

        draw.rectangle([0, H - 5, W, H], fill=(*accent_rgb, 255))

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
        m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
        if m and is_valid_image(m.group(1)):
            img = m.group(1)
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
                    "uid": uid,
                    "source": name,
                    "track_hint": "炸鍋",
                    "pool": pool,
                    "age_mins": age_mins,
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


def fetch_single_feed(cfg, seen_set, vip_list, override_hours=None):
    name, url, limit, track, pool, feed_hours = cfg
    max_hours = override_hours if override_hours is not None else feed_hours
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
                traffic = entry.get("ht_approx_traffic") or tmap.get(title) or ("250+讚" if "hnrss.org" in url else "")
                is_wire = any(k in name for k in ("中央社", "UDN", "BBC"))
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
# 雙池分軌海選 ＋ 3 秒閃卡生成
# ==========================================

def stage1_pool_hunt(items, state, pool_type):
    if not items:
        return []
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M")
    lines = []
    for i, it in enumerate(items):
        tags = [it["source"], format_age(it.get("age_mins"))]
        if it.get("vip_hit"):
            tags.append(f"👑VIP加權:{it['vip_hit']}")
        if it.get("traffic"):
            tags.append(f"熱度:{it['traffic']}")
        lines.append(f"{i}. [{' | '.join(tags)}] {it['title']}")

    history = "\n".join(
        f"- [{e.get('category', '')}] {e.get('headline', '')}（原標：{e.get('raw_title', '')[:30]}）"
        for e in state["sent_events"][-35:]
    ) or "（無）"
    likes = "\n".join(f"- {x}" for x in state["taste"]["likes"][-15:]) or "（尚無）"
    dislikes = "\n".join(f"- {x}" for x in state["taste"]["dislikes"][-15:]) or "（尚無）"

    if pool_type == "zh_breaking":
        role_focus = """本池為【中文即時突發專線】（中央社／UDN／BBC中文／PTT八卦／台灣熱搜）。
專注篩選：台灣與國際重大突發災難事故（重大死傷、強震、大規模停電）、重大政經／司法／食安震撼彈、全台熱議社會爆點。
【極嚴格過濾】：一般車禍、地方小案、政客日常口水互嗆、藝人花邊、美食旅遊業配一律給 6.5 分以下！"""
    else:
        role_focus = """本池為【全球科技／遊戲／動漫／影視一手專線】。
專注篩選：矽谷巨頭與 AI 實質突破（輝達／OpenAI／Anthropic／馬斯克／蘋果）、頂流遊戲大作或 3A 限免史低、熱門動漫新季 PV／台灣重映／影城限量特典、高 CP 手機耳機重磅發表或跳水、實況圈大事件。
【極嚴格過濾】：遊戲小修 Bug、普通折價券、無依據謠言、例行財報與小幅股價波動一律給 6.5 分以下！"""

    prompt = f"""現在是台灣時間 {now_tw}。你是即時情報評審，請從以下候選清單中，強制選出本池最具即時關注價值的 **前 2 則（必須是 2 個不同事件）**，並誠實打 1.0～10.0 分（切勿回傳空陣列）。

{role_focus}

【即時性與舊案過濾鐵則】：
1. **首發優先**：優先選擇發布時間最短（例如幾十分鐘內）的一手突發；若是昨天或前天就發生的舊案整理／媒體補報，沒有重大新進展一律壓到 6.5 分以下。
2. **誠實評分尺標**：
   - **9.0～10.0 分（突發直通車）**：剛發生的重大災難死傷、撼動全台或全球的突發核彈、頂流大作重磅首發。
   - **8.0～8.9 分（達標推播）**：確實有料、新鮮度高且台灣年輕人會想看的一手情報。
   - **7.9 分以下**：平淡例行新聞、舊聞補報、地方小事或口水戰。
3. **同批＋跨批去重**：兩則必須是不同事件；下方【已推播近期事件】報過的同主題直接壓到 4.0 分以下避開。
4. **VIP 與口味加權**：標記「👑VIP加權」且非舊聞重複時酌加 0.4 分；高分偏好（{likes}）加分、降分排除（{dislikes}）扣分。

【已推播近期事件（嚴禁重複同主題）】：
{history}

回傳嚴格 JSON 陣列（固定 2 筆不同主題，依分數高到低排序）：
[{{"index": 編號整數, "score": 8.6, "track": "首發"或"炸鍋", "category": "2~4字分類", "reason": "一句話核心重點", "search_query": "3~5字核心關鍵字"}}]

【候選清單】：
{chr(10).join(lines)}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, list) else []


def stage2_briefing(item, ctx, pick, is_trivia=False):
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M")
    src_text = ctx["full_text"] or "（無詳細全文，請僅依標題與確鑿公開背景解析，絕不編造細節或誇大規格）"
    mode_desc = "深夜硬核科學／技術冷知識閃卡" if is_trivia else f"「{pick.get('track', '首發')}軌」3秒極速情報閃卡"
    vip_note = f"（VIP 哨兵命中：{item['vip_hit']}，請點出最新進度）" if item.get("vip_hit") else ""

    prompt = f"""現在是台灣時間 {now_tw}。你是極簡硬核的科技、動漫影視與時事情報編輯，專長是讓人「3 秒掃完立刻懂」。全程使用繁體中文（台灣用語）。

素材資訊（{mode_desc} {vip_note}）：
- 標題：{item['title']}
- 來源：{item['source']}（收錄時效：{format_age(item.get('age_mins'))}）
- 亮點：{pick.get('reason', '')}
- 多方內文與社群脈絡：
{src_text}

【絕對禁令與時效誠實原則】：
1. 嚴禁農場與情緒字眼（太扯、誇張、放大絕、地表最強、震撼、神作、史詩級、賈維斯）。
2. 嚴禁廢話建議（嚴禁出現「暫無須購票」、「無需過度猜測」、「持續密切追蹤」這類沒意義的湊字句）。
3. **嚴禁把昨日舊案寫成剛剛發生**：對照現在時間（{now_tw}）與內文日期，若事故或消息本質上發生在昨天或更早、本篇屬於後續進展（例如逮捕嫌犯、傷亡更新、官方回應），請在 `card_stat` 或 `headline` 明確帶出「後續」或實際日期，並把焦點放在最新進展。
4. 嚴禁腦補原文沒寫的數字、日期或功能；若是社群傳聞／PTT 爆料，必須如實標示。

【欄位規格】：
1. `category`：2～4 字精簡分類（如 國際突發、台灣焦點、太空科技、動漫新訊、AI巨頭、遊戲重磅）。
2. `credibility`：僅限三選一：`官宣一手`、`媒體報導`、`社群爆料`。
3. `card_title`：壓在圖片上的超精簡大字標，**10～18 字**，直擊核心，禁用驚嘆號與 Emoji。
4. `card_stat`：壓在圖片主標上方的短亮點標籤，**4～12 字**，優先放最吸睛的數字或時態（如 `釀26死10傷`、`後續·逮5人`、`2027.04.16 上映`、`PTT 爆文`），禁用 Emoji。
5. `headline`：文字區主標，**22 字以內**，事實導向、無農場詞。
6. `bullets`：固定 **3 條極短重點**（陣列），每條 `text` 嚴格壓在 **18～28 字**，讓讀者 3 秒掃完；把關鍵數字、日期、專有名詞用 `**粗體**` 標出（每條 1～2 處）：
   - 第 1 條：`icon` 用 `🔹`，`label` 用 `現況`（發生了什麼＋關鍵數字/日期）
   - 第 2 條：`icon` 用 `⚠️`，`label` 用 `限制` 或 `關鍵`（硬體門檻、使用坑點、爭議或關鍵轉折）
   - 第 3 條：若有明確動作（搶票、限免領取、更新、避雷）則 `icon` 用 `🎯`、`label` 用 `動作`；否則 `icon` 用 `💡`、`label` 用 `影響`（一句精準點評，絕不湊廢話）
7. `detail`：**130～200 字**完整背景、專有名詞白話解釋與原文細節（將收在可折疊引用框內；純文字，禁用星號或井字號）。
8. `youtube_query`：最適合搜 YouTube 官方影片、預告或解析的關鍵字。

嚴格回傳 JSON 物件：
{{"category": "分類", "credibility": "媒體報導", "card_title": "10~18字圖卡大標", "card_stat": "4~12字關鍵數據", "headline": "22字以內主標", "bullets": [{{"icon": "🔹", "label": "現況", "text": "..."}}, {{"icon": "⚠️", "label": "關鍵", "text": "..."}}, {{"icon": "💡", "label": "影響", "text": "..."}}], "detail": "130~200字折疊補充細節", "youtube_query": "搜尋詞"}}
"""
    res = call_gemini(prompt, expect_json=True)
    return res if isinstance(res, dict) else {}


def format_flashcard_caption(story_data, item, badge):
    cat_raw = str(story_data.get("category", "重磅快訊")).strip()
    head_raw = str(story_data.get("headline", item["title"])).strip()
    detail_raw = strip_md_stars(story_data.get("detail") or story_data.get("story") or "")

    bullet_html_lines = []
    bullet_plain_lines = []
    bullets = story_data.get("bullets")
    if isinstance(bullets, list) and bullets:
        for b in bullets[:3]:
            if isinstance(b, dict):
                icon = str(b.get("icon", "🔹")).strip() or "🔹"
                label = html.escape(str(b.get("label", "重點")).strip())
                txt_raw = str(b.get("text", "")).strip()
                if txt_raw:
                    bullet_html_lines.append(f"{icon} <b>{label}</b>：{md_bold_to_html(txt_raw)}")
                    bullet_plain_lines.append(f"{label}：{strip_md_stars(txt_raw)}")
            elif isinstance(b, str) and b.strip():
                bullet_html_lines.append(f"🔹 {md_bold_to_html(b.strip())}")
                bullet_plain_lines.append(strip_md_stars(b.strip()))

    if not bullet_html_lines and detail_raw:
        bullet_html_lines.append(html.escape(detail_raw[:160]))
        bullet_plain_lines.append(detail_raw[:160])

    header_line = f"<b>[{badge}・{html.escape(cat_raw)}] {html.escape(head_raw)}</b>"
    core_block = "\n".join(bullet_html_lines)
    caption = f"{header_line}\n\n{core_block}"

    if detail_raw:
        max_detail_len = max(0, 920 - len(caption))
        if max_detail_len >= 40:
            trimmed = detail_raw[:max_detail_len].rstrip()
            if len(detail_raw) > max_detail_len:
                trimmed += "…"
            caption += f"\n\n<blockquote expandable>📖 點擊展開完整背景\n{html.escape(trimmed)}</blockquote>"

    plain_summary = " / ".join(bullet_plain_lines)
    plain_full = (plain_summary + "\n" + detail_raw).strip()
    return cat_raw, head_raw, caption, plain_summary, plain_full


def send_story_to_telegram(story_data, item, ctx, badge):
    cat_raw, head_raw, caption, plain_summary, plain_full = format_flashcard_caption(story_data, item, badge)
    yt_q = str(story_data.get("youtube_query", head_raw)).strip()

    yt_url = ctx["youtube_url"] or f"https://www.youtube.com/results?search_query={quote_plus(yt_q)}"
    yt_label = "🎬 直接看現場影片" if ctx["youtube_url"] else "🎬 搜 YouTube 相關影片"
    btns = [{"text": yt_label, "url": yt_url}]
    if item["link"].startswith("http") and item["link"] != yt_url:
        btns.append({"text": "🔗 查看原文", "url": item["link"]})
    markup = {"inline_keyboard": [btns]}

    msg_ids = []
    card_bytes = build_visual_card(story_data, item, ctx, badge)

    if card_bytes:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "HTML",
                "reply_markup": json.dumps(markup, ensure_ascii=False),
            },
            files={"photo": ("radar_card.jpg", card_bytes, "image/jpeg")},
            timeout=25,
        )
        if r.status_code == 200:
            msg_ids.append(r.json()["result"]["message_id"])
            print("[發送成功] 自動字卡圖＋3秒閃卡")
            return cat_raw, head_raw, plain_summary, plain_full, msg_ids
        print(f"[字卡上傳失敗，改用備援] HTTP {r.status_code}: {r.text[:160]}")

    img = ctx.get("image_url", "")
    if img:
        r = send_tg("sendPhoto", {
            "chat_id": TELEGRAM_CHAT_ID, "photo": img, "caption": caption[:1000],
            "parse_mode": "HTML", "reply_markup": markup,
        })
        if r.status_code == 200:
            msg_ids.append(r.json()["result"]["message_id"])
            return cat_raw, head_raw, plain_summary, plain_full, msg_ids

    mr = send_tg("sendMessage", {
        "chat_id": TELEGRAM_CHAT_ID, "text": caption, "parse_mode": "HTML",
        "disable_web_page_preview": not bool(ctx["youtube_url"]), "reply_markup": markup,
    })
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
        reply_tg(f"🌙 <b>今日情報閃卡彙整（{today_str}）</b>\n\n{bullets}\n\n💬 回覆任一卡片可追問細節，或回「讚／水」調教口味。")
        state["last_night_egg_date"] = today_str
        save_state(state)
        print("[深夜回顧] 已發送今日彙整。")
        return

    print("[深夜彩蛋] 今日偏安靜，啟動硬核科學／技術新知閃卡...")
    trivia_items = fetch_feeds_parallel(TRIVIA_FEEDS, seen_set, [], override_hours=72, include_ptt=False)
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
    img_key = normalize_image_url(ctx.get("image_url", ""))
    story = stage2_briefing(item, ctx, pick, is_trivia=True)
    if story.get("bullets") or story.get("detail") or story.get("story"):
        cat, head, summary, body, mids = send_story_to_telegram(story, item, ctx, "🌙 深夜新知")
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "raw_title": item["title"], "image_key": img_key,
            "summary": summary[:140], "context": (body + "\n" + ctx["full_text"][:500])[:950], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        if item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])
        state["last_night_egg_date"] = today_str
        save_state(state)
        push_event_to_gas(ev)
        print(f"[深夜新知] 已推播：{head}")


def main():
    state, is_first_run = load_state()
    sync_from_gas(state)

    seen_set = set(state["seen_uids"])
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    new_items = fetch_feeds_parallel(FEEDS, seen_set, state["vip_watchlist"], include_ptt=True)

    zh_batch = [it for it in new_items if it.get("pool") == "zh_breaking"][:90]
    geek_batch = [it for it in new_items if it.get("pool") == "global_geek"][:130]

    recent_texts = [
        f"{e.get('headline', '')} {e.get('raw_title', '')}"
        for e in state["sent_events"][-35:]
    ]
    recent_images = {
        e.get("image_key")
        for e in state["sent_events"][-35:]
        if e.get("image_key")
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
        cand_sig = f"{item['title']} {pick.get('reason', '')}"
        if is_duplicate_topic(cand_sig, recent_texts):
            print(f"[同事件去重擋下] {item['title'][:40]}")
            continue

        can_send = (sent_count < MAX_ALERTS_PER_RUN) or (sent_count < MAX_BREAKING_ALERTS and score >= BREAKING_SCORE)
        if not can_send:
            age = item.get("age_mins")
            if len(deferred_uids) < 1 and score >= 8.5 and (age is None or age <= 180):
                deferred_uids.add(item["uid"])
                print(f"[保留下輪補發] ({score:.1f}分) {item['title'][:38]}")
            continue

        ctx = fetch_article_context(item, str(pick.get("search_query", "")).strip())
        img_key = normalize_image_url(ctx.get("image_url", ""))
        if img_key and img_key in recent_images:
            print(f"[同配圖去重擋下] {item['title'][:40]}")
            continue

        story = stage2_briefing(item, ctx, pick)
        if not (story.get("bullets") or story.get("detail") or story.get("story")):
            continue

        badge = "👑 VIP 哨兵" if item.get("vip_hit") else ("⚡ 搶先情報" if pick.get("track") == "首發" else "🔥 全網炸鍋")
        cat, head, summary, body, mids = send_story_to_telegram(story, item, ctx, badge)
        ev = {
            "ts": int(time.time()), "date_tw": today_str, "category": cat,
            "headline": head, "raw_title": item["title"], "image_key": img_key,
            "summary": summary[:140], "context": (body + "\n" + ctx["full_text"][:500])[:950], "msg_ids": mids,
        }
        state["sent_events"].append(ev)
        if item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])
        # 發完這則立刻落地存檔，避免後續意外中斷導致紀錄遺失
        save_state(state)

        recent_texts.append(f"{head} {item['title']}")
        if img_key:
            recent_images.add(img_key)
        push_event_to_gas(ev)
        sent_count += 1
        print(f"[已推播並存檔-{badge}] ({score:.1f}分) {head}")

    for item in new_items:
        if item["uid"] not in deferred_uids and item["uid"] not in seen_set:
            state["seen_uids"].append(item["uid"])
            seen_set.add(item["uid"])

    if is_first_run and sent_count == 0:
        reply_tg("✅ 雙池極速視覺雷達已啟動（即時存檔＋同配圖去重）。")

    run_late_night_egg(state, seen_set, sent_count)
    save_state(state)
    print(f"本次掃描 {len(new_items)} 則新訊（中文池 {len(zh_batch)} / 全球池 {len(geek_batch)}），推播 {sent_count} 則，保留 {len(deferred_uids)} 則下輪補發。")


if __name__ == "__main__":
    main()
