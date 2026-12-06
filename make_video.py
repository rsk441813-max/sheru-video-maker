import asyncio
import math
import os
import random
import re
import subprocess

import requests

VOICE = os.environ.get("VOICE", "hi-IN-MadhurNeural")
W, H = 1080, 1920
SEG_SECONDS = 4.0


def run(cmd):
    subprocess.run(cmd, check=True)


def duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def split_sentences(text):
    parts = re.split(r"(?<=[।!?\.])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def tts(text, path):
    """Free Hindi voice. First choice edge-tts (male Indian voice), backup gTTS."""
    try:
        import edge_tts
        asyncio.run(edge_tts.Communicate(text, VOICE).save(path))
        if os.path.getsize(path) > 1000:
            return
    except Exception as e:
        print("edge-tts failed, using gTTS:", e)
    from gtts import gTTS
    gTTS(text, lang="hi").save(path)


def make_voice(text):
    files, timings, t = [], [], 0.0
    for i, s in enumerate(split_sentences(text)):
        p = f"voice_{i}.mp3"
        tts(s, p)
        d = duration(p)
        files.append(p)
        timings.append((s, t, t + d))
        t += d
    with open("list.txt", "w") as f:
        for p in files:
            f.write(f"file '{p}'\n")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", "list.txt", "-c:a", "libmp3lame", "-q:a", "3", "voice.mp3"])
    return timings, duration("voice.mp3")


def srt_time(x):
    ms = int(round(x * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def make_srt(timings, total):
    lines, n = [], 1
    for text, start, end in timings:
        words = text.split()
        chunks = [words[i:i + 4] for i in range(0, len(words), 4)]
        weights = [sum(len(w) for w in c) + len(c) for c in chunks]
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


def fetch_clips(keywords, need):
    key = os.environ["PIXABAY_API_KEY"]
    found = {}
    for kw in keywords:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": key, "q": kw, "per_page": 15, "safesearch": "true"},
            timeout=30)
        r.raise_for_status()
        for hit in r.json().get("hits", []):
            vids = hit.get("videos", {})
            for size in ("medium", "large", "small"):
                url = (vids.get(size) or {}).get("url")
                if url:
                    found[hit["id"]] = url
                    break
    if not found:
        raise SystemExit("Pixabay se koi clip nahi mili. Keywords badal kar dekho.")
    ids = list(found)
    random.shuffle(ids)
    files = []
    for i, vid in enumerate(ids[: math.ceil(need / SEG_SECONDS) + 2]):
        p = f"clip_{i}.mp4"
        with requests.get(found[vid], stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(p, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        files.append(p)
    return files


def build_video(clips, total):
    n = max(1, math.ceil(total / SEG_SECONDS))
    seg = total / n
    fc = (f"[0:v]split=2[a][b];"
          f"[a]scale=108:192:force_original_aspect_ratio=increase,crop=108:192,"
          f"boxblur=4:2,scale={W}:{H}[bg];"
          f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
          f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30,setsar=1,format=yuv420p")
    with open("segs.txt", "w") as f:
        for i in range(n):
            out = f"seg_{i}.mp4"
            run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1",
                 "-i", clips[i % len(clips)], "-t", f"{seg:.3f}", "-an",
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
    text = os.environ["VOICEOVER"].strip()
    keywords = [k.strip() for k in os.environ.get("KEYWORDS", "forest").split(",") if k.strip()]
    timings, total = make_voice(text)
    make_srt(timings, total)
    clips = fetch_clips(keywords, total)
    build_video(clips, total)
    print(f"Done: final.mp4 ({total:.1f} sec)")


if __name__ == "__main__":
    main()
