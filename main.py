"""Troisième Oreille — conversation vocale en continu (Gradbot + Gradium + Claude).

Lancement local : uvicorn main:app --port 8000
Variables d'environnement : GRADIUM_API_KEY, LLM_API_KEY (clé Anthropic),
LLM_BASE_URL=https://api.anthropic.com/v1/ , LLM_MODEL=claude-haiku-5-5
"""
from __future__ import annotations

import asyncio
import logging
import os
import pathlib

import fastapi
import gradbot

gradbot.init_logging()
log = logging.getLogger("troisieme-oreille")

APP_DIR = pathlib.Path(__file__).parent
RULES = (APP_DIR / "prompts" / "rules.txt").read_text(encoding="utf-8")

# Sites autorisés à utiliser cette voix (empêche l'usage par des tiers).
ALLOWED_ORIGINS = {
    o.strip()
    for o in os.environ.get(
        "ALLOWED_ORIGINS",
        "https://troisiemeoreille.com,https://www.troisiemeoreille.com,"
        "https://julienrochard.github.io",
    ).split(",")
    if o.strip()
}
MAX_SESSION_S = int(os.environ.get("MAX_SESSION_S", "240"))   # 4 min max par conversation
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT", "5"))   # conversations simultanées
MODE_ORAL = (
    "\nMODE ORAL : tu parles à voix haute. Réponds en une à trois phrases courtes, "
    "sans liste ni Markdown, puis laisse la parole. Ta toute première phrase est exactement "
    "l'accueil indiqué ci-dessous."
)

CHARACTERS = {
    "vigneron": {
        "voice": os.environ.get("VOICE_VIGNERON", "eK2ir1QAJx7JQP8g"),
        "hello": "Bonjour ! Entrez, on descend à la cave dans un instant. Je suis Étienne, vigneron en Champagne, sur les coteaux de craie. Qu'est-ce que vous voulez savoir ?",
    },
    "marie_antoinette": {
        "voice": os.environ.get("VOICE_MARIE_ANTOINETTE", "m8gFF1h4OyN25fRO"),
        "hello": "Bonjour. Soyez le bienvenu dans mes jardins. Je vous écoute : que souhaitez-vous savoir sur ma vie à Versailles ?",
    },
    "phare": {
        "voice": os.environ.get("VOICE_PHARE", "KiLmwQLBITLjM8mj"),
        "hello": "Approchez, on est bien ici, malgré le vent. Je veille sur cette côte de granit rose depuis longtemps. Que voulez-vous savoir ?",
    },
}
for key, c in CHARACTERS.items():
    c["prompt"] = (
        (APP_DIR / "prompts" / f"{key}.txt").read_text(encoding="utf-8")
        + "\n"
        + RULES
        + MODE_ORAL
        + f"\nAccueil à dire en premier, mot pour mot : « {c['hello']} »"
    )

cfg = gradbot.config.from_env()
app = fastapi.FastAPI(title="Troisième Oreille — voix")
_active = 0


def make_config(msg: dict) -> gradbot.SessionConfig:
    c = CHARACTERS.get(msg.get("character"), CHARACTERS["vigneron"])
    lang = gradbot.LANGUAGES["fr"]
    runtime = {
        "assistant_speaks_first": True,
        "rewrite_rules": lang.rewrite_rules,
    }
    return gradbot.SessionConfig(
        voice_id=c["voice"],
        language=lang,
        instructions=c["prompt"],
        **(cfg.session_kwargs | runtime),
    )


@app.websocket("/ws/chat")
async def ws_chat(websocket: fastapi.WebSocket) -> None:
    global _active
    origin = websocket.headers.get("origin", "")
    host = websocket.headers.get("host", "")
    if origin and origin not in ALLOWED_ORIGINS and not origin.endswith("//" + host):
        await websocket.close(code=1008)
        return
    if _active >= MAX_CONCURRENT:
        await websocket.close(code=1013)
        return
    _active += 1
    try:
        async def on_start(msg: dict) -> gradbot.SessionConfig:
            return make_config(msg)

        await asyncio.wait_for(
            gradbot.websocket.handle_session(websocket, config=cfg, on_start=on_start, on_config=on_start),
            timeout=MAX_SESSION_S,
        )
    except asyncio.TimeoutError:
        log.info("session terminée (durée maximale atteinte)")
        try:
            await websocket.close()
        except Exception:
            pass
    finally:
        _active -= 1


@app.get("/health")
async def health():
    return {"ok": True, "active": _active}


@app.middleware("http")
async def frame_headers(request, call_next):
    resp = await call_next(request)
    # La page peut être intégrée (iframe) uniquement par le site Troisième Oreille.
    resp.headers["Content-Security-Policy"] = "frame-ancestors 'self' " + " ".join(ALLOWED_ORIGINS)
    resp.headers["Permissions-Policy"] = "microphone=(self)"
    return resp


gradbot.routes.setup(app, config=cfg, static_dir=APP_DIR / "static", with_voices=False)
