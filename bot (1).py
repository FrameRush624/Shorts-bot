import asyncio
import json
import os
import random
import subprocess
import time

import requests

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PIXABAY_KEY = os.environ["PIXABAY_API_KEY"]
PRIVACY = os.environ.get("PRIVACY", "private")
UPLOAD = os.environ.get("UPLOAD", "1") == "1"

# Ücretsiz Gemini modelleri, sırayla denenir
MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite"]
VOICE = "tr-TR-AhmetNeural"
STATE_FILE = "state.json"
WORK = "work"

# Hikaye dünyası: buradaki karakterleri istediğin gibi değiştirebilirsin
DUNYA = """Hikayeler 'Çimen Mahallesi' adlı minik bir böcek mahallesinde geçer.
Karakterler:
- Karınca Kazım: çok çalışkan ama sürekli şanssız, her işi ters gider.
- Uğur Böceği Leyla: kendinden emin, hep büyük planlar yapar ama planlar saçmalıkla biter.
- Örümcek Sedat: aşırı dramatik, her küçük olayı felaket gibi anlatır.
- Arı Berk: hızlı konuşan, mahallenin dedikoducusu.
Ton: komik, absürt, çocuk dostu. Her bölüm kendi içinde bitmeli ama dünya aynı kalmalı."""


def durum_oku():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"episode": 0, "history": []}


def durum_yaz(st):
    st["history"] = st["history"][-12:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def gemini(prompt):
    son_hata = None
    for model in MODELS:
        for deneme in range(2):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0},
                    },
                    timeout=120,
                )
                r.raise_for_status()
                parts = r.json()["candidates"][0]["content"]["parts"]
                metin = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                veri = json.loads(metin)
                if isinstance(veri, list):
                    veri = veri[0]
                return veri
            except Exception as e:
                son_hata = e
                print("Gemini hatası", model, e)
                time.sleep(3)
    raise RuntimeError(f"Gemini çalışmadı: {son_hata}")


def hikaye_yaz(st, ep):
    gecmis = "\n".join(
        f"Bölüm {h['ep']}: {h['title']} - {h['summary']}" for h in st["history"][-6:]
    ) or "Henüz bölüm yok, bu ilk bölüm."
    prompt = f"""Sen komik, absürt Türkçe YouTube Shorts hikayeleri yazan bir senaristsin.

DÜNYA:
{DUNYA}

ÖNCEKİ BÖLÜMLER:
{gecmis}

GÖREV: Bölüm {ep} için yeni bir hikaye yaz. Önceki bölümlerle tutarlı ol, aynı fikri tekrar etme.
Kurallar:
- Türkçe, konuşma dilinde, sesli okunacak. 90-120 kelime.
- İlk cümle izleyiciyi yakalayan bir kanca olsun. Son cümle espri ya da merak uyandıran bir bitiş olsun.
- Sahne tarifi, parantez, emoji, hashtag yazma. Sadece anlatıcının okuyacağı metin.
- Şiddet, küfür, gerçek kişi ve marka yok.

JSON döndür, şu alanlarla:
title: en fazla 60 karakter, merak uyandıran Türkçe başlık
script: okunacak metin
summary: hikayenin tek cümlelik özeti
clips: görüntü için 4 İngilizce stok video arama kelimesi (ör. "ant macro", "ladybug leaf"), hikayedeki böceklere uygun
tags: 5 Türkçe etiket (# olmadan)
"""
    d = gemini(prompt)
    d["script"] = str(d["script"]).strip()
    if len(d["script"].split()) < 40:
        raise RuntimeError("Hikaye çok kısa geldi")
    d["clips"] = [str(x) for x in d.get("clips", [])][:4] or ["insect macro"]
    d["tags"] = [str(x) for x in d.get("tags", [])][:8]
    d["title"] = str(d["title"]).strip()
    d["summary"] = str(d.get("summary", "")).strip()
    return d


async def _edge(metin, yol):
    import edge_tts

    await edge_tts.Communicate(metin, VOICE, rate="+5%").save(yol)


def seslendir(metin, yol):
    for _ in range(3):
        try:
            asyncio.run(_edge(metin, yol))
            if os.path.getsize(yol) > 5000:
                return
        except Exception as e:
            print("edge-tts hatası", e)
            time.sleep(3)
    print("gTTS'e geçiliyor")
    from gtts import gTTS

    gTTS(metin, lang="tr").save(yol)


def sure_al(yol):
    cikti = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", yol]
    )
    return float(cikti.decode().strip())


def srt_zaman(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def altyazi_yaz(metin, sure, yol):
    kelimeler = metin.split()
    parcalar = [" ".join(kelimeler[i : i + 3]) for i in range(0, len(kelimeler), 3)]
    toplam = sum(len(p) for p in parcalar)
    t = 0.0
    satirlar = []
    for n, p in enumerate(parcalar, 1):
        d = sure * len(p) / toplam
        satirlar.append(f"{n}\n{srt_zaman(t)} --> {srt_zaman(t + d)}\n{p}\n")
        t += d
    with open(yol, "w", encoding="utf-8") as f:
        f.write("\n".join(satirlar))


def klip_indir(sorgu, yol):
    for q in (sorgu, "insect macro"):
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_KEY, "q": q, "per_page": 20, "safesearch": "true"},
                timeout=30,
            )
            r.raise_for_status()
            hits = r.json().get("hits", [])
        except Exception as e:
            print("Pixabay hatası", q, e)
            hits = []
        random.shuffle(hits)
        for h in hits:
            v = h.get("videos", {})
            url = (v.get("medium") or v.get("small") or {}).get("url")
            if not url:
                continue
            try:
                with requests.get(url, stream=True, timeout=90) as resp:
                    resp.raise_for_status()
                    with open(yol, "wb") as f:
                        for parca in resp.iter_content(1 << 20):
                            f.write(parca)
                return True
            except Exception as e:
                print("İndirme hatası", e)
    return False


def calistir(komut):
    subprocess.run(komut, check=True)


def video_yap(klipler, ses, sure, altyazi, cikti):
    per = sure / len(klipler) + 0.4
    parcalar = []
    for i, k in enumerate(klipler):
        out = f"{WORK}/p{i}.mp4"
        calistir([
            "ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", k,
            "-t", f"{per:.2f}",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", out,
        ])
        parcalar.append(out)
    with open(f"{WORK}/liste.txt", "w") as f:
        for p in parcalar:
            f.write(f"file '{os.path.abspath(p)}'\n")
    stil = (
        "FontName=DejaVu Sans,FontSize=58,Bold=1,Alignment=2,MarginV=320,"
        "Outline=4,Shadow=0,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000"
    )
    calistir([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{WORK}/liste.txt",
        "-i", ses,
        "-vf", f"subtitles={altyazi}:original_size=1080x1920:force_style='{stil}'",
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", cikti,
    ])


def yukle(yol, baslik, aciklama, etiketler):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    yt = build("youtube", "v3", credentials=creds)
    govde = {
        "snippet": {
            "title": f"{baslik[:80]} #Shorts",
            "description": aciklama,
            "tags": etiketler,
            "categoryId": "24",
            "defaultLanguage": "tr",
        },
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
    }
    istek = yt.videos().insert(
        part="snippet,status",
        body=govde,
        media_body=MediaFileUpload(yol, chunksize=-1, resumable=True, mimetype="video/mp4"),
    )
    cevap = None
    while cevap is None:
        _, cevap = istek.next_chunk()
    print("Yüklendi: https://youtube.com/shorts/" + cevap["id"], "| gizlilik:", PRIVACY)


def main():
    os.makedirs(WORK, exist_ok=True)
    st = durum_oku()
    ep = st["episode"] + 1
    print("Bölüm", ep)

    d = hikaye_yaz(st, ep)
    print("Başlık:", d["title"])

    ses = f"{WORK}/ses.mp3"
    seslendir(d["script"], ses)
    sure = sure_al(ses)
    print("Ses süresi:", round(sure, 1), "sn")

    altyazi = f"{WORK}/altyazi.srt"
    altyazi_yaz(d["script"], sure, altyazi)

    klipler = []
    for i, q in enumerate(d["clips"]):
        yol = f"{WORK}/k{i}.mp4"
        if klip_indir(q, yol):
            klipler.append(yol)
    if not klipler:
        raise RuntimeError("Hiç stok video indirilemedi")

    cikti = f"{WORK}/final.mp4"
    video_yap(klipler, ses, sure, altyazi, cikti)

    aciklama = (
        f"{d['summary']}\n\nBölüm {ep}\n\n#Shorts #böcek #hikaye\n"
        "Görüntüler: Pixabay. Seslendirme yapay zekadır."
    )
    if UPLOAD:
        yukle(cikti, d["title"], aciklama, d["tags"])
        st["episode"] = ep
        st["history"].append({"ep": ep, "title": d["title"], "summary": d["summary"]})
        durum_yaz(st)
    else:
        print("UPLOAD=0, yükleme atlandı. Video:", cikti)


if __name__ == "__main__":
    main()
