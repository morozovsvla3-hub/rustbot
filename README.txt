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

Local Russian intent recognition

Start with the standalone tester. From the project folder, install or update
the dependencies and then run:

    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe test_intents.py

The default CPU model is sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2.
Download it once to models/paraphrase-multilingual-MiniLM-L12-v2. This example
downloads the JSON configuration, tokenizer assets, and default weights:

    .\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', local_dir='models/paraphrase-multilingual-MiniLM-L12-v2', allow_patterns=['*.json', '1_Pooling/config.json', 'model.safetensors', 'sentencepiece.bpe.model'])"

The tester and bot load the model from that local folder. The tester requires
no Discord login or Vosk. Enter a phrase and inspect the top three intent scores,
best example phrases, thresholds, top-two margin, and final result. Use /quit
to exit. To test another JSON file, run test_intents.py --config path/to/intents.json.

Try "поставь музыку на паузу", "сделай громче", "сделай тише",
"не ставь на паузу", "пауза и следующий трек", and "какая сегодня погода".
Test the phrases you actually get from Vosk as well as the intended wording.

Customize intents.json in the project root:

1. To add an intent, add a new key under "intents". For example:
       "now_playing": {
         "enabled": true,
         "examples": ["что сейчас играет", "какая песня играет"]
       }
   Use a comma between intent entries. Set "enabled" to false to disable
   one or delete its entry to remove it. The standalone tool can classify
   an intent without any registered Python handler.
2. To connect one to Python, add an async function accepting (guild, member,
   match) in bot/voice_intents.py and register its name in
   VOICE_INTENT_HANDLERS. For example, add "now_playing": report_test_match
   to try the existing console handler with the example above. The bot
   checks consent, voice membership, playback access, and the configured
   command channel before it calls a handler. The shipped handlers print
   the match for testing. They do not change playback.
3. Improve a command by adding short, complete alternatives that speakers
   actually say. For skip, try "перейди к следующей песне". Keep unrelated
   phrases and negations in your test set rather than adding them as positive
   examples. Include common Vosk errors in tests before broadening examples.
4. Use "similarity_threshold" to tune the default rejection cutoff. An
   individual intent's "threshold" overrides it. Raise the threshold when an
   intent falsely matches unrelated speech. If you lower it, retest nearby
   intents and unrelated speech.
5. Increase "min_margin" if similar intents are being confused. Compare
   distinct test phrases for pause versus stop, and for opposite volume
   directions. Keep examples that express a clear action. A similarity of
   0.80 measures embedding similarity and is not an 80% success estimate.
6. Set "debug" to true to see candidate IDs, scores, threshold, margin,
   rejection reason, and processing time in the bot console. The intent
   debug output omits the spoken text. The existing Vosk transcript print
   is controlled by SPEECH_PRINT_TRANSCRIPTS in bot/config.py.
7. Try another local Sentence Transformers model if representative commands
   remain confused after tuning phrase examples and thresholds, or if CPU
   latency is too high. Set "model_path" to its extracted directory and tune
   scores again with the same test phrases. Keep downloaded weights out of Git.
8. Restart the tester or bot after editing configuration or changing models.
   It loads the model and calculates example embeddings once at startup.

In Discord, start the bot and look for "Local voice intent recognition ready".
Use /wake_start in the configured music command channel if one is set.
Opt in with /voice_opt_in, then say "Yams, поставь музыку на паузу". An accepted,
authorized intent prints "Voice intent: pause" in the bot console.
