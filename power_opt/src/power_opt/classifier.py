from __future__ import annotations

import re
from typing import Any
from collections import Counter

from power_opt.types import AppClass, TelemetrySample


OFFICE_PROCESSES = {
    "chrome", "firefox", "msedge", "brave", "vivaldi", "opera",
    "winword", "excel", "powerpnt", "outlook", "onenote", "teams",
    "code", "devenv", "idea64", "pycharm", "webstorm", "clion",
    "notepad++", "notepad", "wordpad", "acrord32", "foxitreader",
    "slack", "discord", "telegram", "whatsapp", "zoom", "skype",
}

VIDEO_PROCESSES = {
    "mpv", "vlc", "mpc-hc64", "mpc-be64", "potplayer", "kmplayer",
    "chrome", "firefox", "msedge", "brave", "youtube", "netflix",
}

COMPILE_PROCESSES = {
    "gcc", "g++", "clang", "clang++", "msbuild", "csc", "javac",
    "cargo", "rustc", "go", "make", "ninja", "cmake", "gradle",
    "maven", "npm", "yarn", "pnpm", "webpack", "tsc", "esbuild",
    "python", "python3", "pip", "conda", "uv", "poetry",
}

GAME_PROCESSES = {
    "steam", "steamwebhelper", "epicgameslauncher", "goggalaxy",
    "origin", "ubisoftconnect", "eaapp", "battlenet",
    "cs2", "csgo", "dota2", "valorant", "leagueoflegends",
    "cyberpunk2077", "witcher3", "rdr2", "gta5", "warzone",
    "fortnite", "apex", "overwatch", "minecraft", "javaw",
}


def classify_app_class(sample: TelemetrySample) -> AppClass:
    if not sample.top_processes:
        return AppClass.IDLE

    cpu_load = sample.cpu_load_pct
    gpu_load = sample.gpu_load_pct

    process_names = {p["name"].lower().replace(".exe", "") for p in sample.top_processes}
    top_proc = sample.top_processes[0]["name"].lower().replace(".exe", "") if sample.top_processes else ""

    scores = Counter()

    for name in process_names:
        if name in OFFICE_PROCESSES:
            scores[AppClass.OFFICE] += 2
        if name in VIDEO_PROCESSES:
            scores[AppClass.VIDEO] += 2
        if name in COMPILE_PROCESSES:
            scores[AppClass.COMPILE] += 3
        if name in GAME_PROCESSES:
            scores[AppClass.GAME] += 3

    if gpu_load > 30 and any("decode" in p["name"].lower() for p in sample.top_processes):
        scores[AppClass.VIDEO] += 2

    if cpu_load > 70 and len(sample.top_processes) > 3:
        scores[AppClass.COMPILE] += 1

    if gpu_load > 50 and cpu_load > 30:
        scores[AppClass.GAME] += 2

    if cpu_load < 10 and gpu_load < 5:
        return AppClass.IDLE

    if not scores:
        return AppClass.UNKNOWN

    return scores.most_common(1)[0][0]


def get_active_window_class() -> AppClass | None:
    try:
        import psutil
        for proc in psutil.process_iter(["name"]):
            name = proc.info["name"].lower().replace(".exe", "") if proc.info["name"] else ""
            if name in GAME_PROCESSES:
                return AppClass.GAME
    except Exception:
        pass
    return None