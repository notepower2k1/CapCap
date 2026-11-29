"""Compare two installed audio.cpp runtimes through CapCap's real TTS adapter."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import time
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from engines import omnivoice_tts as omni

TEXTS = [
    'Xin chào, hôm nay bạn có khỏe không?',
    'Mình đang kiểm tra tốc độ tạo giọng tiếng Việt để so sánh hai phiên bản trên cùng một máy tính.',
    'Sau khi nhận được lời nhắn, cô ấy quay lại trường để tìm người bạn cũ. Tuy nhiên, cuộc gặp gỡ bất ngờ đã khiến cả hai nhận ra rằng câu chuyện vẫn còn nhiều điều chưa được giải thích.',
]


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--old-runtime', type=Path, required=True)
    parser.add_argument('--new-runtime', type=Path, default=ROOT / 'bin' / 'audio_cpp')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--backends', nargs='+', default=['cuda', 'vulkan'])
    args = parser.parse_args()
    args.old_runtime, args.new_runtime = args.old_runtime.resolve(), args.new_runtime.resolve()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    voice = omni.list_voices()[0]
    data = {'machine': platform.platform(), 'cpu': platform.processor(),
            'voice': voice['id'], 'model': str(omni.model_path()),
            'seed': 1234, 'guidance_scale': 2, 'speed': 1, 'rounds': args.rounds,
            'texts': TEXTS, 'runs': [], 'measurements': []}

    def save():
        (args.output / 'results.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    for backend in args.backends:
        steps = 8 if backend == 'cpu' else 32
        texts = ['Xin chào bạn.'] if backend == 'cpu' else TEXTS
        for version, directory in [('v0.9.3', args.old_runtime), ('v0.9.6', args.new_runtime)]:
            runtime = omni.OmniVoiceRuntime()
            run = dict(backend=backend, version=version, steps=steps, texts=texts)
            data['runs'].append(run)
            try:
                binary = directory / backend / 'audiocpp_server.exe'
                env = dict(os.environ)
                libraries = omni.cuda_library_dir(binary.parent) if backend == 'cuda' else None
                env['PATH'] = os.pathsep.join([str(binary.parent), str(libraries or binary.parent), env.get('PATH', '')])
                build = subprocess.run([str(binary), '--version'], env=env, capture_output=True,
                                       text=True, timeout=20, **omni.subprocess_hidden_kwargs())
                run['build'] = build.stdout.strip()
                if build.returncode or not build.stdout.startswith('audio.cpp ' + version.removeprefix('v')):
                    raise RuntimeError(f'Unexpected executable version: {build.stdout} {build.stderr}')
                with patch.object(omni, 'selected_backend', return_value=backend), \
                     patch.object(omni, 'runtime_path', side_effect=lambda b='cpu': directory / b / 'audiocpp_server.exe'), \
                     patch.object(omni, 'RUNTIME_VERSION', version), \
                     patch.dict(os.environ, {'CAPCAP_OMNIVOICE_STEPS': str(steps)}):
                    started = time.perf_counter()
                    runtime._ensure_server(None)
                    run['server_start_seconds'] = time.perf_counter() - started
                    started = time.perf_counter()
                    runtime.synthesize(text=texts[0], voice=voice['id'], language='vi', speed=1.,
                                       wav_path=args.output / f'{backend}_{version}_warmup.wav')
                    run['first_inference_seconds'] = time.perf_counter() - started
                    print(f'WARM {backend} {version} steps={steps} start={run["server_start_seconds"]:.3f}s first={run["first_inference_seconds"]:.3f}s', flush=True)
                    # Vulkan may compile a different graph/pipeline for each
                    # input length. Warm every workload before timed repeats.
                    run['shape_warmups'] = []
                    for index, text in enumerate(texts[1:], 1):
                        started = time.perf_counter()
                        runtime.synthesize(text=text, voice=voice['id'], language='vi', speed=1.,
                                           wav_path=args.output / f'{backend}_{version}_shape_{index}.wav')
                        run['shape_warmups'].append(time.perf_counter() - started)
                        print(f'WARM SHAPE {backend} {version} text={index}', flush=True)
                    jobs = [(repeat, i, text) for repeat in range(args.rounds) for i, text in enumerate(texts)]
                    random.Random(1234).shuffle(jobs)
                    for repeat, index, text in jobs:
                        output = args.output / f'{backend}_{version}_{index}_{repeat}.wav'
                        started = time.perf_counter()
                        runtime.synthesize(text=text, voice=voice['id'], language='vi', speed=1., wav_path=output)
                        elapsed = time.perf_counter() - started
                        with wave.open(str(output)) as wav:
                            duration = wav.getnframes() / wav.getframerate()
                        row = dict(backend=backend, version=version, steps=steps, text=index,
                                   repeat=repeat, seconds=elapsed, audio_seconds=duration,
                                   rtf=elapsed / duration, output=str(output))
                        data['measurements'].append(row)
                        print(f'MEASURE {backend} {version} text={index} repeat={repeat} time={elapsed:.3f}s audio={duration:.3f}s RTF={row["rtf"]:.3f}', flush=True)
                        save()
            except Exception as exc:
                run['error'] = str(exc)
                print(f'ERROR {backend} {version}: {exc}', flush=True)
            finally:
                runtime.close()
                save()

    summary = []
    for backend in args.backends:
        for version in ('v0.9.3', 'v0.9.6'):
            rows = [r for r in data['measurements'] if r['backend'] == backend and r['version'] == version]
            if rows:
                summary.append(dict(backend=backend, version=version, steps=rows[0]['steps'], n=len(rows),
                                    total_seconds=sum(r['seconds'] for r in rows),
                                    median_seconds=statistics.median(r['seconds'] for r in rows),
                                    audio_seconds=sum(r['audio_seconds'] for r in rows),
                                    rtf=sum(r['seconds'] for r in rows) / sum(r['audio_seconds'] for r in rows)))
    data['summary'] = summary
    save()
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    if any('error' in run for run in data['runs']):
        raise SystemExit('Some backends failed; see results.json')


if __name__ == '__main__':
    main()
