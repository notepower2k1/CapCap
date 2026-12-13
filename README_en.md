# <img src="assets/capcap.png" style="width: 5%; height: auto;"> CapCap

[English](README_en.md) | [Tiếng Việt](README.md)

| 🖥️ Landscape Layout (16:9) | 📱 Portrait Layout (9:16) |
| :---: | :---: |
| ![CapCap Landscape 16:9](assets/preview_1.png) | ![CapCap Portrait 9:16](assets/preview_2.png) |

<p align="center">
  <a href="https://github.com/notepower2k1/CapCap/releases"><img src="https://img.shields.io/github/v/release/notepower2k1/CapCap?style=flat-square&color=blue" alt="Latest Release"></a>
  <a href="https://github.com/notepower2k1/CapCap/releases"><img src="https://img.shields.io/github/downloads/notepower2k1/CapCap/total?style=flat-square&logo=github&color=2ea44f" alt="Downloads"></a>
  <a href="https://github.com/notepower2k1/CapCap/stargazers"><img src="https://img.shields.io/github/stars/notepower2k1/CapCap?style=flat-square&color=gold" alt="Stars"></a>
  <a href="https://github.com/notepower2k1/CapCap/issues"><img src="https://img.shields.io/github/issues/notepower2k1/CapCap?style=flat-square&color=orange" alt="Open Issues"></a>
  <a href="https://github.com/notepower2k1/CapCap/issues?q=is%3Aissue+is%3Aclosed"><img src="https://img.shields.io/github/issues-closed/notepower2k1/CapCap?style=flat-square&color=purple" alt="Closed Issues"></a>
  <a href="https://github.com/notepower2k1/CapCap/blob/main/LICENSE"><img src="https://img.shields.io/github/license/notepower2k1/CapCap?style=flat-square" alt="License"></a>
</p>

![CapCap demo](assets/demo_gif.gif)

### [🎬 Video tutorials](https://www.tiktok.com/@nguyenthach617)

**CapCap** is an all-in-one Windows desktop application for video localization and editing. It automates speech recognition, AI translation, voice-over generation, timed visual layer editing, and final video rendering.

---

## New in 9.4.0

* Compare OCR with speech transcription, detect subtitle regions, and work with multiple text regions.
* Check names, find and replace across episodes, and share pronunciation dictionaries within a series.
* Smoother timelines, three RapidOCR quality levels, and improved Vietnamese numeric readings in Piper.
* Interactive in-app guides, Supporter keys, and a notification bell.
* [Read the full release notes](docs/releases/9.4.0.md).

---

## ✨ Highlights

* **[Video Layout](docs/video-layout.md):** Hook + subtitles, title + part, cinematic frames; solid/image/blur backgrounds, rounded corners and shadows saved with the project.

* 🔄 **Guided 5-Step Pipeline:** Prepare → Transcribe (STT / OCR) → Translate → Voice-over (TTS) → Export.
* 🗂️ **Quality / Performance:** Choose the full editor or a still-frame editor for long videos. Performance processes a sequential queue with independent settings per video, manual rendering, and optional automatic export after processing.
* 📱 **Adaptive Workspace (16:9 & 9:16):** Automatically switches layout between landscape videos (YouTube/Cinema) and portrait videos (TikTok, Shorts, Reels).
* 🧠 **Context-Aware AI Translation & Pronoun Consistency:** Integrates Gemini 2.5, GPT-4o, DeepSeek, Ollama (offline), and Google/Bing Web Translate. Automatically infers character relationships and supports interactive natural-language feedback.
* 🎙️ **Multi-Voice TTS & BGM Separation:** Supports ElevenLabs TTS (studio-grade quality), Piper (offline), Edge TTS, CapCut TTS, and VieNeu TTS (voice cloning). Separates speech from background music (BGM) to preserve original soundtracks.
* 🎬 **Multi-Track Timeline Editor:** Visual subtitle editing, Logo, Blur, Mask, and Text overlays. Supports instant in-place voice regeneration for edited subtitle lines.
* 🧠 **[Series Memory](docs/series-memory.md):** Reuse character profiles, addressing rules and terminology across episodes, with voice-based character suggestions for manual review.
* ⚡ **High-Speed Hardware Rendering:** Automatically selects an available NVIDIA NVENC, Intel Quick Sync, AMD AMF or CPU encoder. Supports standalone audio track export (Voice, BGM, Mix) and export to **CapCut Draft** projects.

---

## 📚 Documentation

* 📖 [How to Use](docs/how-to-use.md)
* 🗂️ [Quality, Performance and the video queue (Vietnamese)](docs/performance-mode.md)
* 💻 [Requirements and Resources](docs/requirements.md)
* ⚙️ [Technical Stack](docs/technical-stack.md)
* 📁 [Project Structure](docs/project-structure.md)
* 📋 [Release Notes](release.md)
* 🎙️ [CapCut Web / PC for STT and TTS (Vietnamese)](docs/capcut-web-pc.md)
* 💬 [Subtitle display modes and bilingual subtitles (Vietnamese)](docs/subtitle-presentation.md)
* 🧠 [Series memory and character suggestions (Vietnamese)](docs/series-memory.md)
* 🔄 [Translation recovery](docs/translation-recovery.md) and [TTS recovery](docs/tts-recovery.md) (Vietnamese)

---

### 💡 MPV Preview Player Troubleshooting

**Quality** uses **libmpv** for smooth, frame-accurate preview. **Performance** uses a still frame without initializing the MPV player:
* **Visual C++ Requirement:** `libmpv-2.dll` requires **Microsoft Visual C++ 2015–2022 Redistributable (x64)** (version >= 14.20).
* **If MPV fails to start:** Run the bundled installer at `installer\vc_redist.x64.exe` or download directly from [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe).

---

## ❤️ Support CapCap

If CapCap is useful to you, consider supporting its continued development:

### 🇻🇳 Domestic Donations (Vietnam)
<img src="assets/qr.png" style="width: 20%; height: auto;">

### 🌍 International Donations
[![Buy Me a Coffee](assets/buymeacoffee.png)](https://buymeacoffee.com/hcaht)

## 📈 Star History

[![Star History Chart](https://api.star-history.com/svg?repos=notepower2k1/CapCap&type=Date)](https://star-history.com/#notepower2k1/CapCap&Date)

---

## 📄 License

CapCap is licensed under the **Apache License 2.0**. See [LICENSE](LICENSE) for details.
