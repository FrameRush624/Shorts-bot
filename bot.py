#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Çimen Mahallesi YouTube Shorts botu.

GitHub Actions ortam değişkenleri:
  GEMINI_API_KEY, PIXABAY_API_KEY, YT_REFRESH_TOKEN, YT_CLIENT_ID,
  YT_CLIENT_SECRET
İsteğe bağlı:
  UPLOAD=1, YOUTUBE_PRIVACY=public, MADE_FOR_KIDS=false
"""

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
# -----------------------------------------------------------------------------
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PIXABAY_KEY = os.environ["PIXABAY_API_KEY"]
UPLOAD = os.environ.get("UPLOAD", "1").strip() == "1"
YOUTUBE_PRIVACY = os.environ.get("YOUTUBE_PRIVACY", "public").strip().lower()
MADE_FOR_KIDS = os.environ.get("MADE_FOR_KIDS", "false").strip().lower() == "true"

if YOUTUBE_PRIVACY not in {"public", "unlisted", "private"}:
    raise ValueError("YOUTUBE_PRIVACY public, unlisted veya private olmalı")

MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]
VOICE = "tr-TR-AhmetNeural"
STATE_FILE = Path("state.json")
WORK = Path("work")
SESSION = requests.Session()

DUNYA = """Hikâyeler 'Çimen Mahallesi' adlı minik bir böcek mahallesinde geçer.
Karakterler:
- Karınca Kazım: Çok çalışkan ama sürekli şanssız; her işi ters gider.
- Uğur Böceği Leyla: Kendinden emin, büyük planlar yapar ama planları saçmalıkla biter.
- Örümcek Sedat: Aşırı dramatik; her küçük olayı felaket gibi anlatır.
- Arı Berk: Hızlı konuşan, mahallenin dedikoducusu.
Ton: Komik, absürt, sıcak ve çocuk dostu. Her bölüm kendi içinde bitmeli;
karakterlerin kişilikleri ve hikâye dünyası tutarlı kalmalı."""


# -----------------------------------------------------------------------------
# DURUM VE JSON
# -----------------------------------------------------------------------------
def durum_oku():
    if not STATE_FILE.exists():
        return {"episode": 0, "history": []}
    try:
        with STATE_FILE.open("r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("state.json bir JSON nesnesi değil")
        data.setdefault("episode", 0)
        data.setdefault("history", [])
        if not isinstance(data["history"], list):
            data["history"] = []
        return data
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print("Durum dosyası okunamadı; yeni durum açılıyor:", exc)
        return {"episode": 0, "history": []}


def durum_yaz(state):
    state["history"] = state.get("history", [])[-12:]
    temp = STATE_FILE.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)
    temp.replace(STATE_FILE)


def json_cozumle(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


# -----------------------------------------------------------------------------
# GEMINI
# -----------------------------------------------------------------------------
def gemini(prompt, temperature=0.9):
    last_error = None
    for model in MODELS:
        for attempt in range(2):
            try:
                response = SESSION.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": temperature,
                        },
                    },
                    timeout=120,
                )
                response.raise_for_status()
                parts = response.json()["candidates"][0]["content"]["parts"]
                raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                data = json_cozumle(raw)
                if isinstance(data, list) and data:
                    data = data[0]
                if not isinstance(data, dict):
                    raise ValueError("Gemini geçerli bir JSON nesnesi döndürmedi")
                return data
            except Exception as exc:
                last_error = exc
                print(f"Gemini hatası ({model}, deneme {attempt + 1}): {exc}")
                time.sleep(3)
    raise RuntimeError(f"Gemini çalışmadı: {last_error}")


def temiz_liste(value, limit, hashtag=False):
    if not isinstance(value, list):
        return []
    result, seen = [], set()
    for item in value:
        item = re.sub(r"\s+", " ", str(item)).strip()
        if not item:
            continue
        if hashtag:
            item = "#" + re.sub(
                r"[^\wğüşöçıİĞÜŞÖÇ]", "", item.lstrip("#"), flags=re.UNICODE
            )
        else:
            item = item.lstrip("#").strip()
        key = item.casefold()
        if item and key not in seen:
            result.append(item)
            seen.add(key)
        if len(result) >= limit:
            break
    return result


def aciklama_tamamla(data, episode):
    """Kısa gelen açıklamayı tekrar ürettir; boş/bozuk sonuçta doğal yedek kullan."""
    description = str(data.get("description", "")).strip()
    if len(description) >= 1500:
        return description

    prompt = f"""Aşağıdaki YouTube Shorts videosu için Türkçe, özgün, doğal ve SEO uyumlu
bir açıklama yaz. 1500-2200 karakter arasında olsun. İlk iki cümle videonun
konusunu net anlatsın. Karakterleri ve hikâyenin gerçek olayını kullan; olmayan
olay uydurma. Arama kelimelerini doğal biçimde geçir, anahtar kelime doldurma.
Sonunda izleyiciye hikâyedeki en komik karakteri sor ve abone olmaya davet et.
Hashtag yazma. Sadece JSON döndür: {{"description":"..."}}
Başlık: {data['title']}
Özet: {data['summary']}
Hikâye: {data['script']}
Bölüm: {episode}
Mevcut açıklama (gerekirse geliştir): {description}
"""
    try:
        improved = str(gemini(prompt, temperature=0.7).get("description", "")).strip()
        if len(improved) > len(description):
            description = improved
    except Exception as exc:
        print("Açıklama genişletme denemesi başarısız:", exc)

    if len(description) < 1500:
        # Model ikinci denemede de kısa dönerse, hikâyeye dayalı doğal bir yedek.
        description = (
            f"{data['title']} | Çimen Mahallesi'nin komik böcek hikâyeleri\n\n"
            f"{data['summary']} Bu Shorts bölümünde Çimen Mahallesi sakinlerinin "
            f"başına gelen beklenmedik ve eğlenceli olayı izliyorsun. Hikâyenin "
            f"merkezinde Karınca Kazım, Uğur Böceği Leyla, Örümcek Sedat ve Arı Berk'in "
            f"kendilerine özgü karakterleri ve komik tepkileri var.\n\n"
            f"{data['script']}\n\n"
            "Çimen Mahallesi'nde her gün başka bir karışıklık yaşanıyor. Bazen "
            "Karınca Kazım'ın iyi niyetli planları ters gidiyor, bazen Leyla'nın "
            "büyük fikirleri herkesi şaşırtıyor, bazen de Sedat küçücük bir olayı "
            "mahalle gündemine taşıyor. Arı Berk ise olan biteni herkesten önce "
            "duyup yorumlamaya hazır. Bu bölümdeki olayın en komik tarafı sence neydi?\n\n"
            "Türkçe kısa hikâyeleri, komik böcek maceralarını ve Çimen Mahallesi'nin "
            "yeni bölümlerini seviyorsan videoyu beğenebilir, düşünceni yorumlarda "
            "paylaşabilir ve yeni Shorts hikâyeleri için kanala abone olabilirsin. "
            "Her bölümde yeni bir olay, tanıdık karakterler ve beklenmedik bir son var.\n\n"
            f"Bölüm {episode} | Çimen Mahallesi"
        )
    return description


def hikaye_yaz(state, episode):
    history = "\n".join(
        f"Bölüm {h.get('ep', '?')}: {h.get('title', '')} - {h.get('summary', '')}"
        for h in state.get("history", [])[-6:]
    ) or "Henüz bölüm yok; bu ilk bölüm."

    prompt = f"""Sen deneyimli bir Türkçe YouTube Shorts senaristi ve SEO editörüsün.

HİKÂYE DÜNYASI:
{DUNYA}

ÖNCEKİ BÖLÜMLER:
{history}

GÖREV: Bölüm {episode} için özgün, eğlenceli, akıcı bir hikâye üret.
HİKÂYE:
- Seslendirmeye uygun, doğal Türkçe ile 90-120 kelime.
- İlk cümle güçlü bir merak kancası; son cümle komik/şaşırtıcı final olsun.
- Önceki bölümlerin olaylarını ve esprilerini tekrarlama.
- Sahne tarifi, parantez, emoji veya hashtag hikâye metnine yazma.
- Küfür, şiddet, gerçek kişi veya marka kullanma.

YOUTUBE METADATA:
- Başlık Türkçe ve en fazla 60 karakter olsun.
- Açıklama 1500-2200 karakter, hikâyeye özel ve doğal SEO diliyle yazılsın.
- İlk iki cümle videonun gerçek konusunu açıkça anlatsın.
- Karakter adları ve konuya uygun arama ifadeleri doğal biçimde geçsin.
- İzleyiciye yorum sorusu sor ve abone olmaya davet et.
- 6-8 alakalı hashtag üret; # işareti olsun. #Shorts mutlaka bulunsun.
- 15-20 alakalı YouTube etiketi üret; # kullanma, kısa arama ifadeleri olsun.
- Stok görüntü araması için 4 kısa İngilizce ifade üret.
- Yanıltıcı veya alakasız anahtar kelime kullanma.

SADECE şu alanları içeren geçerli JSON döndür:
{{
  "title": "En fazla 60 karakter",
  "script": "90-120 kelimelik seslendirme metni",
  "summary": "Tek cümlelik özet",
  "description": "1500-2200 karakterlik açıklama; hashtagleri ekleme",
  "clips": ["English query 1", "query 2", "query 3", "query 4"],
  "hashtags": ["#Shorts", "#TürkçeHikaye"],
  "tags": ["YouTube etiketi 1", "YouTube etiketi 2"]
}}"""

    data = gemini(prompt)
    data["script"] = str(data.get("script", "")).strip()
    data["title"] = str(data.get("title", f"Çimen Mahallesi Bölüm {episode}")).strip()[:60]
    data["summary"] = str(data.get("summary", "")).strip()
    if len(data["script"].split()) < 40:
        raise RuntimeError("Hikâye çok kısa geldi; video üretilmedi")
    if not data["summary"]:
        data["summary"] = data["script"][:180].rsplit(" ", 1)[0]

    data["clips"] = temiz_liste(data.get("clips"), 4) or [
        "ant macro", "ladybug on leaf", "spider web macro", "bee flying flower"
    ]
    data["hashtags"] = temiz_liste(data.get("hashtags"), 8, hashtag=True)
    if "#shorts" not in {h.casefold() for h in data["hashtags"]}:
        data["hashtags"].insert(0, "#Shorts")
    hashtag_defaults = [
        "#ÇimenMahallesi", "#BöcekHikayeleri", "#KomikHikaye",
        "#TürkçeShorts", "#KarıncaKazım", "#UğurBöceği", "#ÖrümcekSedat",
    ]
    for hashtag in hashtag_defaults:
        if len(data["hashtags"]) >= 8:
            break
        if hashtag.casefold() not in {h.casefold() for h in data["hashtags"]}:
            data["hashtags"].append(hashtag)
    data["hashtags"] = data["hashtags"][:8]

    # 15-20 alakalı etiket hedeflenir; YouTube'un 500 karakter sınırı korunur.
    data["tags"] = temiz_liste(data.get("tags"), 20)
    defaults = [
        "Türkçe hikaye", "komik böcek hikayeleri", "Çimen Mahallesi",
        "YouTube Shorts", "kısa hikaye", "komik hikaye", "böcek hikayesi",
        "Türkçe shorts", "animasyon hikaye", "karınca hikayesi",
    ]
    for tag in defaults:
        if len(data["tags"]) >= 20:
            break
        if tag.casefold() not in {x.casefold() for x in data["tags"]}:
            data["tags"].append(tag)

    data["description"] = aciklama_tamamla(data, episode).strip()
    data["description"] = data["description"][:4700].rstrip()
    data["description"] += "\n\n" + " ".join(data["hashtags"])
    data["description"] = data["description"][:4900]

    safe_tags, total = [], 0
    for tag in data["tags"]:
        cost = len(tag) + (1 if safe_tags else 0)
        if total + cost <= 480:
            safe_tags.append(tag)
            total += cost
    data["tags"] = safe_tags
    return data


# -----------------------------------------------------------------------------
# SES, ALTYAZI VE VİDEO
# -----------------------------------------------------------------------------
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
    current, lines = 0.0, []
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
    subtitle_filter = (
        f"subtitles='{subtitles.resolve().as_posix()}':original_size=1080x1920:"
        f"force_style='{style}'"
    )
    calistir([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
        "-i", str(list_file), "-i", str(audio), "-vf", subtitle_filter,
        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        "-shortest", str(output),
    ])


# -----------------------------------------------------------------------------
# YOUTUBE YÜKLEME
# -----------------------------------------------------------------------------
def yukle(path, title, description, tags):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    required = ["YT_REFRESH_TOKEN", "YT_CLIENT_ID", "YT_CLIENT_SECRET"]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError("Eksik YouTube GitHub Secret: " + ", ".join(missing))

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
            "description": description[:4900],
            "tags": tags,
            "categoryId": "24",
            "defaultLanguage": "tr",
            "defaultAudioLanguage": "tr",
        },
        "status": {
            "privacyStatus": YOUTUBE_PRIVACY,
            "selfDeclaredMadeForKids": MADE_FOR_KIDS,
        },
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(
            str(path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4"
        ),
    )
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"YouTube yükleme: %{int(status.progress() * 100)}")
    video_id = response["id"]
    print(
        f"Yüklendi: https://youtube.com/shorts/{video_id} "
        f"| gizlilik: {YOUTUBE_PRIVACY} | etiket: {len(tags)}"
    )
    return video_id


# -----------------------------------------------------------------------------
# ANA AKIŞ
# -----------------------------------------------------------------------------
def main():
    WORK.mkdir(parents=True, exist_ok=True)
    state = durum_oku()
    episode = int(state.get("episode", 0)) + 1
    print("Bölüm:", episode)
    print("YouTube gizlilik ayarı:", YOUTUBE_PRIVACY)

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
        state.setdefault("history"
