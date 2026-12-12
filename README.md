# LightShowPi Song Loudness Report and Playlist Preparation
I wanted to equalize the volumes in my LightShowPi playlists. I hoped to minimize complaints by the neighbors (though we haven't had any after ten years of doing our LightShow Pi shows). I also wanted to make sure that my songs didn't have any whitespaces in the names that would cause the playlist generator to error out. This code was created by Claude by Anthropic. I make no promises about the quality of the code or fitness for use in your application.

There are two files. 
1. **check_loudness.py** - as the name suggests, it checks the loudness of the songs in your playlist/s, then prepares a reportin cvs format. It seeks to check the loudness of songs comparing them to my goal of around -16 LUFS. Am I a sound engineer? No. DO I know what I'm doing? Aside from hosting a podcast, No.
   * check_loudness.py - READ-ONLY loudness survey for a folder of songs.
   * Changes nothing. 
   * Writes loudness_report.csv next to where you run it.

Usage:  python3 check_loudness.py /path/to/playlists
Needs:  ffmpeg and ffprobe (sudo apt install ffmpeg)
3. **level_songs.py** - level_songs.py - level every song to -16 LUFS, give it a safe name, rewrite playlists. SAFE BY DESIGN
  * Your original songs and playlists are NEVER changed or deleted.
  * Everything new is written into a separate output folder.
  * Volume is changed with a plain gain (no compression, no limiter).
  * A song is never boosted past the point where its peaks would hit -1 dBTP,
    so quiet-but-peaky songs may end up a little under -16 instead of distorting.
  * Example:
  python3 level_songs.py ~/Music/playlists ~/Music/leveled --playlist ~/Music/playlists/xmas1.txt
  * Needs: ffmpeg and ffprobe (sudo apt install ffmpeg)
