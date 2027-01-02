# Voice messages (optional)

`transcribe.py FILE` turns a voice message into text, locally on the CPU
(faster-whisper, model `small`). Nothing is sent to a speech service. Without
this setup the bot saves recordings as ordinary files.

With [containers](../README.md#containers-optional) on, install it inside
Claude's container. Open it and get the files, then run the commands below:

```sh
sudo claudebot-container shell
git clone https://github.com/drofji/rpi-tg-claude-bot ~/claudebot-source
cd ~/claudebot-source
```

A setup from before the switch is copied along and needs nothing.

Install as the bot's service user, from a checkout of this repository:

```sh
dir=~/.local/share/claudebot-voice        # or set VOICE_DIR for the bot
mkdir -p "$dir" && cp voice/transcribe.py voice/requirements.txt "$dir/"
python3 -m venv "$dir/venv"
"$dir/venv/bin/pip" install -r "$dir/requirements.txt"
# download the model once; transcribe.py itself never downloads
"$dir/venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('small', download_root='$dir/models')"
```

`VOICE_LANGUAGES` (default `ru,de,en`) lists the languages to choose between.
The model needs about 500 MB of disk space and well over 500 MB of RAM while
running. Bot updates do not touch this folder; copy `transcribe.py` again when
it changes. The dependencies are third-party packages with their own licences.
