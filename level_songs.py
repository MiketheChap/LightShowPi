#!/usr/bin/env python3
"""
level_songs.py - level every song to -16 LUFS, give it a safe name, rewrite playlists.

SAFE BY DESIGN
  * Your original songs and playlists are NEVER changed or deleted.
  * Everything new is written into a separate output folder.
  * Volume is changed with a plain gain (no compression, no limiter).
  * A song is never boosted past the point where its peaks would hit -1 dBTP,
    so quiet-but-peaky songs may end up a little under -16 instead of distorting.

Usage:
  python3 level_songs.py SONG_FOLDER OUT_FOLDER [--playlist FILE ...] [--dry-run]
                         [--lossy-out wav|mp3]

Example:
  python3 level_songs.py ~/Music/playlists ~/Music/leveled --playlist ~/Music/playlists/xmas1.txt

Needs: ffmpeg and ffprobe (sudo apt install ffmpeg)
"""
import argparse, csv, hashlib, json, os, re, shutil, subprocess, sys, unicodedata

TARGET = -16.0          # LUFS goal
CEILING = -1.0          # never let peaks go above this (dBTP) after gain
MAX_STEM = 40           # longest allowed name (without extension)
AUDIO = {".wav", ".flac", ".mp3", ".ogg", ".m4a", ".aac", ".aif", ".aiff"}
LOSSLESS = {".wav", ".flac", ".aif", ".aiff"}

# "DROP:KEEP" - DROP is left out of the new set only if its decoded audio is
# identical to KEEP's. Otherwise both stay and you are told.
DEFAULT_DROPS = ["MannheimSteamroller.mp3:StilleNachtSilentNight.mp3"]


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def measure(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af",
             "loudnorm=I=%s:TP=%s:LRA=11:print_format=json" % (TARGET, CEILING), "-f", "null", "-"])
    m = re.findall(r"\{[^{}]*\}", r.stderr)
    if not m:
        return None
    d = json.loads(m[-1])
    return float(d["input_i"]), float(d["input_tp"])


def probe(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=sample_rate,channels,bits_per_raw_sample,bits_per_sample:format=duration",
             "-of", "json", path])
    try:
        d = json.loads(r.stdout)
        s = d["streams"][0]
        bits = int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0)
        return float(d["format"]["duration"]), int(s.get("sample_rate", 44100)), bits
    except Exception:
        return 0.0, 44100, 0


def audio_md5(path):
    r = run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-map", "0:a:0", "-f", "md5", "-"])
    return r.stdout.strip()


def clean_stem(stem):
    s = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    s = s.replace("&", " and ")
    s = s.replace("'", "").replace("’", "")
    words = [w for w in re.split(r"[^A-Za-z0-9]+", s) if w]
    out = "".join(w[0].upper() + w[1:] for w in words)
    if not out:
        out = "Song"
    if len(out) > MAX_STEM:
        cut = None
        for i in range(MAX_STEM, 19, -1):
            if out[i].isupper() or out[i].isdigit():
                cut = i
                break
        out = out[:cut] if cut else out[:MAX_STEM]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--playlist", action="append", default=[])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--lossy-out", choices=["wav", "mp3"], default="wav")
    ap.add_argument("--no-verify", action="store_true")
    a = ap.parse_args()

    src = os.path.abspath(os.path.expanduser(a.src))
    out = os.path.abspath(os.path.expanduser(a.out))
    if not os.path.isdir(src):
        sys.exit("Song folder not found: " + src)
    if out == src or out.startswith(src + os.sep):
        sys.exit("The output folder must be OUTSIDE the song folder so originals stay untouched.")
    for t in ("ffmpeg", "ffprobe"):
        if not shutil.which(t):
            sys.exit("Please install ffmpeg first:  sudo apt install ffmpeg")

    files = []
    found_lists = []
    for dp, _, fns in os.walk(src):
        for fn in sorted(fns):
            full = os.path.join(dp, fn)
            if os.path.splitext(fn)[1].lower() in AUDIO:
                files.append(full)
            elif not a.playlist and os.path.splitext(fn)[1].lower() not in (".cfg", ".sync"):
                # looks like a playlist? first real line = "title<TAB>path to an audio file"
                try:
                    if os.path.getsize(full) < 2000000:
                        with open(full, encoding="utf-8", errors="strict") as fh:
                            for line in fh:
                                if line.strip():
                                    parts = line.rstrip("\n").split("\t")
                                    if len(parts) >= 2 and os.path.splitext(parts[-1].strip())[1].lower() in AUDIO:
                                        found_lists.append(full)
                                    break
                except Exception:
                    pass
    if not a.playlist:
        a.playlist = found_lists
        print("Playlists found automatically:", ", ".join(os.path.basename(p) for p in found_lists) or "none")
    if not files:
        sys.exit("No songs found in " + src)

    # ---- measure ----
    info = {}
    for i, f in enumerate(files, 1):
        print("[measure %d/%d] %s" % (i, len(files), os.path.basename(f)), flush=True)
        m = measure(f)
        dur, sr, bits = probe(f)
        info[f] = dict(m=m, dur=dur, sr=sr, bits=bits)

    # ---- duplicates: report, and apply the explicit drop rules ----
    groups = {}
    for f, d in info.items():
        if d["m"]:
            groups.setdefault((round(d["m"][0], 1), round(d["m"][1], 1), round(d["dur"], 0)), []).append(f)
    md5 = {}
    dup_report = []
    for g in groups.values():
        if len(g) > 1:
            for f in g:
                md5[f] = audio_md5(f)
            by = {}
            for f in g:
                by.setdefault(md5[f], []).append(f)
            for h, fs in by.items():
                if len(fs) > 1:
                    dup_report.append(fs)

    dropped = {}
    for rule in DEFAULT_DROPS:
        drop_n, keep_n = rule.split(":")
        d_f = [f for f in files if os.path.basename(f) == drop_n]
        k_f = [f for f in files if os.path.basename(f) == keep_n]
        if d_f and k_f:
            for df in d_f:
                same = any(audio_md5(df) == audio_md5(kf) for kf in k_f)
                if same:
                    dropped[df] = keep_n
                else:
                    print("NOTE: %s is NOT identical to %s - keeping both." % (drop_n, keep_n))

    # ---- plan names and gains ----
    used = set()
    plan = []
    problems = []
    for f in files:
        d = info[f]
        if f in dropped:
            plan.append(dict(src=f, status="LEFT OUT (duplicate of %s)" % dropped[f]))
            continue
        if not d["m"] or d["m"][0] < -60:
            problems.append(f)
            continue
        lufs, tp = d["m"]
        ext = os.path.splitext(f)[1].lower()
        stem = clean_stem(os.path.splitext(os.path.basename(f))[0])
        if ext in LOSSLESS:
            new_ext = ".flac" if ext == ".flac" else ".wav"
            if ext in (".aif", ".aiff"):
                new_ext = ".wav"
        else:
            new_ext = ".wav" if a.lossy_out == "wav" else ".mp3"
        rel_dir = os.path.relpath(os.path.dirname(f), src)
        base = stem
        n = 2
        while (rel_dir, base.lower()) in used:
            base = "%s_%d" % (stem[:MAX_STEM - 2], n)
            n += 1
        used.add((rel_dir, base.lower()))
        want = TARGET - lufs
        limit = CEILING - tp
        gain = want if want <= 0 else max(0.0, min(want, limit))
        est_mb = d["dur"] * d["sr"] * 4 / 1e6 if new_ext == ".wav" else d["dur"] * 40000 / 1e6
        plan.append(dict(src=f, rel_dir=rel_dir, new_name=base + new_ext, lufs=lufs, tp=tp, gain=gain,
                         wanted=want, capped=(want > 0 and gain < want - 0.05), est_mb=est_mb,
                         sr=d["sr"], bits=d["bits"], ext=ext, new_ext=new_ext))

    todo = [p for p in plan if "new_name" in p]
    total_mb = sum(p["est_mb"] for p in todo)
    os.makedirs(out, exist_ok=True)
    free_mb = shutil.disk_usage(out).free / 1e6

    # ---- write plan CSV ----
    with open(os.path.join(out, "plan.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["old_file", "new_file", "old_LUFS", "old_peak_dBTP", "gain_dB", "wanted_gain_dB", "note"])
        for p in plan:
            if "new_name" in p:
                note = "quieter than -16 to protect peaks" if p["capped"] else ""
                w.writerow([os.path.relpath(p["src"], src), os.path.join(p["rel_dir"], p["new_name"]),
                            round(p["lufs"], 1), round(p["tp"], 1), round(p["gain"], 1), round(p["wanted"], 1), note])
            else:
                w.writerow([os.path.relpath(p["src"], src), "", "", "", "", "", p["status"]])
        for f in problems:
            w.writerow([os.path.relpath(f, src), "", "", "", "", "", "SKIPPED: silent or unreadable"])

    capped = [p for p in todo if p["capped"]]
    print("\n===== PLAN =====")
    print("Songs to write:", len(todo), "  left out as duplicates:", len(dropped), "  skipped:", len(problems))
    print("Turned down:", sum(1 for p in todo if p["gain"] < -0.05),
          " turned up:", sum(1 for p in todo if p["gain"] > 0.05),
          " already close:", sum(1 for p in todo if abs(p["gain"]) <= 0.05))
    print("Kept under -16 to avoid distortion:", len(capped))
    for p in sorted(capped, key=lambda p: p["wanted"] - p["gain"], reverse=True):
        print("   %-42s ends at %.1f LUFS" % (p["new_name"], p["lufs"] + p["gain"]))
    print("Renamed:", sum(1 for p in todo if p["new_name"] != os.path.basename(p["src"])))
    print("Estimated new size: %.1f GB   free space here: %.1f GB" % (total_mb / 1000, free_mb / 1000))
    if dup_report:
        print("Identical-audio songs found (reported only, nothing removed unless listed above):")
        for fs in dup_report:
            print("   " + "  =  ".join(os.path.basename(x) for x in fs))
    if problems:
        print("Skipped (silent/unreadable):", ", ".join(os.path.basename(x) for x in problems))
    print("Plan saved to:", os.path.join(out, "plan.csv"))

    if a.dry_run:
        print("\nDry run only - no songs were written.")
        return
    if total_mb * 1.1 > free_mb:
        sys.exit("\nNot enough free space for the output. Free some space or pick another OUT folder.")

    # ---- write leveled songs ----
    for i, p in enumerate(todo, 1):
        dest_dir = os.path.join(out, p["rel_dir"]) if p["rel_dir"] != "." else out
        os.makedirs(dest_dir, exist_ok=True)
        p["dest"] = os.path.join(dest_dir, p["new_name"])
        print("[write %d/%d] %s (%+.1f dB)" % (i, len(todo), p["new_name"], p["gain"]), flush=True)
        af = "volume=%.3fdB:precision=double" % p["gain"]
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", p["src"], "-vn", "-map_metadata", "-1", "-af"]
        if p["new_ext"] == ".mp3":
            cmd += [af, "-c:a", "libmp3lame", "-b:a", "320k"]
        elif p["new_ext"] == ".flac":
            hi = p["bits"] > 16
            cmd += [af + (",aresample=osf=s32" if hi else ",aresample=osf=s16:dither_method=triangular"),
                    "-c:a", "flac", "-sample_fmt", "s32" if hi else "s16"]
        else:
            hi = p["ext"] in LOSSLESS and p["bits"] > 16
            if hi:
                cmd += [af + ",aresample=osf=s32", "-c:a", "pcm_s24le"]
            else:
                cmd += [af + ",aresample=osf=s16:dither_method=triangular", "-c:a", "pcm_s16le"]
        cmd += [p["dest"]]
        r = run(cmd)
        if r.returncode != 0:
            print("   FAILED:", r.stderr.strip()[:200])
            p["failed"] = True

    # ---- name map ----
    with open(os.path.join(out, "name_map.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["old_name", "new_name"])
        for p in todo:
            w.writerow([os.path.basename(p["src"]), p["new_name"]])

    # ---- playlists ----
    lookup = {}
    for p in plan:
        lookup[(os.path.basename(os.path.dirname(p["src"])), os.path.basename(p["src"]))] = p
    pl_dir = os.path.join(out, "playlists")
    for pf in a.playlist:
        pf = os.path.abspath(os.path.expanduser(pf))
        if not os.path.isfile(pf):
            print("Playlist not found:", pf)
            continue
        os.makedirs(pl_dir, exist_ok=True)
        lines_out, kept, left, unmatched = [], 0, 0, []
        with open(pf, encoding="utf-8", errors="replace") as fh:
            for line in fh.read().splitlines():
                if not line.strip():
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    lines_out.append(line)
                    unmatched.append(line)
                    continue
                path = parts[-1].strip()
                key = (os.path.basename(os.path.dirname(path)), os.path.basename(path))
                p = lookup.get(key)
                if p is None:
                    lines_out.append(line)
                    unmatched.append(parts[0])
                elif "new_name" not in p:
                    left += 1
                elif p.get("failed"):
                    lines_out.append(line)
                    unmatched.append(parts[0])
                else:
                    new_path = os.path.dirname(path) + "/" + p["new_name"]
                    lines_out.append(os.path.splitext(p["new_name"])[0] + "\t" + new_path)
                    kept += 1
        dest = os.path.join(pl_dir, os.path.basename(pf))
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines_out) + "\n")
        print("Playlist %s: %d entries rewritten, %d duplicate entries removed, %d left unchanged"
              % (os.path.basename(pf), kept, left, len(unmatched)))
        for u in unmatched:
            print("    could not match:", u)

    # ---- verify ----
    if not a.no_verify:
        print("\n===== VERIFY (re-measuring the new files) =====")
        bad = 0
        with open(os.path.join(out, "verify.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["file", "expected_LUFS", "measured_LUFS", "measured_peak_dBTP", "ok"])
            for i, p in enumerate(todo, 1):
                if p.get("failed"):
                    continue
                m = measure(p["dest"])
                exp = p["lufs"] + p["gain"]
                ok = bool(m) and abs(m[0] - exp) <= 0.5 and m[1] <= CEILING + 0.3
                if not ok:
                    bad += 1
                w.writerow([p["new_name"], round(exp, 1), round(m[0], 1) if m else "", round(m[1], 1) if m else "", "yes" if ok else "CHECK"])
                print("[verify %d/%d] %s %s" % (i, len(todo), p["new_name"], "ok" if ok else "<-- CHECK"), flush=True)
        print("Verification: %d of %d look right." % (len(todo) - bad, len(todo)))

    print("\nDone. New songs, name_map.csv and playlists are in:", out)
    print("Your originals were not touched.")


if __name__ == "__main__":
    main()
