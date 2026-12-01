import os
import json
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from google import genai
from pydantic import BaseModel

# 1. All Ears English 官方最新 RSS 備援清單（自動輪詢直到抓到最新單集）
RSS_URLS = [
    "https://libsyn.com",
    "https://megaphone.fm",
    "https://allearsenglish.com"
]

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept': 'application/rss+xml, application/xml, text/xml, */*'
}

audio_url = None
episode_title = ""

for rss_url in RSS_URLS:
    try:
        print(f"正在嘗試讀取 RSS：{rss_url}")
        req = urllib.request.Request(rss_url, headers=HEADERS)
        xml_data = urllib.request.urlopen(req, timeout=15).read()
        root = ET.fromstring(xml_data)

        for item in root.findall('./channel/item'):
            title_el = item.find('title')
            title = title_el.text.strip() if (title_el is not None and title_el.text) else ""
            # 跳過訂閱者專屬與 5 分鐘測驗集數
            if "Quiz" in title or "subscribers" in title.lower():
                continue
            enclosure = item.find('enclosure')
            if enclosure is not None and enclosure.get('url'):
                episode_title = title
                audio_url = enclosure.get('url')
                break
        if audio_url:
            break
    except Exception as e:
        print(f"此來源讀取失敗，切換下一個來源... ({e})")

if not audio_url:
    raise RuntimeError("所有官方 RSS 來源皆無法取得公開音檔連結。")

print(f"成功選中單集：{episode_title}")

# 2. 下載音檔並直接用 ffmpeg 截取精華 2 分鐘 (從第 2 分 30 秒切到 4 分 30 秒)
print("正在下載並切割 2 分鐘音檔...")
audio_req = urllib.request.Request(audio_url, headers=HEADERS)
with urllib.request.urlopen(audio_req, timeout=30) as response, open("full_episode.mp3", "wb") as out_file:
    out_file.write(response.read())

subprocess.run([
    "ffmpeg", "-y", "-ss", "150", "-t", "120",
    "-i", "full_episode.mp3", "-b:a", "96k", "audio.mp3"
], check=True)

os.remove("full_episode.mp3")  # 刪除原檔節省空間
print("audio.mp3 切割完成！")

# 3. 定義輸出資料結構，讓 Gemini 一次產出時間軸字幕、中文翻譯與 10 個語塊
class SubtitleLine(BaseModel):
    start: float
    end: float
    en: str
    zh: str

class ChunkItem(BaseModel):
    phrase: str
    meaning: str
    example: str
    start: float

class LessonData(BaseModel):
    title: str
    subtitles: list[SubtitleLine]
    chunks: list[ChunkItem]

# 4. 上傳音檔給 Gemini 2.5 Flash 進行聽寫與教學整理
print("正在呼叫 Gemini 進行語音轉錄與語塊整理...")
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
uploaded_file = client.files.upload(file="audio.mp3")

prompt = f"""
這是一段 2 分鐘的英文 Podcast 節目（標題：{episode_title}）。
請完成以下三項任務，並嚴格依照指定的 JSON 格式輸出：
1. subtitles：逐句聽寫出音檔中每一句英文對話（en），給出精確的開始秒數（start，從 0.0 開始計算）與結束秒數（end），並附上自然流暢的繁體中文翻譯（zh）。
2. chunks：從這段對話中挑選 10 個最道地、適合練習口說的「常用英文語塊（Chunks / 片語 / 句型）」，附上繁體中文解釋（meaning）、一句實用英文例句（example），以及該語塊在音檔中出現的開始秒數（start）。
"""

response = client.models.generate_content(
    model="gemini-2.5-flash",
    contents=[uploaded_file, prompt],
    config={
        "response_mime_type": "application/json",
        "response_schema": LessonData,
    },
)

# 5. 存成 data.json 供網頁讀取
result_json = json.loads(response.text)
result_json["title"] = episode_title

with open("data.json", "w", encoding="utf-8") as f:
    json.dump(result_json, f, ensure_ascii=False, indent=2)

print("data.json 生成成功！")
