import os
import json
import time
import shutil
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from google import genai
from google.genai import types
from pydantic import BaseModel

MAX_EPISODES = 15
os.makedirs("episodes", exist_ok=True)

# 讀取舊目錄並自動繼承舊單集
index_list = []
if os.path.exists("index.json"):
    with open("index.json", "r", encoding="utf-8") as f:
        index_list = json.load(f)
elif os.path.exists("data.json") and os.path.exists("audio.mp3"):
    with open("data.json", "r", encoding="utf-8") as f:
        old_data = json.load(f)
    ep_id = "ep_initial"
    shutil.move("audio.mp3", f"episodes/{ep_id}.mp3")
    shutil.move("data.json", f"episodes/{ep_id}.json")
    index_list.append({"id": ep_id, "title": old_data.get("title", "Episode 1")})

existing_titles = {ep["title"] for ep in index_list}

# 抓取最新未收錄集數
RSS_URLS = [
    "https://" + "feeds.megaphone.fm/allearsenglish",
    "https://" + "podcasts.files.bbci.co.uk/p02pc9zn.rss",
    "https://" + "podcasts.files.bbci.co.uk/p02pc9tn.rss"
]
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

audio_url = None
episode_title = ""

for rss_url in RSS_URLS:
    try:
        req = urllib.request.Request(rss_url, headers=HEADERS)
        root = ET.fromstring(urllib.request.urlopen(req, timeout=15).read())
        for item in root.findall('./channel/item'):
            t_el = item.find('title')
            title = t_el.text.strip() if (t_el is not None and t_el.text) else ""
            if not title or "Quiz" in title or "subscribers" in title.lower():
                continue
            if title in existing_titles:
                continue
            enc = item.find('enclosure')
            if enc is not None and enc.get('url'):
                episode_title = title
                audio_url = enc.get('url')
                break
        if audio_url:
            break
    except Exception as e:
        print(f"略過來源: {e}")

if not audio_url:
    print("目前無新集數需更新。")
    with open("index.json", "w", encoding="utf-8") as f:
        json.dump(index_list, f, ensure_ascii=False, indent=2)
    exit(0)
print(f"選中最新單集：{episode_title}")
ep_id = f"ep_{int(time.time())}"

# 下載並截取 2 分鐘 (從 150 秒處開始切，跳過開頭廣告)
audio_req = urllib.request.Request(audio_url, headers=HEADERS)
with urllib.request.urlopen(audio_req, timeout=30) as resp, open("full.mp3", "wb") as out:
    out.write(resp.read())

subprocess.run(["ffmpeg", "-y", "-ss", "150", "-t", "120", "-i", "full.mp3", "-vn", "-b:a", "64k", f"episodes/{ep_id}.mp3"], check=True)
os.remove("full.mp3")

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

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(timeout=60000))
uploaded = client.files.upload(file=f"episodes/{ep_id}.mp3")

prompt = f"這是2分鐘英文Podcast（{episode_title}）。請輸出JSON：1.subtitles：逐句聽寫英文(en)、起訖秒數(start,end，從0.0算)、繁中翻譯(zh)。2.chunks：挑10個道地常用語塊(phrase)、繁中解釋(meaning)、實用英文例句(example)、出現開始秒數(start)。"

all_models = [m.name.replace("models/", "") for m in client.models.list() if "gemini" in m.name.lower() and "flash" in m.name.lower()]
priority = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3-flash-preview", "gemini-flash-latest"]
candidates = [m for m in priority if m in all_models] + [m for m in all_models if m not in priority]

response = None
for m_name in candidates:
    try:
        print(f"嘗試模型：{m_name}")
        response = client.models.generate_content(
            model=m_name,
            contents=[uploaded, prompt],
            config={"response_mime_type": "application/json", "response_schema": LessonData}
        )
        break
    except Exception as e:
        print(f"切換模型... ({e})")
        time.sleep(2)

if not response:
    raise RuntimeError("所有模型皆忙線")

res_json = json.loads(response.text)
res_json["title"] = episode_title
with open(f"episodes/{ep_id}.json", "w", encoding="utf-8") as f:
    json.dump(res_json, f, ensure_ascii=False, indent=2)

# 更新目錄並只保留最新 15 集
index_list.insert(0, {"id": ep_id, "title": episode_title})
while len(index_list) > MAX_EPISODES:
    old = index_list.pop()
    for ext in [".mp3", ".json"]:
        p = f"episodes/{old['id']}{ext}"
        if os.path.exists(p):
            os.remove(p)

with open("index.json", "w", encoding="utf-8") as f:
    json.dump(index_list, f, ensure_ascii=False, indent=2)
print("更新完成！")
