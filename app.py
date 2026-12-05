"""Clip Maker backend.
Install:  pip install flask flask-cors yt-dlp requests   (aur ffmpeg install hona chahiye)
Env:      GEMINI_API_KEY=...  (aistudio.google.com se free)
Run:      python app.py
"""
import os, re, json, uuid, subprocess
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import yt_dlp, requests

app = Flask(__name__)
CORS(app)
OUT = os.path.join(os.path.dirname(__file__), "clips")
os.makedirs(OUT, exist_ok=True)
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

# (width, height) per ratio
SIZES = {"9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350), "16:9": (1920, 1080)}


def get_transcript(info_dir):
    """Auto-subtitle (.vtt) ko 'start|text' lines mein badalta hai."""
    vtt = next((f for f in os.listdir(info_dir) if f.endswith(".vtt")), None)
    if not vtt:
        return ""
    lines, t = [], None
    for ln in open(os.path.join(info_dir, vtt), encoding="utf-8"):
        m = re.match(r"(\d+):(\d+):(\d+)\.\d+ -->", ln)
        if m:
            h, mi, s = map(int, m.groups())
            t = h * 3600 + mi * 60 + s
        elif t is not None and ln.strip() and not ln.startswith(("WEBVTT", "Kind", "Language")):
            lines.append(f"{t}|{re.sub(r'<[^>]+>', '', ln.strip())}")
    return "\n".join(lines[::3])[:60000]


def pick_moments(transcript, count):
    prompt = (
        f"Neeche video ka transcript hai (format: second|text). Sabse viral {count} moments chuno, "
        "har clip 20 se 60 second ka, jo shuru se hi attention pakde aur ek poora idea de. "
        'Sirf JSON do: [{"start":int,"end":int,"title":str,"reason":str}]\n\n' + transcript
    )
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        params={"key": os.environ["GEMINI_API_KEY"]},
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=120)
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    text = re.sub(r"```json|```", "", text).strip()
    return json.loads(text)


@app.post("/clip")
def clip():
    data = request.get_json(force=True)
    url, ratio, count = data.get("url", ""), data.get("ratio", "9:16"), int(data.get("count", 5))
    if ratio not in SIZES:
        ratio = "9:16"
    job = os.path.join(OUT, uuid.uuid4().hex[:8])
    os.makedirs(job)
    try:
        opts = {"format": "bv*[height<=1080]+ba/b[height<=1080]", "merge_output_format": "mp4",
                "outtmpl": os.path.join(job, "src.%(ext)s"), "writeautomaticsub": True,
                "writesubtitles": True, "subtitleslangs": ["hi", "en"], "subtitlesformat": "vtt",
                "quiet": True}
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([url])
        transcript = get_transcript(job)
        if not transcript:
            return jsonify(error="Is video mein subtitles nahi mile, isliye moments nahi dhundh sakte."), 422
        moments = pick_moments(transcript, count)
        w, h = SIZES[ratio]
        # Video ko frame mein bharo (center crop), phir exact size
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        clips = []
        for i, m in enumerate(moments):
            name = f"clip{i + 1}.mp4"
            subprocess.run(["ffmpeg", "-y", "-ss", str(m["start"]), "-to", str(m["end"]),
                            "-i", os.path.join(job, "src.mp4"), "-vf", vf,
                            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
                            os.path.join(job, name)], check=True, capture_output=True)
            clips.append({"title": m["title"], "reason": m.get("reason", ""), "start": m["start"],
                          "end": m["end"], "file": f"/files/{os.path.basename(job)}/{name}"})
        return jsonify(clips=clips)
    except Exception as e:
        return jsonify(error=str(e)[:200]), 500


@app.get("/")
def home():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "index.html")


@app.get("/files/<job>/<name>")
def files(job, name):
    return send_from_directory(os.path.join(OUT, job), name)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
