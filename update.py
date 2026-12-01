import os
import json
import urllib.request
import xml.etree.ElementTree as ET
from pydub import AudioSegment
from google import genai
from pydantic import BaseModel

# 1. 設定 All Ears English 公開 RSS 與過濾條件
RSS_URL = "https://megaphone.fm"
print("正在讀取 Podcast RSS...")
req = urllib.request.Request(RSS_URL, headers={'User-Agent': 'Mozilla/5.0'})
xml_data = urllib.request.urlopen(req).read()
root = ET.fromstring(xml_data)

audio_url = None
episode_title = ""

for item in root.findall('./channel/item'):
    title = item.find('title').text or ""
    # 跳過訂閱者專屬與 5 分鐘測驗集數
    if "Quiz" in title or "subscribers" in title.lower():
        continue
    enclosure = item.find('enclosure')
    if enclosure is not None and enclosure.get('url'):
        episode_title = title
        audio_url = enclosure.get('url')
        break

print(f"選中單集：{episode_title}")

# 2. 下載音檔並截取精華 2 分鐘 (從第 2 分 30 秒切到 4 分 30 秒，避開開頭閒聊與廣告)
print("正在下載並切割 2 分鐘音檔...")
urllib.request.urlretrieve(audio_url, "full_episode.mp3")
sound = AudioSegment.from_mp3("full_episode.mp3")

start_ms = 150 * 1000  # 02:30 (150秒)
end_ms = 270 * 1000    # 04:30 (270秒)
if len(sound) < end_ms:
    start_ms = 0
    end_ms = min(len(sound), 120 * 1000)

clip = sound[start_ms:end_ms]
clip.export("audio.mp3", format="mp3", bitrate="96k")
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
