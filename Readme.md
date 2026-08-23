# Jarvis: Intelligent AI Voice Assistant

An extensible, high-performance Python voice assistant built with an object-oriented architecture. It features continuous real-time microphone listening, offline LLM intelligence via Ollama (Phi-3), automated desktop automation, dynamic multi-language text-to-speech, and live news fetching.

## Key Features

* **Continuous Voice Stream:** Real-time audio queue buffering with RMS energy thresholding to reject background noise.
* **Offline Local LLM Integration:** Powered by Ollama (`phi3`) for private, local conversational responses without internet dependency.
* **Multi-Language Speech Processing:** Dynamic language routing for English, Bengali, and Hindi TTS using `gTTS` and native Windows audio drivers.
* **System Automation & Control:** Direct system commands for PC power management (shutdown, restart, lock screen), window applications (Notepad, VS Code, Calculator), and file/folder creation.
* **Hardware Audio & Display Control:** Native API bindings (`pycaw` & `screen_brightness_control`) to adjust master volume levels and display brightness via natural voice commands.
* **Live News Fetching:** Parse top headlines dynamically using Google News RSS search feeds.

## Tech Stack

* **Core:** Python 3.10+
* **Audio & Speech:** `speech_recognition`, `sounddevice`, `gTTS`, `winsound`, `pycaw`
* **Local AI:** `ollama` (Phi-3)
* **System & Media:** `screen_brightness_control`, `webbrowser`, `subprocess`