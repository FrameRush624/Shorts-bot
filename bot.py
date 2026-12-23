import asyncio
import difflib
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
    st["history"] = st.get("history", [])[-200:]
    st["used_clips"] = st.get("used_clips", [])[-600:]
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


def benzer(a, b):
    sade = lambda x: re.sub(r"[^\w ]", "", x.casefold()).strip()
    return difflib.SequenceMatcher(None, sade(a), sade(b)).ratio()


def giris_temizle(script, title):
    """Başlığı okuyan veya kendini tekrar eden açılış cümlelerini siler."""
    cumleler = [c for c in re.split(r"(?<=[.!?…])\s+", script.strip()) if c]
    if len(cumleler) > 1 and benzer(cumleler[0], title) > 0.7:
        cumleler.pop(0)
    while len(cumleler) > 1 and benzer(cumleler[0], cumleler[1]) > 0.7:
        cumleler.pop(1)
    return " ".join(cumleler)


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
- "script" doğrudan hook cümlesiyle başlasın ve hook yalnızca bir kez geçsin. Başlığı okuma, aynı fikri iki cümleyle tekrarlama.
- Her sahneye "subject" alanı ekle: görüntüde mutlaka görünmesi gereken TEK İngilizce isim (örn. "bird"). "visual" ifadesi de bu nesneyi içersin.
- İlk sahnenin subject değeri başlığın ana öznesi olsun.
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
    {{"subject": "bird", "visual": "specific English stock video search phrase", "beat": "bu görüntünün anlattığı kısa sahne"}},
    {{"subject": "...", "visual": "...", "beat": "..."}},
    {{"subject": "...", "visual": "...", "beat": "..."}},
    {{"subject": "...", "visual": "...", "beat": "..."}},
    {{"subject": "...", "visual": "...", "beat": "..."}},
    {{"subject": "...", "visual": "...", "beat": "..."}}
  ],
  "hashtags": ["#Shorts", "#..."],
  "tags": ["15-20 alakalı Türkçe YouTube etiketi"]
}}
"""

    data = gemini(prompt)
    data["script"] = str(data.get("script", "")).strip()
    data["title"] = str(data.get("title", f"Ya Böyle Olsaydı? | {ep}")).strip()[:60]
    data["summary"] = str(data.get("summary", "")).strip()
    data["hook"] = str(data.get("hook", "")).strip()
    data["script"] = giris_temizle(data["script"], data["title"])
    for eski in st.get("history", []):
        if benzer(data["title"], eski.get("title", "")) > 0.75:
            raise RuntimeError("Başlık eski bir videoya çok benziyor")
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
        subject = re.sub(r"[^a-z ]", "", str(scene.get("subject", "")).lower()).split()
        if not subject:
            raise RuntimeError("Sahne öznesi eksik")
        cleaned.append({"subject": subject[-1], "visual": visual, "beat": beat})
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


def kapak_yap(video, output):
    """Başlık yazılı açılış karesini kapak olarak alır."""
    try:
        calistir([
            "ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(video),
            "-frames:v", "1", "-q:v", "3", str(output)
        ])
        return output.exists() and output.stat().st_size > 5000
    except Exception as exc:
        print("Kapak üretilemedi:", exc)
        return False


def youtube_baglan():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
    )
    return build("youtube", "v3", credentials=credentials)


def kapak_yukle(video_id, image_path):
    """Kapak yüklenemese de video yayında kalır."""
    from googleapiclient.http import MediaFileUpload

    for deneme in range(3):
        time.sleep(20)
        try:
            youtube_baglan().thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(image_path), mimetype="image/jpeg"),
            ).execute()
            print("Kapak yüklendi.")
            return True
        except Exception as exc:
            print(f"Kapak yüklenemedi ({deneme + 1}/3):", exc)
    return False


async def _edge(text, path):
    """Sesi kaydeder, kelime zamanlarını döndürür."""
    import edge_tts
    try:
        konusma = edge_tts.Communicate(text, VOICE, rate="+5%", boundary="WordBoundary")
    except TypeError:  # eski edge-tts sürümü
        konusma = edge_tts.Communicate(text, VOICE, rate="+5%")
    kelimeler = []
    with path.open("wb") as output:
        async for parca in konusma.stream():
            if parca["type"] == "audio":
                output.write(parca["data"])
            elif parca["type"] == "WordBoundary":
                bas = parca["offset"] / 1e7
                kelimeler.append((bas, bas + parca["duration"] / 1e7, parca["text"]))
    return kelimeler


def seslendir(text, path):
    for _ in range(3):
        try:
            kelimeler = asyncio.run(_edge(text, path))
            if path.exists() and path.stat().st_size > 5000:
                return kelimeler
        except Exception as exc:
            print("edge-tts hatası:", exc)
            time.sleep(3)
    print("gTTS'e geçiliyor")
    from gtts import gTTS
    gTTS(text, lang="tr").save(str(path))
    return []


def sure_al(path):
    output = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)
    ])
    return float(output.decode().strip())


def ass_zaman(seconds):
    cs = int(round(seconds * 100))
    hours, cs = divmod(cs, 360000)
    minutes, cs = divmod(cs, 6000)
    secs, cs = divmod(cs, 100)
    return f"{hours}:{minutes:02}:{secs:02}.{cs:02}"


def altyazi_yaz(text, title, duration, kelimeler, path):
    """1080x1920 ölçülü ASS dosyası: başta başlık kartı, altta sesle eşzamanlı altyazı."""
    if not kelimeler:  # zaman bilgisi yoksa harf sayısına göre tahmin et
        words = text.split()
        total = max(sum(len(w) for w in words), 1)
        current = 0.0
        for w in words:
            part = duration * len(w) / total
            kelimeler.append((current, current + part, w))
            current += part
    temiz = lambda x: re.sub(r"[{}\\\n]", " ", x).strip()
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,DejaVu Sans,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,6,2,2,80,80,480,1
Style: Baslik,DejaVu Sans,92,&H0000FFFF,&H0000FFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,8,3,8,90,90,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    satir = lambda bas, son, stil, yazi: (
        f"Dialogue: 0,{ass_zaman(bas)},{ass_zaman(son)},{stil},,0,0,0,,{temiz(yazi)}"
    )
    lines = [satir(0, min(2.0, duration), "Baslik", title)]
    gruplar = [kelimeler[i:i + 3] for i in range(0, len(kelimeler), 3)]
    for i, grup in enumerate(gruplar):
        son = gruplar[i + 1][0][0] if i + 1 < len(gruplar) else duration
        lines.append(satir(grup[0][0], son, "Sub", " ".join(k[2] for k in grup)))
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def klip_indir(query, subject, path, used):
    """Etiketinde sahnenin öznesi geçen ve daha önce kullanılmamış klibi indirir."""
    try:
        response = SESSION.get(
            "https://pixabay.com/api/videos/",
            params={"key": PIXABAY_KEY, "q": query[:100], "per_page": 50, "safesearch": "true"},
            timeout=30,
        )
        response.raise_for_status()
        hits = response.json().get("hits", [])
    except Exception as exc:
        # Hata metninde API anahtarı görünebileceği için yalnızca türü yazılır.
        print("Pixabay hatası", query, type(exc).__name__)
        return False
    desen = rf"\b{re.escape(subject)}(s|es)?\b"
    hits = [
        h for h in hits
        if re.search(desen, h.get("tags", "").lower()) and h.get("id") not in used
    ][:6]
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
            if path.stat().st_size > 10_000:
                used.append(hit.get("id"))
                return True
        except Exception as exc:
            print("Klip indirme hatası:", type(exc).__name__)
    return False


def klipleri_topla(scenes, used):
    clips = []
    for index, scene in enumerate(scenes):
        path = WORK / f"clip_{index}.mp4"
        subject = scene["subject"]
        print(f"Sahne {index + 1}/6: {scene['visual']} (özne: {subject})", flush=True)
        kisa = " ".join(scene["visual"].split()[:3])
        if not any(klip_indir(q, subject, path, used) for q in (scene["visual"], kisa, subject)):
            raise LookupError(f"'{subject}' için uygun klip yok")
        clips.append(path)
    return clips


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

    subtitle_filter = f"ass='{subtitles.resolve().as_posix()}'"
    music = WORK / "music_bed.mp3"
    prosedurel_muzik_uret(music, duration, mood)

    # Seslendirme tam seviyede, müzik altta.
    calistir([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-i", str(audio), "-i", str(music),
        "-filter_complex",
        "[2:a]volume=0.5[music];"
        "[1:a][music]amix=inputs=2:duration=first:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]",
        "-vf", subtitle_filter,
        "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
        "-t", f"{duration:.2f}", "-movflags", "+faststart", str(output),
    ])


def yukle(path, title, description, tags):
    from googleapiclient.http import MediaFileUpload

    youtube = youtube_baglan()
    body = {
        "snippet": {
            "title": re.sub(r"[<>]", "", title)[:100],
            "description": re.sub(r"[<>]", "", description),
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
        status, response = request.next_chunk(num_retries=5)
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

    used = list(state.get("used_clips", []))
    for deneme in range(3):
        data = hikaye_yaz(state, episode)
        try:
            clips = klipleri_topla(data["scenes"], used)
            break
        except LookupError as exc:
            print(f"{exc}; yeni senaryo deneniyor ({deneme + 1}/3)", flush=True)
            used = list(state.get("used_clips", []))
    else:
        raise RuntimeError("3 senaryoda da uygun klip bulunamadı")
    print("Başlık:", data["title"])

    audio = WORK / "voice.mp3"
    kelimeler = seslendir(data["script"], audio)
    duration = sure_al(audio) + 0.3
    print("Video süresi:", round(duration, 1), "sn")
    if not 20 <= duration <= 90:
        raise RuntimeError("Ses süresi beklenen aralıkta değil; yükleme yapılmadı")

    subtitles = WORK / "subtitles.ass"
    altyazi_yaz(data["script"], data["title"], duration, kelimeler, subtitles)

    output = WORK / "final.mp4"
    video_yap(clips, audio, duration, subtitles, output, data.get("mood", "wonder"))
    if output.stat().st_size < 500_000:
        raise RuntimeError("Video dosyası bozuk görünüyor; yükleme yapılmadı")
    thumbnail = WORK / "thumbnail.jpg"
    thumbnail_ok = kapak_yap(output, thumbnail)

    if UPLOAD:
        video_id = yukle(output, data["title"], data["description"], data["tags"])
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
        state["used_clips"] = used
        durum_yaz(state)
        if thumbnail_ok:
            kapak_yukle(video_id, thumbnail)
    else:
        print("UPLOAD=0; yükleme atlandı. Video:", output)


if __name__ == "__main__":
    main()
