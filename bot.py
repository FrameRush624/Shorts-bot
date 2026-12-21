import asyncio
import json
import os
import random
import re
import subprocess
import time
from datetime import date, timedelta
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
    # Yedek: yukarıdakiler aşırı yüklenirse (503) bunlar denenir
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]
GEMINI_TOPLAM_SURE = 600  # Gemini için en fazla 10 dakika harca (saniye)
VOICE = "tr-TR-AhmetNeural"
CHANNEL_STRATEGY_FILE = Path("memory/channel_strategy.json")
STATE_FILE = Path("state.json")
WORK = Path("work")

KATEGORILER = [
    "Gelecek dünyası ve şehirler",
    "İnsanlığın geleceği ve insan vücudu",
    "Hayvanlar ve hayvanların olası evrimi",
    "Doğa, iklim ve gezegen senaryoları",
    "Bilim ve geleceğin teknolojileri",
    "Alternatif tarih ve ya şöyle olsaydı senaryoları",
]
KANAL_KONSEPTI = "Ya Böyle Olsaydı? — bilimsel temeli olan, şaşırtıcı ve hayal gücünü çalıştıran kısa varsayım senaryoları."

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
    st["history"] = st.get("history", [])[-60:]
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
    baslangic = time.time()
    beklemeler = [0, 20, 45]  # 3 tur: hemen, 20 sn sonra, 45 sn sonra
    for tur, bekle in enumerate(beklemeler):
        if bekle:
            if time.time() - baslangic + bekle > GEMINI_TOPLAM_SURE:
                break
            print(f"Tüm modeller başarısız; {bekle} sn sonra {tur + 1}. tur...", flush=True)
            time.sleep(bekle)
        for model in MODELS:
            for deneme in range(2):
                if time.time() - baslangic > GEMINI_TOPLAM_SURE:
                    raise RuntimeError(f"Gemini çalışmadı (süre doldu): {son_hata}")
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
                        timeout=90,
                    )
                    if response.status_code == 404:
                        print(f"Model bulunamadı, atlanıyor: {model}", flush=True)
                        son_hata = RuntimeError(f"{model} bulunamadı (404)")
                        break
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
                    print(f"Gemini başarılı: {model}", flush=True)
                    return data
                except Exception as exc:
                    son_hata = exc
                    print(f"Gemini hatası ({model}, deneme {deneme + 1}):", exc, flush=True)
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


def hikaye_yaz_tek(st, ep):
    gecmis = "\n".join(
        f"{h.get('category', '')} | {h.get('title', '')} | {h.get('summary', '')}"
        for h in st.get("history", [])[-40:]
    ) or "Henüz video yok."
    strategy = strateji_oku()
    strategy_text = json.dumps(strategy, ensure_ascii=False, indent=2)

    prompt = f"""Sen Türkçe, yüksek izlenme potansiyelli YouTube Shorts videoları yazan bir senarist ve görsel yönetmensin.

KANAL KONSEPTİ: {KANAL_KONSEPTI}
KATEGORİLER: {', '.join(KATEGORILER)}
ÖNCEKİ VİDEOLAR (bunları ve benzer fikirleri tekrarlama):
{gecmis}

KANAL ANALİZİNDEN ÖĞRENİLEN STRATEJİ (öncelik ver, ancak çeşitliliği koru):
{strategy_text}

Bölüm {ep} için bu kategorilerden birini seç. Kategori dağılımını çeşitlendir; art arda aynı kategoriye saplanma.
İçerik; dünya, insanlık, hayvanlar, doğa, teknoloji, bilim veya alternatif tarih hakkında olabilir.
Varsayımlar ilgi çekici olsun ama gerçek bilgi verdiğin yerlerde uydurma bilimsel kesinlik iddiasında bulunma. Alternatif tarih/kurgu olduğunu açıkça hissettir.

FORMAT:
- Türkçe, doğal ve akıcı anlatım; 85-125 kelime.
- Yaklaşık 30-60 saniyelik seslendirme.
- İlk cümle ilk 2 saniyede merak uyandırsın.
- Tek bir ana varsayımı takip et; mantıklı neden-sonuç zinciri kur; finalde güçlü bir ters köşe veya soru olsun.
- Korku/şiddet/grafik içerik yok; çocuklara yönelik olduğu varsayılmasın.
- 6 ayrı görsel sahne üret. Her sahnenin arama ifadesi, o sahnede anlatılan somut nesne/yer/olayla doğrudan ilgili olsun.
- Görsel arama ifadeleri İngilizce, Pixabay'de bulunabilir gerçek çekim/stock görüntüleri tarif etsin. Soyut, şiirsel veya geleceğe dair stockta bulunması imkânsız ifadeler verme; sahne için mümkün olan en yakın somut görseli tarif et.
- Bir sahne için uygun görüntü bulunamayacaksa genel/alakasız kelime kullanma; en yakın somut görseli seç.

SADECE geçerli JSON döndür:
{{
  "category": "seçilen kategori",
  "title": "60 karakteri geçmeyen merak uyandırıcı başlık",
  "script": "seslendirilecek anlatım",
  "summary": "tek cümlelik özet",
  "hook": "ilk 1-2 saniyede söylenecek en güçlü kısa açılış cümlesi",
  "mood": "mysterious|epic|curious|tense|wonder",
  "description": "konuya özel, doğal ve 500-1800 karakterlik YouTube açıklaması; hashtagleri ekleme",
  "scenes": [
    {{"visual": "specific English stock video search phrase", "beat": "bu görüntünün anlattığı kısa sahne"}},
    {{"visual": "...", "beat": "..."}},
    {{"visual": "...", "beat": "..."}},
    {{"visual": "...", "beat": "..."}},
    {{"visual": "...", "beat": "..."}},
    {{"visual": "...", "beat": "..."}}
  ],
  "hashtags": ["#Shorts", "#..."],
  "tags": ["15-20 alakalı Türkçe YouTube etiketi"]
}}
"""

    data = gemini(prompt)
    data["script"] = str(data.get("script", "")).strip()
    data["title"] = str(data.get("title", f"Ya Böyle Olsaydı? | {ep}")).strip()[:60]
    data["summary"] = str(data.get("summary", "")).strip()
    data["hook"] = str(data.get("hook", "")).strip() or (data["script"].split(".")[0].strip() + ".")
    if data["hook"] and not data["script"].casefold().startswith(data["hook"].casefold()[:min(24, len(data["hook"]))]):
        data["script"] = data["hook"] + " " + data["script"]
    data["mood"] = str(data.get("mood", "wonder")).strip().lower()
    data["category"] = str(data.get("category", "Genel senaryolar")).strip()
    if len(data["script"].split()) < 65:
        raise RuntimeError("Senaryo 30 saniyelik alt sınıra göre çok kısa")
    if len(data["script"].split()) > 145:
        raise RuntimeError("Senaryo 60 saniyelik üst sınıra göre çok uzun")

    scenes = data.get("scenes", [])
    if not isinstance(scenes, list) or len(scenes) != 6:
        raise RuntimeError("Gemini tam 6 sahne üretmedi; alakasız görselle devam edilmeyecek")
    cleaned = []
    for scene in scenes:
        if not isinstance(scene, dict):
            raise RuntimeError("Sahne verisi geçersiz")
        visual = str(scene.get("visual", "")).strip()
        beat = str(scene.get("beat", "")).strip()
        if len(visual.split()) < 2 or not beat:
            raise RuntimeError("Görsel sahne tarifi eksik")
        cleaned.append({"visual": visual, "beat": beat})
    data["scenes"] = cleaned

    data["hashtags"] = temiz_liste(data.get("hashtags"), 8, hashtag=True)
    if "#Shorts" not in data["hashtags"]:
        data["hashtags"].insert(0, "#Shorts")
    data["hashtags"] = data["hashtags"][:8]
    data["tags"] = temiz_liste(data.get("tags"), 20)
    description = str(data.get("description", "")).strip()
    if len(description) < 300:
        description = f"{data['title']}\n\n{data['summary']}\n\n{data['script']}\n\nSence böyle bir durumda ne olurdu? Fikrini yorumlara yaz. Yeni senaryolar için abone ol!"
    data["description"] = (description[:4300].rstrip() + "\n\n" + " ".join(data["hashtags"]))[:4900]
    if not data["tags"]:
        data["tags"] = ["ya böyle olsaydı", "ilginç bilgiler", "gelecek", "bilim", "alternatif tarih", "shorts"]
    return data


def hikaye_yaz(st, ep):
    # Gemini ulaşılamıyorsa tekrar denemenin anlamı yok; ama senaryo
    # uzunluk/sahne doğrulamasından geçmezse yeni senaryo istenir.
    son = None
    for deneme in range(3):
        try:
            return hikaye_yaz_tek(st, ep)
        except RuntimeError as exc:
            if "Gemini çalışmadı" in str(exc):
                raise
            son = exc
            print(f"Senaryo reddedildi ({deneme + 1}/3): {exc}", flush=True)
    raise RuntimeError(f"Geçerli senaryo üretilemedi: {son}")


def strateji_oku():
    """Analyst tarafından güncellenen, üretim prompt'una aktarılan kalıcı kanal stratejisi."""
    default = {
        "version": 1,
        "principles": [
            "İlk 2 saniyede doğrudan şaşırtıcı varsayımı göster.",
            "Her sahne anlatılan cümleyle somut biçimde eşleşsin.",
            "Gereksiz giriş ve tekrar kullanma.",
            "Finalde izleyiciyi yorum yapmaya teşvik eden güçlü bir sonuç veya soru bırak."
        ],
        "successful_topics": [],
        "weak_topics": [],
        "successful_hook_patterns": [],
        "avoid": [],
        "last_updated": None
    }
    try:
        if CHANNEL_STRATEGY_FILE.exists():
            data = json.loads(CHANNEL_STRATEGY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                default.update(data)
    except (OSError, json.JSONDecodeError) as exc:
        print("Kanal stratejisi okunamadı:", exc)
    return default


def prosedurel_muzik_uret(path, duration, mood):
    """Harici telifli parça kullanmadan FFmpeg ile düşük seviyeli ambient ses yatağı üretir."""
    mood_freq = {
        "mysterious": (110, 164.81, 220),
        "epic": (73.42, 110, 146.83),
        "tense": (98, 146.83, 196),
        "curious": (130.81, 196, 261.63),
        "wonder": (110, 164.81, 246.94),
    }
    f1, f2, f3 = mood_freq.get(mood, mood_freq["wonder"])
    d = max(1.0, float(duration) + 0.5)
    source = (
        f"aevalsrc=0.035*sin(2*PI*{f1}*t)+0.022*sin(2*PI*{f2}*t)+"
        f"0.012*sin(2*PI*{f3}*t):s=44100:d={d:.2f}"
    )
    calistir([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
        "-af", f"afade=t=in:st=0:d=1.5,afade=t=out:st={max(0,d-2):.2f}:d=2,alimiter=limit=0.8",
        "-t", f"{d:.2f}", "-ar", "44100", "-ac", "2",
        "-codec:a", "libmp3lame", "-b:a", "128k", str(path)
    ])


def ses_efekti_uret(path, duration):
    """Sahne geçişleri için kısa, sentetik whoosh efektleri."""
    d = max(1.0, float(duration))
    source = f"anoisesrc=color=white:duration={d:.2f}:sample_rate=44100"
    calistir([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
        "-af", "highpass=f=900,lowpass=f=6500,volume=0.10,tremolo=f=2:d=0.6,"
              "afade=t=in:st=0:d=0.08,"
              f"afade=t=out:st={max(0,d-0.18):.2f}:d=0.18",
        "-t", f"{d:.2f}", "-ar", "44100", "-ac", "2",
        "-codec:a", "libmp3lame", "-b:a", "96k", str(path)
    ])


def kapak_yap(clip, title, output):
    """İlk sahneden dikey Shorts kapak karesi üretir."""
    words = re.sub(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü?!.:, -]", "", title).strip()
    words = words[:52]
    # drawtext metnini güvenli kaçır
    escaped = words.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%")
    lines = []
    current = ""
    for word in escaped.split():
        if len(current) + len(word) > 17 and current:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)
    text = r"\n".join(lines[:3])
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "eq=contrast=1.12:saturation=1.18,"
        f"drawbox=x=45:y=1120:w=990:h=520:color=black@0.48:t=fill,"
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
        f"text='{text}':fontcolor=white:fontsize=82:line_spacing=16:"
        "borderw=5:bordercolor=black:x=(w-text_w)/2:y=1260"
    )
    try:
        calistir([
            "ffmpeg", "-y", "-loglevel", "error", "-ss", "1.0", "-i", str(clip),
            "-frames:v", "1", "-vf", vf, "-q:v", "2", str(output)
        ])
        return output.exists() and output.stat().st_size > 10000
    except Exception as exc:
        print("Kapak üretilemedi:", exc)
        return False


def kapak_yukle(video_id, image_path):
    """YouTube Data API thumbnails.set; kanal uygunluğu/işlem durumu nedeniyle başarısız olabilir."""
    try:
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
        # thumbnails.set işlemini video işlenmeden göndermemek için sınırlı süre bekle.
        ready = False
        for attempt in range(18):
            info = youtube.videos().list(part="processingDetails", id=video_id).execute()
            items = info.get("items", [])
            status = items[0].get("processingDetails", {}).get("processingStatus") if items else None
            if status == "succeeded":
                ready = True
                break
            if status == "failed":
                print("YouTube video işleme başarısız; özel kapak atlandı.")
                return False
            time.sleep(10)
        if not ready:
            print("Video işleme henüz tamamlanmadı; özel kapak atlandı.")
            return False
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(image_path), mimetype="image/jpeg", resumable=False)
        ).execute()
        print("Özel Shorts kapağı yüklendi.")
        return True
    except Exception as exc:
        print("Özel kapak yüklenemedi (video yine yayında):", exc)
        return False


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
    # Yalnızca sahneye özel sorgu kullanılır. Alakasız genel fallback kesinlikle yok.
    try:
        response = SESSION.get(
            "https://pixabay.com/api/videos/",
            params={"key": PIXABAY_KEY, "q": query, "per_page": 30, "safesearch": "true"},
            timeout=30,
        )
        response.raise_for_status()
        hits = response.json().get("hits", [])
    except Exception as exc:
        print("Pixabay hatası", query, exc)
        return False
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


def video_yap(clips, audio, duration, subtitles, output, mood="wonder"):
    segment_duration = duration / len(clips) + 0.4
    parts = []
    for index, clip in enumerate(clips):
        part = WORK / f"part_{index}.mp4"
        # Her sahnede yavaş kamera yaklaşması ve hafif renk/kontrast düzenlemesi.
        motion_filter = (
            "scale=1180:2100:force_original_aspect_ratio=increase,"
            "crop=1180:2100,"
            "zoompan=z='min(zoom+0.0007,1.07)':"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            "d=1:s=1080x1920:fps=30,"
            "eq=contrast=1.08:saturation=1.12:brightness=0.01,"
            "fps=30,setsar=1"
        )
        calistir([
            "ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(clip),
            "-t", f"{segment_duration:.2f}", "-vf", motion_filter,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", str(part),
        ])
        parts.append(part)

    list_file = WORK / "concat_list.txt"
    with list_file.open("w", encoding="utf-8") as file:
        for part in parts:
            file.write(f"file '{part.resolve().as_posix()}'\n")

    style = (
        "FontName=DejaVu Sans,FontSize=58,Bold=1,Alignment=2,MarginV=320,"
        "Outline=4,Shadow=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000"
    )
    subtitle_filter = f"subtitles='{subtitles.resolve().as_posix()}':original_size=1080x1920:force_style='{style}'"

    music = WORK / "music_bed.mp3"
    sfx = WORK / "transition_sfx.mp3"
    prosedurel_muzik_uret(music, duration, mood)
    ses_efekti_uret(sfx, duration)

    # Seslendirme önde, müzik ve geçiş sesleri düşük seviyede.
    calistir([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-i", str(audio), "-i", str(music), "-i", str(sfx),
        "-filter_complex",
        "[1:a]volume=1.0[voice];[2:a]volume=0.32[music];"
        "[3:a]volume=0.18[sfx];[voice][music][sfx]amix=inputs=3:duration=first:dropout_transition=2,"
        "alimiter=limit=0.95[aout]",
        "-vf", subtitle_filter,
        "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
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
    for index, scene in enumerate(data["scenes"]):
        clip_path = WORK / f"clip_{index}.mp4"
        print(f"Sahne {index + 1}/6 görsel aranıyor: {scene['visual']}")
        kelimeler = scene["visual"].split()
        sorgular = [scene["visual"]]
        if len(kelimeler) > 3:
            sorgular.append(" ".join(kelimeler[:3]))
        if len(kelimeler) > 2:
            sorgular.append(" ".join(kelimeler[:2]))
        if not any(klip_indir(q, clip_path) for q in sorgular):
            raise RuntimeError(
                f"Sahne {index + 1} için uygun arama sonucundan video indirilemedi. "
                "Alakasız görüntüyle yayın yapılmayacak."
            )
        clips.append(clip_path)

    output = WORK / "final.mp4"
    video_yap(clips, audio, duration, subtitles, output, data.get("mood", "wonder"))
    thumbnail = WORK / "thumbnail.jpg"
    thumbnail_ok = kapak_yap(clips[0], data["title"], thumbnail)

    if UPLOAD:
        video_id = yukle(output, data["title"], data["description"], data["tags"])
        if thumbnail_ok:
            kapak_yukle(video_id, thumbnail)
        state["episode"] = episode
        state.setdefault("history", []).append({
            "ep": episode,
            "video_id": video_id,
            "title": data["title"],
            "summary": data["summary"],
            "category": data["category"],
            "hook": data.get("hook", ""),
            "mood": data.get("mood", "wonder"),
            "published_at": date.today().isoformat(),
        })
        state["last_video_id"] = video_id
        durum_yaz(state)
    else:
        print("UPLOAD=0; yükleme atlandı. Video:", output)


if __name__ == "__main__":
    main()
