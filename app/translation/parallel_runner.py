"""Run indexed batch workers sequentially or in parallel while preserving order."""

import concurrent.futures
import threading


def run_indexed_batches(
    items,
    worker_fn,
    *,
    max_workers=1,
    is_canceled=None,
    on_item_done=None,
    on_error=None,
):
    items = list(items)
    if not items:
        return []

    try:
        worker_count = int(max_workers or 1)
    except (TypeError, ValueError):
        worker_count = 1
    workers = max(1, min(worker_count, len(items)))

    def is_canceled_now():
        return bool(is_canceled and is_canceled())

    if workers <= 1:
        def stop_check():
            return is_canceled_now()

        results = []
        for index, item in enumerate(items):
            if is_canceled_now():
                raise InterruptedError()
            result = worker_fn(index, item, stop_check)
            if on_item_done is not None:
                on_item_done(index, result)
            results.append(result)
        return results

    stop_event = threading.Event()
    callback_lock = threading.Lock()
    results = [None] * len(items)
    first_error = [None]

    def stop_check():
        return stop_event.is_set() or is_canceled_now()

    def record_error(exc):
        if isinstance(exc, InterruptedError):
            if first_error[0] is None:
                first_error[0] = exc
        elif first_error[0] is None or isinstance(first_error[0], InterruptedError):
            first_error[0] = exc

    def run_one(index, item):
        if stop_check():
            raise InterruptedError()
        return worker_fn(index, item, stop_check)

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {
            executor.submit(run_one, index, item): index
            for index, item in enumerate(items)
        }
        failed = False
        for future in concurrent.futures.as_completed(futures):
            index = futures[future]
            try:
                result = future.result()
            except concurrent.futures.CancelledError:
                if not failed and is_canceled_now():
                    record_error(InterruptedError())
                continue
            except BaseException as exc:
                if not failed:
                    failed = True
                    stop_event.set()
                    if on_error is not None:
                        try:
                            on_error()
                        except Exception:
                            pass
                    for pending in futures:
                        pending.cancel()
                record_error(exc)
                continue
            if failed:
                continue
            with callback_lock:
                results[index] = result
                if on_item_done is not None:
                    try:
                        on_item_done(index, result)
                    except BaseException as exc:
                        if not failed:
                            failed = True
                            stop_event.set()
                            if on_error is not None:
                                try:
                                    on_error()
                                except Exception:
                                    pass
                            for pending in futures:
                                pending.cancel()
                        record_error(exc)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    if first_error[0] is not None:
        raise first_error[0]
    return [results[index] for index in range(len(items))]
