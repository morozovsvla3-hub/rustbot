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

Local Russian voice commands with Vosk

Install the Python dependencies from the project folder:
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Download vosk-model-small-ru-0.22 from https://alphacephei.com/vosk/models
and extract it into models/vosk-model-small-ru-0.22. The model directory
should directly contain am, conf, and graph. Set SPEECH_MODEL_PATH in
bot/config.py to use another extracted model. Vosk loads it during startup.
The threshold and command timeouts are also in bot/config.py.

Test in Discord:
1. Confirm the bot console reports "Vosk ready" and "Yams ready".
2. Join a voice channel and use /join. Have a server manager run /wake_start.
3. Run /voice_opt_in in that voice channel. Each speaker opts in separately.
4. Say "Yams" and immediately say a short phrase in Russian, then pause.
   Look for "Vosk transcript:" in the console. The short audio overlap can
   include part of the wake word. After the wake cooldown, try another phrase.
5. Try a second speaker talking during your command. Recognition stays on
   your Discord audio stream until completion or timeout.
6. Run /voice_opt_out or leave the channel to end your consent. The active
   command is discarded if you opt out or disconnect before it finishes.

Recognition uses local models and does not store audio or transcripts.
Console transcript output is enabled for testing. Disable it with
SPEECH_PRINT_TRANSCRIPTS in bot/config.py if your console output is captured.
The separate /listen_test diagnostic saves WAVs only for participants who
explicitly enable record_test with /voice_opt_in.
