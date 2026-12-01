import os
import json
import subprocess
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from google import genai
from pydantic import BaseModel

# 1. 透過 Apple 官方 iTunes API 自動取得 All Ears English 最新官方 RSS 網址
print("正在向 Apple 官方查詢 Podcast RSS 網址...")
search_url = "https://apple.com"
search_res = json.loads(urllib.request.urlopen(search_url).read().decode('utf-8'))
RSS_URL = search_res['results'][0]['feedUrl']
print(f"成功取得官方 RSS：{RSS_URL}")

req = urllib.request.Request(RSS_URL, headers={'User-Agent': 'Mozilla/5.0'})
xml_data = urllib.request.urlopen(req).read()
root = ET.fromstring(xml_data)

audio_url = None
episode_title = ""

for item in root.findall('./channel/item'):
    title_el = item.find('title')
    title = title_el.text if (title_el is not None and title_el.text) else ""
    # 跳過訂閱者專屬與 5 分鐘測驗集數
    if "Quiz" in title or "subscribers" in title.lower():
        continue
    enclosure = item.find('enclosure')
    if enclosure is not None and enclosure.get('url'):
        episode_title = title
        audio_url = enclosure.get('url')
        break

if not audio_url:
    raise RuntimeError("在 RSS 中找不到公開的音檔連結，請檢查節目清單。")

print(f"成功選中單集：{episode_title}")

# 2. 下載音檔並直接用 ffmpeg 截取精華 2 分鐘 (從第 2 分 30 秒切到 4 分 30 秒)
print("正在下載並切割 2 分鐘音檔...")
audio_req = urllib.request.Request(audio_url, headers={'User-Agent': 'Mozilla/5.0'})
with urllib.request.urlopen(audio_req) as response, open("full_episode.mp3", "wb") as out_file:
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
