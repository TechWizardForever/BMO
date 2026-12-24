# Third-party notices

BMO's own code is licensed under the GNU General Public License, version 3 (`LICENSE`). BMO is a free,
non-commercial fan project; it is not affiliated with or endorsed by the owners of Adventure Time. BMO's
name and look belong to them.

## Brains, voice and speech (downloaded or bundled)

| Part | Where it comes from | Licence |
|---|---|---|
| Main, Engineering, Coding brains (Qwen3 30B-A3B, Qwen3-Coder 30B-A3B) | Alibaba Qwen, via Ollama | Apache-2.0 |
| Emergency brain (Qwen3 4B) | Alibaba Qwen, via Ollama | Apache-2.0 |
| Heavy Coding brain (Qwen3.6 35B-A3B, bartowski's Q4_K_M build; on PCs with 27 GiB of memory or more) | Alibaba Qwen, via Hugging Face (`bartowski/Qwen_Qwen3.6-35B-A3B-GGUF`) | Apache-2.0 |
| Vision brain (Gemma 4 26B-A4B, Google's 4-bit build) | Google, via Hugging Face (`google/gemma-4-26B-A4B-it-qat-q4_0-gguf`) | Apache-2.0 |
| BMO's engine (ik_llama.cpp, built on each PC) | ikawrakow/ik_llama.cpp on GitHub | MIT |
| Ollama 0.40.5 | ollama/ollama on GitHub | MIT |
| Whisper base.en / tiny.en / small.en (faster-whisper conversions; small.en for memos) | OpenAI; Systran | MIT |
| Silero VAD (shipped inside faster-whisper) | Silero | MIT |
| Piper 1.8 (`piper-tts`) | OHF-Voice/piper1-gpl | GPL-3.0; source: https://github.com/OHF-Voice/piper1-gpl |
| BMO's Piper voice (`en_US-bemo-best-v3`, release voice-1) | fan-made by BMO's maker for this non-commercial project | see the note above about the character |
| openWakeWord and its feature models | dscripka/openWakeWord | Apache-2.0 |
| BMO's "Hey BMO" detector (`assets/wakeword/hey_bmo.onnx`) | trained for this project with openWakeWord from synthetic voices; the training data includes ACAV100M features | CC BY-NC-SA 4.0 (non-commercial, credit, same licence for changes) |

## Lettering

| Part | Where it comes from | Licence |
|---|---|---|
| Silkscreen pixel font (`assets/fonts/Silkscreen-Regular.ttf`, `assets/fonts/Silkscreen-Bold.ttf`), on BMO's screens | The Silkscreen Project Authors, via Google Fonts | SIL Open Font License 1.1 (`assets/fonts/Silkscreen-OFL.txt`) |
| Jersey 10 pixel font (`assets/fonts/Jersey10-Regular.ttf`), in the frame editor | The Soft Type Project Authors (Sarah Cadigan-Fried), via Google Fonts | SIL Open Font License 1.1 (`assets/fonts/Jersey10-OFL.txt`) |

## Weather, sky and radio information (fetched when asked, or while alerts are on)

| What | Where it comes from | Terms | What it's told |
|---|---|---|---|
| Forecasts and looking up towns | Open-Meteo | CC BY 4.0 | Your saved town's coordinates, rounded to about a kilometer, or the name of a town you ask about |
| Severe weather alerts | US National Weather Service | Public domain | The same rounded coordinates |
| Rain radar | US National Weather Service, through the Iowa Environmental Mesonet | Public domain | Which map squares to send, each about 150 miles wide |
| Map under the radar | OpenStreetMap contributors | ODbL; credited on the radar screen | The same map squares |
| Space station orbit | CelesTrak | Free to use | Nothing about you |
| Solar storm forecast | NOAA Space Weather Prediction Center | Public domain | Nothing about you |
| Radio stations | Radio Browser (radio-browser.info), a free and open station directory | Free to use | The style or station name you ask for; the stream then comes from the station itself |

The moon, planets, space station passes, eclipses and meteor showers are worked out on your own computer.

## Python packages (exact versions from installer/requirements.lock, for coding jobs installer/coding-packages.lock, and on Windows installer/windows.lock)

| Package | Version | Licence (from the package's metadata) |
|---|---|---|
| aiohappyeyeballs | 2.7.1 | Python Software Foundation License |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT |
| aiosignal | 1.4.0 | Apache Software License |
| ajsonrpc | 1.2.0 | MIT License |
| altgraph | 0.17.5 | MIT License |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.15.1 | MIT |
| ast_serialize | 0.13.1 | MIT |
| attrs | 26.1.0 | MIT |
| av | 19.0.2 | BSD-3-Clause |
| beautifulsoup4 | 4.15.0 | MIT License |
| black | 26.12.0 | MIT |
| blinker | 1.9.0 | MIT License |
| bottle | 0.13.5 | MIT License |
| cadquery-ocp | 7.7.2 | Apache Software License |
| cadquery | 2.4.0 | Apache Software License |
| casadi | 3.6.7 | GNU Lesser General Public License v3 or later (LGPLv3+) |
| certifi | 2026.7.22 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| cloudpickle | 3.1.2 | BSD License |
| colorama | 0.4.6 | BSD License |
| contourpy | 1.3.3 | BSD License |
| coverage | 7.18.0 | Apache-2.0 |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| ctranslate2 | 4.8.3 | MIT |
| cycler | 0.12.1 | BSD License |
| ephem | 4.2.1 | MIT License |
| et_xmlfile | 2.0.0 | MIT License |
| ezdxf | 1.3.4 | MIT License |
| fastapi | 0.168.1 | MIT |
| faster-whisper | 1.2.1 | MIT License |
| filelock | 4.2.0 | MIT |
| Flask | 3.1.3 | BSD-3-Clause |
| flatbuffers | 25.12.19 | Apache Software License |
| fonttools | 4.67.0 | MIT |
| frozenlist | 1.8.0 | Apache-2.0 |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.7.0 | Apache-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.28.1 | BSD License |
| huggingface_hub | 1.33.0 | Apache Software License |
| idna | 3.20 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| itsdangerous | 2.2.0 | BSD License |
| Jinja2 | 3.1.6 | BSD License |
| joblib | 1.6.0 | BSD-3-Clause |
| jsonschema-specifications | 2025.9.1 | MIT |
| jsonschema | 4.26.0 | MIT |
| kiwisolver | 1.5.1 | BSD License |
| librt | 0.17.0 | MIT |
| loguru | 0.7.3 | MIT License |
| lxml | 6.2.1 | BSD-3-Clause |
| MarkupSafe | 3.0.3 | BSD-3-Clause |
| marshmallow | 4.4.0 | MIT |
| matplotlib | 3.11.2 | Python Software Foundation License |
| mpmath | 1.3.0 | BSD License |
| multidict | 7.3.0 | Apache-2.0 |
| multimethod | 1.9.1 | Apache Software License |
| mypy | 2.4.1 | MIT |
| mypy_extensions | 1.2.0 | MIT |
| narwhals | 2.27.1 | MIT |
| nlopt | 2.7.1 | MIT License |
| nptyping | 2.0.1 | MIT License |
| numpy | 1.26.4 | BSD License |
| ollama | 0.6.3 | MIT |
| onnxruntime | 1.31.0 | MIT License |
| openpyxl | 3.1.5 | MIT License |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| openwakeword | 0.6.0 | Apache Software License |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pandas | 2.3.3 | BSD License |
| path | 17.0.0 | MIT License |
| pathspec | 1.1.1 | Mozilla Public License 2.0 (MPL 2.0) |
| pathvalidate | 3.3.1 | MIT License |
| pefile | 2024.8.26 | MIT |
| pillow | 11.3.0 | MIT-CMU |
| pip | 26.2.1 | MIT |
| piper-tts | 1.8.0 | GPL-3.0-or-later |
| platformdirs | 4.13.3 | MIT |
| platformio | 6.2.0 | Apache Software License |
| pluggy | 1.7.0 | MIT License |
| propcache | 0.5.4 | Apache-2.0 |
| protobuf | 7.36.2 | 3-Clause BSD License |
| psutil | 7.2.2 | BSD-3-Clause |
| PyAudio | 0.2.14 | MIT License |
| pycparser | 3.11 | BSD-3-Clause |
| pydantic | 2.14.1 | MIT |
| pydantic_core | 2.50.1 | MIT |
| pyelftools | 0.33 | Public Domain |
| pygame | 2.6.1 | GNU Library or Lesser General Public License (LGPL) |
| Pygments | 2.21.0 | BSD-2-Clause |
| pyinstaller-hooks-contrib | 2026.11 | Apache Software License, GNU General Public License v2 (GPLv2) |
| pyinstaller | 6.22.3 | GNU General Public License v2 (GPLv2) |
| pyparsing | 3.3.3 | MIT |
| pypdf | 6.21.0 | BSD-3-Clause |
| pyserial | 3.5 | BSD License |
| PySide6 | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Addons | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Essentials | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Pdf | 6.12.1.140 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_WebEngine | 6.12.1.140 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| pytesseract | 0.3.13 | Apache Software License |
| pytest-asyncio | 1.5.0 | Apache-2.0 |
| pytest | 9.2.0 | MIT |
| python-dateutil | 2.9.0.post0 | BSD License, Apache Software License |
| pytokens | 0.4.1 | MIT License |
| pytz | 2026.6 | MIT License |
| PyVISA-py | 0.8.1 | MIT License |
| PyVISA | 1.16.2 | MIT License |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| PyYAML | 6.0.3 | MIT License |
| referencing | 0.37.0 | MIT |
| requests | 2.34.2 | Apache Software License |
| rpds-py | 2026.9.1 | MIT |
| ruff | 0.17.7 | MIT |
| scikit-learn | 1.9.1 | BSD-3-Clause |
| scipy | 1.17.1 | BSD License |
| semantic-version | 2.10.0 | BSD License |
| setuptools | 84.0.0 | MIT |
| shiboken6 | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| six | 1.17.0 | MIT License |
| soundfile | 0.14.0 | BSD License |
| soupsieve | 3.0.3 | MIT |
| SpeechRecognition | 3.17.0 | BSD-3-Clause |
| SQLAlchemy | 2.1.10 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| sympy | 1.13.1 | BSD License |
| tabulate | 0.10.0 | MIT |
| threadpoolctl | 3.7.0 | BSD-3-Clause |
| tokenizers | 0.22.2 | Apache Software License |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| trimesh | 4.12.2 | MIT License |
| trustme | 1.2.1 | Apache Software License, MIT License |
| typing-inspection | 0.4.4 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| typish | 1.9.3 | MIT License |
| tzdata | 2026.6 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.57.0 | BSD-3-Clause |
| websocket-client | 1.9.2 | Apache-2.0 |
| websockets | 17.4 | BSD-3-Clause |
| Werkzeug | 3.1.9 | BSD-3-Clause |
| win32-setctime | 1.2.1 | MIT |
| wsproto | 1.3.2 | MIT |
| yarl | 1.25.1 | Apache-2.0 |
