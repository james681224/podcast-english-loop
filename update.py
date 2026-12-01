import os
import json
import time
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from google import genai
from google.genai import types
from pydantic import BaseModel

# 1. 讀取 All Ears English 官方 RSS 抓最新公開單集
RSS_URLS = [
    "https://" + "feeds.megaphone.fm/allearsenglish",
    "https://" + "podcasts.files.bbci.co.uk/p02pc9zn.rss",
    "https://" + "podcasts.files.bbci.co.uk/p02pc9tn.rss"
]

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
}

audio_url = None
episode_title = ""

for rss_url in RSS_URLS:
    try:
        print(f"正在讀取 RSS：{rss_url}")
        req = urllib.request.Request(rss_url, headers=HEADERS)
        xml_data = urllib.request.urlopen(req, timeout=15).read()
        root = ET.fromstring(xml_data)

        for item in root.findall('./channel/item'):
            title_el = item.find('title')
            title = title_el.text.strip() if (title_el is not None and title_el.text) else ""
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
        print(f"切換下一個來源... ({e})")

if not audio_url:
    raise RuntimeError("無法取得公開音檔連結。")

print(f"成功選中單集：{episode_title}")

# 2. 下載音檔並直接用 ffmpeg 截取精華 2 分鐘 (去掉封面圖片，只留純音訊，上傳更快)
print("正在下載並切割 2 分鐘音檔...")
audio_req = urllib.request.Request(audio_url, headers=HEADERS)
with urllib.request.urlopen(audio_req, timeout=30) as response, open("full_episode.mp3", "wb") as out_file:
    out_file.write(response.read())

subprocess.run([
    "ffmpeg", "-y", "-ss", "90", "-t", "120",
    "-i", "full_episode.mp3", "-vn", "-b:a", "64k", "audio.mp3"
], check=True)

os.remove("full_episode.mp3")
print("audio.mp3 切割完成！")

# 3. 定義輸出資料結構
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

# 4. 上傳音檔並透過「多模型備援」快速生成（關閉自動痴等重試，遇塞車立刻換下一個模型）
client = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options=types.HttpOptions(timeout=60000)
)
uploaded_file = client.files.upload(file="audio.mp3")

prompt = f"""
這是一段 2 分鐘的英文 Podcast 節目（標題：{episode_title}）。
請完成以下任務並輸出 JSON：
1. subtitles：逐句聽寫每一句英文對話（en），給出精確開始秒數（start，從 0.0 開始）與結束秒數（end），附上自然流暢的繁體中文翻譯（zh）。
2. chunks：挑選 10 個最道地、適合練習口說的「常用英文語塊」，附上繁體中文解釋（meaning）、一句實用英文例句（example），以及該語塊出現的開始秒數（start）。
"""

# 動態取得帳號所有可用模型，依序嘗試直到成功
all_models = [m.name.replace("models/", "") for m in client.models.list() if "gemini" in m.name.lower() and "flash" in m.name.lower()]
priority = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3-flash-preview", "gemini-flash-latest"]
candidates = [m for m in priority if m in all_models] + [m for m in all_models if m not in priority]

response = None
for model_name in candidates:
    try:
        print(f"嘗試使用模型：{model_name}...")
        response = client.models.generate_content(
            model=model_name,
            contents=[uploaded_file, prompt],
            config={
                "response_mime_type": "application/json",
                "response_schema": LessonData,
            },
        )
        print(f"模型 {model_name} 生成成功！")
        break
    except Exception as e:
        print(f"模型 {model_name} 暫時無法使用 ({e})，2 秒後自動切換下一個模型...")
        time.sleep(2)

if not response:
    raise RuntimeError("所有備援模型目前皆忙線中，請稍後再試。")

# 5. 存成 data.json
result_json = json.loads(response.text)
result_json["title"] = episode_title

with open("data.json", "w", encoding="utf-8") as f:
    json.dump(result_json, f, ensure_ascii=False, indent=2)

print("data.json 生成成功！")
