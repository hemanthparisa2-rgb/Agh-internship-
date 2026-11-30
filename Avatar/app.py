import asyncio
import io
import json
import logging
import os
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import edge_tts
import whisper
from flask import Flask, jsonify, render_template, request, send_file
from gtts import gTTS


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
logging.basicConfig(level=logging.INFO)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
WHISPER_MODEL_NAME = os.environ.get("WHISPER_MODEL", "base")
ALLOWED_TTS_LANGUAGES = {"en", "de", "es", "fr", "hi"}
XTTS_MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"
EDGE_TTS_VOICES = {
    "en": "en-US-GuyNeural",
    "de": "de-DE-ChristophNeural",
    "es": "es-ES-AlvaroNeural",
    "fr": "fr-FR-HenriNeural",
    "hi": "hi-IN-MadhurNeural",
}
VOICE_REFERENCE_PATH = os.environ.get(
    "VOICE_REFERENCE_PATH",
    os.path.join(app.instance_path, "voice-reference-nick.wav"),
)
AVATAR_IMAGE_PATH = os.path.join(
    app.static_folder, "images", "advik-avatar.jpeg"
)
AVATAR_VIDEO_PATH = os.path.join(
    app.static_folder, "videos", "advik-speaking.mp4"
)
ALLOWED_MOODS = {"calm", "happy", "curious", "thoughtful", "empathetic", "excited"}
MOOD_FORMAT = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "mood": {"type": "string", "enum": sorted(ALLOWED_MOODS)},
    },
    "required": ["reply", "mood"],
    "additionalProperties": False,
}

_whisper_model = None
_xtts_model = None
_whisper_model_lock = threading.Lock()
_xtts_model_lock = threading.Lock()
_transcription_lock = threading.Lock()
_speech_lock = threading.Lock()


def get_whisper_model():
    global _whisper_model
    with _whisper_model_lock:
        if _whisper_model is None:
            _whisper_model = whisper.load_model(WHISPER_MODEL_NAME)
    return _whisper_model


def get_xtts_model():
    global _xtts_model
    with _xtts_model_lock:
        if _xtts_model is None:
            if os.environ.get("COQUI_TOS_AGREED") != "1":
                raise RuntimeError(
                    "Read the Coqui Public Model License and set "
                    "COQUI_TOS_AGREED=1 before using the local male voice."
                )
            from TTS.api import TTS

            _xtts_model = TTS(XTTS_MODEL_NAME, gpu=False, progress_bar=False)
    return _xtts_model


def create_cloned_voice_audio(text, language):
    if not os.path.isfile(VOICE_REFERENCE_PATH):
        raise FileNotFoundError(
            "The local male voice reference is missing. Put the sample at "
            f"'{VOICE_REFERENCE_PATH}' or set VOICE_REFERENCE_PATH."
        )

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as audio_file:
            temporary_path = audio_file.name
        model = get_xtts_model()
        with _speech_lock:
            model.tts_to_file(
                text=text,
                speaker_wav=VOICE_REFERENCE_PATH,
                language=language,
                speed=1.1,
                split_sentences=False,
                file_path=temporary_path,
            )
        if not os.path.exists(temporary_path) or os.path.getsize(temporary_path) == 0:
            raise RuntimeError("XTTS did not create an audio file.")
        with open(temporary_path, "rb") as audio_file:
            return io.BytesIO(audio_file.read())
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)


async def create_edge_tts_audio_async(text, language):
    audio_stream = io.BytesIO()
    communicate = edge_tts.Communicate(text, voice=EDGE_TTS_VOICES[language])
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_stream.write(chunk["data"])
    if not audio_stream.tell():
        raise RuntimeError("Edge TTS did not return any audio.")
    audio_stream.seek(0)
    return audio_stream


def create_edge_tts_audio(text, language):
    return asyncio.run(create_edge_tts_audio_async(text, language))


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "model": OLLAMA_MODEL,
            "speech_to_text": f"Whisper {WHISPER_MODEL_NAME}",
            "text_to_speech": "Male Microsoft Edge TTS by default; local XTTS and gTTS optional",
            "voice_reference_available": os.path.isfile(VOICE_REFERENCE_PATH),
            "avatar_image_available": os.path.isfile(AVATAR_IMAGE_PATH),
            "avatar_video_available": os.path.isfile(AVATAR_VIDEO_PATH),
        }
    )


@app.post("/api/chat")
def chat():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Send a JSON object with a message."), 400

    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify(error="Please enter a message."), 400
    if len(message) > 4000:
        return jsonify(error="Messages must be 4,000 characters or fewer."), 400

    history = body.get("history", [])
    if not isinstance(history, list):
        return jsonify(error="Conversation history must be a list."), 400

    ollama_messages = [
        {
            "role": "system",
            "content": (
                "You are Advik, the warm, thoughtful AI assistant on the AURA website. "
                "Be helpful, clear, and concise. Keep spoken answers natural and "
                "under 25 words unless the user asks for detail. "
                "Return a subtle mood that fits your reply: calm for ordinary "
                "answers, happy for friendly moments, curious for exploration, "
                "thoughtful for analysis, empathetic for distress, and excited "
                "for genuinely good news. Do not overstate the user's emotions."
            ),
        }
    ]
    for item in history[-12:]:
        if (
            isinstance(item, dict)
            and item.get("role") in {"user", "assistant"}
            and isinstance(item.get("content"), str)
        ):
            content = item["content"].strip()
            if content and len(content) <= 4000:
                ollama_messages.append(
                    {"role": item["role"], "content": content}
                )
    ollama_messages.append({"role": "user", "content": message.strip()})

    payload = json.dumps(
        {
            "model": OLLAMA_MODEL,
            "messages": ollama_messages,
            "format": MOOD_FORMAT,
            "keep_alive": "15m",
            "options": {"num_predict": 80},
            "stream": False,
        }
    ).encode("utf-8")
    model_request = Request(
        f"{OLLAMA_URL.rstrip('/')}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(model_request, timeout=180) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        logging.exception("Ollama request failed")
        return jsonify(error=f"The local AI returned HTTP {exc.code}."), 502
    except URLError:
        logging.exception("Could not connect to Ollama")
        return (
            jsonify(
                error=(
                    "Can't reach Ollama. Start Ollama and make sure "
                    f"'{OLLAMA_MODEL}' is available."
                )
            ),
            503,
        )
    except (TimeoutError, json.JSONDecodeError):
        logging.exception("Ollama returned an invalid response or timed out")
        return jsonify(error="The local AI timed out or returned an invalid response."), 502

    response_message = result.get("message") if isinstance(result, dict) else None
    content = response_message.get("content") if isinstance(response_message, dict) else None
    if not isinstance(content, str):
        logging.error("Ollama response did not contain message content")
        return jsonify(error="The local AI returned an invalid reply."), 502
    try:
        structured_reply = json.loads(content)
    except json.JSONDecodeError:
        logging.exception("Ollama returned an invalid mood response")
        return jsonify(error="The local AI returned an invalid mood response."), 502

    reply = structured_reply.get("reply") if isinstance(structured_reply, dict) else None
    mood = structured_reply.get("mood") if isinstance(structured_reply, dict) else None
    if not isinstance(reply, str) or not reply.strip() or mood not in ALLOWED_MOODS:
        logging.error("Ollama response did not contain a valid reply and mood")
        return jsonify(error="The local AI returned an incomplete reply."), 502
    return jsonify(reply=reply.strip(), mood=mood)


@app.post("/api/transcribe")
def transcribe():
    audio = request.files.get("audio")
    if audio is None or not audio.filename:
        return jsonify(error="Record a voice message before sending it."), 400

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as temporary_file:
            temporary_path = temporary_file.name
            audio.save(temporary_file)
        if os.path.getsize(temporary_path) == 0:
            return jsonify(error="The recording was empty. Please try again."), 400

        model = get_whisper_model()
        with _transcription_lock:
            result = model.transcribe(temporary_path, fp16=False)
        transcript = result.get("text", "").strip()
        if not transcript:
            return jsonify(error="I couldn't hear any speech. Please try again."), 422
        return jsonify(text=transcript)
    except Exception:
        logging.exception("Speech transcription failed")
        return jsonify(error="Speech recognition failed. Check that FFmpeg is installed and retry."), 500
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)


@app.post("/api/speak")
def speak():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Send a JSON object with text to speak."), 400

    text = body.get("text")
    language = body.get("language", "en")
    voice = body.get("voice", "edge_male")
    if not isinstance(text, str) or not text.strip():
        return jsonify(error="There is no text to speak."), 400
    if len(text) > 4000:
        return jsonify(error="Speech text must be 4,000 characters or fewer."), 400
    if language not in ALLOWED_TTS_LANGUAGES:
        return jsonify(error="Choose a supported voice language."), 400
    if voice not in {"edge_male", "xtts", "gtts"}:
        return jsonify(error="Choose a supported assistant voice."), 400

    if voice == "edge_male":
        try:
            audio_stream = create_edge_tts_audio(text.strip(), language)
        except Exception:
            logging.exception("Microsoft Edge male voice generation failed")
            return jsonify(
                error="The online male voice is unavailable. Check your internet connection and retry."
            ), 502
        return send_file(
            audio_stream, mimetype="audio/mpeg", download_name="advik-male-voice.mp3"
        )

    if voice == "xtts":
        if os.environ.get("COQUI_TOS_AGREED") != "1":
            return (
                jsonify(
                    error=(
                        "Read and accept the Coqui Public Model License, then set "
                        "COQUI_TOS_AGREED=1 to enable the local male voice."
                    )
                ),
                503,
            )
        try:
            audio_stream = create_cloned_voice_audio(text.strip(), language)
        except FileNotFoundError as exc:
            logging.error("Local male voice reference is unavailable: %s", exc)
            return jsonify(error=str(exc)), 503
        except Exception:
            logging.exception("Local male XTTS voice generation failed")
            return jsonify(
                error="The local male voice is unavailable. Check XTTS setup and the server log."
            ), 502
        audio_stream.seek(0)
        return send_file(
            audio_stream, mimetype="audio/wav", download_name="advik-male-voice.wav"
        )

    try:
        audio_stream = io.BytesIO()
        gTTS(text=text.strip(), lang=language).write_to_fp(audio_stream)
        audio_stream.seek(0)
    except Exception:
        logging.exception("gTTS could not generate speech")
        return jsonify(error="Text-to-speech is unavailable. Check your internet connection."), 502

    return send_file(audio_stream, mimetype="audio/mpeg", download_name="aura-reply.mp3")


@app.errorhandler(413)
def request_too_large(error):
    logging.warning("Rejected oversized request: %s", error)
    return jsonify(error="Audio recordings must be smaller than 25 MB."), 413


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
