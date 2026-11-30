# AURA — AI voice assistant

AURA uses Whisper for voice input, Ollama for chat, and a male Microsoft Edge
TTS voice by default for faster replies. Speech synthesis is online and sends
reply text to Microsoft. Local XTTS-v2 is available when you prefer speech
generation on this computer, but it can be slow on CPU. gTTS is also available,
but has no voice-gender setting and may sound female. Advik is the assistant;
AURA is the website. The supplied image is shown while Advik is
idle. During speech, AURA plays the supplied, muted Advik video for natural
mouth, facial, and hand movement while the generated voice plays. The video
starts and stops with the speech, but its prerecorded mouth motion cannot
match each generated word. Moods tint the portrait and appear beneath it. The
male voice uses the sample in `instance\voice-reference-nick.wav`.

## Run on Windows

Install FFmpeg and make sure `ffmpeg` is on `PATH` so Whisper can decode
browser recordings. Start Ollama with the configured model. If you choose
local XTTS, read and accept the Coqui Public Model License at
https://tts-hub.github.io/cpml first.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). Whisper downloads its
weights on first use. Male · Edge TTS is the default. Select Male · Local XTTS
for local speech generation (it loads on first use and can be slow on CPU) or
Fast · gTTS for Google's online speech service; gTTS does not let you select
a voice gender. Before launching the app with local XTTS, set
`$env:COQUI_TOS_AGREED = "1"` in PowerShell after accepting its license.

## Configuration

```powershell
$env:OLLAMA_MODEL = "llama3.2:3b"
$env:OLLAMA_URL = "http://127.0.0.1:11434"
$env:WHISPER_MODEL = "base"
.\.venv\Scripts\python.exe app.py
```

The Ollama and Whisper models can be changed with these environment variables.
Whisper downloads a model if it isn't already present in its cache.
