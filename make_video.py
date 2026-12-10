import asyncio
import json
import math
import os
import random
import re
import subprocess

import requests

VOICE_MALE = os.environ.get("VOICE_MALE", "hi-IN-MadhurNeural")
VOICE_FEMALE = os.environ.get("VOICE_FEMALE", "hi-IN-SwaraNeural")
VOICE_NARRATOR = os.environ.get("VOICE_NARRATOR", "hi-IN-MadhurNeural")
W, H = 1080, 1920
SEG_SECONDS = 4.0

SPEAKER_STYLE = {
    "narrator": {"rate": "-2%", "pitch": "-2Hz"},
    "boy": {"rate": "+6%", "pitch": "+8Hz"},
    "girl": {"rate": "-4%", "pitch": "+28Hz"},
}


def run(cmd):
    subprocess.run(cmd, check=True)


def duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def voice_for(speaker):
    s = (speaker or "narrator").strip().lower()
    if s in ("boy", "male", "man", "ladka", "ladka_awaaz"):
        return VOICE_MALE, SPEAKER_STYLE["boy"]
    if s in ("girl", "female", "woman", "ladki"):
        return VOICE_FEMALE, SPEAKER_STYLE["girl"]
    return VOICE_NARRATOR, SPEAKER_STYLE["narrator"]


def tts(text, path, speaker):
    voice, style = voice_for(speaker)
    try:
        import edge_tts
        asyncio.run(edge_tts.Communicate(
            text, voice, rate=style["rate"], pitch=style["pitch"]
        ).save(path))
        if os.path.getsize(path) > 1000:
            return
    except Exception as e:
        print("edge-tts failed, using gTTS:", e)
    from gtts import gTTS
    gTTS(text, lang="hi").save(path)


def make_voice(scenes):
    files, timings, t = [], [], 0.0
    for i, sc in enumerate(scenes):
        p = f"voice_{i}.mp3"
        tts(sc["text"], p, sc.get("speaker"))
        d = duration(p)
        files.append(p)
        timings.append({"text": sc["text"], "start": t, "end": t + d,
                         "visual": sc.get("visual", "")})
        t += d
    with open("list.txt", "w") as f:
        for p in files:
            f.write(f"file '{p}'\n")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", "list.txt", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
         "-c:a", "libmp3lame", "-q:a", "3", "voice.mp3"])
    return timings, duration("voice.mp3")


def srt_time(x):
    ms = int(round(x * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def make_srt(timings, total):
    lines, n = [], 1
    for sc in timings:
        words = sc["text"].split()
        chunks = [words[i:i + 4] for i in range(0, len(words), 4)]
        weights = [sum(len(w) for w in c) + len(c) for c in chunks] or [1]
        start, end = sc["start"], sc["end"]
        t, span = start, end - start
        for c, wt in zip(chunks, weights):
            d = span * wt / sum(weights)
            half = math.ceil(len(c) / 2)
            body = " ".join(c[:half]) + ("\n" + " ".join(c[half:]) if c[half:] else "")
            lines.append(f"{n}\n{srt_time(t)} --> {srt_time(min(t + d, total))}\n{body}\n")
            n += 1
            t += d
    with open("subs.srt", "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


MOOD_BUCKETS = [
    (re.compile(r"haunt|ghost|horror|scary|spook|creep|shadow|demon|evil", re.I),
     ["horror dark", "scary night", "creepy shadow", "dark abandoned"]),
    (re.compile(r"camera|spy|hidden|record", re.I),
     ["security camera", "hidden camera", "cctv night"]),
    (re.compile(r"sad|cry|emotional|tear|grief|lonely", re.I),
     ["sad emotional", "lonely person", "crying sad"]),
    (re.compile(r"old man|village|mother|daughter|family|grandfather|grandmother", re.I),
     ["old man village", "indian family emotional", "village india"]),
    (re.compile(r"forest|jungle|tree|night", re.I),
     ["dark forest night", "forest path"]),
    (re.compile(r"room|house|hallway|wardrobe|bed", re.I),
     ["dark room house", "empty house night"]),
]


def mood_fallbacks(visual_query):
    for pattern, extra_terms in MOOD_BUCKETS:
        if pattern.search(visual_query or ""):
            return extra_terms
    return []


def pixabay_search(key, query):
    r = requests.get(
        "https://pixabay.com/api/videos/",
        params={"key": key, "q": query, "per_page": 10},
        timeout=30)
    r.raise_for_status()
    urls = []
    for hit in r.json().get("hits", []):
        vids = hit.get("videos", {})
        for size in ("medium", "large", "small"):
            url = (vids.get(size) or {}).get("url")
            if url:
                urls.append(url)
                break
    return urls


def fetch_clip_for_scene(key, visual_query, fallback_queries, used_urls):
    tried = [visual_query] + mood_fallbacks(visual_query) + \
        [q for q in fallback_queries if q != visual_query]
    for q in tried:
        if not q:
            continue
        urls = pixabay_search(key, q)
        fresh = [u for u in urls if u not in used_urls]
        if fresh:
            return random.choice(fresh)
        if urls:
            return random.choice(urls)
    return None


def download(url, path):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


def build_video(scene_clip_paths, timings, total):
    fc = (f"[0:v]split=2[a][b];"
          f"[a]scale=108:192:force_original_aspect_ratio=increase,crop=108:192,"
          f"boxblur=4:2,scale={W}:{H}[bg];"
          f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
          f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30,setsar=1,format=yuv420p")
    with open("segs.txt", "w") as f:
        for i, sc in enumerate(timings):
            seg = max(0.5, sc["end"] - sc["start"])
            out = f"seg_{i}.mp4"
            run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1",
                 "-i", scene_clip_paths[i], "-t", f"{seg:.3f}", "-an",
                 "-filter_complex", fc,
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", out])
            f.write(f"file '{out}'\n")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", "segs.txt", "-c", "copy", "silent.mp4"])
    style = ("FontName=Noto Sans Devanagari,FontSize=12,Bold=1,"
             "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
             "BorderStyle=1,Outline=3,Shadow=0,Alignment=2,MarginV=60")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", "silent.mp4", "-i", "voice.mp3",
         "-vf", f"subtitles=subs.srt:force_style='{style}'",
         "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-shortest",
         "-movflags", "+faststart", "final.mp4"])


def main():
    key = os.environ["PIXABAY_API_KEY"]
    fallback_queries = [k.strip() for k in os.environ.get("KEYWORDS", "forest").split(",") if k.strip()]

    scenes_raw = os.environ.get("SCENES", "").strip()
    if scenes_raw:
        scenes = json.loads(scenes_raw)
    else:
        text = os.environ["VOICEOVER"].strip()
        parts = re.split(r"(?<=[।!?\.])\s+", text)
        scenes = [{"text": p.strip(), "speaker": "narrator", "visual": fallback_queries[0] if fallback_queries else ""}
                  for p in parts if p.strip()]

    timings, total = make_voice(scenes)
    make_srt(timings, total)

    used_urls = set()
    clip_paths = []
    for i, sc in enumerate(timings):
        url = fetch_clip_for_scene(key, sc["visual"], fallback_queries, used_urls)
        if url is None:
            raise SystemExit(f"Scene {i} ('{sc['visual']}') ke liye koi Pixabay clip nahi mili.")
        used_urls.add(url)
        p = f"clip_{i}.mp4"
        download(url, p)
        clip_paths.append(p)

    build_video(clip_paths, timings, total)
    print(f"Done: final.mp4 ({total:.1f} sec, {len(scenes)} scenes)")


if __name__ == "__main__":
    main()
