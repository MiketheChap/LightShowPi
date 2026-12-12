#!/usr/bin/env python3
"""
check_loudness.py - READ-ONLY loudness survey for a folder of songs.
Changes nothing. Writes loudness_report.csv next to where you run it.

Usage:  python3 check_loudness.py /path/to/playlists
Needs:  ffmpeg and ffprobe (sudo apt install ffmpeg)
"""
import csv, json, os, re, subprocess, sys

TARGET = -16.0      # LUFS
CEILING = -1.0      # dBTP: highest true peak we will allow after gain
EXTS = {".wav", ".flac", ".mp3", ".ogg", ".m4a", ".aac", ".aif", ".aiff"}


def measure(path):
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn",
           "-af", "loudnorm=I=%s:TP=%s:LRA=11:print_format=json" % (TARGET, CEILING),
           "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    m = re.findall(r"\{[^{}]*\}", r.stderr)
    if not m:
        return None
    d = json.loads(m[-1])
    return float(d["input_i"]), float(d["input_tp"]), float(d["input_lra"])


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                        "-show_entries", "stream=codec_name,sample_rate,bits_per_sample:format=duration",
                        "-of", "json", path], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
        s = d["streams"][0]
        return s.get("codec_name", ""), s.get("sample_rate", ""), s.get("bits_per_sample", ""), float(d["format"]["duration"])
    except Exception:
        return "", "", "", 0.0


def name_problem(fn):
    stem = os.path.splitext(fn)[0]
    p = []
    if re.search(r"[^A-Za-z0-9_\-.]", fn):
        p.append("special/space chars")
    if len(stem) > 40:
        p.append("long name")
    return "; ".join(p)


def main():
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        sys.exit("Usage: python3 check_loudness.py /path/to/playlists")
    root = sys.argv[1]
    files = []
    for dp, _, fns in os.walk(root):
        for fn in sorted(fns):
            if os.path.splitext(fn)[1].lower() in EXTS:
                files.append(os.path.join(dp, fn))
    rows = []
    for i, f in enumerate(files, 1):
        print("[%d/%d] %s" % (i, len(files), os.path.basename(f)), flush=True)
        res = measure(f)
        codec, sr, bits, dur = probe(f)
        if res is None:
            rows.append([f, codec, sr, bits, round(dur), "", "", "", "", "", "COULD NOT MEASURE", name_problem(os.path.basename(f))])
            continue
        lufs, tp, lra = res
        if lufs < -60:
            rows.append([f, codec, sr, bits, round(dur), lufs, tp, lra, "", "", "SILENT/TOO QUIET", name_problem(os.path.basename(f))])
            continue
        gain = TARGET - lufs
        after = tp + gain
        status = "ok (turn down)" if gain <= 0 else "ok (turn up)"
        if after > CEILING:
            status = "WOULD CLIP (needs limiter or smaller boost)"
        rows.append([f, codec, sr, bits, round(dur), round(lufs, 1), round(tp, 1), round(lra, 1),
                     round(gain, 1), round(after, 1), status, name_problem(os.path.basename(f))])

    out = "loudness_report.csv"
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["file", "codec", "rate", "bits", "seconds", "LUFS", "true_peak_dBTP", "LRA",
                    "gain_to_-16_dB", "peak_after_gain_dBTP", "status", "name_problem"])
        w.writerows(rows)

    ok = [r for r in rows if isinstance(r[5], float)]
    print("\n===== SUMMARY =====")
    print("Songs found:", len(files), "  measured:", len(ok))
    if ok:
        l = [r[5] for r in ok]
        print("Loudest: %.1f LUFS   Quietest: %.1f LUFS   Spread: %.1f dB" % (max(l), min(l), max(l) - min(l)))
        print("Need turning DOWN:", sum(1 for r in ok if r[8] <= 0))
        print("Need turning UP:  ", sum(1 for r in ok if r[8] > 0))
        clip = [r for r in ok if str(r[10]).startswith("WOULD CLIP")]
        print("Would clip at -16 without a limiter:", len(clip))
        for r in clip:
            print("   ", os.path.basename(r[0]), "(needs %+.1f dB, peak would hit %.1f dBTP)" % (r[8], r[9]))
        lossy = [r for r in ok if r[1] in ("mp3", "aac", "vorbis", "opus")]
        if lossy:
            print("Lossy files (re-saving costs a little quality):", len(lossy))
    print("Names needing cleanup:", sum(1 for r in rows if r[11]))
    print("\nFull details saved in:", os.path.abspath(out))


if __name__ == "__main__":
    main()
