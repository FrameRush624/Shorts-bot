"""Günde bir adet 5-8 dakikalık tarih / alternatif tarih videosu. bot.py ile aynı klasörde durmalı."""
import json
import math
import random
import re
import shutil
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import bot  # Shorts motorundaki Gemini, ses, klip ve YouTube fonksiyonları

WORK = Path("work_long")
STATE = Path("long_state.json")
JOB = WORK / "job.json"
W, H, FPS = 1920, 1080, 30
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
UA = {"User-Agent": "YaBoyleOlsaydiBot/1.0 (https://github.com)"}
LAND_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_land.geojson"
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p"]


def oku(path, varsayilan):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return varsayilan


def yaz(path, veri):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(veri, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def ff(*args):
    bot.calistir(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)])


# ---------------------------------------------------------------- ARAŞTIRMA
def wiki(sorgu):
    try:
        r = bot.SESSION.get("https://tr.wikipedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": sorgu,
            "gsrlimit": 1, "prop": "extracts|info", "explaintext": 1, "inprop": "url"})
        r.raise_for_status()
        for p in r.json().get("query", {}).get("pages", {}).values():
            return p.get("extract", "")[:7000], p.get("fullurl", "")
    except Exception as exc:
        print("Wikipedia hatası:", exc)
    return "", ""


# ---------------------------------------------------------------- SENARYO
USLUP = """ANLATIM: Arkadaşına heyecanlı bir hikâye anlatan, işini bilen bir belgesel anlatıcısı.
Sıcak, samimi, "sen" diliyle. Kısa ve uzun cümleleri karıştır, konuşma Türkçesi kullan.
Yasak kalıplar: "bu videoda", "hadi başlayalım", "tarihin tozlu sayfaları", "peki ya", "sonuç olarak",
"unutulmamalıdır ki", peş peşe soru sorma, gereksiz abartı.
Her bölüm cevabı sonraki bölümde gelen bir merakla bitsin. Rakamları okunduğu gibi anlaşılır yaz."""


def konu_sec(st):
    takvim = st.get("calendar", [])
    zorunlu = takvim[0] if takvim else "serbest, çok merak uyandıran bir konu"
    eski = "; ".join(h["title"] for h in st["history"][-150:]) or "yok"
    plan = bot.gemini(f"""Türkçe tarih ve alternatif tarih YouTube kanalı için konu planla.
BU VİDEONUN KONUSU: {zorunlu}
ÖNCEKİ VİDEOLAR (tekrarlama): {eski}
JSON döndür: {{"topic":"...", "wiki_queries":["3 adet Türkçe Vikipedi araması"],
"next_topics":["bununla bağlantılı 3 yeni konu; ilki bir sonraki videonun konusu"]}}""")
    if not plan.get("topic") or len(plan.get("next_topics", [])) < 1:
        raise RuntimeError("Konu planı eksik")
    return plan


def senaryo_yaz(plan):
    metinler, linkler = [], []
    for q in plan.get("wiki_queries", [])[:3]:
        metin, link = wiki(str(q))
        if metin and link not in linkler:
            metinler.append(metin)
            linkler.append(link)
    if not metinler:
        raise RuntimeError("Kaynak bulunamadı; kaynaksız video üretilmeyecek")
    kaynak = "\n---\n".join(metinler)
    sonraki = plan["next_topics"][0]
    taslak = bot.gemini(f"""Konu: {plan['topic']}
{USLUP}
KAYNAKLAR (gerçek bilgiler yalnızca buradan; kaynakta olmayan tarih, sayı, söz uydurma):
{kaynak}

8 bölümlük senaryo yaz. Her bölüm 110-125 kelime, toplam 900-1000 kelime.
1. bölümün ilk cümlesi sahnenin ortasından, çarpıcı bir anla başlasın.
Alternatif tarih kısmında bunun varsayım olduğunu açıkça söyle.
Son bölüm ana soruyu cevaplasın ve şu konuyu merak uyandırarak haber versin: {sonraki}
Her bölüme 6 görsel plan ver:
 - {{"type":"image","query":"English Wikimedia Commons search, 2-4 words","subject":"english noun"}} (tarihi tablo, gravür, fotoğraf)
 - {{"type":"clip","query":"English stock video search","subject":"single english noun in the footage"}}
 - en fazla 1 tane {{"type":"map","places":[{{"name":"Türkçe ad","lat":41.0,"lon":28.9}}]}} (olay sırasıyla 2-4 yer)
JSON döndür: {{"title":"en fazla 70 karakter, aranan kelimeleri içeren başlık",
"thumb_text":"2-4 kelimelik küçük resim yazısı","description":"600-1200 karakter","tags":["15 etiket"],
"sections":[{{"heading":"kısa bölüm adı","text":"...","shots":[]}}]}}""")
    bolumler = taslak.get("sections", [])
    if len(bolumler) < 6:
        raise RuntimeError("Senaryoda bölüm eksik")
    # İkinci geçiş: editör doğruluk ve doğallık kontrolü
    edit = bot.gemini(f"""Sen titiz bir editörsün. {USLUP}
Kaynakla çelişen veya kaynakta olmayan gerçek iddiaları çıkar ya da varsayım olduğunu belirt.
Yapay duran cümleleri doğallaştır. Bölüm sayısını ve uzunlukları koru.
KAYNAKLAR: {kaynak}
BÖLÜMLER: {json.dumps([b['text'] for b in bolumler], ensure_ascii=False)}
JSON döndür: {{"texts":["her bölümün son hali"]}}""")
    yeni = edit.get("texts", [])
    if len(yeni) == len(bolumler):
        for b, t in zip(bolumler, yeni):
            b["text"] = str(t).strip()
    kelime = sum(len(b["text"].split()) for b in bolumler)
    if not 750 <= kelime <= 1150:
        raise RuntimeError(f"Senaryo uzunluğu uygun değil: {kelime} kelime")
    taslak["sources"] = linkler
    return taslak


# ---------------------------------------------------------------- GÖRSELLER
def commons_indir(query, path, used):
    """Yalnızca kamu malı / CC0 görselleri alır."""
    try:
        r = bot.SESSION.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": query, "gsrlimit": 20, "prop": "imageinfo",
            "iiprop": "url|mime|size|extmetadata", "iiurlwidth": 1920})
        r.raise_for_status()
        sayfalar = sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
        for p in sayfalar:
            i = p["imageinfo"][0]
            lisans = i.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "").lower()
            if (p["pageid"] in used or i.get("mime") not in ("image/jpeg", "image/png")
                    or i.get("width", 0) < 900 or not ("public domain" in lisans or "cc0" in lisans)):
                continue
            veri = bot.SESSION.get(i.get("thumburl") or i["url"], headers=UA, timeout=60)
            veri.raise_for_status()
            path.write_bytes(veri.content)
            Image.open(path).verify()
            used.append(p["pageid"])
            return True
    except Exception as exc:
        print("Commons hatası:", query, exc)
    return False


def resim_hareket(img_path, out, sure, yon):
    """Bulanık fon üstünde görselin tamamı ve yavaş kamera hareketi."""
    kare = math.ceil(sure * FPS)
    z = f"1+0.12*on/{kare}" if yon % 2 == 0 else f"1.12-0.12*on/{kare}"
    ff("-i", img_path, "-filter_complex",
       "[0:v]split[a][b];"
       "[a]scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160,boxblur=40:2,eq=brightness=-0.15[bg];"
       "[b]scale=3840:2160:force_original_aspect_ratio=decrease[fg];"
       "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
       f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={kare}:s={W}x{H}:fps={FPS},setsar=1",
       "-frames:v", kare, *ENC, out)


def klip_hazirla(clip, out, sure):
    ff("-stream_loop", "-1", "-i", clip, "-t", f"{sure:.3f}", "-an", "-vf",
       f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},"
       "eq=contrast=1.08:saturation=0.9,setsar=1", *ENC, out)


def kara_verisi():
    path = WORK / "land.json"
    if not path.exists():
        r = bot.SESSION.get(LAND_URL, headers=UA, timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    return oku(path, {"features": []})


def harita(places, out, sure):
    """Kıyı haritası üzerinde sırayla çizilen rota. Modern sınır çizilmez."""
    pts = [(float(p["lon"]), float(p["lat"]), str(p["name"])) for p in places][:4]
    lons, lats = [p[0] for p in pts], [p[1] for p in pts]
    cx, cy = (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2
    gen = max(max(lons) - min(lons), (max(lats) - min(lats)) * 16 / 9, 14) * 1.5
    k = W / gen
    px = lambda lon, lat: ((lon - cx) * k + W / 2, H / 2 - (lat - cy) * k * 1.25)
    taban = Image.new("RGB", (W, H), (24, 44, 62))
    d = ImageDraw.Draw(taban)
    for f in kara_verisi()["features"]:
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for poly in polys:
            d.polygon([px(x, y) for x, y in poly[0]], fill=(196, 176, 132), outline=(96, 80, 52))
    nokta = [px(x, y) for x, y, _ in pts]
    font = ImageFont.truetype(FONT, 46)
    n = math.ceil(sure * FPS)
    kare_dir = WORK / "map_frames"
    shutil.rmtree(kare_dir, ignore_errors=True)
    kare_dir.mkdir()
    cizim = max(1, int(n * 0.7))
    for i in range(cizim):
        img = taban.copy()
        d = ImageDraw.Draw(img)
        t = i / max(cizim - 1, 1) * (len(nokta) - 1)
        for j in range(len(nokta) - 1):
            oran = min(max(t - j, 0), 1)
            if oran:
                (x1, y1), (x2, y2) = nokta[j], nokta[j + 1]
                d.line([(x1, y1), (x1 + (x2 - x1) * oran, y1 + (y2 - y1) * oran)], fill=(170, 30, 30), width=10)
        for j, (x, y) in enumerate(nokta):
            if t >= j - 0.01:
                d.ellipse([x - 16, y - 16, x + 16, y + 16], fill=(170, 30, 30), outline="white", width=4)
                d.text((x + 24, y - 56), pts[j][2], font=font, fill="white", stroke_width=4, stroke_fill="black")
        img.save(kare_dir / f"{i:05}.jpg", quality=88)
    ff("-framerate", FPS, "-i", kare_dir / "%05d.jpg", "-vf",
       f"tpad=stop_mode=clone:stop_duration={sure:.2f},setsar=1", "-frames:v", n, *ENC, out)
    shutil.rmtree(kare_dir)


def yazi_karti(metin, path):
    img = Image.new("RGB", (W, H), (20, 24, 36))
    ImageDraw.Draw(img).text((W / 2, H / 2), metin, font=ImageFont.truetype(FONT, 80),
                             fill=(240, 220, 160), anchor="mm")
    img.save(path)


def plan_gorsel(shot, path, sure, sira, used, baslik):
    tip = shot.get("type")
    query = str(shot.get("query", ""))
    try:
        if tip == "map" and len(shot.get("places", [])) >= 2:
            return harita(shot["places"], path, sure)
        ham = path.with_suffix(".src.mp4")
        subject = re.sub(r"[^a-z ]", "", str(shot.get("subject", "")).lower()).split()
        img = path.with_suffix(".img")
        if tip == "image" and commons_indir(query, img, used["images"]):
            return resim_hareket(img, path, sure, sira)
        if subject and bot.klip_indir(query, subject[-1], ham, used["clips"]):
            klip_hazirla(ham, path, sure)
            return ham.unlink()
        if commons_indir(query, img, used["images"]):
            return resim_hareket(img, path, sure, sira)
    except Exception as exc:
        print("Görsel hatası:", query, exc)
    kart = path.with_suffix(".png")
    yazi_karti(baslik[:40], kart)
    resim_hareket(kart, path, sure, sira)


# ---------------------------------------------------------------- BÖLÜM
def altyazi(text, sure, kelimeler, path):
    if not kelimeler:
        words = text.split()
        toplam = sum(map(len, words))
        t = 0.0
        for w in words:
            d = sure * len(w) / toplam
            kelimeler.append((t, t + d, w))
            t += d
    satirlar = []
    grup = [kelimeler[i:i + 7] for i in range(0, len(kelimeler), 7)]
    for i, g in enumerate(grup):
        son = grup[i + 1][0][0] if i + 1 < len(grup) else sure
        yazi = re.sub(r"[{}\\\n]", " ", " ".join(k[2] for k in g))
        satirlar.append(f"Dialogue: 0,{bot.ass_zaman(g[0][0])},{bot.ass_zaman(son)},S,,0,0,0,,{yazi}")
    path.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: S,DejaVu Sans,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,2,160,160,70,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(satirlar) + "\n", encoding="utf-8")


def bolum_uret(i, bolum, used):
    cikti = WORK / f"section_{i}.mp4"
    if cikti.exists():
        print(f"Bölüm {i + 1} hazır, atlanıyor")
        return cikti
    ses = WORK / f"voice_{i}.mp3"
    kelimeler = bot.seslendir(bolum["text"], ses)
    sure = math.ceil((bot.sure_al(ses) + 0.6) * FPS) / FPS
    shots = bolum.get("shots") or [{"type": "clip", "query": "ancient ruins", "subject": "ruins"}]
    # Aynı görsel uzun süre ekranda kalmasın
    adet = max(len(shots), math.ceil(sure / 12))
    parca = sure / adet
    liste = []
    for j in range(adet):
        p = WORK / f"shot_{i}_{j}.mp4"
        shot = shots[j % len(shots)]
        if j >= len(shots) and shot.get("type") == "map":
            shot = shots[0]
        plan_gorsel(shot, p, parca, j, used, bolum.get("heading", ""))
        liste.append(f"file '{p.resolve().as_posix()}'")
    lst = WORK / f"list_{i}.txt"
    lst.write_text("\n".join(liste), encoding="utf-8")
    sub = WORK / f"sub_{i}.ass"
    altyazi(bolum["text"], sure, kelimeler, sub)
    gecici = WORK / f"tmp_{i}.mp4"
    ff("-f", "concat", "-safe", "0", "-i", lst, "-i", ses,
       "-f", "lavfi", "-i", "anoisesrc=color=pink:duration=0.7:sample_rate=44100",
       "-filter_complex",
       f"[0:v]ass='{sub.resolve().as_posix()}'[v];"
       "[2:a]highpass=f=400,lowpass=f=3000,volume=0.25,afade=t=in:d=0.3,afade=t=out:st=0.35:d=0.35[w];"
       "[1:a]aresample=44100,apad[s];[s][w]amix=inputs=2:duration=first:normalize=0[a]",
       "-map", "[v]", "-map", "[a]", "-t", f"{sure:.3f}", *ENC, "-c:a", "aac", "-ar", "44100", "-ac", "2", gecici)
    gecici.replace(cikti)  # yarım dosya "hazır" sayılmasın
    for p in WORK.glob(f"shot_{i}_*"):
        p.unlink()
    return cikti


def birlestir(parcalar, mood="mysterious"):
    lst = WORK / "final_list.txt"
    lst.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in parcalar), encoding="utf-8")
    toplam = sum(bot.sure_al(p) for p in parcalar)
    muzik = WORK / "music.mp3"
    bot.prosedurel_muzik_uret(muzik, toplam, mood)
    final = WORK / "final.mp4"
    ff("-f", "concat", "-safe", "0", "-i", lst, "-i", muzik, "-filter_complex",
       "[1:a]volume=0.4[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5[a]",
       "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-ar", "44100",
       "-b:a", "192k", "-movflags", "+faststart", final)
    return final, toplam


def kucuk_resim(final, yazi):
    kare = WORK / "frame.jpg"
    ff("-ss", "3", "-i", WORK / "section_0.mp4", "-frames:v", "1", kare)
    img = Image.open(kare).convert("RGB").resize((1280, 720))
    golge = Image.new("L", (1280, 720), 0)
    d = ImageDraw.Draw(golge)
    for x in range(900):
        d.line([(x, 0), (x, 720)], fill=int(220 * (1 - x / 900)))
    img = Image.composite(Image.new("RGB", img.size, "black"), img, golge)
    d = ImageDraw.Draw(img)
    kelimeler = yazi.replace("i", "İ").upper().split()[:4]
    boy = 130
    while boy > 50 and max(d.textlength(k, font=ImageFont.truetype(FONT, boy)) for k in kelimeler) > 760:
        boy -= 6
    y = 360 - len(kelimeler) * boy * 0.6
    for n, k in enumerate(kelimeler):
        d.text((60, y + n * boy * 1.2), k, font=ImageFont.truetype(FONT, boy),
               fill=(255, 220, 40) if n % 2 else "white", stroke_width=8, stroke_fill="black")
    out = WORK / "thumbnail.jpg"
    img.save(out, quality=88)
    return out


def aciklama(job, sureler):
    s, t, bolumler = job["script"], 0.0, []
    for b, sure in zip(s["sections"], sureler):
        bolumler.append(f"{int(t // 60)}:{int(t % 60):02} {b.get('heading', 'Bölüm')}")
        t += sure
    return (str(s.get("description", ""))[:1500] + "\n\n" + "\n".join(bolumler)
            + "\n\nKaynaklar:\n" + "\n".join(s["sources"]))[:4900]


def etiketler(liste):
    sonuc, uzunluk = [], 0
    for t in bot.temiz_liste(liste, 20):
        uzunluk += len(t) + 3
        if uzunluk > 450:
            break
        sonuc.append(t)
    return sonuc


def main():
    st = oku(STATE, {"history": [], "calendar": [], "used": {"clips": [], "images": []}})
    job = oku(JOB, {})
    # Yüklenmiş veya 3 kez başarısız olmuş işi temizle
    if job.get("done") or job.get("attempts", 0) >= 3:
        shutil.rmtree(WORK, ignore_errors=True)
        job = {}
    WORK.mkdir(exist_ok=True)
    job["attempts"] = job.get("attempts", 0) + 1
    yaz(JOB, job)

    if "script" not in job:
        for deneme in range(3):
            try:
                plan = konu_sec(st)
                job["script"] = senaryo_yaz(plan)
                job["plan"] = plan
                break
            except Exception as exc:
                print(f"Senaryo denemesi {deneme + 1}/3 başarısız:", exc)
        else:
            raise RuntimeError("Senaryo üretilemedi")
        job["used"] = st["used"]
        yaz(JOB, job)

    parcalar = []
    for i, bolum in enumerate(job["script"]["sections"]):
        print(f"Bölüm {i + 1}/{len(job['script']['sections'])}", flush=True)
        parcalar.append(bolum_uret(i, bolum, job["used"]))
        yaz(JOB, job)

    final, toplam = birlestir(parcalar)
    print(f"Video süresi: {toplam / 60:.1f} dakika")
    if not 300 <= toplam <= 480:
        job.pop("script")  # sonraki çalıştırmada yeni senaryo yazılır
        for p in parcalar:
            p.unlink()
        yaz(JOB, job)
        raise RuntimeError("Süre 5-8 dakika dışında; yüklenmedi")

    baslik = str(job["script"]["title"])[:90]
    resim = kucuk_resim(final, str(job["script"].get("thumb_text") or baslik))
    if not bot.UPLOAD:
        job["attempts"] = 0
        yaz(JOB, job)
        print("UPLOAD=0: yükleme yapılmadı")
        return

    video_id = bot.yukle(final, baslik, aciklama(job, [bot.sure_al(p) for p in parcalar]),
                         etiketler(job["script"].get("tags")))
    job["done"] = True  # aynı video ikinci kez yüklenmesin
    yaz(JOB, job)
    st["history"].append({"title": baslik, "topic": job["plan"]["topic"], "video_id": video_id,
                          "date": date.today().isoformat()})
    st["calendar"] = [str(k) for k in job["plan"]["next_topics"][:3]]
    st["used"] = {k: v[-800:] for k, v in job["used"].items()}
    yaz(STATE, st)
    bot.kapak_yukle(video_id, resim)


if __name__ == "__main__":
    main()
