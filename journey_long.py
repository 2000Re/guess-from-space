"""通常動画(横長)「〇〇川を宇宙からたどる」(2026-12-05〜。それまでは12問のクイズ Guess From Space Challenge)。

11/30 のサンプル(ナイル川)が好評だったので、クイズをやめてこの形にした。毎週、まだ出していない川(data/journeys.json の順)にする。

- 都市の名前・国・位置: Natural Earth 1:10m Populated Places(パブリックドメイン)。data/journeys.json に川ごとの都市の順番
  (上流から下流へ、川沿いのよく知られた都市)
- 距離: 都市から都市へ、まっすぐ測った距離の合計(WGS84)。「our route」と言い、川の本当の長さとは言わない
- 写真: Sentinel-2 cloudless 2016(EOX、CC BY 4.0)。tiles.py のキャッシュと取得の間隔を守る。タイルが MAX_TILES 枚を超えないよう、
  ルートの長さに合わせてズームを下げる
- 読み上げも画面も、都市の名前・国・距離だけ(手で書いた説明はない)
"""
import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pyproj import Geod

import narration as N
import tiles

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "journeys.json"
MAX_TILES = 320
MAX_Z = 10
MOVE = 6.0                       # 都市から都市へ動く秒数
G = Geod(ellps="WGS84")
SPOKEN = {"United States of America": "the United States", "Netherlands": "the Netherlands"}


def country_say(c):
    return SPOKEN.get(c, c)


def build(args, L):
    """L は longform(フォント・mix・render・チャプター・投稿)。meta.json まで書く。"""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    hp = Path(args.history) if args.history else None
    long_history = json.loads(hp.read_text().strip() or "[]") if hp and hp.exists() else []
    number = max([h["number"] for h in long_history], default=0) + 1
    data = json.loads(DATA.read_text())
    done = {h.get("journey") for h in long_history}
    js = data["journeys"]
    j = next((x for x in js if x["key"] not in done), js[(number - 1) % len(js)])
    river, stops = j["river"], j["stops"]
    W, H = L.W, L.H
    tts = N.make_tts(args.tts)
    font = lambda size, bold=True: L.V.font(L.V.SANS_BOLD if bold else L.V.SANS, size)  # noqa: E731

    # ズーム: タイルが MAX_TILES 枚以内に収まる、いちばん細かいズーム
    def size_at(z):
        pts = [tiles.lonlat_to_px(s["lon"], s["lat"], z) for s in stops]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        mw, mh = int(max(xs) - min(xs) + W + 200), int(max(ys) - min(ys) + H + 200)
        return pts, mw, mh, (mw // 256 + 2) * (mh // 256 + 2)
    z = next(z for z in range(MAX_Z, 3, -1) if size_at(z)[3] <= MAX_TILES)
    pts, mw, mh, n_tiles = size_at(z)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    clon = (cx / (256 * 2 ** z)) * 360 - 180
    clat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * cy / (256 * 2 ** z)))))
    print(f"#{number}: {river} {[s['name'] for s in stops]}、ズーム {z}(タイル約 {n_tiles} 枚)", flush=True)
    big = tiles.mosaic(clon, clat, z, mw, mh)
    print("tiles", tiles.stats, flush=True)
    local = [(x - cx + mw / 2, y - cy + mh / 2) for x, y in pts]
    legs = [G.inv(stops[i]["lon"], stops[i]["lat"], stops[i + 1]["lon"], stops[i + 1]["lat"])[2] / 1000
            for i in range(len(stops) - 1)]
    cum = [0.0]
    for d in legs:
        cum.append(cum[-1] + d)
    total_km = cum[-1]
    kmw = tiles.meters_per_px(sum(s["lat"] for s in stops) / len(stops), z) * W / 1000
    first, last = stops[0]["name"], stops[-1]["name"]

    # 場面: 導入(最初の都市)→ 各都市(止まる → 次の都市へ動く)→ 終わり(最後の都市)。どれも10秒以上(チャプター)
    def say_stop(i):
        s = stops[i]
        same = i > 0 and stops[i - 1]["country"] == s["country"]
        where = s["name"] if same else f"{s['name']}, {country_say(s['country'])}"
        if i == 0:
            return f"We start in {where}."
        if i == len(stops) - 1:
            return f"And we arrive in {where}. About {round(total_km, -1):,.0f} kilometers along our route."
        return f"{where}. About {round(cum[i], -1):,.0f} kilometers so far."

    segs = []
    intro_say = (f"Let's follow the {river} from {first} to {last}, as seen from space. About "
                 f"{round(total_km, -1):,.0f} kilometers along our route.")
    for i in range(len(stops)):
        lines = {"say": (intro_say + " " if i == 0 else "") + say_stop(i)}
        clips, dur = _say(tts, lines)
        stay = 0.4 + dur["say"] + 1.2
        move = MOVE if i < len(stops) - 1 else 0.0
        end = max(11.0, stay + move + (2.5 if i == len(stops) - 1 else 0))
        segs.append(dict(i=i, clips=clips, at={"say": 0.4}, effects=[], end=end, stay=end - move,
                         chapter=("Intro · " if i == 0 else "") + stops[i]["name"]))
    outro_clips, outro_dur = _say(tts, {"say": "Which river should we follow next? Tell me in the comments!"})
    segs.append(dict(i=len(stops) - 1, clips=outro_clips, at={"say": 0.4}, effects=[], end=max(11.0, 0.4 + outro_dur["say"] + 1.5),
                     stay=99.0, chapter="Which river next?"))

    def ease(x):
        x = min(1.0, max(0.0, x))
        return x * x * (3 - 2 * x)

    credit = tiles.ATTRIBUTION_LINES
    fb, fr = font(34), font(26, bold=False)

    def make_frame(sg):
        i = sg["i"]

        def frame(t):
            if t < sg["stay"] or i == len(stops) - 1:
                (x, y), km, stay = local[i], cum[i], True
            else:
                u = ease((t - sg["stay"]) / MOVE)
                (x0, y0), (x1, y1) = local[i], local[i + 1]
                x, y, km, stay = x0 + (x1 - x0) * u, y0 + (y1 - y0) * u, cum[i] + legs[i] * u, False
            im = big.crop((int(x - W / 2), int(y - H / 2), int(x + W / 2), int(y + H / 2))).convert("RGBA")
            lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(lay)
            d.rectangle([0, 0, W, 120], fill=(8, 12, 22, 205))
            d.text((60, 36), f"FOLLOW THE {river.upper()} FROM SPACE", font=fb, fill=L.GOLD + (255,))
            d.text((60, 80), f"{first} → {last}", font=fr, fill=(230, 230, 235, 255))
            d.text((W - 60, 44), f"{km:,.0f} km", font=font(44), fill=(250, 250, 252, 255), anchor="rm")
            d.text((W - 60, 90), f"of about {total_km:,.0f} km along our route · view about {kmw:.0f} km wide",
                   font=font(22, bold=False), fill=(210, 210, 220, 255), anchor="rm")
            for s, (px, py) in zip(stops, local):          # 都市の印と名前
                sx, sy = px - x + W / 2, py - y + H / 2
                if -100 < sx < W + 100 and -100 < sy < H + 100:
                    d.ellipse([sx - 9, sy - 9, sx + 9, sy + 9], fill=L.GOLD + (255,), outline=(10, 10, 10, 255), width=3)
                    d.text((sx + 18, sy), s["name"], font=font(40), fill=(250, 250, 252, 255), anchor="lm",
                           stroke_width=4, stroke_fill=(0, 0, 0, 220))
            if stay:
                a = ease(t / 0.5)
                s = stops[i]
                d.rounded_rectangle([60, H - 250, 900, H - 110], radius=18, fill=(8, 12, 22, int(215 * a)),
                                    outline=L.GOLD + (int(180 * a),), width=2)
                d.text((90, H - 228), s["name"], font=font(44), fill=L.GOLD + (int(255 * a),))
                d.text((90, H - 166), f"{s['country']} · {cum[i]:,.0f} km from {first}" if i else s["country"],
                       font=font(30, bold=False), fill=(250, 250, 252, int(255 * a)))
            for k, c in enumerate(credit):
                d.text((W - 30, H - 58 + k * 26), c, font=font(20, bold=False), fill=(235, 235, 235, 230), anchor="ra",
                       stroke_width=2, stroke_fill=(0, 0, 0, 160))
            im.alpha_composite(lay)
            return im
        return frame
    for sg in segs:
        sg["frame"] = make_frame(sg)

    m, total = L.mix(segs)
    starts = L.starts_of(segs)
    L.check_chapters(starts, total)
    wav = out / "audio.wav"
    L.write_wav(wav, m)
    print(f"動画を書き出しています({total:.0f} 秒)", flush=True)
    L.render(out / "video.mp4", wav, segs, total)
    wav.unlink()
    # サムネイル: 2つ目の都市へ動いている途中の写真に、題名
    th = segs[0]["frame"](segs[0]["stay"] + MOVE * 0.5).convert("RGBA")
    d = ImageDraw.Draw(th)
    d.rectangle([0, 0, W, 330], fill=(8, 12, 22, 225))
    d.text((W / 2, 110), f"THE {river.upper()}", font=font(130), fill=L.GOLD + (255,), anchor="mm")
    d.text((W / 2, 250), f"FROM SPACE · {first} → {last}", font=font(70), fill=(250, 250, 252, 255), anchor="mm")
    th.convert("RGB").resize((1280, 720), Image.LANCZOS).save(out / "thumbnail.jpg", quality=90)

    title = f"Follow the {river} From Space: {first} to {last} 🛰️"
    desc = [f"Let's follow the {river} from {first} to {last} on satellite images — about {total_km:,.0f} km along our "
            "route (straight lines between the cities). 🛰️", "", "Chapters:"]
    desc += [f"{L.stamp(st)} {sg['chapter']}" for sg, st in zip(segs, starts)]
    desc += ["", "Stops:"] + [f"{s['name']}, {s['country']}" + (f" · {cum[k]:,.0f} km" if k else "")
                              for k, s in enumerate(stops)]
    desc += ["", "Distances are straight-line distances between the cities on the WGS84 ellipsoid, not the length of the river.",
             f"City names and positions: {data['source']}.", tiles.ATTRIBUTION, "",
             f"Daily satellite quiz Shorts: {L.CHANNEL}", "", "#geography #satellite #rivers #maps"]
    meta = {
        "number": number,
        "journey": j["key"],
        "keys": [],
        "date": datetime.now(L.TZ).date().isoformat(),
        "video": "video.mp4",
        "thumbnail": "thumbnail.jpg",
        "seconds": round(total, 1),
        "title": title[:100],
        "description": "\n".join(desc).replace("<", "‹").replace(">", "›")[:4900],
        "tags": ["geography", "satellite images", "river", river.lower(), "from space", "maps", "travel"],
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    print(f"完了: {out / 'video.mp4'}({total:.0f} 秒)")
    print(meta["description"])


def _say(tts, lines):
    clips = {k: tts(v) for k, v in lines.items()}
    return clips, {k: len(v) / N.SR for k, v in clips.items()}
