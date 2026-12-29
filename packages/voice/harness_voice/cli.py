"""CLI commands for packages/voice (`the-harness voice ...`)."""

from __future__ import annotations

import argparse
import base64
from pathlib import Path
import sys
from types import SimpleNamespace

from harness.sdk import (
    Problem,
    call_host,
    cli_output,
    cli_table,
    data as default_data_dir,
    read_host_address,
)
from harness_voice.catalog import get_vad_model
from harness_voice.host import api_models, api_prepare, api_status, api_transcribe, api_unload


def _local_server():
    return SimpleNamespace(directory=Path(default_data_dir()))


def _fmt_bytes(n: int) -> str:
    value = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} GB"


def _cmd_status(args) -> int:
    info = api_status(_local_server(), {})
    if args.json:
        cli_output(info)
        return 0
    rows = [
        {"field": "destination", "value": info["destination"]},
        {"field": "ready", "value": "yes" if info["ready"] else "no"},
        {"field": "model", "value": f"{info['model']} ({'downloaded' if info['model_downloaded'] else 'not downloaded'})"},
        {"field": "vad", "value": "downloaded" if info["vad_downloaded"] else "not downloaded"},
        {"field": "engine", "value": f"transcribe-cpp {info['engine']['engine_version']} ({'installed' if info['engine']['installed'] else 'not installed'})"},
        {"field": "gpu", "value": "allowed" if info["gpu"]["gpu_allowed"] else ("disabled" if not info["gpu"]["gpu_enabled"] else "fallback to CPU")},
        {"field": "disk", "value": f"{_fmt_bytes(info['disk']['bytes'])} ({info['disk']['files']} file(s))"},
    ]
    print(cli_table(rows, ["field", "value"]))
    return 0


def _cmd_models(args) -> int:
    info = api_models(_local_server(), {})
    if args.json:
        cli_output(info)
        return 0
    rows = [
        {
            "id": m["id"],
            "role": m["role"],
            "size": _fmt_bytes(m["size"]),
            "streaming": "yes" if m["supports_streaming"] else "no",
            "status": "downloaded" if m["downloaded"] else "-",
        }
        for m in info["models"]
    ]
    print(cli_table(rows, ["id", "role", "size", "streaming", "status"]))
    return 0


def _cmd_download(args) -> int:
    res = api_models(_local_server(), {"action": "download", "model": args.model, "include_vad": not args.no_vad})
    if args.json:
        cli_output(res)
    else:
        item = res["result"]
        print(f"Downloaded {item['id']} -> {item['path']} ({_fmt_bytes(item['size'])})")
        if "vad" in item:
            vad = item["vad"]
            print(f"Companion VAD {vad['id']} -> {vad['path']} ({_fmt_bytes(vad['size'])})")
    return 0


def _unload_running_host() -> dict | None:
    """Ask a running Session Host (if any) to unload its voice worker without starting one."""
    addr = read_host_address()
    if not addr or not addr.get("url") or not addr.get("token"):
        return None
    try:
        res = call_host(addr["url"], addr["token"], "/api/voice/unload", {}, 5.0)
        if isinstance(res, dict):
            return {**res, "host_running": True}
    except Exception:
        return None
    return None


def _cmd_delete(args) -> int:
    # Release any mmap'd model inside a running Session Host before unlinking the GGUF file.
    _unload_running_host()
    res = api_models(_local_server(), {"action": "delete", "model": args.model})
    if args.json:
        cli_output(res)
    else:
        item = res["result"]
        if item["deleted"]:
            print(f"Deleted {item['id']} (freed {_fmt_bytes(item['freed_bytes'])})")
        else:
            print(f"{item['id']} was not downloaded")
    return 0


def _cmd_prepare(args) -> int:
    body = {"warm": not args.no_warm, "download": True, "cuda": args.cuda}
    if args.model:
        body["model"] = args.model
    server = _local_server()
    try:
        res = api_prepare(server, body)
    finally:
        # Always SIGKILL-reclaim the temporary warm-up worker instead of relying on stdin EOF.
        api_unload(server, {})
    if args.json:
        cli_output(res)
    else:
        print(f"Ready: model={res['model']} python={res['engine_python']}")
    return 0


def _cmd_transcribe(args) -> int:
    wav_path = Path(args.audio).expanduser().resolve()
    if not wav_path.is_file():
        raise Problem(f"audio file not found: {wav_path}", "pass a readable 16 kHz WAV file", code="voice_file_missing")
    wav_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
    body = {"wav_b64": wav_b64, "raw": bool(args.raw)}
    if args.model:
        body["model"] = args.model
    if args.language:
        body["language"] = args.language
    if args.destination:
        body["destination"] = args.destination
    server = _local_server()
    try:
        res = api_transcribe(server, body)
    finally:
        # Always reclaim the worker after one-shot CLI transcription.
        api_unload(server, {})
    if args.json:
        cli_output(res)
    else:
        print(res["text"])
    return 0


def _cmd_unload(args) -> int:
    res = _unload_running_host()
    if res is None:
        res = {"ok": True, "unloaded": False, "host_running": False}
    if args.json:
        cli_output(res)
    else:
        print("Voice worker unloaded." if res.get("unloaded") else "Voice worker was not running.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="the-harness voice",
        description="Manage local transcribe.cpp GGUF models and run speech-to-text.",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_status = sub.add_parser("status", help="Show voice engine, model, and GPU fallback status")
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=_cmd_status)

    p_models = sub.add_parser("models", help="List curated transcribe.cpp GGUF models and local status")
    p_models.add_argument("--json", action="store_true")
    p_models.set_defaults(func=_cmd_models)

    p_dl = sub.add_parser("download", help="Download a GGUF voice model (and companion Silero VAD)")
    p_dl.add_argument("model", help=f"Model ID (e.g. sensevoice-small, parakeet-tdt-0.6b-v3, {get_vad_model().id})")
    p_dl.add_argument("--no-vad", action="store_true", help="Skip downloading companion Silero VAD")
    p_dl.add_argument("--json", action="store_true")
    p_dl.set_defaults(func=_cmd_download)

    p_del = sub.add_parser("delete", help="Delete a downloaded voice model")
    p_del.add_argument("model", help="Model ID to delete")
    p_del.add_argument("--json", action="store_true")
    p_del.set_defaults(func=_cmd_delete)

    p_prep = sub.add_parser("prepare", help="Install transcribe-cpp venv, download model, and warm worker")
    p_prep.add_argument("--model", help="Model ID (defaults to voice.model setting)")
    p_prep.add_argument("--no-warm", action="store_true", help="Skip warming up the worker process")
    p_prep.add_argument("--cuda", action="store_true", help="Install transcribe-cpp[cu12] for NVIDIA CUDA")
    p_prep.add_argument("--json", action="store_true")
    p_prep.set_defaults(func=_cmd_prepare)

    p_tr = sub.add_parser("transcribe", help="Transcribe a WAV file using local or cloud STT")
    p_tr.add_argument("audio", help="Path to WAV audio file")
    p_tr.add_argument("--model", help="Local model ID override")
    p_tr.add_argument("--language", help="Language code override (e.g. auto, zh, en)")
    p_tr.add_argument("--destination", choices=("local", "cloud"), help="Override voice.destination")
    p_tr.add_argument("--raw", action="store_true", help="Skip 0-LLM normalization (diagnostic raw output)")
    p_tr.add_argument("--json", action="store_true")
    p_tr.set_defaults(func=_cmd_transcribe)

    p_unload = sub.add_parser("unload", help="Terminate any running voice worker to release RAM/VRAM")
    p_unload.add_argument("--json", action="store_true")
    p_unload.set_defaults(func=_cmd_unload)

    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help(sys.stderr)
        return 2
    return int(args.func(args))
