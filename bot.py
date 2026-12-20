import asyncio
import json
import os
import random
import re
import subprocess
import time
from pathlib import Path

import requests

# -----------------------------------------------------------------------------
# AYARLAR
# API anahtarları GitHub Secrets üzerinden okunur; dosyaya yazılmaz.
# Bu sürüm videoları herkese açık yükler.
# -----------------------------------------------------------------------------
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PIXABAY_KEY = os.environ["PIXABAY_API_KEY"]
YOUTUBE_PRIVACY = "public"
UPLOAD = os.environ.get("UPLOAD", "1").strip() == "1"

MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]
VOICE = "tr-TR-AhmetNeural"
STATE_FILE = Path("state.json")
WORK = Path("work")

DUNYA = """Hikâyeler 'Çimen Mahallesi' adlı minik bir böcek mahallesinde geçer.
Karakterler:
- Karınca Kazım: Çok çalışkan ama sürekli şanssız; her işi ters gider.
- Uğur Böceği Leyla: Kendinden emin, büyük planlar yapar ama planları saçmalıkla biter.
- Örümcek Sedat: Aşırı dramatik; her küçük olayı felaket gibi anlatır.
- Arı Berk: Hızlı konuşan, mahallenin dedikoducusu.
Ton: Komik, absürt, sıcak ve çocuk dostu. Her bölüm kendi içinde bitmeli,
karakterlerin kişilikleri ve hikâye dünyası tutarlı kalmalı."""

SESSION = requests.Session()


def durum_oku():
    if STATE_FILE.exists():
        try:
            with STATE_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("state.json biçimi geçersiz")
            data.setdefault("episode", 0)
            data.setdefault("history", [])
            return data
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            print("Durum dosyası okunamadı; yeni durum oluşturuluyor:", exc)
    return {"episode": 0, "history": []}


def durum_yaz(st):
    st["history"] = st.get("history", [])[-12:]
    temp = STATE_FILE.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    temp.replace(STATE_FILE)


def json_cozumle(metin):
    metin = metin.strip()
    metin = re.sub(r"^```(?:json)?\s*", "", metin, flags=re.IGNORECASE)
    metin = re.sub(r"\s*```$", "", metin)
    try:
        return json.loads(metin)
    except json.JSONDecodeError:
        bas = metin.find("{")
        son = metin.rfind("}")
        if bas >= 0 and son > bas:
            return json.loads(metin[bas : son + 1])
        raise


def gemini(prompt):
    son_hata = None
    for model in MODELS:
        for deneme in range(2):
            try:
                response = SESSION.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0.9,
                        },
                    },
                    timeout=120,
                )
                response.raise_for_status()
                parts = response.json()["candidates"][0]["content"]["parts"]
                metin = "".join(
                    part.get("text", "") for part in parts if not part.get("thought")
                )
                data = json_cozumle(metin)
                if isinstance(data, list) and data:
                    data = data[0]
                if not isinstance(data, dict):
                    raise ValueError("Gemini geçerli bir JSON nesnesi döndürmedi")
                return data
            except Exception as exc:
                son_hata = exc
                print(f"Gemini hatası ({model}, deneme {deneme + 1}):", exc)
                time.sleep(3)
    raise RuntimeError(f"Gemini çalışmadı: {son_hata}")


def temiz_liste(deger, limit, hashtag=False):
    if not isinstance(deger, list):
        return []
    sonuc = []
    gorulen = set()
    for item in deger:
        item = re.sub(r"\s+", " ", str(item)).strip()
        if not item:
            continue
        if hashtag:
            item = "#" + re.sub(r"[^\wğüşöçıİĞÜŞÖÇ]", "", item.lstrip("#"), flags=re.UNICODE)
        else:
            item = item.lstrip("#").strip()
        key = item.casefold()
        if item and key not in gorulen:
            sonuc.append(item)
            gorulen.add(key)
        if len(sonuc) >= limit:
            break
    return sonuc


def hikaye_yaz(st, ep):
    gecmis = "\n".join(
        f"Bölüm {h.get('ep', '?')}: {h.get('title', '')} - {h.get('summary', '')}"
        for h in st.get("history", [])[-6:]
    ) or "Henüz bölüm yok; bu ilk bölüm."

    prompt = f"""Sen deneyimli bir Türkçe YouTube Shorts senaristi ve YouTube SEO editörüsün.

HİKÂYE DÜNYASI:
{DUNYA}

ÖNCEKİ BÖLÜMLER:
{gecmis}

GÖREV:
Bölüm {ep} için özgün, eğlenceli, akıcı ve izleyiciyi sonuna kadar tutacak bir hikâye oluştur.

HİKÂYE KURALLARI:
- Hikâye 90-120 kelime olsun; doğal, konuşma dilinde Türkçe kullan.
- İlk cümle güçlü bir merak kancası olsun.
- Son cümlede komik, şaşırtıcı veya tatmin edici bir final olsun.
- Önceki bölümlerin olaylarını veya esprilerini tekrarlama.
- Karakterlerin kişilikleri ve dünya tutarlılığı korunsun.
- Sahne tarifi, parantez, emoji veya hashtag hikâye metnine ekleme.
- Küfür, şiddet, gerçek kişi ve marka kullanma.

YOUTUBE SEO KURALLARI:
- Başlık Türkçe, doğal, merak uyandırıcı ve en fazla 60 karakter olsun.
- Açıklama hikâyeye özel, özgün ve yaklaşık 1000-1800 karakter olsun.
- Açıklamanın ilk iki cümlesi videonun konusunu açıkça anlatsın ve merak uyandırsın.
- Açıklamada ana konu ve karakterlerle ilgili doğal arama kelimeleri kullan; anahtar kelime doldurma yapma.
- İzleyiciyi kendi fikrini yorumlarda paylaşmaya ve kanala abone olmaya davet et.
- Açıklamanın sonunda 6-8 alakalı hashtag ver. Hashtagler açıklama metninden ayrı bir dizi olsun.
- 15-20 alakalı YouTube video etiketi üret. Etiketler # işareti içermesin; kısa arama ifadeleri olsun.
- Etiketler birbirinin kopyası olmasın; hikâyenin konusu, karakterler, böcek hikâyeleri ve Türkçe Shorts aramalarını kapsasın.
- Yanıltıcı, alakasız veya aşırı genel etiket üretme.
- Stok video araması için 4 kısa İngilizce arama ifadesi ver.

SADECE geçerli JSON döndür. Markdown kod çiti veya JSON dışında açıklama yazma.
Şu alanları kullan:
{{
  "title": "En fazla 60 karakterlik başlık",
  "script": "Seslendirilecek 90-120 kelimelik hikâye",
  "summary": "Tek cümlelik özet",
  "description": "1000-1800 karakterlik SEO uyumlu YouTube açıklaması; hashtagleri buraya ekleme",
  "clips": ["English stock video query 1", "query 2", "query 3", "query 4"],
  "hashtags": ["#Shorts", "#TürkçeHikaye"],
  "tags": ["YouTube etiketi 1", "YouTube etiketi 2"]
}}"""

    data = gemini(prompt)
    data["script"] = str(data.get("script", "")).strip()
    data["title"] = str(data.get("title", f"Çimen Mahallesi | Bölüm {ep}")).strip()[:60]
    data["summary"] = str(data.get("summary", "")).strip()

    if len(data["script"].split()) < 40:
        raise RuntimeError("Hikâye çok kısa geldi")
    if not data["summary"]:
        data["summary"] = data["script"][:180].rsplit(" ", 1)[0]

    data["clips"] = temiz_liste(data.get("clips"), 4) or [
        "ant macro", "ladybug on leaf", "spider web macro", "bee flying flower"
    ]
    data["hashtags"] = temiz_liste(data.get("hashtags"), 8, hashtag=True)
    if "#Shorts" not in data["hashtags"]:
        data["hashtags"].insert(0, "#Shorts")
    data["hashtags"] = data["hashtags"][:8]

    data["tags"] = temiz_liste(data.get("tags"), 20)
    defaults = ["Türkçe hikaye", "komik böcek hikayeleri", "Çimen Mahallesi", "YouTube Shorts"]
    for tag in defaults:
        if len(data["tags"]) >= 15:
            break
        if tag.casefold() not in {x.casefold() for x in data["tags"]}:
            data["tags"].append(tag)

    description = str(data.get("description", "")).strip()
    if len(description) < 500:
        description = (
            f"{data['title']} | Çimen Mahallesi'nin komik böcek hikâyeleri\n\n"
            f"{data['summary']}\n\n{data['script']}\n\n"
            "Karınca Kazım, Uğur Böceği Leyla, Örümcek Sedat ve Arı Berk'in "
            "eğlenceli maceralarını kaçırma. Sence bu bölümde en komik karakter kimdi? "
            "Yorumlarda bizimle paylaş! Yeni hikâyeler için kanala abone olmayı unutma."
        )
    description = description[:4300].rstrip()
    description += "\n\n" + " ".join(data["hashtags"])
    data["description"] = description[:4900]

    # YouTube API etiketlerinin toplam uzunluğu 500 karakteri aşmamalı.
    safe_tags = []
    total = 0
    for tag in data["tags"]:
        cost = len(tag) + (1 if safe_tags else 0)
        if total + cost <= 480:
            safe_tags.append(tag)
            total += cost
    data["tags"] = safe_tags
    return data


async def _edge(text, path):
    import edge_tts
    await edge_tts.Communicate(text, VOICE, rate="+5%").save(str(path))


def seslendir(text, path):
    for _ in range(3):
        try:
            asyncio.run(_edge(text, path))
            if path.exists() and path.stat().st_size > 5000:
                return
        except Exception as exc:
            print("edge-tts hatası:", exc)
            time.sleep(3)
    print("gTTS'e geçiliyor")
    from gtts import gTTS
    gTTS(text, lang="tr").save(str(path))


def sure_al(path):
    output = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)
    ])
    return float(output.decode().strip())


def srt_zaman(seconds):
    ms = int(round(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def altyazi_yaz(text, duration, path):
    words = text.split()
    chunks = [" ".join(words[i:i + 3]) for i in range(0, len(words), 3)]
    total = max(sum(len(chunk) for chunk in chunks), 1)
    current = 0.0
    lines = []
    for number, chunk in enumerate(chunks, 1):
        part_duration = duration * len(chunk) / total
        lines.append(
            f"{number}\n{srt_zaman(current)} --> {srt_zaman(current + part_duration)}\n{chunk}\n"
        )
        current += part_duration
    path.write_text("\n".join(lines), encoding="utf-8")


def klip_indir(query, path):
    for search in (query, "insect macro"):
        try:
            response = SESSION.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_KEY, "q": search, "per_page": 20, "safesearch": "true"},
                timeout=30,
            )
            response.raise_for_status()
            hits = response.json().get("hits", [])
        except Exception as exc:
            print("Pixabay hatası", search, exc)
            hits = []
        random.shuffle(hits)
        for hit in hits:
            videos = hit.get("videos", {})
            url = (videos.get("medium") or videos.get("small") or {}).get("url")
            if not url:
                continue
            try:
                with SESSION.get(url, stream=True, timeout=90) as response:
                    response.raise_for_status()
                    with path.open("wb") as output:
                        for chunk in response.iter_content(1 << 20):
                            if chunk:
                                output.write(chunk)
                if path.exists() and path.stat().st_size > 10_000:
                    return True
            except Exception as exc:
                print("Klip indirme hatası:", exc)
    return False


def calistir(command):
    subprocess.run(command, check=True)


def video_yap(clips, audio, duration, subtitles, output):
    segment_duration = duration / len(clips) + 0.4
    parts = []
    for index, clip in enumerate(clips):
        part = WORK / f"part_{index}.mp4"
        calistir([
            "ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(clip),
            "-t", f"{segment_duration:.2f}",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
            "-pix_fmt", "yuv420p", str(part),
        ])
        parts.append(part)

    list_file = WORK / "concat_list.txt"
    with list_file.open("w", encoding="utf-8") as file:
        for part in parts:
            file.write(f"file '{part.resolve().as_posix()}'\n")

    style = (
        "FontName=DejaVu Sans,FontSize=58,Bold=1,Alignment=2,MarginV=320,"
        "Outline=4,Shadow=0,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000"
    )
    subtitle_filter = f"subtitles='{subtitles.resolve().as_posix()}':original_size=1080x1920:force_style='{style}'"
    calistir([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
        "-i", str(list_file), "-i", str(audio), "-vf", subtitle_filter,
        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        "-shortest", str(output),
    ])


def yukle(path, title, description, tags):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    credentials = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=credentials)
    body = {
        "snippet": {
            "title": title[:100],
            "description": description,
            "tags": tags,
            "categoryId": "24",
            "defaultLanguage": "tr",
            "defaultAudioLanguage": "tr",
        },
        "status": {
            "privacyStatus": YOUTUBE_PRIVACY,
            "selfDeclaredMadeForKids": False,
        },
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(
            str(path), chunksize=-1, resumable=True, mimetype="video/mp4"
        ),
    )
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"YouTube yükleme: %{int(status.progress() * 100)}")
    video_id = response["id"]
    print(f"Yüklendi: https://youtube.com/shorts/{video_id} | gizlilik: {YOUTUBE_PRIVACY}")
    return video_id


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    state = durum_oku()
    episode = int(state.get("episode", 0)) + 1
    print("Bölüm", episode)

    data = hikaye_yaz(state, episode)
    print("Başlık:", data["title"])
    print("Açıklama karakter sayısı:", len(data["description"]))
    print("YouTube etiketi sayısı:", len(data["tags"]))
    print("Hashtag sayısı:", len(data["hashtags"]))

    audio = WORK / "voice.mp3"
    seslendir(data["script"], audio)
    duration = sure_al(audio)
    print("Ses süresi:", round(duration, 1), "sn")

    subtitles = WORK / "subtitles.srt"
    altyazi_yaz(data["script"], duration, subtitles)

    clips = []
    for index, query in enumerate(data["clips"]):
        clip_path = WORK / f"clip_{index}.mp4"
        if klip_indir(query, clip_path):
            clips.append(clip_path)
    if not clips:
        raise RuntimeError("Hiç stok video indirilemedi")

    output = WORK / "final.mp4"
    video_yap(clips, audio, duration, subtitles, output)

    if UPLOAD:
        video_id = yukle(output, data["title"], data["description"], data["tags"])
        state["episode"] = episode
        state.setdefault("history", []).append({
            "ep": episode,
            "title": data["title"],
            "summary": data["summary"],
        })
        state["last_video_id"] = video_id
        durum_yaz(state)
    else:
        print("UPLOAD=0; yükleme atlandı. Video:", output)


if __name__ == "__main__":
    main()
    
