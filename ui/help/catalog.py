"""Pure-Python bilingual (English & Vietnamese) help catalog for CapCap.

This module intentionally has zero Qt dependencies so it can be imported,
searched, and validated in headless tests and non-GUI scripts.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LocalizedCopy:
    title: str
    location: str
    role: str
    when_to_use: str
    steps: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class HelpEntry:
    id: str
    category: str
    scope: str
    en: LocalizedCopy
    vi: LocalizedCopy
    parent_id: str = ""
    related_ids: tuple[str, ...] = ()
    locate_ids: tuple[str, ...] = ()
    keywords_en: tuple[str, ...] = ()
    keywords_vi: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuickStartStep:
    id: str
    index: int
    en_title: str
    vi_title: str
    en_summary: str
    vi_summary: str
    en_bullets: tuple[str, ...]
    vi_bullets: tuple[str, ...]
    locate_ids: tuple[str, ...]
    related_ids: tuple[str, ...]


@dataclass(frozen=True)
class LocalizedScenario:
    title: str
    symptom: str
    solutions: tuple[str, ...]
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class HelpScenario:
    id: str
    category: str
    en: LocalizedScenario
    vi: LocalizedScenario
    locate_ids: tuple[str, ...] = ()
    related_scenario_ids: tuple[str, ...] = ()
    keywords_en: tuple[str, ...] = ()
    keywords_vi: tuple[str, ...] = ()


CATEGORY_ORDER: tuple[str, ...] = ("launcher", "editor", "popups")
VALID_CATEGORIES: frozenset[str] = frozenset(CATEGORY_ORDER)
VALID_SCOPES: frozenset[str] = frozenset(
    {"window", "dialog", "tab", "panel", "button", "control"}
)

_CATEGORY_LABELS: dict[str, tuple[str, str]] = {
    "launcher": ("Launcher", "Màn hình khởi động"),
    "editor": ("Editor", "Trình biên tập"),
    "popups": ("Popups & Dialogs", "Hộp thoại & Popup"),
}

SCENARIO_CATEGORY_ORDER: tuple[str, ...] = (
    "voice_audio",
    "transcript_translation",
    "visuals_layout",
    "workflow_support",
)
VALID_SCENARIO_CATEGORIES: frozenset[str] = frozenset(SCENARIO_CATEGORY_ORDER)

_SCENARIO_CATEGORY_LABELS: dict[str, tuple[str, str]] = {
    "voice_audio": ("Voice & Audio", "Giọng đọc & Âm thanh"),
    "transcript_translation": ("Transcript & Translation", "Chép lời & Dịch thuật"),
    "visuals_layout": ("Visuals, Filter & Timeline", "Hình ảnh, Filter & Timeline"),
    "workflow_support": (
        "Queue, Export, Updates & Support",
        "Hàng đợi, Xuất, Cập nhật & Lỗi",
    ),
}


QUICK_START_STEPS: tuple[QuickStartStep, ...] = (
    QuickStartStep(
        id="quickstart.prepare",
        index=1,
        en_title="Prepare & Mode",
        vi_title="Chuẩn bị & Chọn chế độ",
        en_summary=(
            "Check or download required models once in Manage Resources, choose Quality or "
            "Performance mode along with CPU/GPU, then open or add a video."
        ),
        vi_summary=(
            "Kiểm tra hoặc tải model cần dùng một lần trong Quản lý tài nguyên, chọn chế độ "
            "Quality hoặc Performance cùng CPU/GPU, rồi mở hoặc thêm video."
        ),
        en_bullets=(
            "Open Manage Resources to download Whisper, SenseVoice, Piper, OmniVoice, or the GPU Acceleration Pack (CUDA) once.",
            "Select Quality (full timeline & playback editor) or Performance (lightweight video queue) and choose GPU (NVIDIA CUDA) or CPU.",
            "Click + New Project (Quality) or Add videos / Add folder (Performance), or pick a Recent Project card.",
        ),
        vi_bullets=(
            "Mở Quản lý tài nguyên để tải một lần Whisper, SenseVoice, Piper, OmniVoice hoặc gói tăng tốc GPU (CUDA).",
            "Chọn Quality (biên tập đầy đủ với timeline và phát video) hoặc Performance (hàng đợi nhiều video gọn nhẹ) và chọn GPU hoặc CPU.",
            "Bấm + Dự án mới (Quality), Thêm video / Thêm thư mục (Performance), hoặc mở từ danh sách Dự án gần đây.",
        ),
        locate_ids=("launcher.work_mode", "launcher.resources", "launcher.new_project"),
        related_ids=(
            "launcher.work_mode",
            "launcher.resources",
            "launcher.new_project",
            "launcher.device_mode",
        ),
    ),
    QuickStartStep(
        id="quickstart.settings",
        index=2,
        en_title="App Settings",
        vi_title="Cài đặt ứng dụng",
        en_summary=(
            "Open More → Settings to configure transcription source and model, AI translation "
            "provider, and optional voice services before running the pipeline."
        ),
        vi_summary=(
            "Mở Thêm → Cài đặt để chọn nguồn tạo phụ đề, dịch vụ dịch thuật và các dịch vụ "
            "giọng nói tùy chọn trước khi chạy quy trình."
        ),
        en_bullets=(
            "In Transcription, choose Audio (Faster-Whisper or SenseVoice) or Video OCR (RapidOCR or Windows Media OCR) and cleanup filters.",
            "In AI Translation, choose Local AI (offline), Google/Bing (keyless web), Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama (local), or Direct Browser AI; optionally pick a separate AI for analysis & advanced tasks provider.",
            "Optionally configure ElevenLabs API key/model or switch CapCut STT/TTS between CapCut Web and local CapCut PC.",
        ),
        vi_bullets=(
            "Ở tab Nhận dạng & Phụ đề, chọn nguồn Âm thanh (Faster-Whisper / SenseVoice) hoặc Video OCR (RapidOCR / Windows Media OCR) và bộ lọc làm sạch.",
            "Ở tab Dịch bằng AI, chọn Local AI (dịch offline), Google/Bing (miễn phí không cần key), Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama (local) hoặc Trình duyệt AI trực tiếp; có thể chọn riêng nhà cung cấp AI cho phân tích & tác vụ nâng cao.",
            "Tùy chọn nhập API key ElevenLabs hoặc chọn kết nối CapCut Web / CapCut PC cho STT và TTS.",
        ),
        locate_ids=("editor.more_menu", "settings.dialog"),
        related_ids=("settings.dialog", "editor.more_menu", "translation_prompt.dialog"),
    ),
    QuickStartStep(
        id="quickstart.language_voice",
        index=3,
        en_title="Language & Voice",
        vi_title="Ngôn ngữ & Giọng đọc",
        en_summary=(
            "Set source/target languages and subtitle display mode in Language, then pick a "
            "TTS engine and voice in Voice if you want dubbed audio."
        ),
        vi_summary=(
            "Chọn ngôn ngữ gốc, ngôn ngữ đích và chế độ hiển thị phụ đề ở tab Ngôn ngữ, sau đó "
            "chọn bộ máy và giọng đọc ở tab Giọng đọc nếu muốn lồng tiếng."
        ),
        en_bullets=(
            "In Language, pick Original language and Translate to, then select Subtitled, Bilingual (main + secondary), or No subtitles.",
            "In Context, optionally enable Speaker detection or Context & addressing analysis, or link a Series memory.",
            "In Voice, choose Piper, VieNeu, OmniVoice, CapCut, or ElevenLabs, preview a voice sample, and choose a timing sync mode (skip if subtitles-only).",
        ),
        vi_bullets=(
            "Trong tab Ngôn ngữ, chọn Ngôn ngữ gốc, Dịch sang và chế độ Có phụ đề, Song ngữ hoặc Không phụ đề.",
            "Trong tab Ngữ cảnh, có thể bật Nhận diện người nói, Phân tích ngữ cảnh & xưng hô hoặc gắn Bộ nhớ series.",
            "Trong tab Giọng đọc, chọn Piper, VieNeu, OmniVoice, CapCut hoặc ElevenLabs, nghe thử giọng và chọn đồng bộ thời gian (bỏ qua nếu chỉ làm phụ đề).",
        ),
        locate_ids=("editor.tab_language", "editor.tab_voice"),
        related_ids=("editor.tab_language", "editor.tab_voice", "editor.tab_characters"),
    ),
    QuickStartStep(
        id="quickstart.run_edit",
        index=4,
        en_title="Run Pipeline & Post-Edit",
        vi_title="Chạy quy trình & Hậu kỳ",
        en_summary=(
            "Run Full Pipeline or Step-by-Step, refine subtitles on the Timeline and Inspector, "
            "style text, compose Video Layout and visual layers, and check with Fast Preview."
        ),
        vi_summary=(
            "Chạy Toàn bộ quy trình hoặc Từng bước, chỉnh câu trên Timeline/Inspector, tùy biến "
            "Kiểu chữ, Bố cục video, lớp Blur/Logo/Mask/Text/Video phụ và kiểm tra bằng Xem trước nhanh 5s."
        ),
        en_bullets=(
            "Click Generate (Full Pipeline) or open its menu for Step-by-Step so you can review characters and pronouns before translating.",
            "Edit subtitle text, timing, or speaker in the Timeline and Inspector; regenerate TTS in place on edited lines without redoing everything.",
            "Customize typography in Style, framing/templates in Video Layout, add Blur/Logo/Mask/Text/Background layers or a Video Overlay (PiP / Chroma Key), select a Timeline range with Shift + drag, and use the right-click menu on clips for quick edits, then verify with Fast Preview (5s).",
        ),
        vi_bullets=(
            "Bấm Tạo (Toàn bộ quy trình) hoặc mở menu Từng bước để duyệt nhân vật và xưng hô trước khi dịch.",
            "Chỉnh lời, mốc thời gian hoặc người nói trên Timeline và Inspector; bấm Tạo lại TTS ngay trên câu đã sửa.",
            "Chỉnh font/màu/hiệu ứng ở Kiểu chữ, khung hình ở Bố cục video, thêm Blur/Logo/Mask/Text/Nền hoặc Video phụ (PiP / Chroma Key), chọn khoảng thời gian trên Timeline bằng Shift + kéo và dùng menu chuột phải trên clip để thao tác nhanh, rồi kiểm tra bằng Xem trước nhanh 5 giây.",
        ),
        locate_ids=(
            "editor.run_all",
            "editor.tab_style",
            "editor.tab_layout",
            "editor.preview_5s",
        ),
        related_ids=(
            "editor.run_all",
            "editor.timeline",
            "editor.inspector",
            "editor.tab_style",
            "editor.tab_layout",
            "editor.preview_tools",
            "editor.preview_5s",
        ),
    ),
    QuickStartStep(
        id="quickstart.export",
        index=5,
        en_title="Review & Export",
        vi_title="Đánh giá & Xuất video",
        en_summary=(
            "Optionally run Result assessment and AI shortening, then render the final MP4, "
            "export standalone audio, or export an editable CapCut draft."
        ),
        vi_summary=(
            "Tùy chọn chạy Đánh giá kết quả và Rút gọn bằng AI, rồi xuất video MP4 hoàn chỉnh, "
            "xuất file âm thanh riêng hoặc xuất sang bản nháp CapCut."
        ),
        en_bullets=(
            "Open Result assessment to scan for fast reading speed, overlapping voice cues, overflowed text, or out-of-bounds layers.",
            "Select flagged lines and click AI Shortening to review before/after proposals without losing timing or speaker assignments.",
            "Click Export to render MP4 using GPU encoding (NVIDIA NVENC, Intel QSV, or AMD AMF, with automatic libx264 CPU fallback); watch the live frame preview while exporting, and heed the low disk-space warning before starting a long export.",
        ),
        vi_bullets=(
            "Mở Đánh giá kết quả để phát hiện câu đọc quá nhanh, giọng chồng nhau, chữ tràn khung hoặc layer lệch canvas.",
            "Chọn các câu cần xử lý và bấm Rút gọn bằng AI để duyệt đề xuất trước/sau mà vẫn giữ nguyên timing và người nói.",
            "Bấm Xuất để render MP4 bằng GPU (NVIDIA NVENC, Intel QSV hoặc AMD AMF, tự động chuyển CPU libx264 nếu thiếu GPU); theo dõi khung hình live trong lúc xuất và chú ý cảnh báo ổ đĩa sắp hết dung lượng trước khi bắt đầu xuất video dài.",
        ),
        locate_ids=("editor.tab_review", "editor.export", "editor.more_menu"),
        related_ids=(
            "editor.tab_review",
            "result_review.dialog",
            "subtitle_shortening.dialog",
            "editor.export",
            "editor.more_menu",
        ),
    ),
)


def _entry(
    entry_id: str,
    category: str,
    scope: str,
    en: LocalizedCopy,
    vi: LocalizedCopy,
    *,
    parent_id: str = "",
    related_ids: tuple[str, ...] = (),
    locate_ids: tuple[str, ...] = (),
    keywords_en: tuple[str, ...] = (),
    keywords_vi: tuple[str, ...] = (),
) -> tuple[str, HelpEntry]:
    return (
        entry_id,
        HelpEntry(
            id=entry_id,
            category=category,
            scope=scope,
            en=en,
            vi=vi,
            parent_id=parent_id,
            related_ids=related_ids,
            locate_ids=locate_ids,
            keywords_en=keywords_en,
            keywords_vi=keywords_vi,
        ),
    )


HELP_CATALOG: dict[str, HelpEntry] = dict(
    [
        # ------------------------------------------------------------------
        # Launcher (18 entries)
        # ------------------------------------------------------------------
        _entry(
            "launcher.window",
            "launcher",
            "window",
            en=LocalizedCopy(
                title="Launcher Window",
                location="Startup window before opening a project",
                role=(
                    "Entry hub for picking Quality vs Performance mode, CPU/GPU hardware, "
                    "managing model resources, opening recent projects, or running the batch queue."
                ),
                when_to_use="Whenever you launch CapCap, switch work modes, or manage projects and models.",
                steps=(
                    "Pick Quality (full editor) or Performance (batch video queue) in the mode selector.",
                    "Confirm CPU or GPU (CUDA) mode and check resource readiness.",
                    "Open a recent card, create a new project, or add videos to the queue.",
                ),
                notes=(
                    "A video belongs to either Quality or Performance; use Open in Quality in the queue to transfer a Performance project.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cửa sổ Launcher",
                location="Màn hình khởi động trước khi vào trình biên tập",
                role=(
                    "Trung tâm bắt đầu để chọn chế độ Quality hoặc Performance, thiết bị CPU/GPU, "
                    "tải tài nguyên model, mở dự án gần đây hoặc chạy hàng đợi."
                ),
                when_to_use="Khi mới mở CapCap, chuyển chế độ làm việc hoặc quản lý dự án và model.",
                steps=(
                    "Chọn chế độ Quality (biên tập đầy đủ) hoặc Performance (hàng đợi nhiều video).",
                    "Chọn CPU hoặc GPU (CUDA) và kiểm tra trạng thái tài nguyên.",
                    "Mở thẻ dự án gần đây, tạo dự án mới hoặc thêm video vào hàng đợi.",
                ),
                notes=(
                    "Mỗi video thuộc một chế độ riêng; muốn đưa dự án Performance sang biên tập đầy đủ, hãy dùng nút Mở bằng Quality trong hàng đợi.",
                ),
            ),
            locate_ids=("launcher.window",),
            related_ids=("launcher.work_mode", "launcher.device_mode", "launcher.new_project", "launcher.queue_panel"),
            keywords_en=("launcher", "home", "start", "recent projects", "workspace"),
            keywords_vi=("khởi động", "màn hình chính", "dự án gần đây", "launcher"),
        ),
        _entry(
            "launcher.onboarding_tour",
            "launcher",
            "window",
            en=LocalizedCopy(
                title="First-Run Onboarding & Startup Splash",
                location="Startup splash screen, first-run role chooser, and guided Coachmark tour",
                role=(
                    "Shows an animated warm-up splash while FFmpeg, hardware detection, and Resource "
                    "Manager preload, then offers a guided Coachmark tour for beginners on the bundled "
                    "sample project (with built-in sample translation)."
                ),
                when_to_use="On first launch, or when learning the interface through a hands-on guided walkthrough.",
                steps=(
                    "Wait while the startup splash warms up the Editor engine and resources in the background.",
                    "On first run, choose Beginner to start in CPU mode with a guided Coachmark tour on the bundled sample project, or Experienced to go straight to the normal workspace.",
                    "Follow the Coachmark steps on the sample project (pre-translated sample cues) and advance or dismiss the tour when finished.",
                ),
                notes=(
                    "The bundled sample project is only a practice workspace; your own projects and settings stay unchanged.",
                    "Your role choice is remembered so the welcome prompt does not repeat every launch.",
                    "You can reopen the guided tour anytime from More → Quick Start Guide.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hướng dẫn lần đầu & màn hình khởi động",
                location="Màn hình splash khởi động, lựa chọn vai trò lần đầu và tour Coachmark",
                role=(
                    "Hiển thị màn hình khởi động ấm máy trong lúc nạp sẵn FFmpeg, phát hiện phần cứng và "
                    "Quản lý tài nguyên, sau đó gợi ý tour Coachmark cho người mới trên dự án mẫu đi kèm "
                    "(đã có bản dịch mẫu sẵn)."
                ),
                when_to_use="Ở lần mở ứng dụng đầu tiên hoặc khi muốn làm quen giao diện qua hướng dẫn trực quan.",
                steps=(
                    "Chờ màn hình khởi động nạp sẵn trình biên tập và tài nguyên trong nền.",
                    "Ở lần chạy đầu, chọn Người mới để bắt đầu chế độ CPU cùng tour Coachmark trên dự án mẫu, hoặc Đã có kinh nghiệm để vào thẳng không gian làm việc.",
                    "Đi theo từng bước Coachmark trên dự án mẫu (câu phụ đề đã dịch sẵn) rồi bấm tiếp tục hoặc đóng tour khi xong.",
                ),
                notes=(
                    "Dự án mẫu chỉ dùng để luyện tập; dự án và cài đặt của bạn không bị thay đổi.",
                    "Lựa chọn vai trò được ghi nhớ để không hỏi lại ở mỗi lần mở ứng dụng.",
                    "Có thể mở lại tour hướng dẫn bất cứ lúc nào từ Thêm → Hướng dẫn bắt đầu nhanh.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.window",),
            related_ids=(
                "launcher.window",
                "launcher.new_project",
                "launcher.resources",
                "editor.window",
                "settings.dialog",
            ),
            keywords_en=("onboarding", "first run", "beginner", "experienced", "splash", "coachmark", "sample project", "guided tour", "warm up"),
            keywords_vi=("hướng dẫn lần đầu", "người mới", "đã có kinh nghiệm", "splash", "khởi động", "coachmark", "dự án mẫu", "tour hướng dẫn"),
        ),
        _entry(
            "launcher.work_mode",
            "launcher",
            "control",
            en=LocalizedCopy(
                title="Work Mode Selector (Quality / Performance)",
                location="Launcher — top mode dropdown",
                role="Switches between Quality (single-project full timeline editor) and Performance (sequential multi-video queue).",
                when_to_use="Choose Quality for hands-on editing and playback; choose Performance for batch processing many videos.",
                steps=(
                    "Select Quality — full editor to reveal Recent Projects and open the full MPV/timeline workspace.",
                    "Select Performance — video queue to switch the Launcher body to the batch queue table.",
                ),
                notes=(
                    "Independent of CPU/GPU selection and video export quality.",
                    "Existing Quality projects cannot be added directly to Performance, and vice versa.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bộ chọn chế độ làm việc (Quality / Performance)",
                location="Launcher — danh sách chọn chế độ ở phía trên",
                role="Chuyển đổi giữa Quality (biên tập đầy đủ có timeline & phát video) và Performance (hàng đợi xử lý tuần tự nhiều video).",
                when_to_use="Chọn Quality khi cần cắt ghép/chỉnh chi tiết; chọn Performance khi cần xử lý hàng loạt nhiều video.",
                steps=(
                    "Chọn Quality — full editor để hiện danh sách Dự án gần đây và mở trình biên tập đầy đủ.",
                    "Chọn Performance — video queue để hiển thị bảng hàng đợi xử lý nhiều video.",
                ),
                notes=(
                    "Độc lập với lựa chọn CPU/GPU và chất lượng nén video khi xuất.",
                    "Video đã thuộc Quality không thêm trực tiếp vào Performance và ngược lại.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.work_mode",),
            related_ids=("launcher.queue_panel", "editor.window", "performance.editor"),
            keywords_en=("quality", "performance", "work mode", "batch", "queue"),
            keywords_vi=("chế độ", "quality", "performance", "hàng đợi", "biên tập đầy đủ"),
        ),
        _entry(
            "launcher.device_mode",
            "launcher",
            "control",
            en=LocalizedCopy(
                title="CPU / GPU Mode Switch",
                location="Launcher — hardware selector row",
                role="Selects whether transcription, vocal separation, voice matching/TTS, and supported tasks use CPU or NVIDIA CUDA GPU.",
                when_to_use="Select GPU (Recommended) when an NVIDIA GPU and the GPU Acceleration Pack are ready; use CPU otherwise.",
                steps=(
                    "Click GPU (Recommended) if CUDA shows ready, or CPU if no compatible NVIDIA GPU is available.",
                    "If GPU shows Need GPU Acceleration Pack, open Manage Resources to download it.",
                ),
                notes=(
                    "Saved to workspace .env as CAPCAP_DEVICE so both Quality and Performance workers use the chosen hardware.",
                ),
            ),
            vi=LocalizedCopy(
                title="Chuyển đổi chế độ CPU / GPU",
                location="Launcher — hàng chọn phần cứng",
                role="Chọn chạy nhận dạng giọng nói, tách nhạc nền, TTS và các tác vụ hỗ trợ trên CPU hoặc GPU NVIDIA (CUDA).",
                when_to_use="Chọn GPU (Khuyên dùng) khi máy có card NVIDIA và đã cài Gói tăng tốc GPU; chọn CPU khi máy không có CUDA.",
                steps=(
                    "Bấm GPU (Recommended) nếu trạng thái CUDA báo sẵn sàng, hoặc chọn CPU.",
                    "Nếu GPU báo thiếu Gói tăng tốc GPU, mở Quản lý tài nguyên để tải về.",
                ),
                notes=(
                    "Lựa chọn được lưu vào .env (CAPCAP_DEVICE) để cả Quality và worker hàng đợi Performance dùng chung.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.device_mode",),
            related_ids=("launcher.resources", "resource_manager.dialog"),
            keywords_en=("cpu", "gpu", "cuda", "nvidia", "hardware", "nvenc"),
            keywords_vi=("cpu", "gpu", "cuda", "card đồ họa", "phần cứng", "tăng tốc"),
        ),
        _entry(
            "launcher.new_project",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="+ New Project / Add Videos",
                location="Launcher — primary action button",
                role="In Quality mode, opens a file picker to start a project from a video. In Performance mode, switches to Add videos for the queue.",
                when_to_use="When starting localization for a new video file.",
                steps=(
                    "Click + New Project (or Add videos in Performance).",
                    "Choose one or more supported video files (.mp4, .mkv, .avi, .mov, .webm).",
                    "In Quality, wait for initial thumbnail/waveform preparation to open the editor.",
                ),
                notes=(
                    "Disabled if mandatory launch resources for the selected CPU/GPU mode are missing.",
                ),
            ),
            vi=LocalizedCopy(
                title="+ Dự án mới / Thêm video",
                location="Launcher — nút hành động chính",
                role="Ở chế độ Quality, mở hộp thoại chọn video để tạo dự án mới. Ở chế độ Performance, thêm video vào hàng đợi.",
                when_to_use="Khi bắt đầu dịch hoặc lồng tiếng cho một video mới.",
                steps=(
                    "Bấm + Dự án mới (hoặc Thêm video ở chế độ Performance).",
                    "Chọn video định dạng .mp4, .mkv, .avi, .mov hoặc .webm.",
                    "Ở Quality, chờ bước chuẩn bị cache ban đầu để vào trình biên tập.",
                ),
                notes=(
                    "Nút bị khóa nếu thiếu tài nguyên bắt buộc cho chế độ CPU/GPU đang chọn.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.new_project",),
            related_ids=("launcher.resources", "launcher.queue_panel", "editor.window"),
            keywords_en=("new project", "open video", "add videos", "mp4", "start"),
            keywords_vi=("dự án mới", "mở video", "thêm video", "tạo dự án"),
        ),
        _entry(
            "launcher.import_project",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Import Project",
                location="Launcher — primary action row",
                role="Imports either a shared CapCap resource package or an exported CapCut package onto this PC.",
                when_to_use="When moving a CapCap project or CapCut draft bundle from another folder or computer.",
                steps=(
                    "Click Import Project and pick Import CapCap package… or Import exported CapCut package….",
                    "For a CapCut package, select the exported bundle folder and the target CapCut draft directory.",
                    "Close CapCut Desktop before importing directly into CapCut's draft folder.",
                ),
                notes=(
                    "Importing a CapCut package relinks absolute media and system font paths on the destination PC.",
                ),
            ),
            vi=LocalizedCopy(
                title="Nhập dự án",
                location="Launcher — hàng nút chính",
                role="Nhập gói tài nguyên CapCap hoặc gói dự án đã xuất cho CapCut từ máy khác hoặc thư mục khác.",
                when_to_use="Khi chuyển dự án CapCap hoặc gói draft CapCut sang máy mới để dùng tiếp.",
                steps=(
                    "Bấm Nhập dự án và chọn Nhập gói CapCap… hoặc Nhập gói project vào CapCut….",
                    "Với gói CapCut, chọn thư mục gói đã xuất và chọn thư mục draft của CapCut trên máy đích.",
                    "Đóng CapCut Desktop trước khi nhập thẳng vào thư mục draft của CapCut.",
                ),
                notes=(
                    "Bộ nhập sẽ tạo ID mới và tự liên kết lại đường dẫn media cũng như font hệ thống trên máy đích.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.import_project",),
            related_ids=("editor.more_menu", "launcher.new_project"),
            keywords_en=("import", "capcap package", "capcut package", "transfer", "restore"),
            keywords_vi=("nhập dự án", "gói capcap", "gói capcut", "chuyển máy"),
        ),
        _entry(
            "launcher.resources",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Manage Resources",
                location="Launcher — utility action row",
                role="Opens Resource Manager to download, verify, or configure Whisper, SenseVoice, Piper, VieNeu, OmniVoice, CUDA pack, and Series Voice Matching models.",
                when_to_use="On first setup, when switching to GPU mode, or when adding new ASR/TTS voices.",
            ),
            vi=LocalizedCopy(
                title="Quản lý tài nguyên",
                location="Launcher — hàng nút tiện ích",
                role="Mở trình Quản lý tài nguyên để tải, kiểm tra hoặc cấu hình Whisper, SenseVoice, Piper, VieNeu, OmniVoice, gói CUDA và model so giọng Series.",
                when_to_use="Khi thiết lập lần đầu, chuyển sang chế độ GPU hoặc muốn tải thêm giọng/model mới.",
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.resources",),
            related_ids=("resource_manager.dialog", "launcher.device_mode"),
            keywords_en=("resources", "download", "whisper", "sensevoice", "piper", "omnivoice", "cuda"),
            keywords_vi=("tài nguyên", "tải model", "whisper", "sensevoice", "piper", "omnivoice", "cuda"),
        ),
        _entry(
            "launcher.resource_filters",
            "launcher",
            "panel",
            en=LocalizedCopy(
                title="Resource Status Filters & CUDA 12.8 Callout",
                location="Manage Resources — summary counters, Installed / Not downloaded filters, and GPU callout",
                role=(
                    "Shows installed and missing resource counts, filters the resource cards by Installed or "
                    "Not downloaded status, and highlights the GPU Acceleration Pack (CUDA 12.8) callout "
                    "for one-click on-demand download on NVIDIA GPUs."
                ),
                when_to_use="During setup or when GPU mode reports missing CUDA/GPU runtime, or when checking which model packs still need downloading.",
                steps=(
                    "Open Launcher → Manage Resources and read the Installed / Not downloaded counters in the summary bar.",
                    "Click Installed or Not downloaded to filter the resource cards and highlight matching packs by status.",
                    "Follow the GPU CUDA 12.8 callout to download the GPU Acceleration Pack on demand when using an NVIDIA GPU.",
                ),
                notes=(
                    "Counters refresh after downloads or verification; close the dialog so the Launcher re-validates CPU/GPU readiness.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bộ lọc trạng thái tài nguyên & ghi chú CUDA 12.8",
                location="Quản lý tài nguyên — bộ đếm tổng hợp, bộ lọc Đã cài / Chưa tải và ghi chú GPU",
                role=(
                    "Hiển thị số lượng tài nguyên đã cài và còn thiếu, lọc thẻ tài nguyên theo trạng thái "
                    "Đã cài hoặc Chưa tải, và làm nổi bật ghi chú Gói tăng tốc GPU (CUDA 12.8) để tải "
                    "nhanh chỉ với một cú nhấp trên máy có GPU NVIDIA."
                ),
                when_to_use="Khi thiết lập lần đầu, khi chế độ GPU báo thiếu runtime CUDA/GPU hoặc khi cần xem gói model nào chưa tải.",
                steps=(
                    "Mở Launcher → Quản lý tài nguyên và xem bộ đếm Đã cài / Chưa tải ở thanh tổng hợp.",
                    "Bấm Đã cài hoặc Chưa tải để lọc các thẻ tài nguyên và làm nổi bật gói theo đúng trạng thái.",
                    "Làm theo ghi chú GPU CUDA 12.8 để tải Gói tăng tốc GPU theo nhu cầu khi dùng card NVIDIA.",
                ),
                notes=(
                    "Bộ đếm tự làm mới sau khi tải hoặc kiểm tra xong; đóng hộp thoại để Launcher kiểm tra lại điều kiện CPU/GPU.",
                ),
            ),
            parent_id="launcher.resources",
            locate_ids=("launcher.resources", "resource_manager.dialog"),
            related_ids=("launcher.resources", "resource_manager.dialog", "launcher.device_mode", "launcher.onboarding_tour"),
            keywords_en=("installed", "not downloaded", "filter", "resource status", "cuda 12.8", "gpu pack", "one click download"),
            keywords_vi=("đã cài", "chưa tải", "bộ lọc", "trạng thái tài nguyên", "cuda 12.8", "gói gpu", "tải nhanh"),
        ),
        _entry(
            "launcher.media_tools",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Media Tools",
                location="Launcher — utility action row",
                role="Opens standalone FFmpeg utilities to split videos, merge clips, or separate and mux audio/video tracks.",
                when_to_use="Before creating a project when you want to trim, split long videos into parts, or combine clips.",
            ),
            vi=LocalizedCopy(
                title="Công cụ Media",
                location="Launcher — hàng nút tiện ích",
                role="Mở bộ công cụ tách video, ghép video, tách hoặc ghép luồng âm thanh và hình ảnh trước khi biên tập.",
                when_to_use="Khi cần cắt nhỏ video dài, nối nhiều đoạn hoặc xử lý file gốc trước khi tạo dự án.",
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.media_tools",),
            related_ids=("launcher.new_project",),
            keywords_en=("media tools", "split", "merge", "mux", "ffmpeg", "trim"),
            keywords_vi=("công cụ media", "cắt video", "ghép video", "tách âm thanh"),
        ),
        _entry(
            "launcher.clean_data",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Clean Video Data",
                location="Launcher — secondary action row",
                role="Deletes generated project folders and video preview caches to free disk space while keeping source videos and downloaded AI models.",
                when_to_use="When clearing finished test projects or reclaiming disk space across Quality and Performance.",
                notes=(
                    "Updates both Recent Projects and the Performance queue after deletion; locked projects are retained with an error notice.",
                ),
            ),
            vi=LocalizedCopy(
                title="Xóa dữ liệu video",
                location="Launcher — hàng nút thứ hai",
                role="Xóa dữ liệu dự án đã sinh và bộ nhớ đệm preview để giải phóng dung lượng, giữ nguyên video gốc và các model đã tải.",
                when_to_use="Khi muốn dọn sạch dự án cũ hoặc giải phóng ổ đĩa cho cả Quality và Performance.",
                notes=(
                    "Tự động đồng bộ lại danh sách Dự án gần đây và hàng đợi Performance sau khi xóa.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.clean_data",),
            related_ids=("launcher.open_folder", "launcher.queue_panel"),
            keywords_en=("clean", "delete", "cache", "disk space", "clear projects"),
            keywords_vi=("xóa dữ liệu", "dọn dẹp", "cache", "giải phóng dung lượng"),
        ),
        _entry(
            "launcher.open_folder",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Open Project Folder",
                location="Launcher — secondary action row",
                role="Opens the workspace projects/ directory in Windows File Explorer.",
                when_to_use="When you need direct access to saved project files, SRTs, or logs on disk.",
            ),
            vi=LocalizedCopy(
                title="Mở thư mục dự án",
                location="Launcher — hàng nút thứ hai",
                role="Mở thư mục projects/ trong workspace bằng Windows File Explorer.",
                when_to_use="Khi cần kiểm tra trực tiếp file dự án, phụ đề SRT hoặc dữ liệu xuất trên ổ đĩa.",
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.open_folder",),
            related_ids=("launcher.clean_data",),
            keywords_en=("folder", "explorer", "projects", "directory", "workspace"),
            keywords_vi=("thư mục dự án", "explorer", "mở thư mục"),
        ),
        _entry(
            "launcher.queue_panel",
            "launcher",
            "panel",
            en=LocalizedCopy(
                title="Performance Video Queue",
                location="Launcher — visible when Performance mode is selected",
                role="Manages a sequential batch list of videos, each configured independently in the lightweight Performance editor.",
                when_to_use="When processing multiple videos unattended without opening the full timeline for every item.",
                steps=(
                    "Click Add videos or Add folder to populate the queue.",
                    "Select each row and click Configure (or double-click) to set languages, STT, translation, voice, style, and layers.",
                    "Click Process queue to run each pending video sequentially in an isolated worker process.",
                ),
                notes=(
                    "Queue state is persisted in processing_queue.json. Editors cannot open while a queue worker is active.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bảng hàng đợi video Performance",
                location="Launcher — hiển thị khi chọn chế độ Performance",
                role="Quản lý danh sách nhiều video xử lý tuần tự, mỗi video giữ cấu hình độc lập được thiết lập qua trình biên tập Performance gọn nhẹ.",
                when_to_use="Khi cần dịch và lồng tiếng hàng loạt nhiều video mà không cần bật timeline nặng cho từng file.",
                steps=(
                    "Bấm Thêm video hoặc Thêm thư mục để đưa video vào danh sách.",
                    "Chọn từng dòng rồi bấm Thiết lập (hoặc nhấp đúp) để chỉnh ngôn ngữ, STT, dịch, giọng đọc, kiểu chữ và layer.",
                    "Bấm Chạy xử lý để chạy tuần tự từng video đang chờ trong tiến trình riêng.",
                ),
                notes=(
                    "Hàng đợi lưu tại processing_queue.json. Trong lúc hàng đợi đang chạy, mọi đường mở trình biên tập đều bị khóa.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.queue_panel",),
            related_ids=(
                "launcher.work_mode",
                "launcher.queue_configure",
                "launcher.queue_start",
                "launcher.queue_export_selected",
                "performance.editor",
            ),
            keywords_en=("queue", "performance", "batch", "processing_queue", "sequential"),
            keywords_vi=("hàng đợi", "performance", "xử lý hàng loạt", "tuần tự"),
        ),
        _entry(
            "launcher.queue_configure",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Configure (Queue Item)",
                location="Launcher → Performance Queue — action row",
                role="Opens the selected queued video in the Performance editor so you can set per-video options before running the queue.",
                when_to_use="Required for every pending video before Process queue can start.",
                steps=(
                    "Select a queued video and click Configure (or double-click the row).",
                    "Adjust languages, STT/OCR crop, translation, TTS voice, style, or layers.",
                    "Choose More → Back to Launcher to save settings and return to the queue.",
                ),
            ),
            vi=LocalizedCopy(
                title="Thiết lập (mục hàng đợi)",
                location="Launcher → Hàng đợi Performance — hàng nút thao tác",
                role="Mở video đang chọn bằng trình biên tập Performance để cấu hình riêng trước khi chạy hàng đợi.",
                when_to_use="Bắt buộc thiết lập cho từng video đang chờ trước khi bấm Chạy xử lý.",
                steps=(
                    "Chọn video trong bảng rồi bấm Thiết lập (hoặc nhấp đúp dòng).",
                    "Chỉnh ngôn ngữ, nguồn STT/vùng OCR, dịch, giọng đọc, kiểu chữ hoặc layer.",
                    "Vào Thêm → Quay về Launcher để tự động lưu cấu hình và quay lại hàng đợi.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_configure",),
            related_ids=("performance.editor", "launcher.queue_start"),
            keywords_en=("configure", "queue", "setup", "performance editor"),
            keywords_vi=("thiết lập", "cấu hình video", "hàng đợi"),
        ),
        _entry(
            "launcher.queue_open_quality",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Open in Quality",
                location="Launcher → Performance Queue — action row",
                role="Transfers the selected project from the Performance queue into Quality mode for full timeline editing and playback.",
                when_to_use="When a queued or processed video needs timeline trimming, animation preview, or manual Quality polish.",
                notes=(
                    "Removes the item from the Performance queue while preserving all saved subtitles, TTS clips, Fit Voice timings, and layers.",
                ),
            ),
            vi=LocalizedCopy(
                title="Mở bằng Quality",
                location="Launcher → Hàng đợi Performance — hàng nút thao tác",
                role="Chuyển dự án đang chọn từ hàng đợi Performance sang chế độ Quality để chỉnh tiếp trên timeline đầy đủ.",
                when_to_use="Khi muốn xem phát lại mượt, chỉnh animation hoặc sửa chi tiết trên timeline.",
                notes=(
                    "Thao tác này bỏ mục khỏi hàng đợi Performance nhưng giữ nguyên phụ đề, file TTS từng câu, Fit Voice và các layer đã lưu.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_open_quality",),
            related_ids=("editor.window", "performance.editor", "launcher.work_mode"),
            keywords_en=("open in quality", "transfer", "upgrade", "timeline"),
            keywords_vi=("mở bằng quality", "chuyển sang quality", "timeline"),
        ),
        _entry(
            "launcher.queue_auto_export",
            "launcher",
            "control",
            en=LocalizedCopy(
                title="Automatically export video after processing",
                location="Launcher → Performance Queue — checkbox above run controls",
                role="Controls whether each processed queue job immediately renders an MP4 or stops at Processed — not exported.",
                when_to_use="Keep unchecked to inspect or batch-export later; check it for hands-off end-to-end MP4 rendering.",
                notes=(
                    "This preference is remembered across restarts. Unchecked saves time if you want to review subtitles before rendering.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tự động xuất video sau khi xử lý",
                location="Launcher → Hàng đợi Performance — ô kiểm phía trên nút chạy",
                role="Quyết định xem sau khi xử lý xong phụ đề/TTS, hàng đợi có tự render ra file MP4 ngay hay dừng ở trạng thái Đã xử lý – Chưa xuất.",
                when_to_use="Tắt nếu muốn kiểm tra hoặc chọn xuất sau; bật nếu muốn chạy tự động từ đầu đến file MP4 cuối.",
                notes=(
                    "Tùy chọn được nhớ lại sau khi mở lại ứng dụng.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_auto_export",),
            related_ids=("launcher.queue_start", "launcher.queue_export_selected"),
            keywords_en=("auto export", "automatically export", "render", "processed"),
            keywords_vi=("tự động xuất", "xuất sau khi xử lý", "render mp4"),
        ),
        _entry(
            "launcher.queue_start",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Process queue",
                location="Launcher → Performance Queue — bottom run bar",
                role="Starts sequential background processing for all configured pending jobs in the queue.",
                when_to_use="After configuring all pending videos and confirming CPU/GPU and auto-export options.",
                notes=(
                    "Each video runs in its own child process to release RAM/VRAM between items without lowering STT, translation, TTS, or encode quality.",
                ),
            ),
            vi=LocalizedCopy(
                title="Chạy xử lý",
                location="Launcher → Hàng đợi Performance — thanh chạy phía dưới",
                role="Bắt đầu chạy tuần tự các video đang chờ đã được thiết lập trong hàng đợi.",
                when_to_use="Sau khi đã thiết lập xong từng video chờ và chọn chế độ CPU/GPU hoặc tự động xuất.",
                notes=(
                    "Mỗi video chạy trong tiến trình con riêng để giải phóng RAM/VRAM giữa các video mà không giảm chất lượng xử lý.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_start",),
            related_ids=("launcher.queue_configure", "launcher.queue_auto_export", "launcher.queue_stop"),
            keywords_en=("process queue", "start queue", "run batch"),
            keywords_vi=("chạy xử lý", "bắt đầu hàng đợi", "chạy batch"),
        ),
        _entry(
            "launcher.queue_export_selected",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Export selected videos",
                location="Launcher → Performance Queue — bottom run bar",
                role="Renders MP4 files for the selected processed jobs using their saved subtitles, TTS, and layers.",
                when_to_use="When jobs are in Processed — not exported state or when retrying only the MP4 render step.",
                steps=(
                    "Select one or more processed rows using Ctrl or Shift.",
                    "Click Export selected videos.",
                ),
                notes=(
                    "Does not re-run transcription, translation, or TTS and leaves unselected pending jobs untouched.",
                ),
            ),
            vi=LocalizedCopy(
                title="Xuất video đã chọn",
                location="Launcher → Hàng đợi Performance — thanh chạy phía dưới",
                role="Render MP4 cho các video đã xử lý được chọn từ dữ liệu phụ đề, TTS và layer đã lưu.",
                when_to_use="Khi video đang ở trạng thái Đã xử lý – Chưa xuất hoặc chỉ muốn thử lại bước render MP4.",
                steps=(
                    "Giữ Ctrl hoặc Shift để chọn một hay nhiều dòng đã xử lý.",
                    "Bấm Xuất video đã chọn.",
                ),
                notes=(
                    "Không chạy lại nhận dạng, dịch hay tạo giọng và không chạm tới các mục đang chờ khác.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_export_selected",),
            related_ids=("launcher.queue_auto_export", "launcher.queue_panel"),
            keywords_en=("export selected", "render", "processed", "mp4"),
            keywords_vi=("xuất video đã chọn", "đã xử lý chưa xuất", "render lại"),
        ),
        _entry(
            "launcher.queue_stop",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Stop Queue Controls (Stop after current / Stop now)",
                location="Launcher → Performance Queue — bottom run bar",
                role="Stops an active queue either gracefully after the running video finishes or immediately by terminating the worker process tree.",
                when_to_use="When you need to pause or abort a running Performance batch.",
                notes=(
                    "Project files and JSON artifacts are written atomically to reduce corruption risk on Stop now. Use Process again to re-queue stopped items.",
                ),
            ),
            vi=LocalizedCopy(
                title="Nút dừng hàng đợi (Dừng sau video hiện tại / Dừng ngay)",
                location="Launcher → Hàng đợi Performance — thanh chạy phía dưới",
                role="Dừng hàng đợi đang chạy: hoàn tất nốt video hiện tại rồi dừng, hoặc dừng ngay lập tức cây tiến trình worker.",
                when_to_use="Khi cần tạm dừng hoặc hủy giữa chừng lượt chạy Performance.",
                notes=(
                    "Dữ liệu project được ghi nguyên vẹn qua file tạm để hạn chế hỏng file khi dừng gấp. Dùng Xử lý lại để chạy tiếp các mục bị dừng.",
                ),
            ),
            parent_id="launcher.queue_panel",
            locate_ids=("launcher.queue_stop",),
            related_ids=("launcher.queue_start", "launcher.queue_panel"),
            keywords_en=("stop", "stop now", "stop after current", "cancel queue"),
            keywords_vi=("dừng", "dừng ngay", "dừng sau video hiện tại", "hủy hàng đợi"),
        ),
        _entry(
            "launcher.supporter",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Supporter",
                location="Launcher — bottom-left footer",
                role=(
                    "Opens the Supporter dialog to register, paste, and activate an admin-issued "
                    "CCSP-… Supporter key, view remaining duration, or access priority support."
                ),
                when_to_use="When you want to activate a Supporter key to unlock release update notifications and priority support.",
                steps=(
                    "Click Supporter in the bottom-left footer of the Launcher (and click Supporter website if you need to obtain a key).",
                    "Paste your admin-issued CCSP-… key and click Activate key.",
                    "Once active, use the Notification Bell for updates or submit priority support tickets directly.",
                ),
                notes=(
                    "Key duration starts on first activation. Each key binds to 1 installation and is stored encrypted via Windows DPAPI.",
                    "Removing a key does not restore the activation; contact admin for a replacement key if moving to another PC.",
                    "Core video processing remains free without a Supporter key.",
                ),
            ),
            vi=LocalizedCopy(
                title="Nút Supporter",
                location="Launcher — thanh chân trang góc dưới bên trái",
                role=(
                    "Mở hộp thoại Supporter để dán và kích hoạt key CCSP-… do admin cấp, "
                    "xem thời hạn còn lại và truy cập kênh hỗ trợ ưu tiên."
                ),
                when_to_use="Khi bạn muốn kích hoạt key Supporter để nhận thông báo cập nhật và hỗ trợ ưu tiên.",
                steps=(
                    "Bấm nút Supporter ở góc dưới bên trái Launcher (hoặc bấm Supporter website nếu chưa có key).",
                    "Dán mã key CCSP-… do admin cấp rồi bấm Kích hoạt key.",
                    "Sau khi kích hoạt, mở Chuông thông báo để xem bản cập nhật hoặc gửi yêu cầu hỗ trợ ưu tiên.",
                ),
                notes=(
                    "Thời hạn key bắt đầu tính từ lần kích hoạt đầu tiên. Mỗi key chỉ dùng cho 1 máy và được mã hóa an toàn qua Windows DPAPI.",
                    "Bấm Gỡ key sẽ không hoàn lại lượt kích hoạt; hãy liên hệ admin nếu cần đổi máy.",
                    "Mọi tính năng xử lý video cơ bản vẫn hoạt động bình thường không cần key Supporter.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.supporter",),
            related_ids=("launcher.notifications", "launcher.window", "editor.more_menu"),
            keywords_en=("supporter", "key", "ccsp", "activate", "dpapi", "priority support", "license"),
            keywords_vi=("supporter", "key", "ccsp", "kích hoạt", "hỗ trợ ưu tiên", "bản quyền"),
        ),
        _entry(
            "launcher.notifications",
            "launcher",
            "button",
            en=LocalizedCopy(
                title="Notification Bell",
                location="Launcher & Editor — top header bar",
                role=(
                    "Displays release update alerts with download links, admin announcements, "
                    "and priority support ticket status when a valid Supporter key is active."
                ),
                when_to_use="To check for new CapCap releases, read announcements, or follow up on your support tickets.",
                steps=(
                    "Activate a valid Supporter key via the Supporter button first.",
                    "Click the Notification Bell in the Launcher or Editor header to view updates, download links, and ticket status.",
                    "Click Refresh inside the notification panel or reopen the app to check for new messages.",
                ),
                notes=(
                    "Release alerts and admin announcements are unlocked for active Supporter installations.",
                ),
            ),
            vi=LocalizedCopy(
                title="Chuông thông báo",
                location="Launcher & Trình biên tập — thanh tiêu đề phía trên",
                role=(
                    "Hiển thị thông báo phiên bản mới kèm link tải, tin nhắn từ admin "
                    "và trạng thái phiếu hỗ trợ ưu tiên khi đã kích hoạt key Supporter hợp lệ."
                ),
                when_to_use="Khi muốn kiểm tra bản cập nhật CapCap mới, đọc thông báo hoặc theo dõi trạng thái hỗ trợ.",
                steps=(
                    "Kích hoạt key Supporter hợp lệ tại nút Supporter trước.",
                    "Bấm biểu tượng Chuông thông báo trên thanh tiêu đề Launcher hoặc Editor để xem cập nhật, link tải và trạng thái ticket.",
                    "Bấm Làm mới trong bảng thông báo hoặc mở lại ứng dụng để kiểm tra tin mới.",
                ),
                notes=(
                    "Thông báo cập nhật và tin từ admin hoạt động khi máy đang kích hoạt key Supporter còn hạn.",
                ),
            ),
            parent_id="launcher.window",
            locate_ids=("launcher.notifications",),
            related_ids=("launcher.supporter", "launcher.window"),
            keywords_en=("notification", "bell", "updates", "release", "download", "announcements", "ticket"),
            keywords_vi=("chuông thông báo", "cập nhật", "phiên bản mới", "link tải", "thông báo", "ticket"),
        ),
        # ------------------------------------------------------------------
        # Editor (20 entries)
        # ------------------------------------------------------------------
        _entry(
            "editor.window",
            "editor",
            "window",
            en=LocalizedCopy(
                title="Quality Editor Window",
                location="Main workspace opened in Quality mode",
                role=(
                    "Full video localization workspace combining Left Sidebar workflow tabs, "
                    "MPV/Qt real-time video preview, right-side Layer Inspector, and multi-track Timeline."
                ),
                when_to_use="For interactive editing, real-time playback, timing alignment, visual layer design, and exporting.",
                notes=(
                    "Automatically switches between 16:9 Landscape and 9:16 Portrait layout based on video aspect ratio (or toggle manually in More).",
                    "A compact text-only Next-Step guidance bar is ON by default below the header and tells you what to do next and where to click; hide it with its ✕ button or re-enable it with the Help tab checkbox.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cửa sổ Biên tập Quality",
                location="Không gian làm việc chính khi mở ở chế độ Quality",
                role=(
                    "Trình biên tập đầy đủ gồm các tab quy trình ở thanh bên trái, khung xem video "
                    "thời gian thực (MPV/Qt), bảng Inspector bên phải và Timeline nhiều track bên dưới."
                ),
                when_to_use="Khi cần chỉnh sửa trực quan, phát video đồng bộ, căn timing, thiết kế layer và xuất video.",
                notes=(
                    "Tự động chọn bố cục Ngang 16:9 hoặc Dọc 9:16 theo tỷ lệ video (có thể chuyển tay trong menu Thêm).",
                    "Thanh gợi ý Bước tiếp theo dạng văn bản gọn nhẹ mặc định BẬT dưới thanh tiêu đề, cho biết nên làm gì tiếp theo và bấm ở đâu; ẩn bằng nút ✕ hoặc bật lại bằng ô chọn trong tab Trợ giúp.",
                ),
            ),
            locate_ids=("editor.window",),
            related_ids=("editor.run_all", "editor.preview_tools", "editor.timeline", "editor.inspector", "editor.export"),
            keywords_en=("editor", "quality", "workspace", "landscape", "portrait", "main window", "next step", "next-step suggestions", "suggestion bar"),
            keywords_vi=("trình biên tập", "quality", "cửa sổ chính", "bố cục ngang", "bố cục dọc", "bước tiếp theo", "gợi ý bước tiếp theo", "thanh gợi ý"),
        ),
        _entry(
            "performance.editor",
            "editor",
            "window",
            en=LocalizedCopy(
                title="Performance Editor Window",
                location="Lightweight editor opened from the Performance queue",
                role=(
                    "Low-overhead project editor featuring the Left Sidebar settings, a static frame preview "
                    "with layer shortcuts, Inspector, and a virtual subtitle table without MPV playback or timeline drawing."
                ),
                when_to_use="When configuring or reviewing a video in the Performance queue before or after batch processing.",
                steps=(
                    "Configure languages, STT/OCR crop, translation, TTS voice, style, and layers.",
                    "Click Change frame to inspect a specific timestamp on the static preview.",
                    "Choose More → Back to Launcher to save configuration and return to the queue.",
                ),
                notes=(
                    "Closing with X saves and exits the app; use More → Back to Launcher to return to the queue.",
                    "Blur and Mask on the static frame are approximate; full export uses the complete FFmpeg renderer.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cửa sổ Biên tập Performance",
                location="Trình biên tập gọn nhẹ mở từ hàng đợi Performance",
                role=(
                    "Cửa sổ cấu hình nhẹ dùng khung xem một frame tĩnh, Inspector và bảng phụ đề ảo; "
                    "không khởi tạo bộ phát MPV và không vẽ timeline."
                ),
                when_to_use="Khi thiết lập hoặc xem nhanh từng video thuộc hàng đợi Performance.",
                steps=(
                    "Thiết lập ngôn ngữ, nguồn STT/vùng OCR, dịch, giọng đọc, kiểu chữ và layer.",
                    "Nhập thời điểm rồi bấm Đổi khung hình để kiểm tra frame tĩnh tại vị trí bất kỳ.",
                    "Chọn Thêm → Quay về Launcher để lưu cấu hình và quay lại hàng đợi.",
                ),
                notes=(
                    "Đóng bằng nút X sẽ lưu và thoát hẳn app; hãy dùng Thêm → Quay về Launcher để về lại danh sách.",
                    "Hiệu ứng Blur/Mask trên frame tĩnh là bản xem gần đúng; lúc xuất sẽ dùng bộ render đầy đủ.",
                ),
            ),
            locate_ids=("performance.editor",),
            related_ids=("performance.table", "launcher.queue_configure", "launcher.queue_open_quality"),
            keywords_en=("performance editor", "still preview", "change frame", "back to launcher"),
            keywords_vi=("performance", "khung hình tĩnh", "đổi khung hình", "quay về launcher"),
        ),
        _entry(
            "editor.run_all",
            "editor",
            "button",
            en=LocalizedCopy(
                title="Generate (Full Pipeline / Step-by-Step)",
                location="Editor — top header bar",
                role="Runs the localization workflow automatically (Transcript → Translate → TTS) or opens Step-by-Step controls via its dropdown arrow.",
                when_to_use="After configuring Settings, Language, and Voice for your project.",
                steps=(
                    "Click Generate to run the Full Pipeline end-to-end.",
                    "Or open the dropdown arrow to choose Step-by-Step (Run to Transcript, Import Transcript File…, Translate, or Generate Voice).",
                ),
                notes=(
                    "Does not automatically export MP4 — click Export when ready to render.",
                    "A compact non-blocking progress banner shows only the active step without hiding the video preview.",
                    "You can listen to TTS cues that have already been generated while voiceover generation is still running.",
                    "Piper voiceover generation scales adaptively across multiple workers based on available CPU cores.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tạo (Toàn bộ quy trình / Từng bước)",
                location="Trình biên tập — thanh tiêu đề phía trên",
                role="Chạy tự động chuỗi Nhận dạng → Dịch → Tạo giọng (Full Pipeline) hoặc mở menu mũi tên để chạy Từng bước.",
                when_to_use="Sau khi đã thiết lập Cài đặt, Ngôn ngữ và Giọng đọc cho dự án.",
                steps=(
                    "Bấm nút chính để chạy toàn bộ quy trình tự động.",
                    "Hoặc bấm mũi tên bên cạnh để chọn Từng bước (Chép lời, Nhập file SRT gốc…, Dịch, Tạo giọng đọc).",
                ),
                notes=(
                    "Quy trình này chuẩn bị phụ đề và giọng đọc, chưa xuất file MP4 cho đến khi bạn bấm Xuất.",
                    "Thanh tiến trình gọn, không chặn thao tác chỉ hiển thị bước đang chạy mà không che khung xem trước video.",
                    "Có thể nghe thử các câu TTS đã tạo xong ngay trong lúc quá trình tạo giọng đọc vẫn đang tiếp diễn.",
                    "Quá trình tạo giọng Piper tự động chia đa luồng (multi-worker) thích ứng theo số nhân CPU hiện có.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.run_all",),
            related_ids=("pipeline_steps.dialog", "editor.tab_language", "editor.tab_voice", "editor.export"),
            keywords_en=("generate", "run all", "full pipeline", "step-by-step", "transcript", "import srt"),
            keywords_vi=("tạo", "chạy toàn bộ", "quy trình", "từng bước", "chép lời", "nhập phụ đề"),
        ),
        _entry(
            "editor.export",
            "editor",
            "button",
            en=LocalizedCopy(
                title="Export",
                location="Editor — top header bar",
                role="Opens Export Summary to review resolution, FPS, audio mix, subtitles, and visual layers, pick a compression profile, and render the final MP4.",
                when_to_use="When subtitles, voiceover, styling, and visual layers are ready for final output.",
                steps=(
                    "Click Export to inspect the Export Summary; if disk space is low, a low disk-space warning appears before export starts.",
                    "Choose Balanced (Recommended) or Low (Fastest - Smallest File Size) compression.",
                    "Confirm to render with GPU encoding — NVIDIA NVENC, Intel QSV, or AMD AMF — with automatic libx264 CPU fallback, and watch the live frame preview while exporting.",
                ),
                notes=(
                    "You can also export video with visual layers only (Blur, Logo, Mask, Text) even with no subtitles or TTS.",
                    "GPU encoding with automatic libx264 CPU fallback applies across main export, PiP video overlays, transitions, recap, source render, and CapCut draft export.",
                    "The low disk-space warning runs before export so you can free space or pick a smaller output profile; the live frame preview updates while the export is rendering.",
                ),
            ),
            vi=LocalizedCopy(
                title="Xuất video (Export)",
                location="Trình biên tập — thanh tiêu đề phía trên",
                role="Mở bảng Tóm tắt xuất để kiểm tra độ phân giải, FPS, âm thanh, phụ đề và layer, chọn mức nén rồi render file MP4 cuối cùng.",
                when_to_use="Khi đã hoàn tất chỉnh sửa phụ đề, giọng đọc, kiểu chữ và các layer hình ảnh.",
                steps=(
                    "Bấm Xuất để xem lại thông số trong Tóm tắt xuất; nếu ổ đĩa sắp hết dung lượng, cảnh báo ổ đĩa sẽ hiện trước khi bắt đầu xuất.",
                    "Chọn hồ sơ nén Cân bằng (Khuyên dùng) hoặc Thấp (Nhanh nhất - Dung lượng nhỏ).",
                    "Xác nhận để render bằng GPU — NVIDIA NVENC, Intel QSV hoặc AMD AMF — tự động chuyển CPU libx264 khi thiếu GPU, và theo dõi khung hình live trong lúc xuất.",
                ),
                notes=(
                    "Hỗ trợ xuất video chỉ gồm các layer hình ảnh (Logo, Blur, Mask, Text) ngay cả khi không có phụ đề hay giọng đọc.",
                    "Mã hóa GPU kèm tự động chuyển CPU libx264 áp dụng cho xuất video chính, video phụ (PiP), chuyển cảnh, recap, source render và bản nháp CapCut.",
                    "Cảnh báo ổ đĩa chạy trước khi xuất để bạn kịp giải phóng dung lượng hoặc chọn mức nén nhỏ hơn; khung hình live được cập nhật liên tục trong lúc render.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.export",),
            related_ids=("editor.preview_5s", "editor.more_menu", "editor.tab_review"),
            keywords_en=("export", "render", "mp4", "nvenc", "x264", "quality profile", "qsv", "amf", "gpu", "disk space", "live preview"),
            keywords_vi=("xuất video", "render", "mp4", "nvenc", "chất lượng xuất", "qsv", "amf", "gpu", "ổ đĩa", "dung lượng", "xem live"),
        ),
        _entry(
            "editor.preview_5s",
            "editor",
            "button",
            en=LocalizedCopy(
                title="Fast Preview (5s)",
                location="Editor — top header bar",
                role="Renders a quick 5-second sample starting near the current playhead using the real FFmpeg/libass export pipeline.",
                when_to_use="Before full export to verify subtitle ASS wrapping, bilingual positioning, Blur/Mask/Layout rendering, and audio mix.",
                notes=(
                    "Applies the active Export Audio Quality, Video Layout, and subtitle display mode (Subtitled / Bilingual / No subtitles).",
                ),
            ),
            vi=LocalizedCopy(
                title="Xem trước nhanh (5s)",
                location="Trình biên tập — thanh tiêu đề phía trên",
                role="Render nhanh một đoạn mẫu 5 giây quanh vị trí playhead bằng đúng bộ xử lý FFmpeg/libass dùng khi xuất thật.",
                when_to_use="Trước khi xuất toàn bộ video để kiểm tra xuống dòng phụ đề, bố cục song ngữ, Blur/Mask/Khung hình và trộn âm thanh.",
                notes=(
                    "Áp dụng đúng thiết lập Chất lượng âm thanh xuất, Bố cục video và chế độ phụ đề đang chọn.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.preview_5s",),
            related_ids=("editor.export", "editor.tab_style", "editor.tab_layout"),
            keywords_en=("fast preview", "5s", "sample render", "check output"),
            keywords_vi=("xem trước nhanh", "5 giây", "render thử", "kiểm tra trước khi xuất"),
        ),
        _entry(
            "editor.more_menu",
            "editor",
            "button",
            en=LocalizedCopy(
                title="More Menu",
                location="Editor — top header bar (rightmost button)",
                role="Groups Settings, Export Audio (Voice/BGM/Mix), Export Resources (CapCut Draft / CapCap package), Workspace Layout switch, Clean, Feedback, and Exit/Back to Launcher.",
                when_to_use="To open App Settings, export standalone audio or a CapCut draft, switch 16:9/9:16 workspace, or return to the Launcher.",
            ),
            vi=LocalizedCopy(
                title="Menu Thêm (More)",
                location="Trình biên tập — nút ngoài cùng trên thanh tiêu đề",
                role="Tập hợp Cài đặt, Xuất âm thanh (Giọng/Nhạc nền/Mix), Xuất tài nguyên (Sang CapCut / Gói CapCap), chuyển bố cục 16:9–9:16, Dọn dẹp, Phản hồi và Thoát/Quay về Launcher.",
                when_to_use="Khi cần mở Cài đặt, xuất riêng audio, xuất bản nháp CapCut, đổi bố cục giao diện hoặc quay về Launcher.",
            ),
            parent_id="editor.window",
            locate_ids=("editor.more_menu",),
            related_ids=("settings.dialog", "editor.export", "performance.editor"),
            keywords_en=("more", "settings", "export audio", "export to capcut", "export resources", "back to launcher"),
            keywords_vi=("thêm", "cài đặt", "xuất âm thanh", "xuất sang capcut", "xuất tài nguyên", "quay về launcher"),
        ),
        _entry(
            "editor.tab_media",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Media Tab",
                location="Left Sidebar — Media",
                role="Configures output video resolution, FPS, canvas aspect ratio / custom canvas, Fit/Fill framing, and source audio preprocessing.",
                when_to_use="At project start when choosing aspect ratio (16:9, 9:16, 1:1, custom) or enabling vocal separation before transcription.",
                steps=(
                    "Choose Output Quality, Frame rate, Ratio, and Fit/Fill canvas mode (or Reset Framing).",
                    "Choose Audio Processing: Fast (recommended) or Cleaner voice (separates vocals from BGM before transcription).",
                ),
                notes=(
                    "Changing Ratio or Custom video canvas updates the export output canvas and preview framing.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Video và media (Media)",
                location="Thanh bên trái — tab Media",
                role="Thiết lập độ phân giải xuất, FPS, tỷ lệ khung hình / kích thước tùy chỉnh, chế độ Fit/Fill và tiền xử lý âm thanh đầu vào.",
                when_to_use="Khi mới mở video để chọn khung hình (16:9, 9:16, tùy chỉnh) hoặc tách giọng sạch trước khi nhận dạng.",
                steps=(
                    "Chọn Chất lượng xuất, FPS, Tỷ lệ khung hình và chế độ Fit/Fill (hoặc Đặt lại khung hình).",
                    "Chọn Xử lý âm thanh: Nhanh (khuyên dùng) hoặc Làm sạch giọng (tách lời thoại khỏi nhạc nền trước khi chép lời).",
                ),
                notes=(
                    "Thay đổi Tỷ lệ hoặc Khung hình tùy chỉnh sẽ cập nhật trực tiếp canvas xuất video và vùng hiển thị preview.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_media",),
            related_ids=("editor.tab_layout", "editor.tab_audio"),
            keywords_en=("media", "resolution", "fps", "aspect ratio", "canvas", "fit", "fill", "vocal separation"),
            keywords_vi=("media", "độ phân giải", "tỷ lệ khung hình", "canvas", "tách giọng", "tách nhạc"),
        ),
        _entry(
            "editor.tab_audio",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Audio Tab",
                location="Left Sidebar — Audio",
                role="Balances track volumes (A1 Original, TS1 Dub, A2 Music), applies Quick Mix presets, adds Music Layers, and sets Export Audio Quality.",
                when_to_use="After audio tracks exist or when adding background music and tuning dubbing vs original mix levels.",
                steps=(
                    "Optionally add an independent Music Layer.",
                    "Pick a Quick Mix Preset (Original Only, Balanced, Prefer Dub, Dub Only) or fine-tune Track Volumes directly.",
                    "Choose Export Audio Quality (High / Standard / Economy) for Export and Fast Preview.",
                ),
                notes=(
                    "Track Volumes remain authoritative over presets; A2 Music volume appears once a Music Layer is added.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Âm thanh (Audio)",
                location="Thanh bên trái — tab Âm thanh",
                role="Cân chỉnh âm lượng từng track (A1 Gốc, TS1 Giọng đọc, A2 Nhạc nền), chọn preset trộn nhanh, thêm Music Layer và chọn chất lượng audio xuất.",
                when_to_use="Khi thêm nhạc nền hoặc cân bằng độ lớn giữa giọng lồng tiếng và âm thanh gốc.",
                steps=(
                    "Có thể thêm track Nhạc nền (Music Layer) độc lập.",
                    "Chọn nhanh Quick Mix Preset hoặc kéo thanh trượt Âm lượng từng track.",
                    "Chọn Chất lượng âm thanh xuất (Cao / Chuẩn / Tiết kiệm) áp dụng cho Xuất video và Xem trước nhanh.",
                ),
                notes=(
                    "Thanh âm lượng từng track luôn có quyền ưu tiên cao hơn preset; dòng A2 Nhạc nền chỉ hiện khi đã thêm Music Layer.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_audio",),
            related_ids=("editor.tab_media", "editor.tab_voice", "editor.more_menu"),
            keywords_en=("audio", "volume", "bgm", "music layer", "mix", "dub", "a1", "a2"),
            keywords_vi=("âm thanh", "âm lượng", "nhạc nền", "trộn âm", "lồng tiếng"),
        ),
        _entry(
            "editor.tab_language",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Language Tab",
                location="Left Sidebar — Language",
                role="Sets source and target languages, controls video subtitle presentation (Subtitled, Bilingual, or No subtitles) plus secondary subtitle source, and offers Check transcript (AI) to clean OCR/ASR errors before translating.",
                when_to_use="Before running transcription/translation, or anytime you want to turn on bilingual subtitles or hide burned-in subtitles.",
                steps=(
                    "Select Original language and Translate to.",
                    "Choose Subtitles mode: Subtitled, Bilingual (main TS1 + secondary TS2), or No subtitles.",
                    "When Bilingual is selected, pick the secondary source (Original subtitles, Import SRT, or Translate to another language) and click Create / Update.",
                    "Click Check transcript (AI) to audit and clean OCR/ASR typos in the original transcript before translating.",
                ),
                notes=(
                    "Switching to No subtitles keeps TS1 subtitles, SRT, and TTS intact while hiding burned-in captions on preview and export.",
                    "Secondary subtitles never generate a second TTS voice track.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Ngôn ngữ (Language)",
                location="Thanh bên trái — tab Ngôn ngữ",
                role="Chọn ngôn ngữ gốc, ngôn ngữ đích, chế độ phụ đề trên video (Có phụ đề, Song ngữ hoặc Không phụ đề) cùng nguồn phụ đề phụ, và có nút Kiểm tra transcript (AI) để làm sạch lỗi OCR/ASR trước khi dịch.",
                when_to_use="Trước khi chạy nhận dạng/dịch, hoặc khi muốn bật phụ đề song ngữ hay ẩn chữ phụ đề khi xuất.",
                steps=(
                    "Chọn Ngôn ngữ gốc và Dịch sang.",
                    "Chọn chế độ Phụ đề: Có phụ đề, Song ngữ (TS1 chính + TS2 phụ) hoặc Không phụ đề.",
                    "Nếu chọn Song ngữ, chọn nguồn phụ đề phụ (Phụ đề gốc, Nhập SRT hoặc Dịch sang ngôn ngữ khác) rồi bấm Tạo / Cập nhật.",
                    "Bấm Kiểm tra transcript (AI) để rà soát và làm sạch lỗi OCR/ASR trong phụ đề gốc trước khi dịch.",
                ),
                notes=(
                    "Chọn Không phụ đề vẫn giữ nguyên dữ liệu TS1, SRT và giọng TTS để xử lý, chỉ ẩn chữ khi xem trước và xuất.",
                    "Phụ đề phụ TS2 không tạo thêm giọng đọc TTS thứ hai.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_language",),
            related_ids=("editor.tab_style", "editor.tab_voice", "translation_prompt.dialog"),
            keywords_en=("language", "bilingual", "no subtitles", "secondary subtitle", "ts2", "srt"),
            keywords_vi=("ngôn ngữ", "song ngữ", "không phụ đề", "phụ đề phụ", "dịch sang"),
        ),
        _entry(
            "editor.tab_characters",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Context Tab",
                location="Left Sidebar — Context",
                role="Manages speaker diarization, AI character & pronoun analysis, manual profile editing, and cross-episode Series memory.",
                when_to_use="After creating/importing a transcript when translating dialogue with multiple speakers or continuing a multi-episode series.",
                steps=(
                    "Optionally check Speaker detection and/or Context & addressing analysis, then click Analyze.",
                    "Click Review & edit to adjust character names, genders, and two-way addressing rules.",
                    "Click Series memory to link, apply, or update shared characters and terminology across episodes.",
                ),
                notes=(
                    "The checkboxes only govern the Analyze button; Full Pipeline and Performance queue reuse saved compatible analysis.",
                    "Offline Speaker detection still runs even when translation is set to Local AI, while Context & addressing analysis uses the AI for analysis & advanced tasks provider configured in Settings.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Ngữ cảnh (Context)",
                location="Thanh bên trái — tab Ngữ cảnh",
                role="Quản lý nhận diện người nói, phân tích nhân vật & quy tắc xưng hô, chỉnh sửa thủ công và Bộ nhớ series dùng chung nhiều tập.",
                when_to_use="Sau khi đã có phụ đề gốc, đặc biệt với phim/truyện nhiều nhân vật hoặc cần giữ nhất quán xưng hô qua nhiều tập.",
                steps=(
                    "Tích chọn Nhận diện người nói và/hoặc Phân tích ngữ cảnh & xưng hô rồi bấm Phân tích.",
                    "Bấm Duyệt & chỉnh sửa để sửa tên nhân vật, giới tính và quy tắc xưng hô 2 chiều.",
                    "Bấm Bộ nhớ series để liên kết, áp dụng hoặc cập nhật hồ sơ nhân vật và thuật ngữ dùng chung.",
                ),
                notes=(
                    "Hai ô tích chỉ áp dụng cho nút Phân tích; quy trình tự động chỉ dùng lại kết quả đã lưu phù hợp.",
                    "Nhận diện người nói chạy offline vẫn hoạt động bình thường ngay cả khi dịch bằng Local AI, còn Phân tích ngữ cảnh & xưng hô sẽ dùng nhà cung cấp AI cho phân tích & tác vụ nâng cao đã cấu hình trong Cài đặt.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_characters",),
            related_ids=("character_editor.dialog", "series_memory.dialog", "context_review.dialog"),
            keywords_en=("context", "characters", "pronouns", "speaker detection", "diarization", "series memory"),
            keywords_vi=("ngữ cảnh", "nhân vật", "xưng hô", "người nói", "bộ nhớ series", "phân vai"),
        ),
        _entry(
            "editor.tab_voice",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Voice Tab",
                location="Left Sidebar — Voice",
                role="Selects the TTS engine (Piper, VieNeu, OmniVoice, CapCut, ElevenLabs), voice model, cloning, per-speaker voice assignments, and timing sync mode.",
                when_to_use="Whenever generating dubbed voiceovers or adjusting speech speed and Fit Voice behavior.",
                steps=(
                    "Select a Voice engine and Voice model (or click + Clone Voice when supported).",
                    "Click Preview Selected Voice to audition a short sample in the output language.",
                    "Pick a Voice timing synchronization mode (Off, Smart, Timeline Priority, Force Fit, or Reading Rhythm) and assign Detected Speakers if diarized.",
                ),
                notes=(
                    "Thai with ElevenLabs requires Eleven v3; Korean and Russian currently require ElevenLabs unless a local voice is added.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Giọng đọc (Voice)",
                location="Thanh bên trái — tab Giọng đọc",
                role="Chọn bộ máy TTS (Piper, VieNeu, OmniVoice, CapCut, ElevenLabs), mẫu giọng, nhân bản giọng, gán giọng theo người nói và đồng bộ thời gian.",
                when_to_use="Khi tạo thuyết minh/lồng tiếng hoặc điều chỉnh tốc độ đọc và cơ chế Fit Voice.",
                steps=(
                    "Chọn Bộ máy giọng đọc và Giọng đọc (hoặc bấm + Nhân bản giọng nếu engine hỗ trợ).",
                    "Bấm Nghe thử giọng đã chọn để kiểm tra trước khi tạo toàn bộ.",
                    "Chọn chế độ Đồng bộ thời gian giọng (Tắt, Thông minh, Ưu tiên Timeline, Ép khớp hoặc Nhịp đọc) và gán giọng cho từng người nói nếu đã phân vai.",
                ),
                notes=(
                    "Tiếng Thái trên ElevenLabs cần chọn model Eleven v3 trong Cài đặt.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_voice",),
            related_ids=("editor.tab_language", "editor.tab_characters", "settings.dialog"),
            keywords_en=("voice", "tts", "piper", "vieneu", "omnivoice", "elevenlabs", "capcut", "clone", "fit voice"),
            keywords_vi=("giọng đọc", "tts", "lồng tiếng", "nhân bản giọng", "piper", "vieneu", "omnivoice", "fit voice"),
        ),
        _entry(
            "editor.tab_style",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Style Tab",
                location="Left Sidebar — Style",
                role="Controls subtitle presets (TikTok, YouTube, Short, Custom), personal saved style presets, font, size, colors, background box, single-line mode, keyword highlight, and animations.",
                when_to_use="When styling main or secondary subtitles, saving reusable presets, or tuning readability.",
                steps=(
                    "Pick a base preset or configure Font, Size, Text Color, Outline, Background, Position, and Animation.",
                    "In Bilingual mode, switch between Main and Secondary subtitle styles independently (or copy/swap positions).",
                    "Use + Save This Style and My Presets to reuse custom looks across projects.",
                ),
                notes=(
                    "Disabled when No subtitles mode is active, without erasing saved style settings.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Kiểu chữ (Style)",
                location="Thanh bên trái — tab Kiểu chữ",
                role="Tùy chỉnh mẫu chữ (TikTok, YouTube, Short, Tùy chỉnh), lưu bộ kiểu cá nhân, font, cỡ chữ, màu, hộp nền, phụ đề 1 dòng, tô màu từ khóa và animation.",
                when_to_use="Khi thiết kế giao diện phụ đề chính/phụ, lưu mẫu dùng lại hoặc bật chế độ một dòng Netflix.",
                steps=(
                    "Chọn mẫu có sẵn hoặc mở từng mục Font, Cỡ chữ, Vị trí, Nền và Hiệu ứng.",
                    "Khi bật Song ngữ, chọn riêng Kiểu phụ đề chính / Kiểu phụ đề phụ (hoặc sao chép / hoán đổi vị trí).",
                    "Bấm + Lưu kiểu này và dùng Preset của tôi để áp dụng cho các dự án sau.",
                ),
                notes=(
                    "Bảng kiểu bị vô hiệu hóa khi đang chọn Không phụ đề nhưng không làm mất cấu hình đã lưu.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_style",),
            related_ids=("editor.tab_language", "editor.preview_5s", "editor.tab_review"),
            keywords_en=("style", "font", "presets", "karaoke", "highlight", "animation", "single line", "background"),
            keywords_vi=("kiểu chữ", "font", "màu chữ", "hiệu ứng", "một dòng", "nền phụ đề", "lưu kiểu"),
        ),
        _entry(
            "editor.tab_layout",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Video Layout Tab",
                location="Left Sidebar — Video Layout",
                role="Applies built-in framing templates (Hook + Subtitles, Title + Part, Cinema Frame) or saves and reuses custom multi-layer layouts across projects.",
                when_to_use="When framing videos with top/bottom headers, custom backgrounds, rounded corners, drop shadows, or reusable channel templates.",
                steps=(
                    "Pick a built-in template or a saved personal layout, edit text/background/margins/corners, then click Apply Layout.",
                    "Click Save current layout to store ratio, Fit/Fill, framing, visual layers, and subtitle styles for future projects.",
                    "Click Remove layout (or Apply Free) to clear template-generated layers while keeping manual layers.",
                ),
                notes=(
                    "Saved layouts replace personal logo/background image paths with bundled placeholders; use Replace Image in Inspector after applying.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Bố cục video (Video Layout)",
                location="Thanh bên trái — tab Bố cục video",
                role="Áp dụng mẫu khung dựng sẵn (Hook + Phụ đề, Tiêu đề + Part, Khung điện ảnh) hoặc lưu và dùng lại bố cục cá nhân gồm cả layer và kiểu chữ.",
                when_to_use="Khi cần thêm tiêu đề trên/dưới, nền mờ, bo góc, đổ bóng cho khung video hoặc lưu mẫu kênh dùng lại.",
                steps=(
                    "Chọn mẫu dựng sẵn hoặc mẫu cá nhân đã lưu, chỉnh chữ/nền/lề/bo góc rồi bấm Áp dụng bố cục.",
                    "Bấm Lưu bố cục hiện tại để ghi lại tỷ lệ, Fit/Fill, vị trí video, các layer và kiểu hai phụ đề.",
                    "Bấm Gỡ bố cục để bỏ các layer do mẫu tạo nhưng vẫn giữ lại các layer bạn tự thêm.",
                ),
                notes=(
                    "Ảnh logo/nền trong mẫu cá nhân dùng ảnh mẫu đi kèm; sau khi áp dụng hãy chọn layer và bấm Đổi ảnh trong Inspector.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_layout",),
            related_ids=("editor.tab_media", "editor.preview_tools", "editor.preview_5s"),
            keywords_en=("video layout", "template", "hook", "part", "cinema", "save layout", "background"),
            keywords_vi=("bố cục video", "mẫu khung", "hook", "tiêu đề", "khung điện ảnh", "lưu bố cục"),
        ),
        _entry(
            "editor.tab_sequence",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Opening and ending",
                location="Left Sidebar — Opening and ending",
                role=(
                    "Builds an optional opening and ending around the main video: cover image, trailer, "
                    "intro, and outro, with transitions between adjacent parts."
                ),
                when_to_use=(
                    "When adding a cover, trailer, intro, or outro, arranging their order, or previewing "
                    "added clips and transitions before export."
                ),
                steps=(
                    "Enable only the parts you need — cover, trailer, intro, or outro — choose each source and preset. Use the ↑ ↓ buttons on the rows in the left Opening and ending panel to reorder Cover image, Trailer, and Intro even while a part is off, or drag to reorder; Outro stays fixed at the end. All parts are off by default.",
                    "Capture or export an optional cover image (JPG/PNG) without enabling the cover part; when enabled, the cover can also be inserted at the start of the video.",
                    "Select a part to edit it in the Inspector, or click the ◇ diamond between adjacent parts to set the transition (Straight cut, Fade, Fade through black/white, or Dissolve), duration, Audio crossfade, or Apply to all.",
                    "Use the shared preview to watch one part with Preview clip, click Preview added clips to play only the enabled extra clips (skipping the main video and cutting straight between the opening and outro), or use the ◇ diamonds to preview the actual joins with the main video separately. Click Export to render the main video with all enabled extra clips and transitions.",
                ),
                notes=(
                    "In the Trailer Inspector, the Trailer source dropdown selects Main video for manually marked or AI-suggested scenes, or External video for a ready-made trailer file that can be trimmed, volume-adjusted, set to Fit/Fill, and previewed. For Main video, scenes can be marked manually on the timeline, trimmed, reordered, or removed, with original/dub audio and trailer subtitles toggled. AI scene suggestions run only on request, stay in a draft, and must be reviewed and accepted or discarded before replacing an existing trailer.",
                    "The timeline stays on the original video time; assembled timing applies to sequence previews and export. Export still includes the main video; with every part off, export follows the existing main-video flow.",
                    "Each extra row shows its duration. Total added duration counts only enabled extra clips, matching Preview added clips: overlaps are subtracted and main joins are excluded.",
                ),
            ),
            vi=LocalizedCopy(
                title="Mở đầu và kết thúc",
                location="Thanh bên trái — tab Mở đầu và kết thúc",
                role=(
                    "Dựng phần mở đầu và kết thúc tùy chọn quanh video chính: ảnh bìa, trailer, intro và "
                    "outro, kèm chuyển cảnh giữa các phần liền kề."
                ),
                when_to_use=(
                    "Khi muốn thêm ảnh bìa, trailer, intro hoặc outro, sắp xếp thứ tự hoặc xem trước các "
                    "phần ghép và chuyển cảnh trước khi xuất video."
                ),
                steps=(
                    "Chỉ bật những phần cần dùng — Ảnh bìa, Trailer, Intro hoặc Outro — chọn nguồn và preset cho từng phần. Dùng nút ↑ ↓ trên các hàng ở bảng Mở đầu và kết thúc bên trái để đổi thứ tự Ảnh bìa, Trailer và Intro ngay cả khi phần đó đang tắt, hoặc kéo thả để đổi thứ tự; Outro luôn cố định ở cuối. Mặc định tất cả đều tắt.",
                    "Có thể lấy khung hình hoặc xuất ảnh bìa tùy chọn (JPG/PNG) mà không cần bật phần Ảnh bìa; khi bật, ảnh bìa cũng có thể được chèn vào đầu video.",
                    "Chọn một phần để chỉnh trong Inspector, hoặc bấm ký hiệu ◇ (hình thoi) giữa hai phần liền kề để đặt chuyển cảnh (Cắt thẳng, Mờ dần, chuyển qua đen/trắng hoặc Hòa tan), thời lượng, Hòa âm giữa hai đoạn hoặc Áp dụng tất cả.",
                    "Dùng vùng xem trước chung để xem riêng từng phần bằng Xem trước đoạn, bấm Xem trước phần ghép để chỉ phát các phần thêm đang bật (bỏ qua video chính và cắt thẳng giữa phần mở đầu và outro), hoặc dùng ký hiệu ◇ để xem trước riêng các điểm nối thực với video chính. Bấm Xuất để render video chính cùng mọi phần thêm và chuyển cảnh đang bật.",
                ),
                notes=(
                    "Trong Inspector của Trailer, danh sách Nguồn trailer chọn Video chính để dùng cảnh đánh dấu thủ công hoặc AI gợi ý, hoặc Video bên ngoài cho tệp trailer có sẵn; tệp này có thể cắt, chỉnh âm lượng, chọn Fit/Fill và xem trước. Với Video chính, có thể đánh dấu cảnh thủ công trên timeline, cắt, sắp xếp lại hoặc xóa, chọn tiếng gốc/lồng tiếng và bật/tắt phụ đề trailer. AI chỉ gợi ý cảnh khi được yêu cầu; kết quả ở dạng bản nháp và phải được duyệt, chấp nhận hoặc bỏ trước khi thay trailer hiện có.",
                    "Timeline chính vẫn theo thời gian video gốc; thời gian bản ghép chỉ dùng khi xem trước chuỗi và xuất video. Xuất video vẫn luôn gồm video chính; khi tắt hết các phần, xuất video theo luồng video chính hiện tại.",
                    "Mỗi hàng phần thêm hiển thị thời lượng của phần đó. Tổng thời lượng phần ghép chỉ tính các phần thêm đang bật, giống Xem trước phần ghép: trừ phần chồng lấn và không tính các điểm nối với video chính.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_sequence",),
            related_ids=(
                "editor.tab_layout",
                "editor.inspector",
                "editor.preview_tools",
                "editor.timeline",
                "editor.export",
            ),
            keywords_en=(
                "opening and ending", "sequence", "cover", "thumbnail", "capture", "export cover",
                "trailer", "trailer source", "external video", "manual", "ai", "review", "intro", "outro", "transition", "diamond",
                "inspector", "preview added clips", "main video", "total added duration", "duration", "export",
            ),
            keywords_vi=(
                "mở đầu và kết thúc", "chuỗi", "ảnh bìa", "thumbnail", "chụp khung hình", "xuất ảnh bìa",
                "trailer", "nguồn trailer", "video bên ngoài", "thủ công", "ai", "duyệt", "intro", "outro", "chuyển cảnh", "hình thoi",
                "inspector", "xem trước phần ghép", "phần thêm", "video chính", "tổng thời lượng phần ghép", "thời lượng", "xuất video",
            ),
        ),
        _entry(
            "editor.tab_summary",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Summary Tab",
                location="Left Sidebar — Summary",
                role="Generates AI video summaries, viral hook suggestions, and multi-scene recap scripts, and launches Recap Studio to assemble recap clips and narration.",
                when_to_use="After a transcript exists when you want an overview, hook ideas, or a condensed recap video.",
                steps=(
                    "Generate a video summary or hook ideas from the transcript using the configured AI provider.",
                    "Select a target duration and click Create recap script to draft scene-by-scene narration.",
                    "Open Recap studio to trim source scene ranges, generate recap voice, preview, and export.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Tóm tắt (Summary)",
                location="Thanh bên trái — tab Tóm tắt",
                role="Tạo bản tóm tắt nội dung bằng AI, gợi ý câu hook mở đầu và kịch bản recap nhiều cảnh, đồng thời mở Studio Tóm tắt để dựng video recap.",
                when_to_use="Sau khi đã có phụ đề gốc, khi cần tóm tắt nhanh, lấy ý tưởng hook hoặc làm video review/recap ngắn.",
                steps=(
                    "Tạo tóm tắt hoặc gợi ý hook từ phụ đề bằng dịch vụ AI đang cấu hình.",
                    "Chọn thời lượng mục tiêu rồi bấm Tạo kịch bản tóm tắt để sinh lời dẫn theo từng cảnh.",
                    "Mở Studio Tóm tắt để cắt đoạn cảnh nguồn, tạo giọng đọc recap, xem thử và xuất video.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_summary",),
            related_ids=("recap_studio.dialog", "settings.dialog"),
            keywords_en=("summary", "hooks", "recap", "script", "narration"),
            keywords_vi=("tóm tắt", "hook", "recap", "kịch bản", "lời dẫn"),
        ),
        _entry(
            "editor.tab_review",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Result assessment Tab",
                location="Left Sidebar — Result assessment",
                role="Scans subtitles, voice timing, visual layers, and project resources for quality issues, and links to detailed inspection and AI shortening.",
                when_to_use="Before exporting, to spot overly fast reading speeds, voice overlaps, text overflow, missing files, or out-of-canvas layers.",
                steps=(
                    "Click Assess to run background checks on current subtitles, TTS timing, and layers.",
                    "Review counts for Needs review and Suggestions, then open Details or AI Shortening.",
                ),
                notes=(
                    "Assessment is advisory only: it never blocks Export and never alters subtitle text or timings automatically.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Đánh giá kết quả (Result assessment)",
                location="Thanh bên trái — tab Đánh giá kết quả",
                role="Quét kiểm tra chất lượng phụ đề, thời lượng giọng đọc, layer hình ảnh và tài nguyên dự án, dẫn tới cửa sổ chi tiết và Rút gọn bằng AI.",
                when_to_use="Trước khi xuất video, để phát hiện câu đọc quá nhanh, giọng chồng nhau, chữ tràn khung hoặc layer nằm ngoài canvas.",
                steps=(
                    "Bấm Đánh giá để kiểm tra dữ liệu phụ đề, giọng và layer hiện tại.",
                    "Xem số mục Cần xem lại / Gợi ý rồi mở bảng chi tiết hoặc chọn câu để Rút gọn bằng AI.",
                ),
                notes=(
                    "Kết quả chỉ mang tính tham khảo: không chặn nút Xuất và không tự ý sửa nội dung hay timing.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_review",),
            related_ids=("result_review.dialog", "subtitle_shortening.dialog", "editor.export"),
            keywords_en=("result assessment", "review", "qc", "overflow", "cps", "voice overlap"),
            keywords_vi=("đánh giá kết quả", "kiểm tra lỗi", "chữ tràn", "tốc độ đọc", "chồng giọng"),
        ),
        _entry(
            "editor.tab_advanced",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Advanced Tab",
                location="Left Sidebar — Advanced",
                role="Displays live runtime logs for transcription, translation, TTS, and export, with Export Logs and Clear Logs actions.",
                when_to_use="When diagnosing errors, checking CapCut PC/Browser AI/CUDA diagnostics, or attaching logs to a bug report.",
            ),
            vi=LocalizedCopy(
                title="Tab Nâng cao (Advanced)",
                location="Thanh bên trái — tab Nâng cao",
                role="Hiển thị nhật ký chạy thời gian thực (runtime log) của chép lời, dịch, TTS và xuất video cùng nút Xuất log và Xóa log.",
                when_to_use="Khi cần kiểm tra chi tiết lỗi kết nối CapCut PC, Browser AI, CUDA hoặc gửi log hỗ trợ.",
            ),
            parent_id="editor.window",
            locate_ids=("editor.tab_advanced",),
            related_ids=("editor.more_menu", "settings.dialog"),
            keywords_en=("advanced", "logs", "runtime log", "diagnostics", "export logs", "debug"),
            keywords_vi=("nâng cao", "log", "nhật ký", "chẩn đoán lỗi", "xuất log"),
        ),
        _entry(
            "editor.preview_tools",
            "editor",
            "panel",
            en=LocalizedCopy(
                title="Preview & Visual Layer Tools",
                location="Editor — Preview panel and toolbar",
                role="Plays video via MPV/Qt, allows paused drag-and-drop framing and subtitle positioning, and provides shortcuts for Blur, Logo, Mask, Text, Background, Video Overlay (PiP), OCR region, and OCR Translate.",
                when_to_use="When positioning overlays on the video canvas, adding a PiP video overlay with live Chroma Key, adjusting the OCR subtitle crop box, or quickly translating on-screen text.",
                steps=(
                    "Use playback controls, zoom/fit framing, or Large Frame Preview to inspect pixels.",
                    "Click Blur, Logo, Mask, Text, Background, or Video Overlay (PiP) (or the vertical toolbar in 9:16 Portrait mode) to add timed layers.",
                    "Pause and select a subtitle or visual layer to drag/resize it directly on the preview, including dragging and resizing PiP video overlays on the canvas with live Chroma Key (green screen removal) preview.",
                ),
                notes=(
                    "OCR Translate captures visible frame text independently without modifying project subtitles or timeline data.",
                    "Chroma Key applies live in the preview so you can tune green screen removal before export.",
                ),
            ),
            vi=LocalizedCopy(
                title="Khung xem trước & Công cụ Layer",
                location="Trình biên tập — Khung Preview và thanh công cụ dưới/cạnh preview",
                role="Phát video mượt bằng MPV/Qt, cho phép kéo thả khung hình và vị trí chữ khi tạm dừng, đồng thời có nút thêm Blur, Logo, Mask, Text, Nền, Video phụ (PiP), vùng OCR và OCR Translate.",
                when_to_use="Khi căn vị trí các lớp phủ trên màn hình, thêm video phụ (PiP) kèm xem trước Chroma Key trực tiếp, chỉnh vùng quét OCR hoặc dịch nhanh chữ trên khung hình.",
                steps=(
                    "Dùng nút phát, tua khung hình hoặc Mở xem khung hình lớn để soi chi tiết.",
                    "Bấm Blur, Logo, Mask, Text, Nền hoặc Video phụ (PiP) (hoặc thanh dọc ở bố cục 9:16) để thêm layer.",
                    "Tạm dừng video và chọn câu/layer để kéo chỉnh vị trí trực tiếp trên preview, bao gồm kéo và thu phóng video phụ (PiP) trên khung hình với xem trước Chroma Key (xóa phông xanh) trực tiếp.",
                ),
                notes=(
                    "OCR Translate chỉ chụp dịch nhanh trên frame hiện tại, không làm thay đổi phụ đề hay dữ liệu timeline.",
                    "Chroma Key được xử lý trực tiếp trong khung xem trước để bạn tinh chỉnh xóa phông xanh trước khi xuất video.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.preview_tools",),
            related_ids=("editor.inspector", "editor.timeline", "editor.tab_layout"),
            keywords_en=("preview", "mpv", "blur", "blur layer", "logo", "mask", "text", "background", "ocr translate", "drag", "pip", "video overlay", "chroma key", "green screen"),
            keywords_vi=("preview", "xem trước", "blur", "lớp làm mờ", "logo", "mask", "text", "nền", "ocr", "kéo thả", "pip", "video phụ", "xóa phông xanh", "chroma key"),
        ),
        _entry(
            "editor.timeline",
            "editor",
            "panel",
            en=LocalizedCopy(
                title="Multi-Track Timeline",
                location="Editor — bottom panel in Quality mode",
                role="Edits timing, splits, trims, locks, and track rows across Video (V1), Audio (A1), Music, Main/Secondary Subtitles, PiP Video Overlay (P1 PiP), Blur, Logo, Mask, Text, and Background.",
                when_to_use="When aligning subtitle cues to speech, organizing multi-row segments, trimming visual layers, or selecting a range for partial re-transcription.",
                steps=(
                    "Scrub the ruler to seek preview; drag segment edges to adjust timing or split at the playhead.",
                    "Shift + drag on the ruler to select a range, then use Alt: OCR/Whisper to re-transcribe only a problematic interval.",
                    "Right-click a V1 Video or A1 Audio clip to open the context menu for Split, Insert Video Clip, Transitions, Freeze Frame, Speed, Volume, Merge, and Delete.",
                    "Scroll the mouse wheel over the timeline to zoom in/out, and toggle compact track density to fit more tracks on screen; insert PiP clips on the P1 PiP track.",
                    "Toggle Mute, Hide, or Lock in a track header to protect finished tracks from accidental edits.",
                ),
                notes=(
                    "Compact track density keeps all tracks readable on smaller screens while preserving the same editing behavior.",
                ),
            ),
            vi=LocalizedCopy(
                title="Timeline nhiều track",
                location="Trình biên tập — khu vực phía dưới ở chế độ Quality",
                role="Chỉnh thời điểm, cắt ghép, kéo dài, khóa và sắp xếp các track Video (V1), Âm thanh gốc (A1), Nhạc nền, Phụ đề chính/phụ, Video phụ (P1 PiP), Blur, Logo, Mask, Text và Nền.",
                when_to_use="Khi căn khớp phụ đề với lời thoại, chỉnh thời lượng các lớp hình ảnh hoặc khoanh vùng nhận dạng lại một đoạn.",
                steps=(
                    "Kéo playhead trên thước thời gian để tua; kéo mép segment để đổi độ dài hoặc cắt tại playhead.",
                    "Shift + kéo trên thước thời gian để chọn một khoảng, rồi dùng Alt: OCR/Whisper để chỉ chép lời lại đoạn bị lỗi.",
                    "Bấm chuột phải vào clip V1 Video hoặc A1 Audio để mở menu ngữ cảnh gồm Tách (Split), Chèn video (Insert Video Clip), Chuyển cảnh (Transitions), Đóng băng khung hình (Freeze Frame), Tốc độ (Speed), Âm lượng (Volume), Gộp (Merge) và Xóa (Delete).",
                    "Cuộn con lăn chuột trên timeline để thu phóng (zoom) và bật mật độ track gọn (compact track density) để hiển thị nhiều track hơn; chèn clip video phụ vào track P1 PiP.",
                    "Dùng nút Tắt tiếng, Ẩn hoặc Khóa ở đầu mỗi track để tránh chỉnh nhầm.",
                ),
                notes=(
                    "Mật độ track gọn giúp vẫn đọc rõ mọi track trên màn hình nhỏ mà không thay đổi cách thao tác.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.timeline",),
            related_ids=("editor.inspector", "editor.preview_tools", "editor.window"),
            keywords_en=("timeline", "tracks", "ts1", "ts2", "split", "lock", "select range", "scrub", "pip", "p1 pip", "right click", "shift drag", "freeze frame", "transition", "zoom"),
            keywords_vi=("timeline", "track", "cắt đoạn", "khóa track", "chọn khoảng", "thước thời gian", "pip", "p1 pip", "chuột phải", "shift kéo", "đóng băng khung hình", "chuyển cảnh", "zoom"),
        ),
        _entry(
            "editor.inspector",
            "editor",
            "panel",
            en=LocalizedCopy(
                title="Layer & Subtitle Inspector",
                location="Editor — right-hand side panel",
                role="Edits properties of the selected timeline item: original/translated text, speaker, speed, in-place TTS regeneration, timing restore, Video Overlay (PiP) properties, A1 Audio, or Blur/Logo/Mask/Text/Background settings.",
                when_to_use="After selecting any subtitle cue or layer on the Timeline (or row in Performance) to modify its text, voice, or visual attributes.",
                steps=(
                    "Select a Main (TS1) or Secondary (TS2) subtitle, a visual/audio layer, a PiP Video Overlay on P1 PiP, or an A1 Audio clip.",
                    "Edit text, speaker, voice speed, opacity, blur strength, coordinates, or keyframes.",
                    "For a Video Overlay (PiP), tune position, scale, opacity, Chroma Key, and PiP audio volume/mute; for an A1 Audio clip, adjust volume and mute.",
                    "Click Regenerate TTS on an edited TS1 cue to update just that line's voiceover, or Restore timing to revert to the last pipeline timing.",
                ),
                notes=(
                    "A1 Audio inspector controls the original audio track, while PiP audio volume/mute controls only the inserted video overlay's sound.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bảng thuộc tính (Inspector)",
                location="Trình biên tập — bảng bên phải khung preview",
                role="Chỉnh chi tiết đối tượng đang chọn: lời gốc/lời dịch, người nói, tốc độ đọc, Tạo lại TTS tức thì, Khôi phục thời gian, thuộc tính Video phụ (PiP), âm thanh A1, hoặc thông số Blur/Logo/Mask/Text/Nền.",
                when_to_use="Khi cần sửa nội dung câu phụ đề, đổi người nói, tạo lại giọng một câu hoặc tinh chỉnh tọa độ và thông số layer.",
                steps=(
                    "Chọn một câu phụ đề chính/phụ, một layer hình ảnh/âm thanh, video phụ (PiP) trên track P1 PiP hoặc clip âm thanh A1.",
                    "Sửa nội dung, người nói, tốc độ, độ mờ, tọa độ hoặc keyframe.",
                    "Với Video phụ (PiP), chỉnh vị trí, tỉ lệ (scale), độ mờ (opacity), Chroma Key và âm lượng/tắt tiếng âm thanh PiP; với clip âm thanh A1, chỉnh âm lượng và tắt tiếng.",
                    "Bấm Tạo lại TTS trên câu TS1 vừa sửa để tổng hợp lại riêng câu đó, hoặc Khôi phục thời gian về mốc sau lần chạy quy trình gần nhất.",
                ),
                notes=(
                    "Inspector âm thanh A1 điều khiển track tiếng gốc, còn âm lượng/tắt tiếng của PiP chỉ điều khiển âm thanh của video phụ đã chèn.",
                ),
            ),
            parent_id="editor.window",
            locate_ids=("editor.inspector",),
            related_ids=("editor.timeline", "editor.preview_tools", "performance.table"),
            keywords_en=("inspector", "regenerate tts", "restore timing", "speaker", "keyframe", "edit subtitle", "pip", "video overlay", "chroma key", "a1 audio"),
            keywords_vi=("inspector", "thuộc tính", "tạo lại tts", "khôi phục thời gian", "sửa phụ đề", "pip", "video phụ", "xóa phông xanh", "âm thanh a1"),
        ),
        _entry(
            "editor.subtitle_inspector_tabs",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Subtitle Inspector — 3 Tabs (List / Edit / Tools)",
                location="Editor — right-hand Subtitle Inspector after selecting a TS1/TS2 subtitle",
                role=(
                    "Splits subtitle editing into three focused tabs: List for a virtualized full-height cue "
                    "list with quick search/filter, Edit for the active cue card and voice regeneration, "
                    "and Tools for batch actions including Find & Replace All."
                ),
                when_to_use="When proofreading long projects, jumping between cues, or finding and batch-fixing subtitle text.",
                steps=(
                    "Open List to browse all cues and use the quick search box or All / Needs TTS / Extended filter.",
                    "Open Edit to change the selected cue's text, timing, speaker, or speed and regenerate its voice in place.",
                    "Open Tools for Find & Replace All, Import SRT, Auto-Fit All Voice, and Revert All Freezes.",
                ),
                notes=(
                    "The active cue card in Edit stays persistent while scrubbing, reducing list rebuilds and playback stutter.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bảng kiểm tra phụ đề — 3 tab (Danh sách / Chỉnh sửa / Công cụ)",
                location="Trình biên tập — bảng phụ đề bên phải sau khi chọn câu TS1/TS2",
                role=(
                    "Chia việc sửa phụ đề thành ba tab riêng: Danh sách với danh sách câu ảo hóa toàn chiều "
                    "cao kèm tìm kiếm/lọc nhanh, Chỉnh sửa cho câu đang chọn và tạo lại giọng, và Công cụ "
                    "cho các thao tác hàng loạt gồm Tìm & thay thế tất cả."
                ),
                when_to_use="Khi rà soát dự án dài, chuyển nhanh giữa các câu hoặc tìm và sửa hàng loạt nội dung phụ đề.",
                steps=(
                    "Mở Danh sách để duyệt toàn bộ câu và dùng ô tìm kiếm nhanh hoặc bộ lọc Tất cả / Chờ tạo TTS / Kéo dài.",
                    "Mở Chỉnh sửa để đổi nội dung, thời gian, người nói hoặc tốc độ của câu đang chọn và tạo lại giọng ngay tại chỗ.",
                    "Mở Công cụ để dùng Tìm & thay thế tất cả, Nhập SRT, Khớp giọng đọc toàn bộ và Hoàn tác toàn bộ đóng băng.",
                ),
                notes=(
                    "Thẻ câu đang chọn trong Chỉnh sửa được giữ ổn định khi tua video, giúp danh sách không dựng lại và phát mượt hơn.",
                ),
            ),
            parent_id="editor.inspector",
            locate_ids=("editor.inspector",),
            related_ids=(
                "editor.inspector",
                "editor.timeline",
                "editor.subtitle_list_tab",
                "editor.subtitle_edit_tab",
                "editor.subtitle_tools_tab",
            ),
            keywords_en=("subtitle inspector", "3 tabs", "list", "edit", "tools", "subtitle panel", "cue editor"),
            keywords_vi=("bảng kiểm tra phụ đề", "3 tab", "danh sách", "chỉnh sửa", "công cụ", "bảng phụ đề"),
        ),
        _entry(
            "editor.subtitle_list_tab",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="List Tab (Search, Filter & Virtualized Cue List)",
                location="Subtitle Inspector → List",
                role=(
                    "Displays a virtualized full-height cue list built for long projects, with a quick search "
                    "box and filter modes: All, Needs TTS, and Extended (cues with extended/frozen video time)."
                ),
                when_to_use="When scanning many subtitle cues, locating specific text or speakers, or isolating cues that need TTS or have timeline extensions.",
                steps=(
                    "Type in the quick search box to match translated text, original text, speaker, or cue number (#1, #2, ...).",
                    "Pick a filter: All, Needs TTS (dirty cues awaiting voice regeneration), or Extended (cues with extended duration).",
                    "Single-click a cue to select and seek; double-click it to jump to its details in the Edit tab.",
                ),
                notes=(
                    "With an empty search and All selected, the list mirrors every cue; filters combine with the search query.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Danh sách (tìm kiếm, lọc & danh sách câu ảo hóa)",
                location="Bảng kiểm tra phụ đề → Danh sách",
                role=(
                    "Hiển thị danh sách câu ảo hóa toàn chiều cao cho dự án dài, kèm ô tìm kiếm nhanh và "
                    "các bộ lọc: Tất cả, Chờ tạo TTS và Kéo dài (câu có thời lượng video được kéo dài/đóng băng)."
                ),
                when_to_use="Khi duyệt nhiều câu phụ đề, tìm nội dung hoặc người nói cụ thể, hoặc lọc riêng câu cần tạo TTS hay đã kéo dài timeline.",
                steps=(
                    "Nhập vào ô tìm kiếm nhanh để khớp lời dịch, lời gốc, người nói hoặc số thứ tự câu (#1, #2, ...).",
                    "Chọn bộ lọc: Tất cả, Chờ tạo TTS (câu đã sửa chưa tạo lại giọng) hoặc Kéo dài (câu có thời lượng mở rộng).",
                    "Bấm một câu để chọn và tua tới; nhấp đúp để mở chi tiết câu đó ở tab Chỉnh sửa.",
                ),
                notes=(
                    "Khi ô tìm kiếm trống và chọn Tất cả, danh sách hiển thị đầy đủ mọi câu; bộ lọc kết hợp cùng từ khóa tìm kiếm.",
                ),
            ),
            parent_id="editor.subtitle_inspector_tabs",
            locate_ids=("editor.inspector",),
            related_ids=(
                "editor.subtitle_inspector_tabs",
                "editor.subtitle_edit_tab",
                "editor.subtitle_tools_tab",
                "editor.timeline",
            ),
            keywords_en=("list tab", "virtualized", "search", "filter", "needs tts", "extended", "seek"),
            keywords_vi=("tab danh sách", "ảo hóa", "tìm kiếm", "bộ lọc", "chờ tạo tts", "kéo dài", "tua"),
        ),
        _entry(
            "editor.subtitle_edit_tab",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Edit Tab (Per-Cue Editing & Voice Regeneration)",
                location="Subtitle Inspector → Edit",
                role=(
                    "Shows the active cue card with text, timing, speaker, voice/speed, Restore timing, "
                    "and Regenerate voice, plus ◀ / ▶ buttons to move between cues without rebuilding the list."
                ),
                when_to_use="When fixing a specific subtitle cue's wording, speaker, speed, or timing, or regenerating just that cue's TTS.",
                steps=(
                    "Click ◀ or ▶ in the header to step to the previous or next cue.",
                    "Edit the cue text, timing, speaker, voice, or speed in the active card.",
                    "Click Regenerate voice to re-synthesize only this cue in place, or Restore timing to revert timing to the last pipeline run.",
                ),
                notes=(
                    "Double-clicking a row in the List tab jumps straight to that cue's Edit details.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Chỉnh sửa (sửa từng câu & tạo lại giọng)",
                location="Bảng kiểm tra phụ đề → Chỉnh sửa",
                role=(
                    "Hiển thị thẻ câu đang chọn với nội dung, thời gian, người nói, giọng/tốc độ, Khôi phục "
                    "thời gian và Tạo lại giọng, cùng nút ◀ / ▶ để chuyển câu mà không dựng lại danh sách."
                ),
                when_to_use="Khi sửa lời, người nói, tốc độ hay mốc thời gian của một câu cụ thể, hoặc tạo lại TTS riêng cho câu đó.",
                steps=(
                    "Bấm ◀ hoặc ▶ ở đầu bảng để tới câu trước hoặc câu tiếp theo.",
                    "Sửa nội dung, thời gian, người nói, giọng đọc hoặc tốc độ ngay trong thẻ câu đang chọn.",
                    "Bấm Tạo lại giọng để tổng hợp lại riêng câu này, hoặc Khôi phục thời gian để trả mốc thời gian về lần chạy quy trình gần nhất.",
                ),
                notes=(
                    "Nhấp đúp một dòng ở tab Danh sách sẽ chuyển thẳng tới chi tiết câu đó ở Chỉnh sửa.",
                ),
            ),
            parent_id="editor.subtitle_inspector_tabs",
            locate_ids=("editor.inspector",),
            related_ids=(
                "editor.subtitle_inspector_tabs",
                "editor.subtitle_list_tab",
                "editor.tab_voice",
                "normalizer_dict.dialog",
            ),
            keywords_en=("edit tab", "per cue", "previous", "next", "regenerate voice", "restore timing", "tts"),
            keywords_vi=("tab chỉnh sửa", "từng câu", "câu trước", "câu tiếp", "tạo lại giọng", "khôi phục thời gian", "tts"),
        ),
        _entry(
            "editor.subtitle_tools_tab",
            "editor",
            "tab",
            en=LocalizedCopy(
                title="Tools Tab (Find & Replace All, Import SRT, Check transcript (AI), Auto-Fit, Revert Freezes)",
                location="Subtitle Inspector → Tools",
                role=(
                    "Collects batch subtitle actions: Find & Replace All with an optional Match case toggle, "
                    "Import SRT, Check transcript (AI) to clean OCR/ASR errors in the original transcript before translating, "
                    "Auto-Fit All Voice for overflowed cues, Revert All Freezes, plus utility "
                    "shortcuts such as Subtitle Editor and Normalizer Dictionary."
                ),
                when_to_use="When fixing recurring text across many cues, importing an external SRT, cleaning OCR/ASR transcript errors, or fitting/reverting all voice-driven video extensions.",
                steps=(
                    "In Find & Replace, enter the search text and replacement, optionally check Match case, then click Replace All and review the status label.",
                    "Click Import SRT to load an external translated SRT into the project.",
                    "Click Check transcript (AI) to inspect and fix suspected OCR/ASR errors in the original transcript before translating.",
                    "Click Auto-Fit All Voice to freeze video where dubbed voice overflows, or Revert All Freezes to restore original video and subtitle timing.",
                ),
                notes=(
                    "Auto-Fit All Voice and Revert All Freezes are enabled only when segments/voice data exist; the Replace All status label reports how many cues changed.",
                ),
            ),
            vi=LocalizedCopy(
                title="Tab Công cụ (Tìm & thay thế tất cả, nhập SRT, kiểm tra transcript (AI), tự khớp giọng, hoàn tác đóng băng)",
                location="Bảng kiểm tra phụ đề → Công cụ",
                role=(
                    "Tập hợp thao tác phụ đề hàng loạt: Tìm & thay thế tất cả kèm tùy chọn Phân biệt hoa/thường, "
                    "Nhập SRT, Kiểm tra transcript (AI) để làm sạch lỗi OCR/ASR trong phụ đề gốc trước khi dịch, "
                    "Khớp giọng đọc toàn bộ cho câu bị tràn và Hoàn tác toàn bộ đóng băng, cùng lối tắt "
                    "tiện ích như Trình chỉnh sửa phụ đề và Từ điển chuẩn hóa."
                ),
                when_to_use="Khi cần sửa lặp từ khóa trên nhiều câu, nhập SRT ngoài, làm sạch lỗi OCR/ASR trong transcript gốc hoặc tự khớp/hoàn tác toàn bộ phần kéo dài video do giọng đọc.",
                steps=(
                    "Trong Tìm & thay thế, nhập nội dung cần tìm và nội dung thay thế, có thể tích Phân biệt hoa/thường, rồi bấm Thay thế tất cả và xem dòng trạng thái.",
                    "Bấm Nhập SRT để nạp phụ đề dịch từ file SRT bên ngoài vào dự án.",
                    "Bấm Kiểm tra transcript (AI) để kiểm tra và sửa các lỗi OCR/ASR nghi ngờ trong transcript gốc trước khi dịch.",
                    "Bấm Khớp giọng đọc toàn bộ để đóng băng khung hình tại câu giọng đọc bị tràn, hoặc Hoàn tác toàn bộ đóng băng để trả video và phụ đề về mốc gốc.",
                ),
                notes=(
                    "Khớp giọng đọc toàn bộ và Hoàn tác toàn bộ đóng băng chỉ bật khi đã có câu/giọng đọc; dòng trạng thái Thay thế tất cả cho biết đã sửa bao nhiêu câu.",
                ),
            ),
            parent_id="editor.subtitle_inspector_tabs",
            locate_ids=("editor.inspector",),
            related_ids=(
                "editor.subtitle_inspector_tabs",
                "editor.subtitle_list_tab",
                "editor.subtitle_edit_tab",
                "subtitle_editor.dialog",
                "normalizer_dict.dialog",
            ),
            keywords_en=("tools tab", "find replace", "replace all", "match case", "import srt", "auto-fit all voice", "revert all freezes"),
            keywords_vi=("tab công cụ", "tìm và thay thế", "thay thế tất cả", "phân biệt hoa thường", "nhập srt", "khớp giọng đọc toàn bộ", "hoàn tác đóng băng"),
        ),
        _entry(
            "editor.layer_motion",
            "editor",
            "panel",
            en=LocalizedCopy(
                title="Watermark Motion for Logo & Text Layers",
                location="Logo Inspector (L1) and Text Inspector (T1) — Motion and Motion speed",
                role=(
                    "Animates Logo and Text layers across the canvas using 7 motion modes: Static, "
                    "Left → Right, Right → Left, Top → Bottom, Bottom → Top, Diagonal ↘, and Bounce (DVD), "
                    "with a Motion speed slider."
                ),
                when_to_use="When turning a fixed logo watermark or text overlay into a moving watermark for longer visibility and branding.",
                steps=(
                    "Select a Logo or Text layer on the Timeline to open its Inspector.",
                    "Pick a Motion mode (Static keeps the fixed position; the other six move the layer across the canvas).",
                    "Adjust the Motion speed slider to tune movement speed, then press play in the live preview to verify.",
                ),
                notes=(
                    "Motion is evaluated by the same logic for live Preview and FFmpeg Export, so exported position over time matches what you preview.",
                    "Choosing Static disables Motion speed and preserves the layer's fixed coordinates.",
                ),
            ),
            vi=LocalizedCopy(
                title="Chuyển động watermark cho lớp Logo & Chữ",
                location="Inspector Logo (L1) và Inspector Chữ (T1) — Chuyển động và Tốc độ chuyển động",
                role=(
                    "Di chuyển lớp Logo và Chữ trên khung hình bằng 7 chế độ chuyển động: Tĩnh, Trái → Phải, "
                    "Phải → Trái, Trên → Dưới, Dưới → Trên, Chéo ↘ và Nảy khung (DVD), kèm thanh trượt Tốc độ chuyển động."
                ),
                when_to_use="Khi muốn biến logo watermark hoặc chữ phủ cố định thành watermark chuyển động để dễ thấy và tăng nhận diện thương hiệu.",
                steps=(
                    "Chọn một lớp Logo hoặc Chữ trên Timeline để mở Inspector tương ứng.",
                    "Chọn chế độ Chuyển động (Tĩnh giữ vị trí cố định; sáu chế độ còn lại di chuyển lớp trên khung hình).",
                    "Kéo thanh Tốc độ chuyển động để điều chỉnh tốc độ rồi phát thử trên preview để kiểm tra.",
                ),
                notes=(
                    "Chuyển động được tính cùng một logic ở preview trực tiếp và khi xuất FFmpeg, nên vị trí theo thời gian khi xuất khớp đúng bản xem trước.",
                    "Ở chế độ Tĩnh, thanh Tốc độ chuyển động bị khóa và lớp giữ nguyên tọa độ cố định.",
                ),
            ),
            parent_id="editor.inspector",
            locate_ids=("editor.inspector",),
            related_ids=(
                "editor.inspector",
                "editor.preview_tools",
                "editor.timeline",
                "editor.export",
                "editor.preview_5s",
            ),
            keywords_en=("motion", "watermark", "logo motion", "text motion", "bounce dvd", "diagonal", "motion speed", "preview", "ffmpeg export"),
            keywords_vi=("chuyển động", "watermark", "logo", "chữ", "nảy khung dvd", "chéo", "tốc độ chuyển động", "xem trước", "xuất ffmpeg"),
        ),
        _entry(
            "editor.layer_undo_redo",
            "editor",
            "control",
            en=LocalizedCopy(
                title="Visual Layer Undo / Redo (Ctrl+Z / Ctrl+Y)",
                location="Editor — Timeline Undo/Redo buttons and keyboard shortcuts",
                role=(
                    "Reverts or reapplies visual-layer edits for Logo, Text, Mask, and Blur layers, including "
                    "accidental deletion and finished drag/resize adjustments, restoring track layers and the "
                    "selected layer."
                ),
                when_to_use="Right after deleting a visual layer by mistake or finishing an unwanted drag/resize move on the timeline or preview.",
                steps=(
                    "Press Ctrl+Z (or click the Timeline Undo button) to step back through visual layer changes.",
                    "Press Ctrl+Y (or click Redo) to reapply an undone change.",
                    "Keep pressing Ctrl+Z to continue restoring earlier layer states; starting a new edit clears the redo branch.",
                ),
                notes=(
                    "Visual layer and timeline edits share the same Undo/Redo history, with snapshots covering L1 Logo, M1 Mask, B1 Blur, and T1 Text tracks.",
                    "Delete actions and drag/resize moves are recorded as undo steps once the drag/resize finishes.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hoàn tác / Làm lại lớp hình ảnh (Ctrl+Z / Ctrl+Y)",
                location="Trình biên tập — nút Hoàn tác/Làm lại trên Timeline và phím tắt",
                role=(
                    "Hoàn tác hoặc làm lại các chỉnh sửa lớp hình ảnh gồm Logo, Chữ, Mask và Blur, kể cả "
                    "xóa nhầm hoặc thao tác kéo/thu phóng vừa hoàn tất, đồng thời khôi phục các lớp trên "
                    "track và lớp đang được chọn."
                ),
                when_to_use="Ngay sau khi lỡ xóa một lớp hình ảnh hoặc vừa kéo/thu phóng nhầm trên timeline hay preview.",
                steps=(
                    "Nhấn Ctrl+Z (hoặc bấm nút Hoàn tác trên Timeline) để lùi lại thay đổi lớp hình ảnh.",
                    "Nhấn Ctrl+Y (hoặc bấm Làm lại) để áp dụng lại thay đổi vừa hoàn tác.",
                    "Tiếp tục nhấn Ctrl+Z để khôi phục các trạng thái lớp trước đó; tạo chỉnh sửa mới sẽ xóa nhánh làm lại.",
                ),
                notes=(
                    "Chỉnh sửa lớp hình ảnh và timeline dùng chung lịch sử Hoàn tác/Làm lại, với ảnh chụp trạng thái của các track L1 Logo, M1 Mask, B1 Blur và T1 Text.",
                    "Thao tác xóa và kéo/thu phóng được ghi thành bước hoàn tác sau khi thao tác kéo/thu phóng kết thúc.",
                ),
            ),
            parent_id="editor.timeline",
            locate_ids=("editor.timeline", "editor.inspector"),
            related_ids=(
                "editor.timeline",
                "editor.inspector",
                "editor.preview_tools",
                "editor.layer_motion",
            ),
            keywords_en=("undo", "redo", "ctrl+z", "ctrl+y", "visual layer", "delete layer", "drag", "resize", "logo", "mask", "blur", "text"),
            keywords_vi=("hoàn tác", "làm lại", "ctrl+z", "ctrl+y", "lớp hình ảnh", "xóa lớp", "kéo", "thu phóng", "logo", "mask", "blur", "chữ"),
        ),
        _entry(
            "performance.table",
            "editor",
            "panel",
            en=LocalizedCopy(
                title="Performance Virtual Subtitle Table",
                location="Performance Editor — lower half below preview & inspector",
                role="Displays Start, End, and editable Subtitle text in a fast virtual table without creating per-cue timeline widgets.",
                when_to_use="In Performance mode to browse cues, edit translated text inline, select a cue in the Inspector, or trigger Regenerate selected voice.",
                steps=(
                    "Click a row to load the cue into the Inspector.",
                    "Double-click the Subtitle cell to edit text inline.",
                    "Use Batch Fit Voice or Regenerate selected voice below the table as needed.",
                ),
                notes=(
                    "Clicking a row updates the preview text without automatically seeking the still image; use Change frame to fetch another frame.",
                ),
            ),
            vi=LocalizedCopy(
                title="Bảng phụ đề ảo (Performance)",
                location="Trình biên tập Performance — nửa dưới bên dưới preview & inspector",
                role="Hiển thị Bắt đầu, Kết thúc và nội dung Phụ đề trên bảng dữ liệu ảo nhẹ, cho phép sửa chữ trực tiếp mà không vẽ timeline.",
                when_to_use="Trong chế độ Performance để duyệt danh sách câu, sửa lời trực tiếp, chọn câu sang Inspector hoặc tạo lại giọng câu đang chọn.",
                steps=(
                    "Bấm một dòng để nạp câu đó vào bảng Inspector.",
                    "Nhấp đúp ô Phụ đề để sửa nội dung trực tiếp.",
                    "Dùng nút Fit Voice hoặc Tạo lại giọng câu đã chọn ở thanh bên dưới khi cần.",
                ),
                notes=(
                    "Bấm chọn dòng chỉ đổi chữ xem trước, không tự động lấy lại ảnh frame; hãy dùng Đổi khung hình nếu muốn đổi mốc ảnh.",
                ),
            ),
            parent_id="performance.editor",
            locate_ids=("performance.table",),
            related_ids=("performance.editor", "editor.inspector"),
            keywords_en=("table", "performance", "virtual table", "inline edit", "regenerate voice"),
            keywords_vi=("bảng phụ đề", "performance", "sửa trực tiếp", "tạo lại giọng"),
        ),
        # ------------------------------------------------------------------
        # Popups & Dialogs (19 entries)
        # ------------------------------------------------------------------
        _entry(
            "settings.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="App Settings Dialog",
                location="Editor → More → Settings",
                role="Centralizes Transcription (Audio Whisper/SenseVoice vs Video OCR + cleanup filters), AI Translation providers including Local AI and multi-API OpenAI-compatible services, the separate AI for analysis & advanced tasks provider, ElevenLabs API key/model, and CapCut Web/PC backend.",
                when_to_use="Before running transcription, translation, ElevenLabs TTS, or CapCut STT/TTS.",
                steps=(
                    "Transcription tab: pick Audio (Faster-Whisper or SenseVoice) or Video (RapidOCR or Windows Media OCR) and Whisper cleanup toggles.",
                    "AI Translation tab: pick Local AI (offline translation), Google/Bing (keyless web), Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama (local), or Direct Browser AI (Gemini/ChatGPT + concurrent batches). For OpenAI-compatible providers, leave the Model field blank by default to enter any model ID you want.",
                    "Analysis & advanced tasks: choose the optional separate AI for analysis & advanced tasks provider (Google AI Studio, OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama, etc.) used for Context & addressing analysis and other advanced AI tasks, independent of the translation provider.",
                    "ElevenLabs tab: paste API key, click Save Key, and choose model (use Eleven v3 for Thai). CapCut tab: choose CapCut Web or CapCut PC.",
                ),
                notes=(
                    "Local AI performs offline translation only and needs no API key or network connection.",
                    "OpenAI-compatible providers share a Model field that starts blank, so you can paste any model ID (for example a newly released Gemini, DeepSeek, Grok, or OpenRouter model) without editing code.",
                    "The separate AI for analysis & advanced tasks dropdown lets you translate offline with Local AI while still using a stronger hosted provider for Context & addressing analysis and other advanced tasks.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Cài đặt (Settings)",
                location="Trình biên tập → Thêm → Cài đặt",
                role="Thiết lập tập trung cho Nhận dạng & Phụ đề (Audio Whisper/SenseVoice hay Video OCR và bộ lọc), các nhà cung cấp Dịch bằng AI gồm Local AI và nhiều dịch vụ tương thích OpenAI, nhà cung cấp AI cho phân tích & tác vụ nâng cao chọn riêng, ElevenLabs API và kết nối CapCut Web/PC.",
                when_to_use="Trước khi chạy chép lời, dịch AI, tạo giọng ElevenLabs hoặc CapCut STT/TTS.",
                steps=(
                    "Tab Nhận dạng & Phụ đề: chọn nguồn Âm thanh (Whisper/SenseVoice) hoặc Video (RapidOCR/Windows OCR) và các tùy chọn làm sạch Whisper.",
                    "Tab Dịch bằng AI: chọn Local AI (dịch offline), Google/Bing (miễn phí không cần key), Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama (local) hoặc Trình duyệt AI trực tiếp (Gemini/ChatGPT và số luồng song song). Với nhà cung cấp tương thích OpenAI, ô Model mặc định để trống để bạn tự nhập bất kỳ mã model nào.",
                    "Phân tích & tác vụ nâng cao: chọn riêng AI cho phân tích & tác vụ nâng cao (Google AI Studio, OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama...) dùng cho phân tích ngữ cảnh & xưng hô và các tác vụ AI nâng cao khác, độc lập với nhà cung cấp dịch.",
                    "Tab ElevenLabs: nhập API key và chọn model (tiếng Thái dùng Eleven v3). Tab CapCut: chọn CapCut Web hoặc CapCut PC chạy nền.",
                ),
                notes=(
                    "Local AI chỉ thực hiện dịch offline, không cần API key hay kết nối mạng.",
                    "Các nhà cung cấp tương thích OpenAI dùng chung ô Model mặc định để trống, giúp bạn dán mã model bất kỳ (ví dụ model Gemini, DeepSeek, Grok hoặc OpenRouter mới) mà không cần sửa mã nguồn.",
                    "Danh sách AI cho phân tích & tác vụ nâng cao chọn riêng cho phép dịch offline bằng Local AI nhưng vẫn dùng nhà cung cấp mạnh hơn cho phân tích ngữ cảnh & xưng hô và các tác vụ nâng cao.",
                ),
            ),
            locate_ids=("settings.dialog",),
            related_ids=("editor.more_menu", "translation_prompt.dialog", "resource_manager.dialog"),
            keywords_en=("settings", "transcription", "whisper", "sensevoice", "ocr", "browser ai", "elevenlabs", "capcut pc", "ollama", "local ai", "openai", "deepseek", "grok", "openrouter", "custom openai", "analysis provider"),
            keywords_vi=("cài đặt", "nhận dạng", "dịch ai", "browser ai", "elevenlabs", "capcut pc", "ollama", "local ai", "ai local", "openai", "deepseek", "grok", "openrouter", "custom openai", "ai phân tích", "tác vụ nâng cao"),
        ),
        _entry(
            "translation_prompt.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Translation Settings & Prompt Review",
                location="Opens before AI translation (main or secondary subtitles)",
                role="Lets you pick built-in genre presets or personal saved presets, customize prompt instructions, toggle character/pronoun review, and confirm before sending prompts.",
                when_to_use="When translating with an AI provider or creating translated secondary subtitles in Bilingual mode.",
                steps=(
                    "Select a built-in genre preset or one of your personal presets (use Save preset / Delete preset to manage your library).",
                    "Optionally edit the prompt (supports {{source_lang}}, {{target_lang}}, and {{context_guidance}}).",
                    "Choose whether to review character & pronoun rules before translating, then start translation.",
                ),
                notes=(
                    "Secondary subtitle prompts are stored separately per project and do not overwrite the main subtitle prompt.",
                    "Prompts apply to AI providers and do not alter keyless Google/Bing web translation.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cài đặt dịch và kiểm tra prompt",
                location="Mở trước khi chạy dịch (phụ đề chính hoặc phụ đề phụ)",
                role="Chọn preset theo thể loại hoặc thư viện preset cá nhân, tùy chỉnh prompt dịch, bật/tắt duyệt xưng hô nhân vật và xác nhận trước khi gửi AI.",
                when_to_use="Khi dịch bằng AI hoặc khi bấm Tạo / Cập nhật phụ đề phụ theo ngôn ngữ khác.",
                steps=(
                    "Chọn preset thể loại có sẵn hoặc preset cá nhân (dùng Lưu preset / Xóa preset để quản lý).",
                    "Có thể sửa prompt (hỗ trợ {{source_lang}}, {{target_lang}}, {{context_guidance}}).",
                    "Chọn có dừng duyệt nhân vật & xưng hô trước khi dịch hay không rồi bắt đầu dịch.",
                ),
                notes=(
                    "Prompt của phụ đề phụ được lưu riêng theo project, không ghi đè prompt chính.",
                    "Prompt chỉ có hiệu lực với dịch AI, không tác động tới Google/Bing Translate.",
                ),
            ),
            locate_ids=("translation_prompt.dialog",),
            related_ids=("settings.dialog", "context_review.dialog", "editor.tab_language"),
            keywords_en=("prompt review", "preset", "save preset", "translation settings", "genre", "bilingual prompt"),
            keywords_vi=("kiểm tra prompt", "preset dịch", "lưu preset", "thể loại", "hướng dẫn dịch"),
        ),
        _entry(
            "context_review.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Dialogue Context & Pronoun Review Dialog",
                location="Opens after AI dialogue analysis when character/pronoun review is enabled",
                role="Displays extracted character profiles, genders, roles, and two-way addressing rules so you can verify or correct them before batch translation.",
                when_to_use="When translating multi-character stories or dramas where pronoun consistency matters.",
                steps=(
                    "Edit character names, genders, or pronoun pairs directly in the text box.",
                    "Or type correction instructions into the feedback box and click Re-analyze with Feedback (or press Enter).",
                    "Click Continue to enforce the rules during translation, or Skip Rules to translate without them.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Duyệt nhân vật & Quy tắc xưng hô",
                location="Mở sau bước phân tích ngữ cảnh khi bật kiểm tra nhân vật trước khi dịch",
                role="Hiển thị hồ sơ nhân vật, giới tính, vai vế và quy tắc xưng hô 2 chiều do AI phân tích để bạn kiểm tra hoặc sửa trước khi dịch hàng loạt.",
                when_to_use="Khi dịch phim, truyện ngắn hoặc hội thoại nhiều nhân vật dễ bị lật ngôi xưng hô.",
                steps=(
                    "Sửa trực tiếp tên nhân vật, giới tính hoặc cặp xưng hô trong khung nội dung.",
                    "Hoặc nhập ghi chú chỉnh sửa vào ô phản hồi rồi bấm Phân tích lại theo phản hồi (hoặc nhấn Enter).",
                    "Bấm Tiếp tục để áp dụng quy tắc suốt các batch dịch, hoặc Bỏ qua quy tắc.",
                ),
            ),
            locate_ids=("context_review.dialog",),
            related_ids=("translation_prompt.dialog", "character_editor.dialog", "editor.tab_characters"),
            keywords_en=("context review", "pronouns", "addressing", "re-analyze", "feedback", "characters"),
            keywords_vi=("duyệt ngữ cảnh", "xưng hô", "quy tắc 2 chiều", "phân tích lại", "lật ngôi"),
        ),
        _entry(
            "series_memory.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Series Memory Dialog",
                location="Editor → Context tab → Series memory",
                role="Shares character profiles, two-way pronoun relationships, preferred terminology, and shared rules across episodes of a series without calling AI.",
                when_to_use="When localizing multi-episode dramas, anime, or channels where character names and pronouns must stay consistent.",
                steps=(
                    "Episode 1: click Create new series → Create new series from this episode to save profiles and rules.",
                    "Later episodes: choose the series, match each episode speaker in Who is this character in the series?, then click Use for this episode.",
                    "Expand Terminology and shared rules (optional) to maintain proper nouns or translation rules.",
                ),
                notes=(
                    "Target language must match the series. Episode-specific summaries are kept separate and never copied into shared rules.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Bộ nhớ series",
                location="Trình biên tập → tab Ngữ cảnh → Bộ nhớ series",
                role="Dùng chung tên nhân vật, hồ sơ, quan hệ xưng hô, thuật ngữ và quy tắc dịch giữa nhiều tập cùng series mà không cần gọi AI.",
                when_to_use="Khi làm nhiều tập phim/truyện/kênh cần giữ thống nhất tên riêng và cách xưng hô giữa các tập.",
                steps=(
                    "Ở tập đầu: bấm Tạo series mới → Tạo series mới từ tập này để lưu hồ sơ và xưng hô.",
                    "Ở tập tiếp theo: chọn series, kiểm tra bảng Nhân vật này là ai trong series?, rồi bấm Dùng cho tập này.",
                    "Mở mục Thuật ngữ và quy tắc chung (tùy chọn) để thêm tên riêng hoặc hướng dẫn dùng chung.",
                ),
                notes=(
                    "Ngôn ngữ đích của tập phải khớp với series. Tóm tắt riêng của từng tập không bị chép vào bộ nhớ chung.",
                ),
            ),
            locate_ids=("series_memory.dialog",),
            related_ids=(
                "editor.tab_characters",
                "series_memory.use_btn",
                "series_memory.update_btn",
                "series_memory.voice_matching",
                "character_editor.dialog",
            ),
            keywords_en=("series", "series memory", "episodes", "terminology", "shared rules", "unlink"),
            keywords_vi=("series", "bộ nhớ series", "nhiều tập", "thuật ngữ", "xưng hô", "quy tắc chung"),
        ),
        _entry(
            "series_memory.use_btn",
            "popups",
            "button",
            en=LocalizedCopy(
                title="Use for this episode",
                location="Series Memory Dialog — bottom primary action",
                role="Copies the matched series character profiles, addressing relationships, terminology, and shared rules into the current project.",
                when_to_use="In each new episode after reviewing speaker-to-character links and voice suggestions.",
                notes=(
                    "Does not overwrite speaker labels, cue timestamps, or TTS voice selections. Never auto-syncs other episodes.",
                ),
            ),
            vi=LocalizedCopy(
                title="Dùng cho tập này",
                location="Hộp thoại Bộ nhớ series — nút hành động chính ở dưới",
                role="Chép hồ sơ nhân vật, quan hệ xưng hô, thuật ngữ và quy tắc chung từ series vào project hiện tại.",
                when_to_use="Sau khi đã chọn xong series và kiểm tra ghép nhân vật cho tập đang mở.",
                notes=(
                    "Không đổi nhãn người nói, thời gian câu hay giọng TTS của tập. Cũng không tự ghi ngược mẫu giọng mới lên thư viện chung.",
                ),
            ),
            parent_id="series_memory.dialog",
            locate_ids=("series_memory.use_btn",),
            related_ids=("series_memory.dialog", "series_memory.update_btn"),
            keywords_en=("use for this episode", "apply series", "copy profiles"),
            keywords_vi=("dùng cho tập này", "áp dụng series"),
        ),
        _entry(
            "series_memory.update_btn",
            "popups",
            "button",
            en=LocalizedCopy(
                title="Update series memory",
                location="Series Memory Dialog — bottom action bar",
                role="Publishes confirmed episode profile changes, new characters, terminology, shared rules, and prepared voiceprints back into the shared series library.",
                when_to_use="After editing profiles in Review & edit or confirming a new character in the current episode so future episodes inherit them.",
                notes=(
                    "Only updates the shared library; click Use for this episode afterward if you also want to re-apply shared updates to this project.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cập nhật bộ nhớ series",
                location="Hộp thoại Bộ nhớ series — thanh nút ở dưới",
                role="Lưu các chỉnh sửa hồ sơ đã xác nhận, nhân vật mới, thuật ngữ, quy tắc chung và mẫu giọng đã chuẩn bị vào thư viện series dùng chung.",
                when_to_use="Sau khi sửa nhân vật ở Duyệt & chỉnh sửa hoặc khi tập mới xuất hiện nhân vật mới cần lưu cho các tập sau.",
                notes=(
                    "Chỉ cập nhật thư viện dùng chung; nếu muốn áp dụng ngược lại ngay cho tập hiện tại, hãy bấm thêm Dùng cho tập này.",
                ),
            ),
            parent_id="series_memory.dialog",
            locate_ids=("series_memory.update_btn",),
            related_ids=("series_memory.dialog", "series_memory.use_btn", "series_memory.voice_matching"),
            keywords_en=("update series memory", "publish", "save series", "voiceprint"),
            keywords_vi=("cập nhật bộ nhớ series", "lưu series", "cập nhật thư viện"),
        ),
        _entry(
            "series_memory.voice_matching",
            "popups",
            "panel",
            en=LocalizedCopy(
                title="Voice Matching Suggestions (Series Memory)",
                location="Series Memory Dialog — Voice suggestion column & status bar",
                role="Locally compares clean episode speaker segments against saved character voiceprints (ERes2Net via Sherpa ONNX) to suggest who each speaker is.",
                when_to_use="In multi-episode series to pre-fill character links even when SPEAKER_00 / SPEAKER_01 IDs swap between episodes.",
                steps=(
                    "Wait briefly while the dialog prepares clean speaker embeddings locally (no audio is sent to external AI).",
                    "Check the Voice suggestion status: Strong match, Check, New character?, or Undetermined.",
                    "Confirm or adjust each dropdown manually, then click Use for this episode or Update series memory.",
                ),
                notes=(
                    "Up to 6 non-duplicate embeddings are stored per character when creating or updating series memory; raw audio is never saved.",
                ),
            ),
            vi=LocalizedCopy(
                title="Gợi ý nhân vật theo giọng (Bộ nhớ series)",
                location="Hộp thoại Bộ nhớ series — cột Gợi ý theo giọng và dòng trạng thái",
                role="Đối chiếu cục bộ các đoạn thoại rõ của người nói với mẫu giọng đã lưu (ERes2Net qua Sherpa ONNX) để gợi ý đúng nhân vật giữa các tập.",
                when_to_use="Khi nhãn SPEAKER_00, SPEAKER_01 bị đảo giữa các tập và bạn muốn gợi ý nhân vật tự động.",
                steps=(
                    "Chờ ngắn để hộp thoại trích đặc trưng giọng cục bộ từ âm thanh gốc (không gửi mẫu giọng lên AI ngoài).",
                    "Xem trạng thái gợi ý: Khớp tốt, Cần kiểm tra, Nhân vật mới? hoặc Chưa xác định.",
                    "Xác nhận hoặc chỉnh tay lại danh sách nhân vật rồi mới bấm Dùng cho tập này hoặc Cập nhật bộ nhớ series.",
                ),
                notes=(
                    "Lưu tối đa 6 mẫu đặc trưng mỗi nhân vật khi tạo/cập nhật series; không lưu âm thanh gốc và không ghi đè lựa chọn bạn đã sửa tay.",
                ),
            ),
            parent_id="series_memory.dialog",
            locate_ids=("series_memory.voice_matching",),
            related_ids=("series_memory.dialog", "series_memory.update_btn", "resource_manager.dialog"),
            keywords_en=("voice matching", "voiceprint", "speaker identity", "eres2net", "sherpa onnx"),
            keywords_vi=("gợi ý theo giọng", "nhận diện giọng", "mẫu giọng", "khớp tốt", "eres2net"),
        ),
        _entry(
            "character_editor.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Character & Addressing Editor (Review & edit)",
                location="Editor → Context tab → Review & edit",
                role="Inspects and edits episode cues, speaker assignments, character profiles, two-way pronoun pairs, and context notes.",
                when_to_use="To assign speakers manually (especially in OCR mode), refine character details, or prepare clean profiles before saving to Series Memory.",
                steps=(
                    "Review cues alongside Original dialogue, Translated text, Character, and Status.",
                    "Update character profiles, gender, or two-way addressing pairs.",
                    "Save changes; affected cues are flagged if translation or TTS needs updating.",
                ),
            ),
            vi=LocalizedCopy(
                title="Trình chỉnh sửa nhân vật & xưng hô (Duyệt & chỉnh sửa)",
                location="Trình biên tập → tab Ngữ cảnh → Duyệt & chỉnh sửa",
                role="Xem và chỉnh sửa từng câu thoại, gán người nói, hồ sơ nhân vật, cặp xưng hô 2 chiều và ghi chú ngữ cảnh của tập.",
                when_to_use="Khi cần gán nhãn người nói thủ công (đặc biệt với OCR), sửa thông tin nhân vật hoặc chuẩn bị hồ sơ trước khi lưu vào Bộ nhớ series.",
                steps=(
                    "Duyệt danh sách câu với Lời thoại gốc, Bản dịch, Nhân vật và Trạng thái.",
                    "Chỉnh tên, vai trò, giới tính hoặc quan hệ xưng hô 2 chiều.",
                    "Lưu thay đổi để cập nhật hướng dẫn dịch cho tập hiện tại.",
                ),
            ),
            locate_ids=("character_editor.dialog",),
            related_ids=("editor.tab_characters", "series_memory.dialog", "context_review.dialog"),
            keywords_en=("character editor", "review and edit", "speaker assignment", "profiles", "pronouns"),
            keywords_vi=("duyệt và chỉnh sửa", "chỉnh nhân vật", "gán người nói", "hồ sơ nhân vật"),
        ),
        _entry(
            "result_review.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Result Assessment Details Dialog",
                location="Editor → Result assessment tab → Details",
                role="Non-modal table listing every flagged subtitle cue, voice cue, layer, or resource grouped into Needs review and Suggestion with filters and Jump to location.",
                when_to_use="When inspecting assessment findings side-by-side with the main editor preview and timeline.",
                steps=(
                    "Filter by Category (Subtitles, Voice, Visual layers, Resources) and Priority (Needs review / Suggestion).",
                    "Click a row to inspect detailed observations, or click Jump to location to scroll the timeline there.",
                    "Hold Ctrl/Shift to select subtitle rows and click AI Shortening when lines are too long or fast.",
                ),
            ),
            vi=LocalizedCopy(
                title="Cửa sổ chi tiết Đánh giá kết quả",
                location="Trình biên tập → tab Đánh giá kết quả → Chi tiết",
                role="Bảng không khóa giao diện chính liệt kê các vấn đề theo mức Cần xem lại và Gợi ý, hỗ trợ lọc theo nhóm và nhảy thẳng tới vị trí trên timeline.",
                when_to_use="Khi muốn vừa xem danh sách lỗi/gợi ý vừa chỉnh trực tiếp trên preview và timeline.",
                steps=(
                    "Lọc kết hợp theo Nhóm (Phụ đề, Giọng đọc, Layer hình ảnh, Tài nguyên) và Mức độ.",
                    "Bấm một dòng để đọc giải thích chi tiết hoặc bấm Đến vị trí để cuộn timeline tới câu/layer đó.",
                    "Giữ Ctrl/Shift chọn các câu phụ đề dài rồi bấm Rút gọn bằng AI.",
                ),
            ),
            locate_ids=("result_review.dialog",),
            related_ids=("editor.tab_review", "subtitle_shortening.dialog", "editor.timeline"),
            keywords_en=("result review", "assessment", "needs review", "suggestion", "jump to location"),
            keywords_vi=("chi tiết đánh giá", "cần xem lại", "gợi ý", "đến vị trí"),
        ),
        _entry(
            "subtitle_shortening.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="AI Subtitle Shortening Dialog",
                location="Result Assessment Details → select subtitle rows → AI Shortening",
                role="Generates concise before/after subtitle rewrites via your configured AI provider (up to 20 cues per batch) for explicit line-by-line approval.",
                when_to_use="When flagged cues exceed safe reading speed, wrap awkwardly, or cause voice duration overflow.",
                steps=(
                    "Click Generate proposals to send the selected cues with timing, speaker, and saved context/pronoun rules.",
                    "Review each proposed rewrite (use Retry missing if any batch fails).",
                    "Click Apply checked proposals to update only checked lines as a single Undo/Redo step.",
                ),
                notes=(
                    "Does not fall back to Google Translate. Editing primary subtitles flags affected TTS cues for regeneration without auto-synthesizing.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Rút gọn phụ đề bằng AI",
                location="Chi tiết Đánh giá kết quả → chọn câu phụ đề → Rút gọn bằng AI",
                role="Nhờ AI đang cấu hình tạo đề xuất viết gọn từng câu (tối đa 20 câu mỗi lượt) kèm so sánh trước/sau để bạn duyệt trước khi áp dụng.",
                when_to_use="Khi câu phụ đề quá dài, tràn vùng hiển thị, tốc độ đọc cao hoặc làm giọng đọc vượt thời lượng.",
                steps=(
                    "Bấm Tạo đề xuất để gửi các câu đã chọn kèm thời lượng, người nói và ngữ cảnh/xưng hô đã lưu.",
                    "Kiểm tra từng câu đề xuất (dùng Thử lại phần còn thiếu nếu có batch lỗi).",
                    "Tích chọn các câu đạt yêu cầu rồi bấm Áp dụng các đề xuất đã chọn (hỗ trợ Hoàn tác/Làm lại gộp một bước).",
                ),
                notes=(
                    "Không tự fallback sang Google Translate. Áp dụng lên phụ đề chính sẽ đánh dấu câu TTS liên quan cần tạo lại giọng.",
                ),
            ),
            locate_ids=("subtitle_shortening.dialog",),
            related_ids=("result_review.dialog", "editor.tab_review", "editor.inspector"),
            keywords_en=("ai shortening", "shorten subtitles", "concise", "proposals", "before after"),
            keywords_vi=("rút gọn bằng ai", "rút gọn phụ đề", "tạo đề xuất", "trước sau"),
        ),
        _entry(
            "resource_manager.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Manage Resources Dialog",
                location="Launcher → Manage Resources",
                role="Downloads, verifies, and opens folders for Whisper models, SenseVoice, CUDA/cuDNN GPU Acceleration Pack, Piper voices, VieNeu, OmniVoice, RapidOCR, Speaker Detection, and Series Voice Matching.",
                when_to_use="During initial setup, when enabling GPU mode, or when adding offline TTS/ASR packs.",
                steps=(
                    "Check status badges and the Installed / Not downloaded counters in the Resources tab; click Installed or Not downloaded to filter the cards.",
                    "Download required or optional packs, follow the GPU CUDA 12.8 callout when using an NVIDIA GPU, and configure OmniVoice runtime settings in the OmniVoice tab if needed.",
                    "Close the dialog so the Launcher re-validates CPU/GPU readiness.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Quản lý tài nguyên",
                location="Launcher → Quản lý tài nguyên",
                role="Tải xuống, kiểm tra tính toàn vẹn và mở thư mục chứa Whisper, SenseVoice, Gói tăng tốc GPU (CUDA), giọng Piper, VieNeu, OmniVoice, RapidOCR, Nhận diện người nói và So giọng Series.",
                when_to_use="Khi cài đặt lần đầu, bật chế độ GPU hoặc tải thêm các gói giọng/model offline.",
                steps=(
                    "Xem huy hiệu trạng thái và bộ đếm Đã cài / Chưa tải trong tab Tài nguyên; bấm Đã cài hoặc Chưa tải để lọc nhanh các thẻ.",
                    "Tải các gói cần thiết, làm theo ghi chú GPU CUDA 12.8 khi dùng card NVIDIA và cấu hình OmniVoice ở tab OmniVoice nếu cần.",
                    "Đóng hộp thoại để Launcher tự kiểm tra lại điều kiện CPU/GPU.",
                ),
            ),
            locate_ids=("resource_manager.dialog",),
            related_ids=("launcher.resources", "launcher.device_mode", "settings.dialog"),
            keywords_en=("resource manager", "models", "download", "cuda", "cuda 12.8", "installed", "not downloaded", "filter", "whisper", "piper", "omnivoice", "sensevoice"),
            keywords_vi=("quản lý tài nguyên", "tải model", "cuda", "cuda 12.8", "đã cài", "chưa tải", "bộ lọc", "whisper", "piper", "omnivoice", "sensevoice"),
        ),
        _entry(
            "recap_studio.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Recap Studio Dialog",
                location="Editor → Summary tab → Open Recap Studio",
                role="Dedicated studio to map recap script scenes to source video spans, adjust source timecodes, generate recap voiceovers, preview, and export the final recap video.",
                when_to_use="After creating a recap script in the Summary tab to turn it into an edited recap video.",
                steps=(
                    "Review or adjust each scene's source start/end span on the recap timeline.",
                    "Edit narration text and generate recap voice tracks per scene.",
                    "Preview the assembled recap and render the final recap MP4.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Studio Tóm tắt (Recap Studio)",
                location="Trình biên tập → tab Tóm tắt → Mở Studio Tóm tắt",
                role="Không gian dựng video recap riêng để ghép từng đoạn kịch bản với khoảng cảnh trên video gốc, chỉnh timecode, tạo giọng dẫn recap, xem thử và xuất MP4.",
                when_to_use="Sau khi đã tạo kịch bản tóm tắt ở tab Tóm tắt và muốn dựng thành video recap hoàn chỉnh.",
                steps=(
                    "Kiểm tra hoặc kéo chỉnh khoảng thời gian cảnh nguồn cho từng đoạn trên timeline recap.",
                    "Sửa lời dẫn và tạo giọng đọc recap cho từng đoạn.",
                    "Xem trước bản ghép rồi xuất video recap hoàn chỉnh.",
                ),
            ),
            locate_ids=("recap_studio.dialog",),
            related_ids=("editor.tab_summary",),
            keywords_en=("recap studio", "recap", "scenes", "narration", "summary"),
            keywords_vi=("studio tóm tắt", "recap studio", "dựng recap", "cảnh nguồn", "lời dẫn"),
        ),
        _entry(
            "pipeline_steps.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Choose Processing Steps Dialog",
                location="Editor → Generate dropdown → Step-by-Step / Choose steps",
                role="Lets you toggle Transcript, Translate, and Generate Voice individually while automatically reusing valid existing artifacts when earlier steps are unchecked.",
                when_to_use="When you imported an external SRT, already have a transcript/translation, or want to re-run only Translation or Voice.",
                steps=(
                    "Check only the stages you want to run (Transcript, Translate, Generate Voice).",
                    "Read the status hints below each checkbox to confirm what will be reused vs regenerated.",
                    "Click Start to run the selected steps.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Chọn bước xử lý",
                location="Trình biên tập → mũi tên nút Tạo → Chạy từng bước / Chọn bước",
                role="Cho phép bật/tắt riêng từng bước Nhận dạng, Dịch và Tạo giọng, tự động tái sử dụng dữ liệu sẵn có khi bỏ chọn bước trước.",
                when_to_use="Khi bạn đã nhập file SRT ngoài, đã có sẵn bản chép lời/dịch hoặc chỉ muốn chạy lại bước Dịch hay Tạo giọng.",
                steps=(
                    "Đánh dấu vào những bước cần chạy (Nhận dạng, Dịch, Tạo giọng đọc).",
                    "Xem dòng gợi ý bên dưới mỗi ô để biết bước nào sẽ dùng lại kết quả cũ.",
                    "Bấm Bắt đầu để thực thi các bước đã chọn.",
                ),
            ),
            locate_ids=("pipeline_steps.dialog",),
            related_ids=("editor.run_all", "editor.tab_language", "editor.tab_voice"),
            keywords_en=("pipeline steps", "choose steps", "step by step", "reuse transcript", "partial run"),
            keywords_vi=("chọn bước xử lý", "từng bước", "dùng lại phụ đề", "chạy từng phần"),
        ),
        _entry(
            "resource_export.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Export Resources & CapCap Package Dialog",
                location="Editor → More → Export Resources → Export Resources… (or Launcher → Import Project → Import CapCap package…)",
                role="Lets you pick individual files or groups (Original transcript, Translated subtitles, Individual TTS clips, Audio and rendered video, Media, Project editing data) to export or re-import as a portable CapCap package.",
                when_to_use="When exporting standalone SRT/audio/TTS assets without re-rendering, or transferring a complete editable project to another computer.",
                steps=(
                    "Check individual files or entire resource groups (or use Select all resources / Clear selection).",
                    "Include Source video, Project editing data, and Media when moving a project to another PC.",
                    "Click Export to save the bundle, then restore it on the target PC via Launcher → Import Project → Import CapCap package….",
                ),
                notes=(
                    "Source video must be checked during export if you want to re-import the package back into CapCap.",
                    "API keys, downloaded models, and preview caches are never packaged. Re-importing a package with the same project_uuid offers to open the existing project.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Xuất tài nguyên & Gói CapCap",
                location="Trình biên tập → Thêm → Xuất tài nguyên → Xuất tài nguyên… (hoặc Launcher → Nhập dự án → Nhập gói CapCap…)",
                role="Cho phép chọn từng file lẻ hoặc theo nhóm (Phụ đề gốc, Phụ đề đã dịch, Từng file TTS riêng lẻ, Âm thanh & video đã xuất, Media, Dữ liệu chỉnh sửa dự án) để xuất hoặc nhập lại dưới dạng gói CapCap.",
                when_to_use="Khi cần lấy riêng file SRT/audio/TTS mà không cần chạy lại, hoặc chuyển toàn bộ dự án đang dựng sang máy tính khác.",
                steps=(
                    "Tích chọn từng file hoặc cả nhóm tài nguyên (hoặc dùng Chọn tất cả / Bỏ chọn tất cả).",
                    "Tích chọn Video nguồn, Dữ liệu chỉnh sửa dự án và Media nếu muốn mang dự án sang máy khác.",
                    "Bấm Xuất để tạo gói, sau đó mở lại ở máy đích qua Launcher → Nhập dự án → Nhập gói CapCap….",
                ),
                notes=(
                    "Bắt buộc phải tích chọn Video nguồn khi xuất thì gói mới có thể nhập lại vào CapCap.",
                    "API key, model đã tải và bộ nhớ đệm preview không bao giờ được đóng gói. Khi nhập gói trùng project_uuid, app sẽ hỏi mở dự án hiện có.",
                ),
            ),
            locate_ids=("resource_export.dialog",),
            related_ids=("editor.more_menu", "launcher.import_project", "editor.export"),
            keywords_en=("export resources", "capcap package", "import package", "transfer", "project_uuid", "srt", "tts clips"),
            keywords_vi=("xuất tài nguyên", "gói capcap", "nhập gói", "chuyển máy", "project_uuid", "file lẻ"),
        ),
        _entry(
            "voice_clone.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Create Voice Clone Dialog",
                location="Editor → Voice tab → + Clone Voice (with VieNeu-TTS or OmniVoice selected)",
                role="Creates and saves a custom cloned voice from a short reference audio clip and its exact transcript for VieNeu-TTS or OmniVoice.",
                when_to_use="When you want dubbing or narration to match a specific speaker's voice instead of built-in preset voices.",
                steps=(
                    "Enter a Voice Name and choose the speaker Gender.",
                    "Browse for a clean 3–15 second audio sample (up to 30 seconds max) with minimal background noise, and preview it.",
                    "Type the exact transcript spoken in the sample audio and click Save to add the cloned voice to your Voice list.",
                ),
                notes=(
                    "OmniVoice and VieNeu-TTS voice cloning require their respective model packs in Manage Resources.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Tạo bản sao giọng đọc",
                location="Trình biên tập → tab Giọng đọc → + Nhân bản giọng (khi chọn VieNeu-TTS hoặc OmniVoice)",
                role="Tạo và lưu giọng đọc nhân bản từ một đoạn âm thanh mẫu ngắn kèm lời thoại khớp chính xác cho VieNeu-TTS hoặc OmniVoice.",
                when_to_use="Khi bạn muốn giọng thuyết minh/lồng tiếng giống một giọng người thật cụ thể thay vì dùng giọng mẫu có sẵn.",
                steps=(
                    "Nhập Tên giọng đọc và chọn Giới tính.",
                    "Chọn file âm thanh mẫu sạch, ít tạp âm dài 3–15 giây (tối đa 30 giây) và nghe thử kiểm tra.",
                    "Nhập chính xác nội dung câu nói trong file mẫu rồi bấm Lưu để thêm vào danh sách Giọng đọc.",
                ),
                notes=(
                    "Nhân bản giọng cần tải trước gói tài nguyên VieNeu hoặc OmniVoice trong Quản lý tài nguyên.",
                ),
            ),
            locate_ids=("voice_clone.dialog",),
            related_ids=("editor.tab_voice", "resource_manager.dialog"),
            keywords_en=("voice clone", "clone voice", "vieneu", "omnivoice", "reference audio", "sample", "transcript"),
            keywords_vi=("tạo bản sao giọng đọc", "nhân bản giọng", "vieneu", "omnivoice", "mẫu audio", "giọng mẫu"),
        ),
        _entry(
            "normalizer_dict.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Pronunciation / Normalizer Dictionary Dialog",
                location="Editor → Inspector (Subtitle cue) → Normalizer Dictionary",
                role="Edits project-level Acronyms and Non-Vietnamese Words transliteration rules so Piper TTS pronounces abbreviations, numbers, and foreign terms accurately.",
                when_to_use="After Translation is complete when Piper TTS misreads acronyms (e.g., AI, CEO, GPU) or English words mixed into Vietnamese subtitles.",
                steps=(
                    "Switch between the Acronyms and Non-Vietnamese Words tabs.",
                    "Add or edit original terms alongside their phonetic transliteration, then save.",
                    "Test immediately with Preview Voice or Regenerate Voice on affected cues.",
                ),
                notes=(
                    "Entries are saved per project and affect Piper TTS pronunciation only; displayed subtitle text stays unchanged.",
                ),
            ),
            vi=LocalizedCopy(
                title="Từ điển chuẩn hóa phát âm",
                location="Trình biên tập → Bảng thuộc tính (Inspector) → Từ điển chuẩn hóa",
                role="Chỉnh sửa quy tắc đọc Chữ viết tắt và Từ tiếng nước ngoài theo từng dự án để Piper TTS phát âm chuẩn xác các từ viết tắt, ký hiệu hoặc tiếng Anh xen kẽ.",
                when_to_use="Sau khi hoàn tất bước Dịch, khi thấy giọng Piper đọc sai chữ viết tắt (AI, CEO, GPU…) hoặc từ tiếng Anh lẫn trong phụ đề tiếng Việt.",
                steps=(
                    "Chọn tab Chữ viết tắt (Acronyms) hoặc Từ không phải tiếng Việt (Non-Vietnamese Words).",
                    "Thêm hoặc sửa từ gốc kèm cách phiên âm dễ đọc rồi bấm Lưu.",
                    "Dùng Nghe thử giọng hoặc Tạo lại giọng ở câu bị ảnh hưởng để kiểm tra ngay.",
                ),
                notes=(
                    "Từ điển được lưu riêng cho từng dự án và chỉ tác động lên phát âm Piper TTS, không làm thay đổi chữ phụ đề hiển thị.",
                ),
            ),
            locate_ids=("normalizer_dict.dialog",),
            related_ids=("editor.tab_voice", "editor.inspector"),
            keywords_en=("normalizer dictionary", "pronunciation", "acronyms", "transliteration", "piper", "phonetic"),
            keywords_vi=("từ điển chuẩn hóa", "phát âm", "viết tắt", "phiên âm", "piper", "đọc sai"),
        ),
        _entry(
            "media_tools.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Media Tools Dialog",
                location="Launcher → Media Tools",
                role="Provides four standalone FFmpeg utilities: Split / Trim Video, Merge Videos, Separate Audio / Video, and Mux Audio + Video.",
                when_to_use="Before opening a project when you need to cut long recordings into parts, join clips, extract audio tracks, or combine video and audio.",
                steps=(
                    "Pick a tab: Split / Trim Video (by duration, equal parts, or time range), Merge Videos, Separate Audio / Video, or Mux Audio + Video.",
                    "Choose the input file(s), output format/mode (stream copy or re-encode), and destination path.",
                    "Run the operation and use the resulting media file directly in a new Quality or Performance project.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại Công cụ Media",
                location="Launcher → Công cụ Media",
                role="Cung cấp bốn công cụ FFmpeg độc lập: Cắt / Chia video, Ghép nhiều video, Tách âm thanh / hình ảnh và Ghép âm thanh + video (Mux).",
                when_to_use="Trước khi tạo dự án, khi cần cắt video dài thành nhiều phần, nối clip, trích xuất file âm thanh hoặc lồng audio mới vào video.",
                steps=(
                    "Chọn tab tương ứng: Cắt / Chia video (theo thời lượng, chia đều hoặc khoảng thời gian), Ghép video, Tách âm thanh / video hoặc Mux âm thanh + video.",
                    "Chọn file nguồn, chế độ xử lý (stream copy nhanh hoặc mã hóa lại) và thư mục lưu.",
                    "Chạy xử lý rồi đưa file kết quả vào dự án Quality hoặc hàng đợi Performance.",
                ),
            ),
            locate_ids=("media_tools.dialog",),
            related_ids=("launcher.media_tools", "launcher.new_project"),
            keywords_en=("media tools", "split", "trim", "merge", "separate audio", "mux", "ffmpeg"),
            keywords_vi=("công cụ media", "cắt video", "chia video", "ghép video", "tách âm thanh", "mux"),
        ),
        _entry(
            "subtitle_editor.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="Subtitle Editor Dialog",
                location="Editor → Inspector (Subtitle cue) → Subtitle Editor",
                role="Batch-reviews, searches, replaces, deletes/restores, and edits all translated subtitle lines in a single table alongside timestamps and original text while preserving timing, speakers, and styles.",
                when_to_use="When proofreading or fixing multiple translated subtitle lines at once instead of clicking cues one by one on the Timeline.",
                steps=(
                    "Use Find / Replace All to fix recurring names or terminology, or double-click any row in Translated text to edit directly (or use AI Rewrite… / Delete Selected).",
                    "Click Update to apply your staged edits back to the project while keeping cue timings, speaker links, and styles intact.",
                    "Regenerate TTS only for the lines whose text changed.",
                ),
                notes=(
                    "Use Delete Selected instead of leaving a subtitle cell blank. Unchanged cues retain their existing cached TTS audio.",
                ),
            ),
            vi=LocalizedCopy(
                title="Trình chỉnh sửa phụ đề tập trung",
                location="Trình biên tập → Bảng thuộc tính (Inspector) → Trình chỉnh sửa phụ đề",
                role="Duyệt, tìm kiếm, thay thế hàng loạt, xóa/khôi phục và sửa toàn bộ lời thoại đã dịch trong một bảng duy nhất kèm mốc thời gian và câu gốc mà vẫn giữ nguyên timing, người nói và kiểu chữ.",
                when_to_use="Khi cần rà soát chính tả, sửa thuật ngữ đồng loạt hoặc chỉnh nhiều câu phụ đề cùng lúc thay vì bấm từng câu trên Timeline.",
                steps=(
                    "Dùng Tìm kiếm / Thay thế tất cả để sửa nhanh tên riêng hoặc nhấp đúp vào cột Bản dịch để sửa trực tiếp (hoặc dùng Viết lại bằng AI… / Xóa dòng đã chọn).",
                    "Bấm Cập nhật để lưu toàn bộ thay đổi mà không làm lệch timing, vai người nói hay kiểu chữ.",
                    "Chỉ những câu bị thay đổi nội dung mới cần tạo lại giọng TTS.",
                ),
                notes=(
                    "Hãy dùng Xóa dòng đã chọn nếu muốn bỏ câu thay vì để trống nội dung. Các câu giữ nguyên sẽ vẫn dùng lại cache giọng TTS cũ.",
                ),
            ),
            locate_ids=("subtitle_editor.dialog",),
            related_ids=("editor.inspector", "editor.tab_review", "subtitle_shortening.dialog"),
            keywords_en=("subtitle editor", "batch edit", "find and replace", "proofread", "translated text", "preserve timing"),
            keywords_vi=("trình chỉnh sửa phụ đề", "sửa hàng loạt", "tìm và thay thế", "rà soát", "giữ nguyên timing"),
        ),
        _entry(
            "supporter.dialog",
            "popups",
            "dialog",
            en=LocalizedCopy(
                title="CapCap Supporter Dialog",
                location="Launcher → Supporter (bottom-left footer)",
                role="Activates, refreshes, or removes an admin-issued CCSP-… Supporter key, displays activation status, installation ID, and expiry date, and gives direct access to Notification Bell and Priority Support.",
                when_to_use="When activating a new Supporter key, checking key expiration, updating release status, or opening Priority Support.",
                steps=(
                    "Paste your admin-issued CCSP-… key into the key field and click Activate key (or click Supporter website if you need to register/obtain a key).",
                    "Check Status, Expires, and Installation fields, and click Refresh to sync updates or ticket status.",
                    "Use the Notification Bell in the dialog or open Priority Support if you need assistance (or Remove key to clear local activation).",
                ),
                notes=(
                    "Each key activates 1 installation only and is stored encrypted via Windows DPAPI. Removing a key does not restore its activation.",
                ),
            ),
            vi=LocalizedCopy(
                title="Hộp thoại CapCap Supporter",
                location="Launcher → Nút Supporter (góc dưới bên trái)",
                role="Kích hoạt, làm mới hoặc gỡ key CCSP-… do admin cấp; xem trạng thái, mã bản cài đặt (Installation ID), ngày hết hạn và mở nhanh Chuông thông báo hoặc Hỗ trợ ưu tiên.",
                when_to_use="Khi cần nhập key Supporter mới, kiểm tra hạn dùng, làm mới trạng thái cập nhật hoặc gửi yêu cầu Hỗ trợ ưu tiên.",
                steps=(
                    "Dán mã key CCSP-… do admin cấp vào ô nhập rồi bấm Kích hoạt key (hoặc bấm Trang Supporter để đăng ký nhận key).",
                    "Kiểm tra mục Trạng thái, Hết hạn và Bản cài đặt; bấm Làm mới để đồng bộ thông báo hoặc trạng thái phiếu hỗ trợ.",
                    "Mở Chuông thông báo hoặc Hỗ trợ ưu tiên khi cần trợ giúp (hoặc bấm Gỡ key để xóa kích hoạt trên máy hiện tại).",
                ),
                notes=(
                    "Mỗi key chỉ kích hoạt cho 1 bản cài đặt và được lưu mã hóa qua Windows DPAPI. Gỡ key không hoàn lại lượt kích hoạt.",
                ),
            ),
            locate_ids=("supporter.dialog",),
            related_ids=("launcher.supporter", "launcher.notifications"),
            keywords_en=("supporter dialog", "ccsp", "activate key", "installation id", "expiry", "notification bell", "priority support"),
            keywords_vi=("hộp thoại supporter", "ccsp", "kích hoạt key", "mã bản cài đặt", "hết hạn", "chuông thông báo", "hỗ trợ ưu tiên"),
        ),
    ]
)


def get_entry(help_id: str) -> HelpEntry | None:
    """Return the HelpEntry matching ``help_id``, or None if missing."""
    return HELP_CATALOG.get(str(help_id or "").strip())


def _normalize_lang(lang: str) -> str:
    return "vi" if str(lang or "").strip().lower().startswith("vi") else "en"


def localized_copy(entry: HelpEntry, lang: str) -> LocalizedCopy:
    """Return the localized copy for ``entry`` ('vi' or default 'en')."""
    return entry.vi if _normalize_lang(lang) == "vi" else entry.en


def category_label(category: str, lang: str) -> str:
    """Return a display label for ``category`` in the requested language."""
    pair = _CATEGORY_LABELS.get(category)
    if pair is None:
        return category
    return pair[1] if _normalize_lang(lang) == "vi" else pair[0]


def _ordered_entries() -> list[HelpEntry]:
    by_cat: dict[str, list[HelpEntry]] = {cat: [] for cat in CATEGORY_ORDER}
    extra: list[HelpEntry] = []
    for entry in HELP_CATALOG.values():
        if entry.category in by_cat:
            by_cat[entry.category].append(entry)
        else:
            extra.append(entry)
    ordered: list[HelpEntry] = []
    for cat in CATEGORY_ORDER:
        ordered.extend(by_cat[cat])
    ordered.extend(extra)
    return ordered


SCENARIO_LIST: tuple[HelpScenario, ...] = (
    # ------------------------------------------------------------------
    # Group 1: voice_audio (6)
    # ------------------------------------------------------------------
    HelpScenario(
        id="scenario.tts_fast_overlap",
        category="voice_audio",
        en=LocalizedScenario(
            title="TTS voice sounds too fast or overlaps",
            symptom=(
                "The dubbed TTS speech rushes through lines, sounds unnatural due to heavy speedup, "
                "or collides with the next cue."
            ),
            solutions=(
                "Open the Voice tab and switch Voice sync mode to Fit Voice so CapCap slows down video segments or freezes frames instead of rushing speech.",
                "Select the rushed cue on the Timeline, then lower per-cue speed in the Inspector or widen the cue segment if there is free space.",
                "Open the Result assessment tab and use Shorten with AI on overly long lines, then regenerate TTS for the shortened cues.",
            ),
        ),
        vi=LocalizedScenario(
            title="Giọng đọc TTS bị nhanh, gấp hoặc chồng câu sau",
            symptom=(
                "Giọng lồng tiếng đọc quá nhanh, nghe gấp gáp mất tự nhiên vì bị tăng tốc quá mức "
                "hoặc đè lên câu tiếp theo."
            ),
            solutions=(
                "Vào tab Giọng đọc và chuyển chế độ đồng bộ sang Fit Voice để CapCap tự làm chậm video hoặc giữ khung hình thay vì ép giọng đọc nhanh.",
                "Chọn câu bị nhanh trên Timeline, giảm tốc độ riêng trong bảng Inspector hoặc kéo rộng đoạn câu nếu khoảng trống còn dư.",
                "Mở tab Đánh giá kết quả và bấm Rút gọn bằng AI cho các câu quá dài, sau đó tạo lại giọng TTS cho những câu đã rút gọn.",
            ),
        ),
        locate_ids=("editor.tab_voice", "editor.inspector", "editor.tab_review"),
        related_scenario_ids=(
            "scenario.tts_quality",
            "scenario.edit_single_cue",
            "scenario.preview_review_capcut",
        ),
        keywords_en=("tts", "fast", "speed", "overlap", "fit voice", "shorten", "rushed"),
        keywords_vi=("tts", "nhanh", "gấp", "chồng câu", "fit voice", "rút gọn", "tốc độ"),
    ),
    HelpScenario(
        id="scenario.tts_quality",
        category="voice_audio",
        en=LocalizedScenario(
            title="Voice is not natural or good enough",
            symptom=(
                "The synthesized voice sounds robotic, muffled, low-resolution, or gets drowned out "
                "by background music."
            ),
            solutions=(
                "Open the Voice tab and switch to a higher-quality TTS engine/model (ElevenLabs, CapCut TTS, VieNeu, or OmniVoice voice clone with higher quality steps).",
                "Open the Audio tab and set Export Audio Quality to Standard or High (48 kHz stereo) instead of Economy (16 kHz mono).",
                "Rebalance the Voice vs Music/Original volume sliders in the Audio tab so speech stays clear and prominent.",
            ),
        ),
        vi=LocalizedScenario(
            title="Giọng đọc chưa hay hoặc chưa tự nhiên",
            symptom=(
                "Giọng đọc nghe còn máy móc, bị nghẹt, chất lượng âm thanh thấp hoặc bị nhạc nền lấn át."
            ),
            solutions=(
                "Vào tab Giọng đọc để đổi sang engine/model chất lượng cao hơn (ElevenLabs, CapCut TTS, VieNeu, hoặc nhân bản giọng OmniVoice với số bước chất lượng cao hơn).",
                "Mở tab Âm thanh và đặt Chất lượng âm thanh xuất sang Chuẩn hoặc Cao (48 kHz stereo) thay vì Tiết kiệm (16 kHz mono).",
                "Cân chỉnh lại thanh âm lượng Giọng đọc so với Nhạc nền/Âm thanh gốc trong tab Âm thanh để lời thoại nổi rõ.",
            ),
        ),
        locate_ids=("editor.tab_voice", "editor.tab_audio"),
        related_scenario_ids=("scenario.tts_fast_overlap", "scenario.remove_original_voice"),
        keywords_en=("voice", "natural", "quality", "elevenlabs", "capcut tts", "vieneu", "omnivoice", "48 khz"),
        keywords_vi=("giọng đọc", "tự nhiên", "chất lượng", "hay", "âm thanh", "nhạc nền", "48 khz"),
    ),
    HelpScenario(
        id="scenario.remove_original_voice",
        category="voice_audio",
        en=LocalizedScenario(
            title="Remove original voice (keep BGM & dubbing)",
            symptom=(
                "The original speaker's voice is still audible underneath the new dubbing, or you want "
                "only background music plus your dubbed voice."
            ),
            solutions=(
                "Before running: open the Media tab and set Audio Cleanup to Cleaner voice (remove original voice) so CapCap separates vocals and keeps the BGM for mixing.",
                "If already processed in Fast mode: open the Advanced tab and click Separate Voice and Background.",
                "To mute all original audio (including original BGM): open the Audio tab and pick the Dub Only preset, drag Original volume to 0%, or mute the Original Audio track on the Timeline.",
            ),
            notes=(
                "Running in GPU (CUDA) mode with the GPU Acceleration Pack makes vocal separation much faster.",
            ),
        ),
        vi=LocalizedScenario(
            title="Muốn xóa giọng gốc (giữ nhạc nền & lồng tiếng)",
            symptom=(
                "Giọng nói gốc trong video vẫn còn lọt vào dưới giọng lồng tiếng mới, hoặc bạn muốn "
                "chỉ giữ lại nhạc nền gốc cùng giọng đọc mới."
            ),
            solutions=(
                "Trước khi chạy: mở tab Media và đặt Xử lý âm thanh sang Giọng sạch hơn (xóa giọng gốc) để CapCap tách lời gốc và giữ lại nhạc nền để trộn.",
                "Nếu đã lỡ chạy chế độ Nhanh: mở tab Nâng cao và bấm Tách giọng nói và nhạc nền.",
                "Nếu muốn tắt toàn bộ âm thanh gốc (kể cả nhạc nền gốc): vào tab Âm thanh chọn preset Chỉ lồng tiếng, kéo âm lượng Gốc về 0% hoặc tắt tiếng track Âm thanh gốc trên Timeline.",
            ),
            notes=(
                "Chạy ở chế độ GPU (CUDA) kèm Gói tăng tốc GPU sẽ tách giọng và nhạc nền nhanh hơn rất nhiều.",
            ),
        ),
        locate_ids=("editor.tab_media", "editor.tab_audio", "editor.tab_advanced", "editor.timeline"),
        related_scenario_ids=("scenario.tts_quality", "scenario.edit_single_cue"),
        keywords_en=("remove voice", "original voice", "bgm", "dub only", "separate", "vocal", "audio cleanup"),
        keywords_vi=("xóa giọng gốc", "tách giọng", "nhạc nền", "chỉ lồng tiếng", "giọng sạch hơn"),
    ),
    HelpScenario(
        id="scenario.edit_single_cue",
        category="voice_audio",
        en=LocalizedScenario(
            title="Edit a few cues without rerunning the whole video",
            symptom=(
                "Only a handful of subtitle lines have typos, wrong speaker voices, or timing issues, "
                "and you do not want to rerun the full pipeline."
            ),
            solutions=(
                "Select the cue on the Timeline, edit its text, speaker, or speed in the Inspector, and click Regenerate TTS for that cue only.",
                "Use the 3-tab Subtitle Inspector: search and filter in List (All / Needs TTS / Extended), step between cues with ◀/▶ in Edit, and run Find & Replace All, Import SRT, Auto-Fit All Voice, or Revert All Freezes from Tools.",
                "To proofread or find-and-replace across many lines at once without changing timing, speakers, or styles, click Subtitle Editor in the Inspector and regenerate TTS only for modified lines.",
                "If timing was shifted accidentally while dragging, click Restore timing in the Inspector to revert that cue's original timing.",
            ),
        ),
        vi=LocalizedScenario(
            title="Sửa vài câu phụ đề/giọng mà không chạy lại cả video",
            symptom=(
                "Chỉ có vài câu bị sai chính tả, nhầm người nói hoặc lệch nhịp và bạn không muốn chạy lại toàn bộ quy trình."
            ),
            solutions=(
                "Chọn câu đó trên Timeline, sửa nội dung, người nói hoặc tốc độ trong bảng Inspector rồi bấm Tạo lại TTS cho riêng câu đó.",
                "Dùng Bảng kiểm tra phụ đề 3 tab: tìm và lọc ở Danh sách (Tất cả / Chờ tạo TTS / Kéo dài), chuyển câu bằng ◀/▶ ở Chỉnh sửa, rồi chạy Tìm & thay thế tất cả, Nhập SRT, Khớp giọng đọc toàn bộ hoặc Hoàn tác toàn bộ đóng băng ở Công cụ.",
                "Nếu cần rà soát hoặc tìm-thay-thế nhiều dòng cùng lúc mà vẫn giữ nguyên timing, người nói và kiểu chữ, bấm Trình chỉnh sửa phụ đề (Subtitle Editor) trong Inspector rồi chỉ tạo lại TTS cho những câu đã sửa.",
                "Nếu lỡ kéo lệch thời gian của câu, bấm Khôi phục timing trong Inspector để trả lại mốc thời gian gốc.",
            ),
        ),
        locate_ids=("editor.inspector", "editor.timeline", "subtitle_editor.dialog"),
        related_scenario_ids=("scenario.tts_fast_overlap", "scenario.timeline_layers"),
        keywords_en=("edit cue", "regenerate tts", "single cue", "restore timing", "typo", "subtitle editor", "subtitle inspector", "3 tabs", "list edit tools", "find replace", "needs tts", "extended"),
        keywords_vi=("sửa câu", "tạo lại tts", "chính tả", "khôi phục timing", "không chạy lại", "trình chỉnh sửa phụ đề", "bảng kiểm tra phụ đề", "3 tab", "tìm và thay thế", "chờ tạo tts", "kéo dài"),
    ),
    HelpScenario(
        id="scenario.voice_clone",
        category="voice_audio",
        en=LocalizedScenario(
            title="Clone a custom voice from an audio sample (VieNeu / OmniVoice)",
            symptom=(
                "You want the dubbed narration or dialogue to sound like a specific person or character "
                "using a short reference recording instead of stock voices."
            ),
            solutions=(
                "Open Launcher → Manage Resources to make sure the VieNeu or OmniVoice pack is downloaded.",
                "In the Editor's Voice tab, select VieNeu-TTS or OmniVoice as the Voice engine, then click + Clone Voice.",
                "Upload a clean 3–15 second audio clip (max 30 seconds, minimal background music/noise), type the exact spoken transcript, save, and audition with Preview Selected Voice.",
            ),
        ),
        vi=LocalizedScenario(
            title="Nhân bản giọng đọc từ mẫu audio (VieNeu / OmniVoice)",
            symptom=(
                "Bạn muốn giọng thuyết minh hoặc lồng tiếng giống một giọng người thật hoặc nhân vật cụ thể "
                "từ đoạn ghi âm mẫu thay vì các giọng mặc định."
            ),
            solutions=(
                "Mở Launcher → Quản lý tài nguyên để đảm bảo đã tải gói VieNeu hoặc OmniVoice.",
                "Trong tab Giọng đọc của Editor, chọn bộ máy VieNeu-TTS hoặc OmniVoice rồi bấm + Nhân bản giọng.",
                "Chọn đoạn audio sạch dài 3–15 giây (tối đa 30 giây, ít tạp âm/nhạc nền), nhập chính xác lời thoại trong đoạn mẫu, lưu lại rồi bấm Nghe thử giọng đã chọn.",
            ),
        ),
        locate_ids=("editor.tab_voice", "voice_clone.dialog"),
        related_scenario_ids=("scenario.tts_quality", "scenario.tts_fast_overlap"),
        keywords_en=("voice clone", "clone", "vieneu", "omnivoice", "sample", "reference audio", "custom voice"),
        keywords_vi=("nhân bản giọng", "tạo giọng", "vieneu", "omnivoice", "mẫu audio", "giọng tùy chỉnh"),
    ),
    HelpScenario(
        id="scenario.pronunciation_dict",
        category="voice_audio",
        en=LocalizedScenario(
            title="TTS mispronounces acronyms, numbers, or foreign words",
            symptom=(
                "Piper TTS reads abbreviations (like AI, CEO, GPU), symbols, or English loanwords "
                "awkwardly inside Vietnamese subtitles, while you still want the subtitle text to look clean on screen."
            ),
            solutions=(
                "Select a subtitle cue on the Timeline and click Normalizer Dictionary in the Inspector (available after Translation completes).",
                "Add entries under Acronyms or Non-Vietnamese Words mapping the written word to a phonetic spelling Piper reads naturally, then save. When working in a series, shared entries are also stored in Series Memory so names, foreign words, and acronyms read consistently across episodes while individual projects can still override entries.",
                "Click Preview Voice or Regenerate voice on the affected cue; subtitle text on screen remains untouched.",
            ),
            notes=(
                "Vietnamese Piper normalization also automatically improves readings for age ranges, units, temperatures, times, and dates.",
            ),
        ),
        vi=LocalizedScenario(
            title="TTS đọc sai chữ viết tắt, số hoặc từ tiếng Anh xen tiếng Việt",
            symptom=(
                "Giọng đọc Piper phát âm ngượng hoặc sai các từ viết tắt (AI, CEO, GPU…), ký hiệu hay từ tiếng Anh xen kẽ "
                "trong câu tiếng Việt, nhưng bạn vẫn muốn giữ nguyên chữ đẹp trên phụ đề."
            ),
            solutions=(
                "Chọn một câu phụ đề trên Timeline và bấm Từ điển chuẩn hóa (Normalizer Dictionary) trong bảng Inspector (mở sau khi xong bước Dịch).",
                "Thêm từ cần chỉnh vào tab Chữ viết tắt hoặc Từ không phải tiếng Việt kèm cách phiên âm để Piper đọc tự nhiên rồi lưu lại. Khi làm theo series, các mục dùng chung được lưu vào Bộ nhớ series để tên riêng, từ nước ngoài và từ viết tắt đọc đồng nhất qua các tập, trong khi từng dự án vẫn có thể ghi đè riêng.",
                "Bấm Nghe thử hoặc Tạo lại giọng ở câu vừa chỉnh; chữ phụ đề hiển thị trên video vẫn giữ nguyên không đổi.",
            ),
            notes=(
                "Bộ chuẩn hóa giọng Piper tiếng Việt cũng tự động đọc mượt hơn các khoảng tuổi, đơn vị đo, nhiệt độ, giờ và ngày tháng.",
            ),
        ),
        locate_ids=("editor.tab_voice", "normalizer_dict.dialog"),
        related_scenario_ids=("scenario.tts_quality", "scenario.edit_single_cue", "scenario.series_multi_episode"),
        keywords_en=("pronunciation", "normalizer dictionary", "acronym", "mispronounce", "foreign words", "piper", "series dictionary"),
        keywords_vi=("phát âm", "đọc sai", "từ điển chuẩn hóa", "viết tắt", "tiếng anh xen", "piper", "từ điển phát âm", "bộ nhớ series"),
    ),
    # ------------------------------------------------------------------
    # Group 2: transcript_translation (5)
    # ------------------------------------------------------------------
    HelpScenario(
        id="scenario.stt_inaccurate_ocr",
        category="transcript_translation",
        en=LocalizedScenario(
            title="Inaccurate transcript or video has hardcoded subtitles",
            symptom=(
                "Speech-to-text misses words due to background noise/accents, or the video already "
                "has burned-in subtitles on screen that you want to extract directly."
            ),
            solutions=(
                "Open More → Settings → Transcription: pick a larger Whisper model for better accuracy, or switch Subtitle Source to OCR (RapidOCR with Fast / Balanced / Standard quality presets — Standard is default — or Windows Media OCR with auto or 1–8 multithreading) and use Auto-detect subtitle regions or drag the OCR box on the preview.",
                "If both spoken audio and burned-in subtitles exist, switch to Hybrid (OCR + STT) to compare and pick the best wording per line.",
                "Keep the Whisper repeat-phrase and silence cleanup filters enabled in Transcription settings to reduce hallucinated loops, or import an external .srt directly if you already have one.",
            ),
        ),
        vi=LocalizedScenario(
            title="Chép lời sai nhiều hoặc video có phụ đề cứng sẵn",
            symptom=(
                "Nhận dạng giọng nói (STT) bị sai hoặc thiếu chữ do tạp âm/giọng địa phương, hoặc video "
                "đã có sẵn phụ đề cứng trên khung hình muốn quét trực tiếp."
            ),
            solutions=(
                "Vào Thêm → Cài đặt → Chép lời (Transcription): chọn model Whisper lớn hơn để chính xác hơn, hoặc đổi Nguồn phụ đề sang OCR (RapidOCR với mức chất lượng Nhanh / Cân bằng / Tiêu chuẩn — mặc định là Tiêu chuẩn — hoặc Windows Media OCR đa luồng tự động / 1–8 luồng) rồi dùng Tự tìm vùng phụ đề gốc hoặc kéo khung vùng OCR trên màn hình xem trước.",
                "Nếu video có cả lời thoại lẫn phụ đề cứng, hãy chuyển sang chế độ Kết hợp OCR + STT (Hybrid) để đối chiếu và chọn câu chuẩn nhất.",
                "Giữ bật các bộ lọc chống lặp từ và lọc khoảng lặng của Whisper trong cài đặt Chép lời để tránh bị lặp chữ ảo, hoặc nhập trực tiếp file .srt bên ngoài nếu đã có sẵn.",
            ),
        ),
        locate_ids=("editor.more_menu", "editor.preview_tools", "settings.dialog"),
        related_scenario_ids=("scenario.hybrid_ocr_stt", "scenario.translation_context", "scenario.bilingual_subtitles"),
        keywords_en=("stt", "whisper", "ocr", "rapidocr", "hardcoded subtitles", "srt", "transcript", "windows ocr", "threads", "quality preset", "balanced", "standard"),
        keywords_vi=("chép lời", "stt", "whisper", "ocr", "phụ đề cứng", "srt", "sai chữ", "đa luồng", "windows ocr", "cân bằng", "tiêu chuẩn", "tự tìm vùng"),
    ),
    HelpScenario(
        id="scenario.hybrid_ocr_stt",
        category="transcript_translation",
        en=LocalizedScenario(
            title="Combine OCR + STT, auto-detect subtitle regions & extract screen text",
            symptom="Audio speech-to-text and burned-in subtitles each miss different parts, or the video has on-screen titles/captions you want to turn into separate timed Text Layers.",
            solutions=(
                "Open More → Settings → Transcription, choose Hybrid (OCR + STT), and use Auto-detect subtitle regions on the preview (supporting multiple text regions per frame) to frame the burned-in subtitle area cleanly.",
                "After running, open the OCR vs STT comparison view (filtered to differences by default), inspect the synced video frame and replay each audio clip, then pick the wording to keep.",
                "Enable converting non-dialogue on-screen captions/titles into separate timed Text Layers (or send captured text directly from OCR Translator to a Text Layer on the Timeline).",
            ),
            notes=("Auto-detected OCR regions and comparison picks should still be reviewed quickly on tricky frames.",),
        ),
        vi=LocalizedScenario(
            title="Kết hợp OCR + STT, tự tìm nhiều vùng phụ đề & tách chữ màn hình",
            symptom="Chép lời bằng âm thanh và quét chữ OCR mỗi bên đều có chỗ sai/thiếu khác nhau, hoặc video có chữ tiêu đề/chú thích trên màn hình muốn tách thành lớp chữ riêng theo thời gian.",
            solutions=(
                "Vào Thêm → Cài đặt → Chép lời (Transcription), chọn chế độ Kết hợp OCR + STT (Hybrid) và dùng Tự tìm vùng phụ đề gốc trên khung xem trước (hỗ trợ phát hiện nhiều vùng chữ trên cùng 1 khung hình) để ôm gọn phụ đề.",
                "Sau khi chạy, mở bảng đối chiếu OCR và STT (mặc định lọc sẵn các đoạn khác biệt), xem trực tiếp khung hình video và nghe lại từng đoạn rồi chọn câu chính xác cần giữ.",
                "Bật chuyển chữ giới thiệu/chú thích trên màn hình thành lớp chữ (Text Layer) riêng theo thời gian, hoặc gửi trực tiếp kết quả từ công cụ Dịch OCR (OCR Translator) thành Text Layer trên Timeline.",
            ),
            notes=("Các vùng OCR tự tìm và kết quả đối chiếu vẫn nên kiểm tra lướt lại ở những khung hình phức tạp.",),
        ),
        locate_ids=("editor.more_menu", "editor.preview_tools", "settings.dialog", "editor.timeline"),
        related_scenario_ids=("scenario.stt_inaccurate_ocr", "scenario.blur_follow_subtitles", "scenario.timeline_layers"),
        keywords_en=("hybrid", "ocr stt", "compare ocr", "auto detect region", "multi region", "screen text", "text layer", "ocr translator"),
        keywords_vi=("hybrid", "kết hợp ocr", "so sánh ocr", "đối chiếu ocr", "tự tìm vùng", "nhiều vùng", "chữ màn hình", "text layer", "lớp chữ riêng"),
    ),
    HelpScenario(
        id="scenario.translation_context",
        category="transcript_translation",
        en=LocalizedScenario(
            title="AI translation lacks context or uses wrong pronouns",
            symptom=(
                "Translated dialogue feels stiff, misses story context, mixes up character gender/age, "
                "or uses inconsistent pronouns (e.g., anh/em, tôi/cậu)."
            ),
            solutions=(
                "Open the Context tab, enable Speaker detection and Context analysis, click Analyze, then open Review & edit to fix character profiles and pronoun rules (or submit feedback for AI to re-analyze).",
                "Select the matching Genre Preset inside Translation Settings & Prompt Review so the AI follows the right tone and terminology.",
                "In More → Settings, switch from free Google/Bing translation to an AI provider such as Gemini, OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama, or Direct Browser AI; when translating with Local AI, choose a separate AI for analysis & advanced tasks provider so Context & addressing analysis still runs with a hosted model.",
            ),
        ),
        vi=LocalizedScenario(
            title="AI dịch chưa hay, sai xưng hô hoặc thiếu ngữ cảnh",
            symptom=(
                "Bản dịch nghe cứng, thiếu mạch truyện, nhầm vai vế/giới tính nhân vật hoặc xưng hô lộn xộn."
            ),
            solutions=(
                "Mở tab Ngữ cảnh, bật Nhận diện người nói & Phân tích ngữ cảnh, bấm Phân tích rồi mở Xem lại & chỉnh sửa để sửa hồ sơ nhân vật và quy tắc xưng hô (hoặc gửi góp ý để AI phân tích lại).",
                "Chọn Preset thể loại phù hợp trong Cài đặt dịch & Xem lại Prompt để AI bám đúng văn phong và thuật ngữ.",
                "Trong Thêm → Cài đặt, chuyển từ Google/Bing miễn phí sang AI như Gemini, OpenAI, DeepSeek, Grok, OpenRouter, Custom OpenAI, Ollama hoặc Direct Browser AI; khi dịch bằng Local AI, hãy chọn riêng nhà cung cấp AI cho phân tích & tác vụ nâng cao để Phân tích ngữ cảnh & xưng hô vẫn dùng model mạnh.",
            ),
        ),
        locate_ids=("editor.tab_characters", "editor.more_menu", "translation_prompt.dialog"),
        related_scenario_ids=("scenario.series_multi_episode", "scenario.stt_inaccurate_ocr"),
        keywords_en=("translation", "pronouns", "context", "speaker", "genre preset", "gemini", "openai", "deepseek", "grok", "openrouter", "custom openai", "local ai", "analysis provider"),
        keywords_vi=("dịch", "xưng hô", "ngữ cảnh", "nhân vật", "thể loại", "prompt", "ai", "grok", "openrouter", "custom openai", "local ai", "ai phân tích"),
    ),
    HelpScenario(
        id="scenario.series_multi_episode",
        category="transcript_translation",
        en=LocalizedScenario(
            title="Multi-episode series: keep names & pronouns consistent",
            symptom=(
                "Across episodes of the same series, character names, terms, or pronoun pairs change "
                "from episode to episode."
            ),
            solutions=(
                "On Episode 1: open the Context tab → Series memory and click Create new series from this episode once characters and pronouns are finalized.",
                "On later episodes: pick the saved series in Series memory, review character links (confirming any local Voice-matching suggestions), and click Use for this episode before translating; shared Series Pronunciation Dictionary entries are also applied across episodes.",
                "When new characters appear or profiles are refined, click Update series memory, or run Series Name Consistency Check & Series-wide Find/Replace to preview matches across episodes, pick lines to fix (or restore if needed), and auto-mark changed lines for voice regeneration.",
            ),
        ),
        vi=LocalizedScenario(
            title="Video là series nhiều tập, muốn giữ nhất quán tên & xưng hô",
            symptom=(
                "Khi dịch nhiều tập trong cùng một bộ phim/series, tên nhân vật, thuật ngữ hoặc cách xưng hô bị đổi qua từng tập."
            ),
            solutions=(
                "Ở Tập 1: vào tab Ngữ cảnh → Bộ nhớ series và bấm Tạo series mới từ tập này sau khi đã chốt tên và xưng hô nhân vật.",
                "Ở các tập sau: chọn đúng series trong Bộ nhớ series, kiểm tra liên kết nhân vật (xác nhận các gợi ý khớp giọng nội bộ nếu có) rồi bấm Dùng cho tập này trước khi dịch; Từ điển phát âm dùng chung của series cũng được áp dụng đồng bộ qua các tập.",
                "Khi có nhân vật mới hoặc vừa chỉnh hồ sơ, bấm Cập nhật bộ nhớ series, hoặc dùng Kiểm tra tên nhất quán & Tìm/Thay thế toàn series để xem trước các đoạn khớp qua nhiều tập, chọn dòng cần sửa (hoặc khôi phục nếu cần) và tự đánh dấu tạo lại giọng cho các câu đã đổi.",
            ),
        ),
        locate_ids=("editor.tab_characters", "series_memory.dialog"),
        related_scenario_ids=("scenario.translation_context", "scenario.pronunciation_dict"),
        keywords_en=("series", "multi episode", "consistent", "names", "pronouns", "voice matching", "memory", "find replace", "consistency check", "pronunciation"),
        keywords_vi=("series", "nhiều tập", "nhất quán", "tên nhân vật", "xưng hô", "bộ nhớ series", "kiểm tra tên", "thay thế toàn series", "từ điển phát âm"),
    ),
    HelpScenario(
        id="scenario.browser_ai_extension",
        category="transcript_translation",
        en=LocalizedScenario(
            title="Translate with Gemini / ChatGPT Web without an API key",
            symptom=(
                "You want context-aware AI translation using your existing Gemini or ChatGPT web session "
                "without paying for or configuring an API key."
            ),
            solutions=(
                "Open More → Settings → AI Translation and select Direct Browser AI (Gemini / ChatGPT Web).",
                "Choose your browser profile / target service (Gemini or ChatGPT) and set concurrent batch workers if desired, then ensure you are signed in to that web session in your browser.",
                "Start translation and review genre presets or context/pronoun rules in the Translation Settings & Prompt Review dialog; Direct Browser AI runs in a dedicated browser window that auto-focuses on start and automatically tiles parallel worker windows.",
            ),
            notes=(
                "Keep the dedicated AI browser windows visible and uncovered while translating (a top visibility banner reminds you while active).",
                "After updating CapCap, reload the extension in chrome://extensions or edge://extensions so it stays in sync.",
            ),
        ),
        vi=LocalizedScenario(
            title="Dịch AI không cần API key qua trình duyệt (Gemini / ChatGPT Web)",
            symptom=(
                "Bạn muốn dùng AI dịch mượt theo ngữ cảnh bằng tài khoản Gemini hoặc ChatGPT trên trình duyệt "
                "mà không cần mua hay nhập API key."
            ),
            solutions=(
                "Vào Thêm → Cài đặt → Dịch bằng AI và chọn Trình duyệt AI trực tiếp (Direct Browser AI — Gemini / ChatGPT Web).",
                "Chọn dịch vụ web (Gemini hoặc ChatGPT) cùng số luồng xử lý song song phù hợp, đảm bảo trình duyệt đã đăng nhập sẵn tài khoản đó.",
                "Chạy dịch và chọn preset thể loại hoặc duyệt quy tắc nhân vật/xưng hô trong hộp thoại Kiểm tra prompt; Direct Browser AI chạy trong cửa sổ trình duyệt riêng tự động đưa lên trước khi bắt đầu và tự xếp lát các cửa sổ luồng song song.",
            ),
            notes=(
                "Giữ các cửa sổ trình duyệt AI hiển thị rõ và không bị che khuất trong lúc đang dịch (có dải nhắc hiển thị ở phía trên khi đang chạy).",
                "Sau khi cập nhật CapCap phiên bản mới, hãy reload extension trong chrome://extensions hoặc edge://extensions để đồng bộ.",
            ),
        ),
        locate_ids=("editor.more_menu", "settings.dialog", "translation_prompt.dialog"),
        related_scenario_ids=("scenario.translation_context", "scenario.series_multi_episode"),
        keywords_en=("browser ai", "gemini web", "chatgpt web", "no api key", "direct browser ai", "extension", "dedicated window", "parallel", "reload extension"),
        keywords_vi=("trình duyệt ai", "browser ai", "không cần api key", "gemini", "chatgpt", "dịch ai miễn phí", "cửa sổ riêng", "song song", "reload extension"),
    ),
    # ------------------------------------------------------------------
    # Group 3: visuals_layout (7)
    # ------------------------------------------------------------------
    HelpScenario(
        id="scenario.video_style_decorate",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Video looks plain or needs hardcoded subtitle blur",
            symptom=(
                "Original burned-in text clashes with new subtitles, or the video looks plain and "
                "needs branded logos, titles, backgrounds, or cleaner subtitle styling."
            ),
            solutions=(
                "Open the Style tab to customize font, size %, border/shadow/background box, animations, or apply saved My Presets.",
                "Use the Preview toolbar to add Blur (to cover original hardcoded text), Logo, Mask, Text, or Background layers.",
                "Select a Logo or Text layer and choose one of 7 Motion modes in its Inspector (Static, Left → Right, Right → Left, Top → Bottom, Bottom → Top, Diagonal ↘, Bounce (DVD)), then tune Motion speed; live Preview matches FFmpeg Export.",
                "Open the Video Layout tab to apply Hook + Subtitles, Title + Part, or Cinematic templates with rounded corners, drop shadow, or your saved custom layouts.",
            ),
            notes=(
                "Enable Blur following subtitles in the Inspector for a Blur layer so blur only appears when original subtitles are shown.",
            ),
        ),
        vi=LocalizedScenario(
            title="Video đơn điệu, cần che chữ gốc hoặc trang trí đẹp hơn",
            symptom=(
                "Chữ gốc dính sẵn trên video đè lên phụ đề mới, hoặc khung hình còn trống trải cần thêm logo, tiêu đề, nền hay kiểu chữ đẹp hơn."
            ),
            solutions=(
                "Mở tab Kiểu chữ để chỉnh font, cỡ chữ %, viền/đổ bóng/khung nền, hiệu ứng động hoặc áp dụng Preset của tôi.",
                "Dùng thanh công cụ Xem trước để thêm lớp Làm mờ (che chữ gốc), Logo, Mặt nạ (Mask), Chữ hoặc Hình nền.",
                "Chọn lớp Logo hoặc Chữ rồi chọn một trong 7 chế độ Chuyển động trong Inspector (Tĩnh, Trái → Phải, Phải → Trái, Trên → Dưới, Dưới → Trên, Chéo ↘, Nảy khung (DVD)), sau đó chỉnh Tốc độ chuyển động; bản xem trước khớp với lúc xuất FFmpeg.",
                "Mở tab Bố cục video để áp dụng mẫu Hook + Phụ đề, Tiêu đề + Phần hoặc Điện ảnh với bo góc, đổ bóng hoặc bố cục tùy chỉnh đã lưu.",
            ),
            notes=(
                "Bật Blur theo phụ đề trong Inspector ở lớp Làm mờ để khung làm mờ chỉ hiện đúng lúc có phụ đề gốc.",
            ),
        ),
        locate_ids=("editor.tab_style", "editor.preview_tools", "editor.tab_layout"),
        related_scenario_ids=(
            "scenario.blur_follow_subtitles",
            "scenario.video_filter_framing",
            "scenario.video_ratio",
            "scenario.timeline_layers",
        ),
        keywords_en=("blur", "hardcoded", "style", "logo", "mask", "layout", "template", "decorate", "motion", "watermark", "bounce dvd", "diagonal", "motion speed"),
        keywords_vi=("che chữ", "làm mờ", "blur", "kiểu chữ", "logo", "trang trí", "bố cục", "chuyển động", "watermark", "nảy khung dvd", "chéo", "tốc độ chuyển động"),
    ),
    HelpScenario(
        id="scenario.blur_follow_subtitles",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Blur only while subtitles appear & hug original subtitle regions",
            symptom="A full-length blur box obscures the video even when no original subtitle is on screen, or you want the blur area to tightly match the detected subtitle bounds.",
            solutions=(
                "Create or select a Blur layer on the Timeline, then enable Blur following subtitles in the Inspector to automatically split blur intervals to match primary subtitle timing (gaps without subtitles stay unblurred).",
                "Editing subtitle timing automatically updates linked follow-subtitle blur segments, and you can restore the original full blur region anytime.",
                "Combine with Auto-detect subtitle regions from OCR so the blur box hugs the original burned-in text tightly instead of covering a large area.",
            ),
        ),
        vi=LocalizedScenario(
            title="Làm mờ tự động theo phụ đề chính & ôm sát vùng phụ đề gốc",
            symptom="Vùng làm mờ chạy suốt cả video khiến khung hình bị mờ cả lúc không có chữ gốc, hoặc bạn muốn khung làm mờ ôm gọn sát vị trí phụ đề gốc.",
            solutions=(
                "Tạo hoặc chọn một lớp Làm mờ (Blur) trên Timeline, sau đó bật Blur theo phụ đề trong Inspector để tự động tách các đoạn làm mờ theo đúng thời điểm xuất hiện của phụ đề chính (đoạn không có phụ đề sẽ không bị mờ).",
                "Khi kéo chỉnh thời gian phụ đề, các đoạn blur theo phụ đề sẽ tự cập nhật đồng bộ; bạn luôn có thể bấm khôi phục lại vùng blur ban đầu.",
                "Kết hợp với Tự tìm vùng phụ đề gốc của OCR để đặt khung làm mờ ôm sát chữ gốc thay vì che một mảng lớn.",
            ),
        ),
        locate_ids=("editor.preview_tools", "editor.timeline", "editor.inspector"),
        related_scenario_ids=("scenario.video_style_decorate", "scenario.hybrid_ocr_stt", "scenario.timeline_layers"),
        keywords_en=("blur follow subtitles", "timed blur", "subtitle blur", "hug subtitle", "auto blur", "restore blur"),
        keywords_vi=("blur theo phụ đề", "làm mờ theo phụ đề", "ôm sát phụ đề", "tự động làm mờ", "khôi phục blur"),
    ),
    HelpScenario(
        id="scenario.video_filter_framing",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Apply color filters, mirror video, and adjust framing",
            symptom=(
                "The video looks dull or needs a color preset, needs horizontal flipping to avoid "
                "mirror issues, or the subject is off-center when cropped."
            ),
            solutions=(
                "Click the Video track on the Timeline to open the Video Inspector: choose a Filter preset or adjust Brightness, Contrast, and Saturation sliders (use Reset filter to revert).",
                "Toggle Mirror horizontally in the Video Inspector to flip the source video left-to-right while keeping subtitles, text, and logos readable.",
                "In the Media tab, switch between Fit and Fill; in Fill mode drag the preview framing to shift focus, or click Reset Framing in the Media tab to recenter.",
            ),
        ),
        vi=LocalizedScenario(
            title="Chỉnh màu (Filter), lật gương và căn khung hình (Framing)",
            symptom=(
                "Video hơi tối hoặc nhạt màu cần chỉnh filter, cần lật gương ngang khung hình gốc, "
                "hoặc chủ thể bị lệch tâm khi cắt khung."
            ),
            solutions=(
                "Bấm vào track Video trên Timeline để mở Video Inspector: chọn Preset màu hoặc kéo thanh Độ sáng, Độ tương phản, Độ bão hòa (bấm Đặt lại filter để khôi phục mặc định).",
                "Bật Lật gương ngang trong Video Inspector để lật trái-phải video gốc mà vẫn giữ phụ đề, chữ và logo đúng chiều đọc.",
                "Trong tab Media, chọn Vừa khung (Fit) hoặc Lấp đầy (Fill); ở chế độ Fill có thể kéo trực tiếp khung xem trước để dời vùng lấy nét, hoặc bấm Đặt lại khung hình trong tab Media.",
            ),
        ),
        locate_ids=("editor.timeline", "editor.inspector", "editor.tab_media"),
        related_scenario_ids=("scenario.video_ratio", "scenario.video_style_decorate"),
        keywords_en=("filter", "color", "brightness", "contrast", "saturation", "mirror", "flip", "framing", "fill"),
        keywords_vi=("filter", "chỉnh màu", "lật gương", "ngang", "khung hình", "framing", "độ sáng"),
    ),
    HelpScenario(
        id="scenario.video_ratio",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Video aspect ratio does not fit (16:9 ↔ 9:16, 1:1...)",
            symptom=(
                "You need to convert a horizontal 16:9 clip into vertical 9:16 Shorts/TikTok, "
                "square 1:1, or a custom canvas size without breaking existing layers."
            ),
            solutions=(
                "Open the Media tab and change Ratio to 16:9, 9:16, 1:1, 4:3, or open Custom video canvas by ratio/pixels.",
                "Choose Fit (shows full video with padding/background) or Fill (crops to fill the target frame).",
                "Keep Auto-adjust layers enabled so subtitles, text overlays, and logos scale and reposition automatically.",
            ),
        ),
        vi=LocalizedScenario(
            title="Tỉ lệ khung hình video chưa phù hợp (16:9 ↔ 9:16, 1:1...)",
            symptom=(
                "Cần chuyển video ngang 16:9 sang dọc 9:16 (TikTok/Shorts), vuông 1:1 hoặc kích thước riêng "
                "mà không làm hỏng vị trí các layer."
            ),
            solutions=(
                "Mở tab Media và đổi Tỉ lệ (Ratio) sang 16:9, 9:16, 1:1, 4:3 hoặc chọn Khung hình tùy chỉnh theo tỉ lệ/pixel.",
                "Chọn Fit (giữ nguyên video kèm nền đệm) hoặc Fill (phóng vừa kín khung hình).",
                "Giữ bật Tự động căn chỉnh layer để phụ đề, chữ và logo tự co giãn và dời vị trí phù hợp.",
            ),
        ),
        locate_ids=("editor.tab_media", "editor.tab_layout"),
        related_scenario_ids=("scenario.video_filter_framing", "scenario.video_style_decorate"),
        keywords_en=("aspect ratio", "16:9", "9:16", "1:1", "canvas", "fit", "fill", "auto-adjust"),
        keywords_vi=("tỉ lệ", "khung hình", "16:9", "9:16", "1:1", "fit", "fill", "tự động căn chỉnh"),
    ),
    HelpScenario(
        id="scenario.bilingual_subtitles",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Create bilingual subtitles or hide subtitles on video",
            symptom=(
                "You want both source and translated subtitles on screen at once, or you want "
                "clean dubbing-only video with no subtitles burned in."
            ),
            solutions=(
                "Open the Language tab and switch Subtitle mode to Bilingual (picking Original, Import SRT, or Translate to 2nd language) or No subtitles (keeps dubbing audio).",
                "Open the Style tab and toggle between Primary and Secondary subtitle styles to set independent font sizes, colors, or drag their vertical positions on paused preview.",
            ),
        ),
        vi=LocalizedScenario(
            title="Làm phụ đề song ngữ hoặc ẩn phụ đề trên video",
            symptom=(
                "Muốn hiển thị đồng thời hai dòng phụ đề (ngôn ngữ gốc + bản dịch), hoặc muốn xuất video "
                "chỉ có giọng lồng tiếng mà không hiện chữ phụ đề."
            ),
            solutions=(
                "Vào tab Ngôn ngữ và chuyển Chế độ phụ đề sang Song ngữ (nguồn Gốc / Nhập SRT / Dịch ngôn ngữ thứ 2) hoặc Không phụ đề (vẫn giữ âm thanh lồng tiếng).",
                "Mở tab Kiểu chữ để chuyển qua lại giữa Phụ đề chính và Phụ đề phụ, chỉnh cỡ chữ/màu riêng hoặc kéo vị trí trực tiếp trên khung hình đang tạm dừng.",
            ),
        ),
        locate_ids=("editor.tab_language", "editor.tab_style"),
        related_scenario_ids=("scenario.video_style_decorate", "scenario.edit_single_cue"),
        keywords_en=("bilingual", "two languages", "hide subtitles", "no subtitles", "primary", "secondary"),
        keywords_vi=("song ngữ", "2 ngôn ngữ", "ẩn phụ đề", "không phụ đề", "phụ đề chính", "phụ đề phụ"),
    ),
    HelpScenario(
        id="scenario.timeline_layers",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Layers overlap, appear in wrong order, or get edited by mistake",
            symptom=(
                "A logo, blur box, text overlay, or sticker appears behind another layer, starts at "
                "the wrong time, or gets accidentally dragged while editing."
            ),
            solutions=(
                "On the Timeline, drag layer clips horizontally to adjust start/end timing.",
                "Drag overlay track headers vertically on the Timeline to change render stacking order.",
                "If you accidentally delete a Logo, Text, Mask, or Blur layer or finish a bad drag/resize, press Ctrl+Z (or Timeline Undo) to restore it; Ctrl+Y redoes the step.",
                "Click the eye, speaker, or lock icons on track headers to hide, mute, or lock tracks, and select any layer to fine-tune position, size, and opacity in the Inspector.",
            ),
        ),
        vi=LocalizedScenario(
            title="Các layer sai thứ tự hiển thị, lệch thời gian hoặc sợ sửa nhầm",
            symptom=(
                "Logo, ô làm mờ, chữ hoặc nhãn bị lớp khác che mất, xuất hiện sai thời điểm hoặc dễ bị kéo nhầm khi thao tác."
            ),
            solutions=(
                "Trên Timeline, kéo ngang các thanh layer để chỉnh thời điểm bắt đầu và kết thúc.",
                "Kéo dọc phần đầu (header) của các track lớp phủ trên Timeline để sắp xếp lại thứ tự hiển thị trên/dưới.",
                "Nếu lỡ xóa lớp Logo, Chữ, Mask hoặc Blur hay vừa kéo/thu phóng nhầm, nhấn Ctrl+Z (hoặc Hoàn tác trên Timeline) để khôi phục; Ctrl+Y làm lại bước vừa hoàn tác.",
                "Bấm biểu tượng mắt, loa hoặc ổ khóa trên đầu track để ẩn, tắt tiếng hoặc khóa track, và chọn layer bất kỳ để tinh chỉnh vị trí, kích thước, độ mờ trong Inspector.",
            ),
        ),
        locate_ids=("editor.timeline", "editor.inspector"),
        related_scenario_ids=("scenario.video_style_decorate", "scenario.edit_single_cue"),
        keywords_en=("layer", "timeline", "order", "overlap", "lock", "hide", "mute", "inspector", "undo", "redo", "ctrl+z", "ctrl+y", "visual layer", "delete layer"),
        keywords_vi=("layer", "timeline", "thứ tự", "đè nhau", "khóa track", "ẩn", "tắt tiếng", "hoàn tác", "làm lại", "ctrl+z", "ctrl+y", "lớp hình ảnh"),
    ),
    HelpScenario(
        id="scenario.recap_studio",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Summarize a video or build a short Recap / Review video",
            symptom=(
                "You have a long video and want a quick AI overview, viral hook ideas, or a condensed "
                "recap/review video with trimmed source scenes and narration."
            ),
            solutions=(
                "Ensure a transcript exists, then open the Summary tab to generate an AI summary, hook suggestions, or a scene-by-scene recap script at your target duration.",
                "Click Open Recap Studio to map each script line to source video start/end timecodes on the recap timeline.",
                "Edit narration text, generate recap voiceovers per scene, preview the assembled cuts, and export the final recap MP4.",
            ),
        ),
        vi=LocalizedScenario(
            title="Tóm tắt nội dung hoặc dựng video Recap / Review ngắn",
            symptom=(
                "Bạn có một video dài và muốn tóm tắt nhanh nội dung, lấy ý tưởng hook mở đầu "
                "hoặc dựng thành video recap/review ngắn có cắt cảnh và giọng dẫn riêng."
            ),
            solutions=(
                "Sau khi đã có phụ đề gốc, mở tab Tóm tắt (Summary) để tạo bản tóm tắt AI, gợi ý câu hook hoặc kịch bản recap theo thời lượng mong muốn.",
                "Bấm Mở Studio Tóm tắt (Recap Studio) để gắn từng đoạn kịch bản với khoảng thời gian cảnh nguồn trên timeline recap.",
                "Chỉnh lời dẫn, tạo giọng đọc recap cho từng đoạn, xem thử bản ghép rồi xuất file video recap MP4.",
            ),
        ),
        locate_ids=("editor.tab_summary", "recap_studio.dialog"),
        related_scenario_ids=("scenario.video_style_decorate", "scenario.preview_review_capcut"),
        keywords_en=("recap", "summary", "review video", "recap studio", "hooks", "narration", "scenes"),
        keywords_vi=("tóm tắt", "recap", "review", "recap studio", "hook", "lời dẫn", "cắt cảnh"),
    ),
    # ------------------------------------------------------------------
    # Group 4: workflow_support (7)
    # ------------------------------------------------------------------
    HelpScenario(
        id="scenario.batch_performance",
        category="workflow_support",
        en=LocalizedScenario(
            title="Process many videos or keep long videos lightweight",
            symptom=(
                "You have a folder of videos to localize sequentially, or long videos feel sluggish "
                "in the full real-time Quality timeline on lower-spec hardware."
            ),
            solutions=(
                "On the Launcher, switch work mode to Performance — video queue.",
                "Add multiple videos or an entire folder, configure each item in the lightweight still-frame Performance editor (then More → Back to Launcher), and click Process queue to run each video sequentially in an isolated worker process.",
                "When finished, click Export selected videos for batch export or Open in Quality if a specific video needs timeline polish.",
            ),
        ),
        vi=LocalizedScenario(
            title="Xử lý nhiều video liên tục hoặc video dài / máy yếu bị nặng",
            symptom=(
                "Cần làm hàng loạt nhiều video liên tiếp, hoặc video dài khiến trình biên tập Quality đầy đủ bị nặng trên máy cấu hình vừa."
            ),
            solutions=(
                "Trên Launcher, chuyển chế độ làm việc sang Performance — hàng đợi video.",
                "Thêm nhiều video hoặc cả thư mục, bấm Thiết lập từng video trong trình biên tập Performance ảnh tĩnh gọn nhẹ (xong bấm Thêm → Quay về Launcher), rồi bấm Chạy xử lý để chạy tuần tự từng video trong tiến trình riêng.",
                "Khi xong, bấm Xuất video đã chọn để xuất hàng loạt hoặc Mở trong Quality nếu cần chỉnh sâu trên timeline.",
            ),
        ),
        locate_ids=("launcher.work_mode", "launcher.queue_panel", "performance.editor"),
        related_scenario_ids=("scenario.preview_review_capcut", "scenario.troubleshooting_logs"),
        keywords_en=("batch", "queue", "performance", "many videos", "long video", "lightweight", "folder"),
        keywords_vi=("hàng loạt", "hàng đợi", "performance", "nhiều video", "video dài", "máy yếu", "nhẹ"),
    ),
    HelpScenario(
        id="scenario.preview_review_capcut",
        category="workflow_support",
        en=LocalizedScenario(
            title="Preview before export or continue editing in CapCut",
            symptom=(
                "You want to verify final audio mix, styling, and cue timing before a long export, "
                "or move the finished assets into CapCut Desktop."
            ),
            solutions=(
                "Click Fast Preview to render a 5-second sample around the playhead with final styling and audio mix.",
                "Open the Result assessment tab to detect subtitle overflow, tight timing, voice overlaps, or missing-work warnings (missing/empty/possibly untranslated lines and speech regions that may not have been transcribed — advisory only, does not block export).",
                "Click Export to render MP4 (or standalone Voice/BGM/Mix audio), optionally enabling Strip source metadata on export in Export settings (removes inherited title, author, comments, chapters; off by default, saved per project), or choose More → Export Resources → Export to CapCut to open the project in CapCut Desktop.",
            ),
        ),
        vi=LocalizedScenario(
            title="Kiểm tra nhanh trước khi xuất hoặc dựng tiếp trên CapCut Desktop",
            symptom=(
                "Muốn kiểm tra thử âm thanh trộn, kiểu chữ và nhịp câu trước khi xuất toàn bộ video, "
                "hoặc đưa sang CapCut Desktop để dựng tiếp."
            ),
            solutions=(
                "Bấm Xem nhanh 5s (Fast Preview) để xuất thử đoạn 5 giây tại vị trí con trỏ kèm đầy đủ kiểu chữ và âm thanh trộn.",
                "Mở tab Đánh giá kết quả để rà soát lỗi tràn dòng, thời lượng quá ngắn, chồng giọng hoặc cảnh báo bỏ sót (dòng trống/nghi chưa dịch và vùng lời nói có thể chưa được chép lời — chỉ mang tính cảnh báo tham khảo, không chặn xuất video).",
                "Bấm Xuất video để render MP4 (hoặc xuất riêng Voice/BGM/Mix), có thể bật tùy chọn Xóa metadata nguồn khi xuất trong cài đặt Xuất video (gỡ tiêu đề, tác giả, ghi chú, chapter sẵn có từ video gốc; mặc định tắt và lưu theo từng dự án), hoặc vào Thêm → Xuất tài nguyên → Xuất sang CapCut để mở dự án trên CapCut Desktop.",
            ),
        ),
        locate_ids=("editor.preview_5s", "editor.tab_review", "editor.export", "editor.more_menu"),
        related_scenario_ids=(
            "scenario.tts_fast_overlap",
            "scenario.batch_performance",
            "scenario.export_capcut_draft",
            "scenario.export_resources_package",
        ),
        keywords_en=("fast preview", "5s", "review", "assessment", "export", "capcut", "desktop", "metadata", "strip metadata", "missing translation", "missed speech"),
        keywords_vi=("xem nhanh", "5s", "đánh giá kết quả", "xuất video", "capcut", "desktop", "xóa metadata", "metadata", "thiếu bản dịch", "chưa dịch", "bỏ sót lời nói"),
    ),
    HelpScenario(
        id="scenario.supporter_updates",
        category="workflow_support",
        en=LocalizedScenario(
            title="Get update notifications (register & use Supporter key)",
            symptom=(
                "You want in-app release alerts with download links, admin announcements, and "
                "priority support ticket tracking using a Supporter key."
            ),
            solutions=(
                "Open Supporter at the bottom-left of Launcher and click Supporter website to register/support and receive an admin-issued CCSP-… key (no Google sign-in inside the app).",
                "Paste the key into the Supporter dialog and click Activate key; key duration starts on first successful activation and is stored encrypted on this installation.",
                "Once active, check the Notification Bell in the Launcher or Editor header for release updates, download links, admin notices, and ticket status (click Refresh or reopen the app to check, and use Supporter or More → Feedback for priority support with optional log attachment).",
            ),
            notes=(
                "Each key activates 1 installation only; Remove key does not restore the activation (contact admin for a replacement key when moving PCs).",
                "Private admin messages sent by device ID still arrive in the Notification Bell even without an active Supporter key.",
                "Free video processing works normally without a Supporter key.",
            ),
        ),
        vi=LocalizedScenario(
            title="Muốn nhận thông báo cập nhật (đăng ký & dùng Key Supporter)",
            symptom=(
                "Bạn muốn nhận thông báo bản phát hành mới kèm link tải, tin từ admin và theo dõi "
                "yêu cầu hỗ trợ ưu tiên bằng key Supporter."
            ),
            solutions=(
                "Mở nút Supporter ở góc dưới bên trái Launcher và bấm Supporter website để đăng ký/ủng hộ và nhận key CCSP-… do admin cấp (ứng dụng không yêu cầu đăng nhập Google bên trong).",
                "Dán key vào hộp thoại Supporter rồi bấm Kích hoạt key; thời hạn bắt đầu tính từ lần kích hoạt thành công đầu tiên và được lưu mã hóa trên máy này.",
                "Khi key đang hoạt động, Chuông thông báo ở tiêu đề Launcher/Editor sẽ hiển thị bản cập nhật kèm link tải, thông báo từ admin và trạng thái phiếu hỗ trợ (bấm Làm mới hoặc mở lại app để kiểm tra; dùng Supporter hoặc Thêm → Góp ý để gửi hỗ trợ ưu tiên kèm tùy chọn đính kèm log).",
            ),
            notes=(
                "Mỗi key chỉ kích hoạt được cho 1 máy; Gỡ key không hoàn lại lượt kích hoạt (liên hệ admin để xin key thay thế khi đổi máy).",
                "Tin nhắn riêng của admin gửi theo mã thiết bị vẫn hiển thị trong Chuông thông báo ngay cả khi chưa kích hoạt key Supporter.",
                "Chức năng xử lý video miễn phí vẫn hoạt động bình thường khi không có key Supporter.",
            ),
        ),
        locate_ids=("launcher.supporter", "launcher.notifications", "supporter.dialog"),
        related_scenario_ids=("scenario.troubleshooting_logs",),
        keywords_en=("supporter", "update", "notification", "bell", "ccsp", "activate key", "priority support", "device message", "private message"),
        keywords_vi=("supporter", "cập nhật", "chuông thông báo", "key", "ccsp", "kích hoạt", "hỗ trợ ưu tiên", "mã thiết bị", "tin nhắn riêng"),
    ),
    HelpScenario(
        id="scenario.troubleshooting_logs",
        category="workflow_support",
        en=LocalizedScenario(
            title="App errors, missing models, or preview/GPU issues",
            symptom=(
                "A step fails with an error, local AI/TTS/OCR models are missing, GPU mode is "
                "unavailable, or MPV video preview fails to initialize on Windows."
            ),
            solutions=(
                "Open the Advanced tab → click Export Logs, then report bugs or request features via GitHub Issues, open the Community page directly from More → Feedback / GitHub Issues, or send logs via Priority Support if you have an active Supporter key.",
                "Open Manage Resources from the Launcher or Settings to download missing Whisper/TTS/OCR models or the GPU CUDA Acceleration Pack; use the Installed / Not downloaded counters and filter buttons to isolate missing packs, and follow the CUDA 12.8 GPU callout for one-click download.",
                "If MPV preview fails to start on Windows, install installer\\vc_redist.x64.exe (Microsoft Visual C++ Redistributable x64) and restart CapCap.",
                "If you are unsure where to begin, reopen the guided Coachmark tour from More → Quick Start Guide or choose it on first-run Beginner onboarding.",
            ),
        ),
        vi=LocalizedScenario(
            title="Tool gặp lỗi, thiếu model hoặc không chạy được preview/GPU",
            symptom=(
                "Ứng dụng báo lỗi khi chạy, thiếu model AI/TTS/OCR, không bật được chế độ GPU "
                "hoặc khung xem trước MPV không khởi tạo được trên Windows."
            ),
            solutions=(
                "Mở tab Nâng cao → bấm Xuất Logs, sau đó báo lỗi hoặc góp ý tính năng qua GitHub Issues, mở trang Cộng đồng trực tiếp từ Thêm → Góp ý / GitHub Issues, hoặc gửi log qua Hỗ trợ ưu tiên nếu đang kích hoạt Supporter.",
                "Mở Quản lý tài nguyên từ Launcher hoặc Cài đặt để tải các model Whisper/TTS/OCR còn thiếu hoặc Gói tăng tốc GPU CUDA; dùng bộ đếm và nút lọc Đã cài / Chưa tải để lọc nhanh gói còn thiếu, rồi làm theo ghi chú GPU CUDA 12.8 để tải chỉ với một cú nhấp.",
                "Nếu khung xem trước MPV không chạy trên Windows, hãy cài đặt file installer\\vc_redist.x64.exe (Microsoft Visual C++ Redistributable x64) rồi khởi động lại CapCap.",
                "Nếu chưa biết bắt đầu từ đâu, mở lại tour Coachmark từ Thêm → Hướng dẫn bắt đầu nhanh hoặc chọn chế độ Người mới ở lần chạy đầu.",
            ),
        ),
        locate_ids=("editor.tab_advanced", "editor.more_menu", "launcher.resources"),
        related_scenario_ids=("scenario.supporter_updates", "scenario.batch_performance"),
        keywords_en=("error", "logs", "export logs", "missing model", "gpu", "cuda", "cuda 12.8", "installed", "not downloaded", "filter", "mpv", "vc_redist", "github", "issues", "community", "coachmark", "onboarding"),
        keywords_vi=("lỗi", "logs", "xuất logs", "thiếu model", "gpu", "cuda", "cuda 12.8", "đã cài", "chưa tải", "bộ lọc", "mpv", "vc_redist", "github", "cộng đồng", "báo lỗi", "góp ý", "coachmark", "hướng dẫn lần đầu"),
    ),
    HelpScenario(
        id="scenario.export_resources_package",
        category="workflow_support",
        en=LocalizedScenario(
            title="Export individual assets (SRT, audio, TTS) or move a project to another PC",
            symptom=(
                "You only want to grab SRT subtitles, BGM/voice audio, or individual TTS clips without re-rendering, "
                "or you want to back up and transfer an editable CapCap project to a different computer."
            ),
            solutions=(
                "Open More → Export Resources → Export Resources… and pick individual files or resource groups (Original transcript, Translated subtitles, Individual TTS clips, Audio and rendered video, Media, Project editing data) without re-running translation, TTS, or render.",
                "To move an editable project to another PC, make sure Source video, Project editing data, and any used Media layers are checked before exporting.",
                "On the destination PC, click Launcher → Import Project → Import CapCap package… to restore the bundle into a local project.",
            ),
            notes=(
                "Source video must be checked during export to re-import the package into CapCap. API keys, downloaded models, and preview caches are never packaged.",
                "If you re-import a package with the same project_uuid on a PC that already has it, CapCap offers to open the existing project.",
            ),
        ),
        vi=LocalizedScenario(
            title="Xuất tài nguyên lẻ (SRT, audio, TTS) hoặc chuyển dự án sang máy khác",
            symptom=(
                "Bạn chỉ muốn lấy riêng file phụ đề SRT, audio/nhạc nền, các file TTS lẻ mà không cần render lại, "
                "hoặc muốn đóng gói toàn bộ dự án đang dựng để chuyển sang máy tính khác."
            ),
            solutions=(
                "Vào Thêm → Xuất tài nguyên → Xuất tài nguyên… rồi tích chọn từng file lẻ hoặc theo nhóm (Phụ đề gốc, Phụ đề đã dịch, Từng file TTS riêng lẻ, Âm thanh & video đã xuất, Media, Dữ liệu chỉnh sửa dự án) mà không cần chạy lại dịch, TTS hay xuất video.",
                "Để chuyển dự án sang máy khác làm tiếp, hãy đảm bảo đã tích chọn Video nguồn (Source video), Dữ liệu chỉnh sửa dự án và các file Media đi kèm.",
                "Trên máy mới, bấm Launcher → Nhập dự án → Nhập gói CapCap… để khôi phục thành dự án hoàn chỉnh.",
            ),
            notes=(
                "Bắt buộc phải tích chọn Video nguồn khi xuất thì gói mới nhập lại vào CapCap được. API key, model đã tải và bộ nhớ đệm preview không bao giờ được đóng gói.",
                "Nếu nhập lại gói có cùng project_uuid trên máy đã có dự án đó, CapCap sẽ gợi ý mở trực tiếp dự án hiện có.",
            ),
        ),
        locate_ids=("editor.more_menu", "launcher.import_project", "resource_export.dialog"),
        related_scenario_ids=("scenario.export_capcut_draft", "scenario.preview_review_capcut"),
        keywords_en=("export resources", "capcap package", "srt", "tts clips", "transfer pc", "import package", "project_uuid"),
        keywords_vi=("xuất tài nguyên", "gói capcap", "srt", "tts lẻ", "chuyển máy", "nhập gói", "project_uuid"),
    ),
    HelpScenario(
        id="scenario.export_capcut_draft",
        category="workflow_support",
        en=LocalizedScenario(
            title="Export project to CapCut Desktop (or transfer CapCut package to another PC)",
            symptom=(
                "You want to continue editing CapCap's subtitles, TTS clips, BGM, overlays, and timing in CapCut Desktop, "
                "or share that CapCut draft bundle with another computer."
            ),
            solutions=(
                "Close CapCut Desktop first if exporting directly into CapCut's draft folder, then open More → Export Resources → Export to CapCut….",
                "CapCap creates an editable CapCap_<video>_<id> draft with primary and secondary subtitle tracks, per-cue TTS clips, BGM, Fit Voice slow/freeze splits, and Blur/Mask/Logo/Text layers & keyframes.",
                "To move the exported CapCut draft to another computer, use Launcher → Import Project → Import exported CapCut package… on the destination PC instead of dragging the folder directly.",
            ),
            notes=(
                "Do not copy/drag raw CapCut draft folders manually across PCs because media and font paths are absolute; the importer relinks them automatically.",
                "Color filters/LUTs and text animations are not transferred to CapCut drafts, and custom subtitle fonts must be installed on the target PC.",
            ),
        ),
        vi=LocalizedScenario(
            title="Xuất dự án sang CapCut Desktop (và chuyển gói CapCut sang máy khác)",
            symptom=(
                "Bạn muốn đưa toàn bộ phụ đề, từng câu TTS, nhạc nền và layer từ CapCap sang CapCut Desktop để dựng tiếp, "
                "hoặc gửi gói bản nháp CapCut đó sang một máy tính khác."
            ),
            solutions=(
                "Đóng CapCut Desktop trước khi xuất thẳng vào thư mục draft của CapCut, sau đó vào Thêm → Xuất tài nguyên → Xuất sang CapCut….",
                "CapCap sẽ tạo bản nháp CapCap_<video>_<id> chỉnh sửa được với track phụ đề chính/phụ, từng clip TTS theo câu, nhạc nền BGM, các đoạn Fit Voice làm chậm/đóng băng khung hình cùng layer Blur/Mask/Logo/Text và keyframe.",
                "Khi chuyển gói CapCut sang máy khác, trên máy đích hãy dùng Launcher → Nhập dự án → Nhập gói project vào CapCut… thay vì kéo thả thư mục thủ công.",
            ),
            notes=(
                "Không kéo thả trực tiếp thư mục draft CapCut sang máy khác vì đường dẫn file media và font là đường dẫn tuyệt đối; trình nhập của CapCap sẽ tự liên kết lại.",
                "Bộ lọc màu/LUT và hiệu ứng chữ (text animation) không được chuyển sang CapCut, và máy đích cần cài sẵn các font chữ đã dùng.",
            ),
        ),
        locate_ids=("editor.more_menu", "launcher.import_project"),
        related_scenario_ids=("scenario.export_resources_package", "scenario.preview_review_capcut"),
        keywords_en=("capcut", "export to capcut", "capcut draft", "import capcut package", "relink", "fit voice"),
        keywords_vi=("capcut", "xuất sang capcut", "draft capcut", "nhập gói capcut", "chuyển máy", "fit voice"),
    ),
    HelpScenario(
        id="scenario.media_tools",
        category="workflow_support",
        en=LocalizedScenario(
            title="Split, trim, merge videos, or separate/mux audio quickly",
            symptom=(
                "Before starting a localization project, you need to split a long video into parts, trim a segment, "
                "merge clips together, extract audio, or mux a new audio track into a video."
            ),
            solutions=(
                "Click Media Tools in the Launcher utility row to open the FFmpeg Media Tools dialog.",
                "Pick the matching tab: Split / Trim Video (by duration, equal parts, or exact timestamps), Merge Videos (stream copy or 1080p re-encode), Separate Audio / Video, or Mux Audio + Video.",
                "Run the task and load the output file directly into a new Quality project or the Performance queue.",
            ),
        ),
        vi=LocalizedScenario(
            title="Cắt, ghép video hoặc tách / ghép âm thanh nhanh (Công cụ Media)",
            symptom=(
                "Trước khi bắt đầu dự án, bạn cần chia nhỏ video dài, cắt một đoạn ngắn, nối nhiều clip lại, "
                "trích xuất file âm thanh riêng hoặc ghép track âm thanh vào video."
            ),
            solutions=(
                "Bấm Công cụ Media trên hàng nút tiện ích của Launcher để mở hộp thoại Công cụ Media (FFmpeg).",
                "Chọn đúng tab chức năng: Cắt / Chia video (theo thời lượng, chia đều hoặc mốc giờ), Ghép video (copy luồng nhanh hoặc chuẩn 1080p), Tách âm thanh / video hoặc Ghép âm thanh + video (Mux).",
                "Chạy xử lý và đưa file đầu ra trực tiếp vào dự án Quality mới hoặc hàng đợi Performance.",
            ),
        ),
        locate_ids=("launcher.media_tools", "media_tools.dialog"),
        related_scenario_ids=("scenario.batch_performance", "scenario.export_resources_package"),
        keywords_en=("media tools", "split", "trim", "merge", "separate", "mux", "audio", "ffmpeg"),
        keywords_vi=("công cụ media", "cắt video", "chia video", "ghép video", "tách âm thanh", "mux", "ffmpeg"),
    ),
    HelpScenario(
        id="scenario.v1_a1_editing_ripple_history",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Split, merge, Ripple Move, and browse edit history on V1/A1",
            symptom=(
                "You want to cut out a section of the original video/audio without re-encoding, "
                "rejoin clips you accidentally split, push following clips together cleanly, or jump back several edits."
            ),
            solutions=(
                "Select a V1 Video or A1 Audio clip on the timeline and use Split at the playhead or selection bounds; deleting keeps a gap while preserving other tracks.",
                "Select adjacent pieces from the same source and click Merge to rejoin them cleanly.",
                "Toggle Ripple Move on a track when you want dragging a clip to push or sit flush against neighboring clips instead of colliding.",
                "Open the Edit History popup next to Undo/Redo to inspect recent timeline actions and jump back to an earlier step.",
            ),
        ),
        vi=LocalizedScenario(
            title="Cắt, gộp đoạn, đẩy đoạn (Ripple Move) và xem Lịch sử chỉnh sửa",
            symptom=(
                "Bạn muốn cắt bỏ đoạn video/âm thanh gốc ngay trên timeline mà không cần xuất lại, "
                "gộp lại các đoạn lỡ cắt liền nhau, kéo dồn các đoạn sau hoặc quay lại nhanh nhiều bước chỉnh sửa."
            ),
            solutions=(
                "Chọn clip trên track V1 Video hoặc A1 Audio rồi nhấn Tách tại đầu phát hoặc hai biên vùng chọn; xóa clip sẽ giữ khoảng trống và không làm lệch các track khác.",
                "Chọn các đoạn liền kề cùng nguồn và nhấn Gộp để nối lại thành một đoạn duy nhất.",
                "Bật/tắt nút Đẩy sau (Ripple Move) trên từng track khi muốn kéo clip tự xếp sát hoặc đẩy các clip phía sau thay vì báo lỗi trùng vị trí.",
                "Mở popup Lịch sử chỉnh sửa cạnh nút Hoàn tác/Làm lại để xem danh sách thao tác và quay lại nhanh.",
            ),
        ),
        locate_ids=("editor.timeline",),
        related_scenario_ids=("scenario.timeline_layers",),
        keywords_en=("split", "merge", "ripple move", "undo", "redo", "edit history", "v1", "a1"),
        keywords_vi=("tách đoạn", "cắt video", "gộp đoạn", "đẩy sau", "ripple", "lịch sử chỉnh sửa", "hoàn tác"),
    ),
    HelpScenario(
        id="scenario.crop_zoom_rotate_video",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Crop, zoom/pan, flip, or straighten the source video",
            symptom=(
                "You want to trim unwanted borders, zoom into the main subject, rotate sideways footage, "
                "or slightly tilt a crooked shot without distorting subtitles, text, or logos."
            ),
            solutions=(
                "Select the V1 Video track to open the tabbed Video Inspector (Layout / Crop & Rotate / Color) and switch to Crop & Rotate.",
                "Toggle Crop frame to drag the 4-corner crop box directly over the dimmed preview (rule-of-thirds grid included), then toggle it off to apply.",
                "Use Rotate 90°, Flip vertically, or the Tilt angle slider (-45° to +45°). Keep Auto-fill corners enabled to zoom slightly and avoid black corner triangles.",
                "Raise Zoom (1.00x–3.00x) to unlock Pan X and Pan Y sliders. Subtitles, text, and logos remain anchored to the output canvas.",
            ),
            notes=(
                "Position Blur or Delogo regions before cropping or zooming so the interactive drag box lines up with the uncropped source frame.",
            ),
        ),
        vi=LocalizedScenario(
            title="Cắt khung (Crop), Zoom/Pan, lật hoặc xoay nghiêng video",
            symptom=(
                "Bạn muốn cắt bỏ viền thừa, phóng to vào nhân vật chính, xoay video bị quay ngang "
                "hoặc căn thẳng góc quay hơi nghiêng mà không làm méo phụ đề, chữ hay logo."
            ),
            solutions=(
                "Chọn track V1 Video để mở Video Inspector chia 3 tab (Bố cục / Cắt & xoay / Màu sắc) rồi chuyển sang tab Cắt & xoay.",
                "Bật nút Cắt khung trên preview để kéo khung 4 cạnh trực tiếp (có làm tối vùng ngoài và lưới 1/3), sau đó bỏ chọn nút để áp dụng.",
                "Dùng Xoay 90°, Lật dọc hoặc thanh Góc nghiêng (-45° → +45°). Giữ bật Tự zoom lấp góc đen để không bị hở 4 góc.",
                "Tăng Zoom (1.00x–3.00x) để mở thanh Dịch ngang và Dịch dọc. Phụ đề, chữ và logo vẫn giữ nguyên kích thước chuẩn trên khung xuất.",
            ),
            notes=(
                "Nên đặt/kéo vùng Blur hoặc Delogo trước khi cắt hoặc zoom để khung kéo trên preview khớp đúng hình gốc.",
            ),
        ),
        locate_ids=("editor.timeline", "editor.inspector"),
        related_scenario_ids=("scenario.video_filter_framing", "scenario.video_ratio"),
        keywords_en=("crop", "zoom", "pan", "rotate", "tilt", "straighten", "flip", "framing"),
        keywords_vi=("cắt khung", "crop", "zoom", "dịch khung", "xoay", "lật dọc", "góc nghiêng"),
    ),
    HelpScenario(
        id="scenario.blur_modes_delogo",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Choose between Smooth Blur, Mosaic, and Blend Background (Delogo)",
            symptom=(
                "A standard rectangular blur looks harsh over hardcoded subtitles or a corner watermark, "
                "or you want a cleaner blend or pixelated mosaic effect that matches between preview and export."
            ),
            solutions=(
                "Select a region on track B1 to open the tabbed Blur Inspector (Effect / Region & Timing).",
                "Under Effect, pick Smooth Blur (Gaussian + feathered edge), Mosaic (Pixelate), or Blend Background (Delogo) to interpolate from surrounding pixels.",
                "Adjust Blur radius, Opacity, or Pixel size as needed; preview and FFmpeg export now apply the same mode, strength, and opacity.",
                "Switch to Region & Timing to find subtitle regions, follow subtitles automatically, edit Start/End times, or copy/paste style.",
            ),
        ),
        vi=LocalizedScenario(
            title="Chọn 3 kiểu làm mờ: Mờ mượt, Ô vuông (Mosaic) hoặc Hòa nền (Delogo)",
            symptom=(
                "Vùng làm mờ hình chữ nhật thông thường trông bị cứng trên phụ đề gốc hoặc logo góc màn hình, "
                "hoặc bạn muốn kiểu che hòa nền tự nhiên / ô vuông mosaic giống hệt giữa xem trước và khi xuất."
            ),
            solutions=(
                "Chọn một vùng trên track B1 để mở Blur Inspector chia 2 tab (Hiệu ứng / Vùng & thời gian).",
                "Ở tab Hiệu ứng, chọn Mờ mượt (Gaussian + làm mềm viền), Ô vuông (Mosaic), hoặc Hòa nền (Delogo) để nội suy từ nền xung quanh.",
                "Điều chỉnh bán kính, độ mờ hoặc kích thước ô pixel; bản xem trước và video xuất ra dùng cùng kiểu mờ, độ mạnh và độ mờ.",
                "Chuyển sang tab Vùng & thời gian để tự tìm vùng phụ đề, làm mờ theo phụ đề, chỉnh thời gian Start/End hoặc sao chép/dán kiểu.",
            ),
        ),
        locate_ids=("editor.timeline", "editor.inspector"),
        related_scenario_ids=("scenario.blur_follow_subtitles", "scenario.crop_zoom_rotate_video"),
        keywords_en=("blur", "delogo", "mosaic", "pixelate", "feather", "watermark", "opacity"),
        keywords_vi=("làm mờ", "hòa nền", "delogo", "mosaic", "ô vuông", "viền mềm", "mờ mượt"),
    ),
    HelpScenario(
        id="scenario.voice_base_speed_sync",
        category="voice_audio",
        en=LocalizedScenario(
            title="Match speaking speed across multiple cloned voices",
            symptom=(
                "Different cloned voices in the same video naturally speak at different speeds at 1.0x "
                "because each reference clip has its own pacing."
            ),
            solutions=(
                "From the Voice tab, click Assign voices per speaker (or open Characters & context directly).",
                "Click Sync voice speeds, pick a baseline mode (Auto: fastest for 2 voices / P75 for 3+, Fastest, Median, or a specific character), and click Measure voices.",
                "Each local voice is measured once on a shared sentence and cached globally (paid API voices are skipped automatically). Click Apply synced speeds to raise only slower voices (capped at 1.30x).",
                "You can also fine-tune or reset Base speed (0.50x–2.00x) per character manually; it applies before global voice speed and Fit Voice.",
            ),
        ),
        vi=LocalizedScenario(
            title="Đồng bộ tốc độ đọc giữa nhiều giọng clone",
            symptom=(
                "Các giọng clone khác nhau trong cùng một video có tốc độ đọc mặc định (1.0x) nhanh chậm lệch nhau "
                "vì phụ thuộc vào tốc độ của từng đoạn audio mẫu."
            ),
            solutions=(
                "Từ tab Giọng đọc, bấm Gán giọng theo từng speaker (hoặc mở trực tiếp Nhân vật & ngữ cảnh).",
                "Bấm Đồng bộ tốc độ giọng, chọn mốc chuẩn (Tự động: 2 giọng lấy giọng nhanh nhất, ≥3 giọng lấy P75; hoặc nhanh nhất / trung vị / theo 1 nhân vật) rồi nhấn Đo tốc độ.",
                "Mỗi giọng cục bộ chỉ đo 1 lần bằng câu chuẩn và lưu cache dùng chung (tự bỏ qua giọng API trả phí). Nhấn Áp dụng đồng bộ để chỉ tăng nhẹ các giọng chậm (giới hạn 1.30x).",
                "Bạn vẫn có thể chỉnh tay hoặc đặt lại Tốc độ nền (0.50x–2.00x) cho từng nhân vật; mức này áp dụng trước tốc độ chung và Fit Voice.",
            ),
        ),
        locate_ids=("editor.tab_voice", "editor.tab_characters", "character_editor.dialog"),
        related_scenario_ids=("scenario.voice_clone", "scenario.tts_loudness_lufs_ducking"),
        keywords_en=("base speed", "sync voice speeds", "speaking rate", "voice clone", "pacing"),
        keywords_vi=("tốc độ nền", "đồng bộ tốc độ giọng", "giọng clone", "nhanh chậm"),
    ),
    HelpScenario(
        id="scenario.tts_loudness_lufs_ducking",
        category="voice_audio",
        en=LocalizedScenario(
            title="Balance TTS loudness, normalize export LUFS, and duck background music",
            symptom=(
                "Some dubbed lines sound noticeably louder or softer than others, the final MP4 volume feels uneven, "
                "or background music competes with dialogue."
            ),
            solutions=(
                "Enable TTS loudness balancing in Voice settings so each generated clip is leveled evenly before mixing.",
                "Keep Audio Ducking enabled so background music lowers automatically while characters are speaking.",
                "In Export settings, pick a target loudness preset (-14, -16, or -18 LUFS) or leave it Off to skip normalization.",
            ),
        ),
        vi=LocalizedScenario(
            title="Cân bằng âm lượng TTS, chuẩn hóa LUFS đầu ra và tự hạ nhạc nền",
            symptom=(
                "Một số câu lồng tiếng bị to nhỏ không đều nhau, âm lượng video xuất cuối hơi nhỏ hoặc quá lớn, "
                "hoặc nhạc nền lấn át lời thoại."
            ),
            solutions=(
                "Bật tùy chọn cân bằng âm lượng TTS ở phần Giọng đọc để các câu thoại được đưa về mức âm lượng đồng đều.",
                "Dùng Audio Ducking để nhạc nền tự động hạ nhỏ mỗi khi có lời thoại và tăng lại khi hết thoại.",
                "Khi xuất video, chọn mức chuẩn hóa âm lượng đầu ra (-14, -16 hoặc -18 LUFS) hoặc để Tắt nếu muốn giữ nguyên.",
            ),
        ),
        locate_ids=("editor.tab_voice", "editor.export"),
        related_scenario_ids=("scenario.voice_base_speed_sync", "scenario.tts_quality"),
        keywords_en=("loudness", "lufs", "balance", "ducking", "volume", "normalize"),
        keywords_vi=("cân bằng âm lượng", "lufs", "chuẩn hóa âm lượng", "hạ nhạc nền", "ducking"),
    ),
    HelpScenario(
        id="scenario.phase1_ux_and_help_diagnostics",
        category="workflow_support",
        en=LocalizedScenario(
            title="Use quick shortcuts, locked cues, batch styles, System Doctor, and cache cleanup",
            symptom=(
                "You want to review subtitles faster with the keyboard, protect approved lines from accidental overwrites, "
                "reuse layer styling across tracks, export a bilingual script, or check disk space and missing tools."
            ),
            solutions=(
                "Open the left-hand Help tab for quick access to the Shortcuts dialog with live search (F2 edits text, Alt+Left/Right jumps cues, Ctrl+B splits, Alt+M merges, Alt+R/H toggles), Normalizer Dictionary, System Doctor, and Cache Cleanup.",
                "Lock finished subtitle cues so translation refreshes, batch edits, AI QA, and SRT imports leave them untouched.",
                "Copy style from one layer (Text, Blur, Mask, or Logo) and paste or apply it to selected compatible layers across tracks with per-track Undo.",
                "Use hidden timeline mouse gestures: Shift + drag on the ruler to select a range, right-click a clip for the context menu (Split, Insert Video Clip, Transitions, Freeze Frame, Speed, Volume, Merge, Delete), and scroll the mouse wheel to zoom.",
                "Run System Doctor to check FFmpeg, FFprobe, libmpv, GPU/CUDA, RapidOCR, extension status, and free disk space; use Cache Cleanup to inspect project sizes and reclaim old temporary files safely.",
                "Use the default-ON text-only Next-Step guidance bar below the header to see what to do next and where to click; hide it with its ✕ button or re-enable it via the Help tab checkbox.",
            ),
        ),
        vi=LocalizedScenario(
            title="Phím tắt nhanh, khóa câu, áp dụng style hàng loạt, System Doctor & dọn cache",
            symptom=(
                "Bạn muốn duyệt phụ đề nhanh bằng bàn phím, bảo vệ các câu đã sửa chuẩn khỏi bị ghi đè, "
                "dùng lại kiểu dáng cho nhiều layer, xuất kịch bản song ngữ hoặc kiểm tra lỗi môi trường và dung lượng ổ đĩa."
            ),
            solutions=(
                "Mở tab Trợ giúp bên trái để truy cập nhanh Bảng phím tắt có tìm kiếm trực tiếp (F2 sửa câu, Alt+Trái/Phải chuyển câu, Ctrl+B tách, Alt+M gộp...), Từ điển chuẩn hóa, System Doctor và Dọn cache.",
                "Bấm khóa các câu phụ đề đã duyệt để khi dịch lại, sửa hàng loạt, chạy AI QA hoặc nhập SRT không bị ghi đè.",
                "Sao chép style từ một layer (Text, Blur, Mask hoặc Logo) và dán/áp dụng hàng loạt sang các layer tương thích (có Undo riêng từng track).",
                "Dùng các thao tác chuột ẩn trên timeline: Shift + kéo trên thước để chọn khoảng, chuột phải vào clip để mở menu ngữ cảnh (Tách, Chèn video, Chuyển cảnh, Đóng băng khung hình, Tốc độ, Âm lượng, Gộp, Xóa) và cuộn con lăn chuột để zoom.",
                "Chạy System Doctor để kiểm tra FFmpeg, libmpv, GPU/CUDA, RapidOCR, extension và dung lượng đĩa; dùng Dọn cache để xem dung lượng từng project và dọn file tạm an toàn.",
                "Dùng thanh gợi ý Bước tiếp theo dạng văn bản mặc định BẬT dưới thanh tiêu đề để biết nên làm gì tiếp theo và bấm ở đâu; ẩn bằng nút ✕ hoặc bật lại bằng ô chọn trong tab Trợ giúp.",
            ),
        ),
        locate_ids=("editor.export", "editor.subtitle_inspector_tabs", "editor.timeline"),
        related_scenario_ids=("scenario.troubleshooting_logs", "scenario.edit_single_cue"),
        keywords_en=("shortcuts", "lock cue", "copy style", "batch apply", "bilingual script", "system doctor", "cache cleanup", "shortcuts search", "shift drag", "right click", "mouse wheel zoom", "next step", "next-step suggestions", "suggestion bar"),
        keywords_vi=("phím tắt", "khóa câu", "sao chép style", "hàng loạt", "kịch bản song ngữ", "system doctor", "dọn cache", "tìm kiếm phím tắt", "shift kéo", "chuột phải", "zoom", "bước tiếp theo", "gợi ý bước tiếp theo", "thanh gợi ý"),
    ),
    HelpScenario(
        id="scenario.pip_video_overlay_chroma_key",
        category="visuals_layout",
        en=LocalizedScenario(
            title="Add a Picture-in-Picture video overlay and remove its green screen with Chroma Key",
            symptom=(
                "You want to place a second video (webcam reaction, product shot, or green-screen presenter) "
                "on top of the main video, remove its green background live, control its audio, and export it cleanly."
            ),
            solutions=(
                "In the Preview toolbar click Video Overlay (PiP) to insert a clip, or insert it directly on the P1 PiP track on the Timeline.",
                "Drag and resize the PiP overlay directly on the preview canvas to set its position and scale, then fine-tune position, scale, and opacity in the Inspector.",
                "Enable Chroma Key (green screen removal) for the PiP clip and tune it with live preview so the background disappears before export; adjust PiP audio volume or mute in the Inspector.",
                "Export the project with GPU-accelerated PiP rendering (NVIDIA NVENC, Intel QSV, or AMD AMF with automatic libx264 CPU fallback).",
            ),
            notes=(
                "PiP audio is mixed independently from A1 Audio, so you can mute the overlay or lower its volume without touching the original audio.",
            ),
        ),
        vi=LocalizedScenario(
            title="Chèn video phụ (PiP) và xóa phông xanh bằng Chroma Key",
            symptom=(
                "Bạn muốn đặt một video thứ hai (góc quay phản ứng, sản phẩm hoặc người quay phông xanh) "
                "lên trên video chính, xóa nền xanh trực tiếp, điều khiển âm thanh và xuất video sạch đẹp."
            ),
            solutions=(
                "Trên thanh công cụ Xem trước, bấm Video phụ (PiP) để chèn clip, hoặc chèn trực tiếp vào track P1 PiP trên Timeline.",
                "Kéo và thu phóng video phụ (PiP) trực tiếp trên khung xem trước để đặt vị trí và tỉ lệ, rồi tinh chỉnh vị trí, tỉ lệ và độ mờ trong Inspector.",
                "Bật Chroma Key (xóa phông xanh / tách nền xanh) cho clip PiP và tinh chỉnh với bản xem trước trực tiếp để nền biến mất trước khi xuất; chỉnh âm lượng hoặc tắt tiếng âm thanh PiP trong Inspector.",
                "Xuất video với render PiP tăng tốc GPU (NVIDIA NVENC, Intel QSV hoặc AMD AMF, tự động chuyển CPU libx264 nếu thiếu GPU).",
            ),
            notes=(
                "Âm thanh PiP được trộn độc lập với âm thanh A1, nên có thể tắt tiếng hoặc giảm âm lượng video phụ mà không ảnh hưởng tiếng gốc.",
            ),
        ),
        locate_ids=("editor.preview_tools", "editor.timeline", "editor.inspector", "editor.export"),
        related_scenario_ids=("scenario.timeline_layers", "scenario.video_style_decorate"),
        keywords_en=("pip", "video overlay", "picture in picture", "p1 pip", "chroma key", "green screen", "remove background", "pip audio"),
        keywords_vi=("video phụ", "chèn video phụ", "pip", "p1 pip", "xóa phông xanh", "tách nền xanh", "chroma key", "âm thanh pip"),
    ),
    HelpScenario(
        id="scenario.ai_providers_and_analysis_split",
        category="transcript_translation",
        en=LocalizedScenario(
            title="Use Local AI for offline translation with a separate AI for analysis & advanced tasks",
            symptom=(
                "You want private offline translation with Local AI, but still need a hosted provider such as "
                "Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter, or Custom OpenAI for Context & addressing analysis and other advanced tasks."
            ),
            solutions=(
                "Open More → Settings → AI Translation and choose Local AI for offline translation only; then pick a separate AI for analysis & advanced tasks provider for Context & addressing analysis and advanced tasks.",
                "Configure your hosted provider (Google AI Studio / Gemini, OpenAI, DeepSeek, Grok, xAI, OpenRouter, or Custom OpenAI) with its API key and base URL; the Model field is blank by default so you can enter any custom model ID.",
                "Run Context analysis on the Context tab: offline Speaker detection still works with Local AI, while Context & addressing analysis uses the AI for analysis & advanced tasks provider configured in Settings.",
            ),
            notes=(
                "Local AI needs no API key or internet connection; the separate analysis provider is only called for analysis and advanced tasks you run.",
            ),
        ),
        vi=LocalizedScenario(
            title="Dùng Local AI dịch offline cùng AI phân tích & tác vụ nâng cao chọn riêng",
            symptom=(
                "Bạn muốn dịch offline riêng tư bằng Local AI nhưng vẫn cần nhà cung cấp mạnh như "
                "Google AI Studio (Gemini), OpenAI, DeepSeek, Grok, OpenRouter hoặc Custom OpenAI cho phân tích ngữ cảnh & xưng hô và tác vụ nâng cao."
            ),
            solutions=(
                "Mở Thêm → Cài đặt → Dịch bằng AI và chọn Local AI để dịch offline; sau đó chọn riêng nhà cung cấp AI cho phân tích & tác vụ nâng cao cho phân tích ngữ cảnh & xưng hô và tác vụ nâng cao.",
                "Cấu hình nhà cung cấp (Google AI Studio / Gemini, OpenAI, DeepSeek, Grok, xAI, OpenRouter hoặc Custom OpenAI) với API key và base URL; ô Model mặc định để trống nên bạn có thể nhập bất kỳ model ID tùy chỉnh nào.",
                "Chạy Phân tích trên tab Ngữ cảnh: Nhận diện người nói offline vẫn hoạt động với Local AI, còn Phân tích ngữ cảnh & xưng hô dùng nhà cung cấp AI cho phân tích & tác vụ nâng cao đã cấu hình trong Cài đặt.",
            ),
            notes=(
                "Local AI không cần API key hay internet; nhà cung cấp phân tích riêng chỉ được gọi cho các tác vụ phân tích và nâng cao mà bạn chạy.",
            ),
        ),
        locate_ids=("settings.dialog", "editor.tab_characters", "translation_prompt.dialog"),
        related_scenario_ids=("scenario.translation_context", "scenario.series_multi_episode"),
        keywords_en=("local ai", "analysis provider", "google ai studio", "gemini", "openai", "deepseek", "grok", "xai", "openrouter", "custom openai", "model id", "offline translation"),
        keywords_vi=("local ai", "ai local", "ai phân tích", "tách riêng ai", "dịch offline", "tác vụ nâng cao", "google ai studio", "gemini", "openai", "deepseek", "grok", "xai", "openrouter", "custom openai", "model id"),
    ),
    HelpScenario(
        id="scenario.timeline_gestures_and_live_progress",
        category="workflow_support",
        en=LocalizedScenario(
            title="Use timeline mouse gestures, live progress, live TTS listening, and faster GPU/Piper runs",
            symptom=(
                "You want faster timeline editing, a progress display that does not block the preview, "
                "a way to listen to finished voice lines while TTS is still running, or you hit disk-space and slow-export issues."
            ),
            solutions=(
                "Use hidden timeline gestures: Shift + drag on the ruler to select a range, right-click a clip for the context menu (Split, Insert Video Clip, Transitions, Freeze Frame, Speed, Volume, Merge, Delete), scroll the mouse wheel to zoom, and search live in the Shortcuts dialog.",
                "Watch the compact non-blocking progress banner: it shows only the active step without hiding the video preview, and you can listen to completed TTS cues (live TTS) while voiceover generation is still running.",
                "Watch the live frame preview during export, and heed the low disk-space warning before starting a long render so you can free space or pick a smaller profile.",
                "Speed up rendering with GPU encoding (NVIDIA NVENC, Intel QSV, or AMD AMF, with automatic libx264 CPU fallback) and adaptive multi-worker Piper scaling for voiceover generation.",
            ),
            notes=(
                "GPU encoding applies across main export, PiP overlays, transitions, recap, source render, and CapCut draft export.",
            ),
        ),
        vi=LocalizedScenario(
            title="Thao tác chuột trên timeline, tiến trình gọn, nghe thử TTS và tăng tốc GPU/Piper",
            symptom=(
                "Bạn muốn thao tác timeline nhanh hơn, thanh tiến trình không che khung xem trước, "
                "nghe thử các câu giọng đã tạo xong khi quá trình tạo giọng vẫn đang chạy, hoặc gặp cảnh báo ổ đĩa và xuất video chậm."
            ),
            solutions=(
                "Dùng các thao tác chuột ẩn trên timeline: Shift + kéo trên thước để chọn khoảng, chuột phải vào clip để mở menu ngữ cảnh (Tách, Chèn video, Chuyển cảnh, Đóng băng khung hình, Tốc độ, Âm lượng, Gộp, Xóa), cuộn con lăn chuột để zoom và tìm kiếm trực tiếp trong Bảng phím tắt.",
                "Theo dõi thanh tiến trình gọn, không chặn thao tác: chỉ hiển thị bước đang chạy mà không che khung xem trước video, đồng thời có thể nghe thử các câu TTS đã tạo xong (live TTS) ngay khi quá trình tạo giọng đọc vẫn đang chạy.",
                "Theo dõi khung hình live khi xuất video và chú ý cảnh báo ổ đĩa sắp hết dung lượng trước khi render lâu để kịp giải phóng dung lượng hoặc chọn mức nén nhỏ hơn.",
                "Tăng tốc render bằng mã hóa GPU (NVIDIA NVENC, Intel QSV hoặc AMD AMF, tự động chuyển CPU libx264 khi thiếu GPU) và cơ chế đa luồng Piper thích ứng cho quá trình tạo giọng đọc.",
            ),
            notes=(
                "Mã hóa GPU áp dụng cho xuất video chính, video phụ (PiP), chuyển cảnh, recap, source render và bản nháp CapCut.",
            ),
        ),
        locate_ids=("editor.timeline", "editor.run_all", "editor.export"),
        related_scenario_ids=("scenario.phase1_ux_and_help_diagnostics", "scenario.v1_a1_editing_ripple_history"),
        keywords_en=("shift drag", "right click", "mouse wheel zoom", "shortcuts search", "progress banner", "live tts", "live preview export", "disk space warning", "nvenc", "qsv", "amf", "piper workers"),
        keywords_vi=("shift kéo", "chuột phải", "zoom", "tìm kiếm phím tắt", "thanh tiến trình", "nghe thử khi đang tạo giọng", "xem live", "cảnh báo ổ đĩa", "nvenc", "qsv", "amf", "đa luồng piper"),
    ),
)

HELP_SCENARIOS: dict[str, HelpScenario] = {s.id: s for s in SCENARIO_LIST}


def get_scenario(scenario_id: str) -> HelpScenario | None:
    """Return the HelpScenario matching ``scenario_id``, or None if missing."""
    return HELP_SCENARIOS.get(str(scenario_id or "").strip())


def localized_scenario(scenario: HelpScenario, lang: str) -> LocalizedScenario:
    """Return the localized copy for ``scenario`` ('vi' or default 'en')."""
    return scenario.vi if _normalize_lang(lang) == "vi" else scenario.en


def scenario_category_label(category: str, lang: str) -> str:
    """Return a display label for scenario ``category`` in the requested language."""
    pair = _SCENARIO_CATEGORY_LABELS.get(category)
    if pair is None:
        return category
    return pair[1] if _normalize_lang(lang) == "vi" else pair[0]


def _ordered_scenarios() -> list[HelpScenario]:
    by_cat: dict[str, list[HelpScenario]] = {cat: [] for cat in SCENARIO_CATEGORY_ORDER}
    extra: list[HelpScenario] = []
    for scenario in SCENARIO_LIST:
        if scenario.category in by_cat:
            by_cat[scenario.category].append(scenario)
        else:
            extra.append(scenario)
    ordered: list[HelpScenario] = []
    for cat in SCENARIO_CATEGORY_ORDER:
        ordered.extend(by_cat[cat])
    ordered.extend(extra)
    return ordered


def _scenario_matches(scenario: HelpScenario, needle: str) -> bool:
    if needle in scenario.id.casefold():
        return True
    for copy in (scenario.en, scenario.vi):
        if needle in copy.title.casefold() or needle in copy.symptom.casefold():
            return True
        if any(needle in item.casefold() for item in copy.solutions):
            return True
        if any(needle in item.casefold() for item in copy.notes):
            return True
    for kw in (*scenario.keywords_en, *scenario.keywords_vi):
        if needle in kw.casefold():
            return True
    return False


def search_scenarios(query: str, lang: str = "en") -> list[HelpScenario]:
    """Search HELP_SCENARIOS across both English and Vietnamese fields and IDs.

    Returns all scenarios in category/definition order when ``query`` is empty.
    ``lang`` is accepted for caller symmetry and future ranking needs.
    """
    _ = _normalize_lang(lang)
    ordered = _ordered_scenarios()
    needle = str(query or "").strip().casefold()
    if not needle:
        return ordered
    return [scenario for scenario in ordered if _scenario_matches(scenario, needle)]


def _entry_matches(entry: HelpEntry, needle: str) -> bool:
    if needle in entry.id.casefold():
        return True
    for copy in (entry.en, entry.vi):
        if any(
            needle in field.casefold()
            for field in (copy.title, copy.location, copy.role, copy.when_to_use)
        ):
            return True
        if any(needle in item.casefold() for item in copy.steps):
            return True
        if any(needle in item.casefold() for item in copy.notes):
            return True
    for kw in (*entry.keywords_en, *entry.keywords_vi):
        if needle in kw.casefold():
            return True
    return False


def search_entries(query: str, lang: str = "en") -> list[HelpEntry]:
    """Search HELP_CATALOG across both English and Vietnamese fields and entry IDs.

    Returns all entries in category/definition order when ``query`` is empty.
    ``lang`` is accepted for caller symmetry and future ranking needs.
    """
    _ = _normalize_lang(lang)
    ordered = _ordered_entries()
    needle = str(query or "").strip().casefold()
    if not needle:
        return ordered
    return [entry for entry in ordered if _entry_matches(entry, needle)]


def validate_catalog() -> list[str]:
    """Validate HELP_CATALOG, QUICK_START_STEPS, and HELP_SCENARIOS; return error strings."""
    errors: list[str] = []

    for key, entry in HELP_CATALOG.items():
        if entry.id != key:
            errors.append(f"Entry key mismatch: key={key!r} != entry.id={entry.id!r}")
        if entry.category not in VALID_CATEGORIES:
            errors.append(f"{key}: invalid category {entry.category!r}")
        if entry.scope not in VALID_SCOPES:
            errors.append(f"{key}: invalid scope {entry.scope!r}")
        for lang_code, copy in (("en", entry.en), ("vi", entry.vi)):
            for field_name in ("title", "location", "role", "when_to_use"):
                if not str(getattr(copy, field_name, "")).strip():
                    errors.append(f"{key}.{lang_code}.{field_name} must be non-empty")
        if entry.parent_id:
            if entry.parent_id == entry.id:
                errors.append(f"{key}: parent_id cannot reference self")
            elif entry.parent_id not in HELP_CATALOG:
                errors.append(f"{key}: unknown parent_id {entry.parent_id!r}")
        for rel_id in entry.related_ids:
            if rel_id not in HELP_CATALOG:
                errors.append(f"{key}: unknown related_id {rel_id!r}")
        for loc_id in entry.locate_ids:
            if loc_id not in HELP_CATALOG:
                errors.append(f"{key}: unknown locate_id {loc_id!r}")

    if not QUICK_START_STEPS:
        errors.append("QUICK_START_STEPS must not be empty")
    seen_step_ids: set[str] = set()
    for expected_idx, step in enumerate(QUICK_START_STEPS, start=1):
        if not str(step.id).strip():
            errors.append(f"QuickStartStep #{expected_idx}: id must be non-empty")
        elif step.id in seen_step_ids:
            errors.append(f"QuickStartStep duplicate id {step.id!r}")
        else:
            seen_step_ids.add(step.id)
        if step.index != expected_idx:
            errors.append(f"{step.id}: expected index {expected_idx}, got {step.index}")
        for field_name in ("en_title", "vi_title", "en_summary", "vi_summary"):
            if not str(getattr(step, field_name, "")).strip():
                errors.append(f"{step.id}.{field_name} must be non-empty")
        if not step.en_bullets:
            errors.append(f"{step.id}.en_bullets must not be empty")
        if not step.vi_bullets:
            errors.append(f"{step.id}.vi_bullets must not be empty")
        for loc_id in step.locate_ids:
            if loc_id not in HELP_CATALOG:
                errors.append(f"{step.id}: unknown locate_id {loc_id!r}")
        for rel_id in step.related_ids:
            if rel_id not in HELP_CATALOG:
                errors.append(f"{step.id}: unknown related_id {rel_id!r}")

    if len(SCENARIO_LIST) < 16:
        errors.append(f"SCENARIO_LIST must contain at least 16 scenarios, got {len(SCENARIO_LIST)}")
    seen_scenario_ids: set[str] = set()
    for idx, scenario in enumerate(SCENARIO_LIST, start=1):
        if not str(scenario.id).strip():
            errors.append(f"HelpScenario #{idx}: id must be non-empty")
        elif scenario.id in seen_scenario_ids:
            errors.append(f"HelpScenario duplicate id {scenario.id!r}")
        else:
            seen_scenario_ids.add(scenario.id)

    for key, scenario in HELP_SCENARIOS.items():
        if scenario.id != key:
            errors.append(f"Scenario key mismatch: key={key!r} != scenario.id={scenario.id!r}")
        if scenario.category not in VALID_SCENARIO_CATEGORIES:
            errors.append(f"{key}: invalid scenario category {scenario.category!r}")
        for lang_code, copy in (("en", scenario.en), ("vi", scenario.vi)):
            for field_name in ("title", "symptom"):
                if not str(getattr(copy, field_name, "")).strip():
                    errors.append(f"{key}.{lang_code}.{field_name} must be non-empty")
            if not copy.solutions or any(not str(sol).strip() for sol in copy.solutions):
                errors.append(f"{key}.{lang_code}.solutions must be non-empty")
        for loc_id in scenario.locate_ids:
            if loc_id not in HELP_CATALOG:
                errors.append(f"{key}: unknown locate_id {loc_id!r}")
        for rel_id in scenario.related_scenario_ids:
            if rel_id == scenario.id:
                errors.append(f"{key}: related_scenario_ids cannot reference self")
            elif rel_id not in HELP_SCENARIOS:
                errors.append(f"{key}: unknown related_scenario_id {rel_id!r}")

    return errors
