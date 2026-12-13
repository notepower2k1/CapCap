import os
import sys
import unittest
from unittest.mock import MagicMock, patch
import numpy as np
import cv2

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
for p in (PROJECT_ROOT, APP_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import ocr_processor


class TestOcrEnhancements(unittest.TestCase):
    def test_quality_affects_only_rapidocr_cache(self):
        from services.project_service import ProjectService
        from ocr_quality import ocr_quality, DETECTOR_SIZES
        service = ProjectService(PROJECT_ROOT)
        def signatures(backend):
            with patch.dict(os.environ, OCR_BACKEND=backend):
                result = []
                for value in ("fast", "balanced", "standard", "invalid"):
                    os.environ["OCR_QUALITY"] = value
                    result.append(service.build_ocr_transcription_signature(__file__))
                return result
        fast, balanced, standard, invalid = signatures("rapidocr")
        self.assertEqual(len({fast, balanced, standard}), 3)
        self.assertEqual(invalid, standard)
        self.assertEqual(len(set(signatures("winocr"))), 1)
        self.assertEqual(DETECTOR_SIZES[ocr_quality("FAST")], 224)
        self.assertEqual(DETECTOR_SIZES[ocr_quality("balanced")], 416)
        self.assertEqual(DETECTOR_SIZES[ocr_quality("")], 736)

    def test_shared_detector_size_restored_even_after_failure(self):
        engine = MagicMock()
        engine.text_det.limit_side_len = 736
        seen = []
        def recognize(*args, **kwargs):
            seen.append(engine.text_det.limit_side_len)
            if len(seen) == 2:
                raise RuntimeError("failed inference")
            return MagicMock(txts=[])
        engine.side_effect = recognize
        image = np.zeros((64, 256, 3), dtype=np.uint8)
        ocr_processor.ocr_frame(engine, image, detector_size=224)
        self.assertEqual(engine.text_det.limit_side_len, 736)
        with self.assertRaises(RuntimeError):
            ocr_processor.ocr_frame(engine, image, detector_size=416)
        ocr_processor.ocr_frame(engine, image)
        self.assertEqual(seen, [224, 416, 736])

    def test_detector_tables_match_all_byte_values_and_reuse_storage(self):
        cache = {}
        image = np.arange(256, dtype=np.uint8).reshape(16, 16)
        image = np.stack((image, image.T, 255 - image), axis=2)
        previous = None
        for mean, std in [
            ([.485, .456, .406], [.229, .224, .225]),
            ([.5] * 3, [.5] * 3),
        ]:
            target = MagicMock(scale=1/255., mean=np.array(mean), std=np.array(std))
            target.resize.side_effect = lambda img: img
            preprocess = ocr_processor._ReusableDetectorPreProcess(target, cache)
            for sample in (image, image[::-1]):
                expected = ((sample.astype(np.float32)*target.scale - target.mean) / target.std)
                actual = preprocess(sample)
                np.testing.assert_array_equal(actual, expected.transpose(2, 0, 1)[None].astype(np.float32))
                self.assertEqual(actual.dtype, np.float32)
                self.assertTrue(actual.flags.c_contiguous)
                if previous is not None:
                    self.assertIs(actual, previous)
                previous = actual
        small = preprocess(image[:8])
        self.assertEqual(small.shape, (1, 3, 8, 16))
        self.assertIsNot(previous, small)
        self.assertIs(preprocess(image.astype(np.float32)), target.return_value)
        target.resize.side_effect = None
        target.resize.return_value = None
        self.assertIsNone(preprocess(image))

    @patch("ocr_processor.subprocess.run")
    def test_hybrid_ocr_only_changes_recognition_on_measured_gpu(self, run):
        engine = MagicMock()
        det = engine.text_det.session.session
        rec = engine.text_rec.session.session
        det.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        rec.get_providers.return_value = det.get_providers.return_value
        run.return_value.stdout = "NVIDIA GeForce RTX 2060, 6144\n"
        ocr_processor._configure_ocr_sessions(engine, "PP-OCRv4")
        run.assert_not_called()
        rec.set_providers.assert_not_called()
        ocr_processor._configure_ocr_sessions(engine, "PP-OCRv6")
        rec.set_providers.assert_called_once_with(["CPUExecutionProvider"])
        det.set_providers.assert_not_called()

    @patch("ocr_processor.subprocess.run")
    def test_unverified_hardware_keeps_existing_providers(self, run):
        for report in ("RTX 3060, 6144", "RTX 2060, 12288", "RTX 2060 SUPER, 8192",
                       "RTX 2060, 6144\nRTX 4090, 24576", "N/A", ""):
            run.return_value.stdout = report
            self.assertFalse(ocr_processor._use_cpu_recognition("PP-OCRv6"))
        run.side_effect = FileNotFoundError()
        self.assertFalse(ocr_processor._use_cpu_recognition("PP-OCRv6"))

    def test_sanitize_ocr_line_repairs_radicals(self):
        # '亻尔' -> '你'
        self.assertEqual(ocr_processor._sanitize_ocr_line("临走之前再求亻尔个事"), "临走之前再求你个事")
        # '亻故' -> '做'
        self.assertEqual(ocr_processor._sanitize_ocr_line("好人亻故到底"), "好人做到底")
        # '彳亍' (2 chars) -> '行' (1 char)
        self.assertEqual(ocr_processor._sanitize_ocr_line("彳亍行行行行"), "行行行行行")

    def test_sanitize_ocr_line_strips_chinese_punctuation(self):
        self.assertEqual(ocr_processor._sanitize_ocr_line("、 ． 我今天挺谢谢你的"), "我今天挺谢谢你的")
        self.assertEqual(ocr_processor._sanitize_ocr_line("好事这是好事 ，"), "好事这是好事")
        self.assertEqual(ocr_processor._sanitize_ocr_line("——这理由有点牵强啊……"), "这理由有点牵强啊")

    def test_dim_background_for_ocr(self):
        # Create an image with bright white text in center on a gray background
        h, w = 100, 400
        img = np.full((h, w, 3), 100, dtype=np.uint8)  # gray background
        # Add white subtitle box
        img[30:70, 50:350] = (255, 255, 255)  # white text

        dimmed = ocr_processor._dim_background_for_ocr(img)
        self.assertIsNotNone(dimmed)
        self.assertEqual(dimmed.shape, img.shape)
        
        # White text area should still be bright (close to 255)
        text_pixel = dimmed[50, 100]
        self.assertGreater(text_pixel[0], 240)
        
        # Background pixel should be significantly dimmed (100 * 0.20 = 20)
        bg_pixel = dimmed[10, 10]
        self.assertLess(bg_pixel[0], 40)

    def test_dim_background_for_ocr_handles_edge_cases(self):
        self.assertIsNone(ocr_processor._dim_background_for_ocr(None))
        empty = np.array([])
        self.assertEqual(ocr_processor._dim_background_for_ocr(empty).size, 0)
        
        # All black frame -> ratio < 0.0005 -> returned untouched
        black = np.zeros((100, 100, 3), dtype=np.uint8)
        self.assertTrue(np.array_equal(ocr_processor._dim_background_for_ocr(black), black))

    def test_merge_adjacent_handles_fuzzy_and_exact(self):
        segments = [
            {"start": 212.75, "end": 213.25, "text": "临走之前再求你个事"},
            {"start": 213.25, "end": 214.25, "text": "临走之前再求亻尔个事"},  # will be sanitized to '你'
            {"start": 214.25, "end": 215.75, "text": "临走之前再求你个事"},
            {"start": 220.00, "end": 222.00, "text": "完全不同的一句话"},
        ]
        merged = ocr_processor._merge_adjacent(segments, max_gap=0.5)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "临走之前再求你个事")
        self.assertAlmostEqual(merged[0]["start"], 212.75)
        self.assertAlmostEqual(merged[0]["end"], 215.75)
        self.assertEqual(merged[1]["text"], "完全不同的一句话")

    def test_merge_adjacent_substring_flicker(self):
        # When OCR drops a trailing or leading character on one frame
        segments = [
            {"start": 10.0, "end": 11.0, "text": "你住哪啊"},
            {"start": 11.0, "end": 11.5, "text": "你住"},  # short substring flicker
            {"start": 15.0, "end": 16.0, "text": "拜拜"},
        ]
        merged = ocr_processor._merge_adjacent(segments, max_gap=0.5)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "你住哪啊")
        self.assertAlmostEqual(merged[0]["start"], 10.0)
        self.assertAlmostEqual(merged[0]["end"], 11.5)

    def test_crop_hash_and_hamming_distance(self):
        # Frame A: black background with white text block at x=50..100
        img_a = np.zeros((100, 400, 3), dtype=np.uint8)
        img_a[40:60, 50:150] = (255, 255, 255)
        h_a = ocr_processor._crop_hash(img_a)

        # Frame A_identical: same text, but background has subtle noise
        img_a_noisy = img_a.copy()
        img_a_noisy[0:20, 0:20] = (20, 30, 25)  # background noise
        h_a_noisy = ocr_processor._crop_hash(img_a_noisy)

        # Distance should be 0.0 or negligible (< threshold)
        dist_same = ocr_processor._hamming_distance(h_a, h_a_noisy)
        self.assertLess(dist_same, ocr_processor.EXACT_HASH_THRESHOLD)

        # Frame B: completely different text position / shape at x=200..350
        img_b = np.zeros((100, 400, 3), dtype=np.uint8)
        img_b[40:60, 200:350] = (255, 255, 255)
        h_b = ocr_processor._crop_hash(img_b)

        # Distance between different text shapes must exceed threshold
        dist_diff = ocr_processor._hamming_distance(h_a, h_b)
        self.assertGreater(dist_diff, ocr_processor.EXACT_HASH_THRESHOLD)

    def test_crop_hash_edge_cases(self):
        self.assertEqual(ocr_processor._hamming_distance(None, None), 1.0)
        blank_a = np.zeros((10, 10), dtype=bool)
        blank_b = np.zeros((10, 10), dtype=bool)
        self.assertEqual(ocr_processor._hamming_distance(blank_a, blank_b), 0.0)


    def test_merge_adjacent_preserves_character_names_and_single_chars(self):
        # Character name at 37s must not be swallowed by next sentence at 41s or within max_gap
        segments = [
            {"start": 37.12, "end": 37.62, "text": "由嘉郁"},
            {"start": 37.80, "end": 39.50, "text": "由嘉郁你真行啊"},
        ]
        merged = ocr_processor._merge_adjacent(segments, max_gap=0.5)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "由嘉郁")
        self.assertEqual(merged[1]["text"], "由嘉郁你真行啊")

        # 1-character utterance must not be swallowed
        segments_single = [
            {"start": 35.12, "end": 35.62, "text": "嗯"},
            {"start": 35.80, "end": 36.50, "text": "嗯好的"},
        ]
        merged_single = ocr_processor._merge_adjacent(segments_single, max_gap=0.5)
        self.assertEqual(len(merged_single), 2)
        self.assertEqual(merged_single[0]["text"], "嗯")
        self.assertEqual(merged_single[1]["text"], "嗯好的")

    def test_is_blank_region_preserves_single_character_strokes(self):
        # 1080p crop with 1 small single character (e.g. 35 bright pixels)
        h, w = 150, 800
        img = np.zeros((h, w, 3), dtype=np.uint8)
        # Put 35 bright pixels resembling a small character stroke
        img[70:75, 400:407] = (220, 220, 220)
        self.assertFalse(ocr_processor._is_blank_region(img))

        # Truly blank frame
        blank = np.zeros((h, w, 3), dtype=np.uint8)
        self.assertTrue(ocr_processor._is_blank_region(blank))

    @staticmethod
    def _rect_box(x0, y0, x1, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

    def test_sanitize_ocr_line_drops_pure_symbols(self):
        for symbol_only in ("€", "「」", "■ +", "« »"):
            self.assertEqual(ocr_processor._sanitize_ocr_line(symbol_only), "")
        self.assertEqual(ocr_processor._sanitize_ocr_line("嗯"), "嗯")
        self.assertEqual(ocr_processor._sanitize_ocr_line("OK"), "OK")
        self.assertEqual(ocr_processor._sanitize_ocr_line("1"), "1")

    def test_ocr_frame_drops_edge_slivers_and_noise(self):
        image = np.zeros((100, 400, 3), dtype=np.uint8)
        engine = MagicMock()
        engine.return_value = MagicMock(
            txts=["4.", "11", "1", "t", "话被王世平挑白了"],
            boxes=[
                self._rect_box(10, 0, 30, 4),    # h=4px micro-sliver (Rule A)
                self._rect_box(40, 0, 70, 18),   # y=[0,18] non-alpha '11' (Rule B)
                self._rect_box(80, 0, 100, 43),  # y=[0,43] low-score '1' (Rule C)
                self._rect_box(120, 0, 140, 13), # y=[0,13] low-score edge sliver + tiny vs 44px box
                self._rect_box(50, 35, 350, 79), # real 44px subtitle box
            ],
            scores=[0.95, 0.90, 0.65, 0.70, 0.96],
        )
        self.assertEqual(ocr_processor.ocr_frame(engine, image), ["话被王世平挑白了"])

        # Explicit check for y=[0,13] low-score '4.' alone
        engine.return_value = MagicMock(
            txts=["4."],
            boxes=[self._rect_box(10, 0, 30, 13)],
            scores=[0.70],
        )
        self.assertEqual(ocr_processor.ocr_frame(engine, image), [])

    def test_ocr_frame_preserves_valid_short_and_tight_crop_subtitles(self):
        image_100 = np.zeros((100, 400, 3), dtype=np.uint8)
        for text in ("嗯", "OK", "1"):
            engine = MagicMock()
            engine.return_value = MagicMock(
                txts=[text],
                boxes=[self._rect_box(180, 30, 220, 70)],
                scores=[0.92],
            )
            self.assertEqual(ocr_processor.ocr_frame(engine, image_100), [text])

        tight_crop = np.zeros((50, 400, 3), dtype=np.uint8)
        engine = MagicMock()
        engine.return_value = MagicMock(
            txts=["她怎么知道的"],
            boxes=[self._rect_box(50, 0, 350, 38)],
            scores=[0.95],
        )
        self.assertEqual(ocr_processor.ocr_frame(engine, tight_crop), ["她怎么知道的"])

    def test_ocr_frame_without_boxes_or_scores_compatibility(self):
        image = np.zeros((80, 300, 3), dtype=np.uint8)

        win_engine = MagicMock()
        win_engine.return_value = ocr_processor.WindowsMediaOcrResult(["、嗯", "€", "你好世界"])
        self.assertEqual(ocr_processor.ocr_frame(win_engine, image), ["嗯", "你好世界"])

        mock_engine = MagicMock()
        mock_engine.return_value = MagicMock(txts=["OK", "「」", "再见"])
        self.assertEqual(ocr_processor.ocr_frame(mock_engine, image), ["OK", "再见"])


if __name__ == "__main__":
    unittest.main()
