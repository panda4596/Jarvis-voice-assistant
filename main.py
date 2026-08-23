import datetime
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Optional

from gtts import gTTS
import numpy as np
import ollama
import screen_brightness_control as sbc
import sounddevice as sd
import speech_recognition as sr
import winsound

from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

import musiclibrary

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)


@dataclass
class AssistantConfig:
    sample_rate: int = 16000
    wake_words: List[str] = ("hey jarvis", "jarvis", "জারভিস", "जार्विस", "service")
    stop_words: List[str] = ("stop", "abort", "terminate", "thamo", "them", "থামো", "رکو")
    default_news_lang: str = "en"
    ollama_model: str = "phi3"


class VoiceAssistant:
    def __init__(self, config: AssistantConfig = AssistantConfig()):
        self.config = config
        self.audio_queue = queue.Queue()
        self.mic_stream: Optional[sd.InputStream] = None
        self.recognizer = sr.Recognizer()

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: dict, status: sd.CallbackFlags) -> None:
        """Continuously feeds incoming audio chunks into the thread-safe queue."""
        if status:
            logging.warning(f"Audio Stream Status: {status}")
        self.audio_queue.put(indata.copy())

    def start_microphone_stream(self) -> None:
        """Initializes and starts the continuous input audio stream."""
        try:
            self.mic_stream = sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=1,
                dtype="int16",
                callback=self._audio_callback
            )
            self.mic_stream.start()
            logging.info("Microphone stream successfully initialized and listening.")
        except Exception as err:
            logging.error(f"Failed to initialize microphone stream: {err}")

    def stop_microphone_stream(self) -> None:
        """Gracefully stops and closes the active microphone stream."""
        if self.mic_stream and self.mic_stream.active:
            self.mic_stream.stop()
            self.mic_stream.close()
            logging.info("Microphone stream stopped.")

    def clear_audio_buffer(self) -> None:
        """Clears stale audio data from the input queue."""
        with self.audio_queue.mutex:
            self.audio_queue.queue.clear()

    def listen(self, duration: float = 3.5, energy_threshold: int = 200, clear_buffer: bool = False) -> str:
        """
        Reads buffered audio frames from the queue, validates energy levels,
        and transcribes speech using Google Speech Recognition.
        """
        if clear_buffer:
            self.clear_audio_buffer()

        frames_needed = int(self.config.sample_rate * duration)
        recorded_frames = []
        total_samples = 0

        while total_samples < frames_needed:
            try:
                data = self.audio_queue.get(timeout=1.0)
                recorded_frames.append(data)
                total_samples += len(data)
            except queue.Empty:
                continue

        if not recorded_frames:
            return ""

        audio_np = np.concatenate(recorded_frames, axis=0)
        
        # Calculate RMS energy to filter ambient silence
        rms = np.sqrt(np.mean(audio_np.astype(np.float32) ** 2))
        if rms < energy_threshold:
            return ""

        audio_data = sr.AudioData(audio_np.tobytes(), self.config.sample_rate, 2)

        # Attempt speech recognition across supported regional languages
        for lang in ["en-US", "bn-IN", "hi-IN"]:
            try:
                transcript = self.recognizer.recognize_google(audio_data, language=lang)
                if transcript:
                    return transcript.lower().strip()
            except sr.UnknownValueError:
                continue
            except sr.RequestError as req_err:
                logging.error(f"Speech recognition service error ({lang}): {req_err}")
                break

        return ""

    def speak(self, text: str) -> None:
        """Synthesizes text to speech using gTTS and plays it via Windows Multimedia API."""
        logging.info(f"Jarvis: {text}")
        try:
            # Language detection based on character encodings
            if any("\u0980" <= char <= "\u09ff" for char in text):
                lang = "bn"
            elif any("\u0900" <= char <= "\u097f" for char in text):
                lang = "hi"
            else:
                lang = "en"

            tts = gTTS(text=text, lang=lang, slow=False)
            tts.save("voice.mp3")

            # Convert MP3 to WAV format for native playback via winsound
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "voice.mp3", "voice.wav"],
                check=True
            )

            winsound.PlaySound("voice.wav", winsound.SND_FILENAME)
            self.clear_audio_buffer()

        except Exception as err:
            logging.error(f"Text-to-speech execution error: {err}")

    def fetch_news(self, query: str = "", lang: str = "en") -> List[str]:
        """Fetches top news headlines from Google News RSS feed."""
        try:
            stopwords = [
                "news", "headlines", "today's", "todays", "today", "khobor", 
                "খবর", "আজকের", "নিউজ", "সংবাদ", "समाचार", "خبر", "tell me", 
                "give me", "show", "bolo", "sanao", "shunao", "latest", "of", 
                "about", "for", "the"
            ]
            
            topic = query.lower()
            for word in stopwords:
                topic = topic.replace(word, "").strip()

            encoded_topic = urllib.parse.quote(topic) if topic else ""

            if encoded_topic:
                url = f"https://news.google.com/rss/search?q={encoded_topic}&hl={lang}&gl=IN&ceid=IN:{lang}"
            else:
                url = f"https://news.google.com/rss?hl={lang}&gl=IN&ceid=IN:{lang}"

            request = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            )
            
            with urllib.request.urlopen(request) as response:
                xml_data = response.read()

            root = ET.fromstring(xml_data)
            headlines = []

            for item in root.findall("./channel/item")[:5]:
                title = item.find("title").text
                clean_title = title.replace("|", ",").replace(" - ", ", source ")
                headlines.append(clean_title)

            return headlines
        except Exception as err:
            logging.error(f"Failed to fetch news feed: {err}")
            return []

    def ask_llm(self, prompt: str) -> str:
        """Generates an offline conversational response using Ollama."""
        try:
            if any("\u0980" <= char <= "\u09ff" for char in prompt):
                lang_instruction = "Reply strictly in Bengali language using standard Bengali script."
            elif any("\u0900" <= char <= "\u097f" for char in prompt):
                lang_instruction = "Reply strictly in Hindi language using Devanagari script."
            else:
                lang_instruction = "Reply strictly in English."

            system_prompt = (
                f"You are Jarvis, a concise desktop assistant. Keep responses brief. {lang_instruction}"
            )
            
            response = ollama.chat(
                model=self.config.ollama_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
            )
            return response["message"]["content"]
        except Exception as err:
            logging.error(f"Ollama inference error: {err}")
            return "I am currently unable to process your request offline."

    def adjust_volume(self, query: str) -> None:
        """Adjusts master audio device parameters based on natural language instructions."""
        try:
            numbers = re.findall(r"\d+", query)
            target_scalar = int(numbers[0]) / 100.0 if numbers and 0 <= int(numbers[0]) <= 100 else None

            speakers = AudioUtilities.GetSpeakers()
            interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = interface.QueryInterface(IAudioEndpointVolume)

            if "mute" in query and "unmute" not in query:
                volume.SetMute(1, None)
                self.speak("Muting system audio.")
            elif "unmute" in query:
                volume.SetMute(0, None)
                self.speak("Unmuting system audio.")
            else:
                current_vol = volume.GetMasterVolumeLevelScalar()
                if target_scalar is not None:
                    volume.SetMasterVolumeLevelScalar(target_scalar, None)
                    self.speak(f"Volume set to {int(target_scalar * 100)} percent.")
                elif any(w in query for w in ["increase", "up", "badhao"]):
                    delta = (int(numbers[0]) / 100.0) if numbers else 0.10
                    volume.SetMasterVolumeLevelScalar(min(1.0, current_vol + delta), None)
                    self.speak("Increasing volume.")
                elif any(w in query for w in ["decrease", "down", "kam"]):
                    delta = (int(numbers[0]) / 100.0) if numbers else 0.10
                    volume.SetMasterVolumeLevelScalar(max(0.0, current_vol - delta), None)
                    self.speak("Decreasing volume.")
        except Exception as err:
            logging.error(f"Volume control failed: {err}")
            self.speak("Unable to adjust volume controls.")

    def adjust_brightness(self, query: str) -> None:
        """Sets display brightness according to text directives."""
        numbers = re.findall(r"\d+", query)
        try:
            current_bright = sbc.get_brightness(display=0)[0]
            if numbers:
                val = int(numbers[0])
                if any(w in query for w in ["increase", "up", "badhao"]):
                    new_bright = min(100, current_bright + val)
                elif any(w in query for w in ["decrease", "down", "kam"]):
                    new_bright = max(0, current_bright - val)
                else:
                    new_bright = max(0, min(100, val))
                
                sbc.set_brightness(new_bright)
                self.speak(f"Brightness set to {new_bright} percent.")
            else:
                sbc.set_brightness(50)
                self.speak("Brightness set to default 50 percent.")
        except Exception as err:
            logging.error(f"Brightness control failed: {err}")
            self.speak("Unable to set screen brightness.")

    def create_desktop_item(self, query: str) -> None:
        """Creates a file or folder on the primary user Desktop."""
        try:
            desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
            is_folder = any(w in query for w in ["folder", "ফোল্ডার", "फोल्डर"])
            item_name = "New_Folder" if is_folder else "New_File.txt"

            for keyword in ["named", "naam", "name", "নাম"]:
                if keyword in query:
                    parts = query.split(keyword)
                    if len(parts) > 1:
                        parsed_name = parts[1].strip().split()[0]
                        if parsed_name:
                            item_name = parsed_name if is_folder else (
                                parsed_name if parsed_name.endswith(".txt") else f"{parsed_name}.txt"
                            )
                            break

            target_path = os.path.join(desktop_path, item_name)
            os.makedirs(desktop_path, exist_ok=True)

            if is_folder:
                os.makedirs(target_path, exist_ok=True)
                self.speak(f"Created folder {item_name} on your Desktop.")
            else:
                with open(target_path, "w", encoding="utf-8") as file:
                    file.write("")
                self.speak(f"Created file {item_name} on your Desktop.")

        except Exception as err:
            logging.error(f"File creation error: {err}")
            self.speak("Failed to create requested item.")

    def handle_command(self, query: str) -> bool:
        """Processes transcribed user commands. Returns False to terminate execution loop."""
        if not query:
            return True

        logging.info(f"Command Received: {query}")

        # Stop / Abort active playback
        if any(word in query for word in self.config.stop_words):
            winsound.PlaySound(None, winsound.SND_PURGE)
            self.speak("Operation aborted.")
            return True

        # System Termination
        if "shutdown jarvis" in query or "exit jarvis" in query:
            self.speak("Shutting down system. Goodbye.")
            return False

        # News Extraction
        elif any(w in query for w in ["news", "headlines", "khobor", "খবর", "সংবাদ", "समाचार"]):
            is_bengali = any("\u0980" <= c <= "\u09ff" for c in query)
            is_hindi = any("\u0900" <= c <= "\u097f" for c in query)

            lang = "bn" if is_bengali else ("hi" if is_hindi else "en")
            self.speak("Fetching top news headlines.")

            headlines = self.fetch_news(query=query, lang=lang)
            if headlines:
                for idx, line in enumerate(headlines, start=1):
                    self.speak(f"Headline {idx}: {line}")
            else:
                self.speak("Unable to retrieve news at this time.")

        # System Lock & Power Management
        elif any(w in query for w in ["lock screen", "lock pc", "লক করো"]):
            self.speak("Locking workstation.")
            os.system("rundll32.exe user32.dll,LockWorkStation")

        elif any(w in query for w in ["shutdown pc", "turn off pc"]):
            self.speak("Shutting down local computer.")
            os.system("shutdown /s /t 1")

        elif any(w in query for w in ["restart pc", "reboot pc"]):
            self.speak("Restarting system.")
            os.system("shutdown /r /t 1")

        # Hardware Volume & Brightness Controls
        elif any(w in query for w in ["volume", "mute", "unmute", "sound", "শব্দ"]):
            self.adjust_volume(query)

        elif any(w in query for w in ["brightness", "উজ্জ্বলতা", "ब्राइटनेस"]):
            self.adjust_brightness(query)

        # File Operations
        elif any(w in query for w in ["create", "banao", "তৈরি"]) and any(w in query for w in ["file", "folder"]):
            self.create_desktop_item(query)

        # Web & Application Launchers
        elif "open google" in query:
            webbrowser.open("https://google.com")
            self.speak("Opening Google.")

        elif "open youtube" in query:
            webbrowser.open("https://youtube.com")
            self.speak("Opening YouTube.")

        elif "open github" in query:
            webbrowser.open("https://github.com")
            self.speak("Opening GitHub.")

        elif "play" in query or "gan bajao" in query:
            song_query = re.sub(r"play|chalao|গান বাজাও", "", query).strip().lower()
            match_found = False
            for track_title, link in musiclibrary.music.items():
                if track_title.lower() in song_query:
                    webbrowser.open(link)
                    self.speak(f"Playing {track_title}.")
                    match_found = True
                    break
            if not match_found:
                self.speak("Track could not be found in library.")

        elif "open notepad" in query:
            os.system("start notepad")
            self.speak("Opening Notepad.")

        elif "open calculator" in query:
            os.system("start calc")
            self.speak("Opening Calculator.")

        elif "open code" in query or "open vs code" in query:
            os.system("code")
            self.speak("Opening Visual Studio Code.")

        # Utilities
        elif "time" in query or "সময়" in query:
            now = datetime.datetime.now().strftime("%I:%M %p")
            self.speak(f"The current time is {now}.")

        # Offline AI Model Fallback
        else:
            response = self.ask_llm(query)
            self.speak(response)

        return True

    def run(self) -> None:
        """Main operational execution loop."""
        self.start_microphone_stream()
        self.speak("Jarvis system fully initialized and operational.")

        try:
            while True:
                logging.info("Listening for wake word...")
                wake_query = self.listen(duration=3.0, energy_threshold=200)

                if any(word in wake_query for word in self.config.wake_words):
                    self.speak("Ready")

                    command_query = self.listen(duration=5.0, energy_threshold=180, clear_buffer=True)
                    should_continue = self.handle_command(command_query)

                    if not should_continue:
                        break

        finally:
            self.stop_microphone_stream()


if __name__ == "__main__":
    assistant = VoiceAssistant()
    assistant.run()