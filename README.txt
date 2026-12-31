YAMS continuous-audio patch

Replace these two files in your existing project:
  bot/voice_receive.py
  bot/wake_word.py

What changed:
- The 48 kHz -> 16 kHz decimator now carries incomplete 3-sample groups
  between Discord packets independently for each speaker. It no longer resets
  its downsampling phase at every packet.
- YAMS monitor output now reports the maximum score, maximum RMS and maximum
  peak observed across all 80 ms frames in the reporting interval, plus the
  number of frames processed. This makes short score peaks visible.

What did NOT change:
- VoiceRecvClient / Discord voice receiving setup.
- Outgoing music playback, FFmpeg, Davey, or dependencies.
- Model threshold (0.50), cooldown (5 seconds), model loading, or detection logic.

Install:
1. Stop the bot.
2. Extract the ZIP.
3. Copy the two files from the bot folder into your project's bot folder,
   replacing the existing files.
4. Start the bot and run /wake_start as before.

This patch was syntax-checked, but not live-tested against your Discord server.
