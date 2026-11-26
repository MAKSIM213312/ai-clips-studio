"""Готовые пресеты монтажа."""
from __future__ import annotations

PRESETS: dict[str, dict] = {
    "dynamic": {
        "name": "Динамичный",
        "description": "Слежение за лицом, зум на склейках, яркие цвета, «прыгающие» субтитры",
        "layout": "auto", "dynamic_zoom": True, "zoom_amount": 1.10, "color": "vivid",
        "remove_silence": True, "transitions": True, "sub_animation": "pop",
    },
    "podcast": {
        "name": "Подкаст / интервью",
        "description": "Спокойный кадр на говорящем, лёгкий зум, естественные цвета",
        "layout": "auto", "dynamic_zoom": True, "zoom_amount": 1.05, "color": "natural",
        "remove_silence": True, "transitions": True, "sub_animation": "pop",
    },
    "cinematic": {
        "name": "Кинематографичный",
        "description": "Всё видео в кадре на размытом фоне, тёплая цветокоррекция, плавные затухания",
        "layout": "blur", "dynamic_zoom": False, "zoom_amount": 1.0, "color": "cinematic",
        "remove_silence": False, "transitions": True, "sub_animation": "fade",
    },
    "clean": {
        "name": "Без эффектов",
        "description": "Только кадрирование 9:16 и субтитры, без зума и обработки цвета",
        "layout": "auto", "dynamic_zoom": False, "zoom_amount": 1.0, "color": "none",
        "remove_silence": False, "transitions": False, "sub_animation": "none",
    },
}

COLOR_FILTERS = {
    "vivid": "eq=contrast=1.07:saturation=1.22:brightness=0.01:gamma=0.98,unsharp=5:5:0.45",
    "natural": "eq=contrast=1.03:saturation=1.07,unsharp=5:5:0.3",
    "cinematic": "eq=contrast=1.08:saturation=0.92:gamma=0.97,colorbalance=rs=0.04:gs=0.0:bs=-0.04:rh=0.03:bh=-0.03",
    "none": "",
}


def preset(name: str) -> dict:
    return PRESETS.get(name, PRESETS["dynamic"])
