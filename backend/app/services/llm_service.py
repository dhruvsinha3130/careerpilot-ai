import hashlib
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import httpx

from ..config import settings
from ..database import db


class LLMQuotaError(Exception):
    def __init__(self, provider: str, message: str):
        self.provider = provider
        self.message = message
        super().__init__(message)


class LLMNotConfiguredError(Exception):
    pass


class LLMService:
    """
    Free-tier-first LLM client:
    - Primary: Google Gemini API (Google AI Studio), dynamically discovering available Flash models.
    - Optional backup: Groq API (only when user supplies GROQ_API_KEY).
    - Never uses paid APIs automatically.
    """

    GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
    GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
    _MODEL_CACHE: Dict[str, Tuple[float, str]] = {}

    async def _aget_keys(self, user_id: str) -> Dict[str, str]:
        s = await db.aget_user_settings_raw(user_id)
        return {
            "gemini_key": (s.get("gemini_api_key") or settings.GEMINI_API_KEY or "").strip(),
            "gemini_model": (s.get("gemini_model") or "").strip(),
            "groq_key": (s.get("groq_api_key") or settings.GROQ_API_KEY or "").strip(),
            "groq_model": (s.get("groq_model") or "llama-3.3-70b-versatile").strip(),
        }

    def _get_keys(self, user_id: str) -> Dict[str, str]:
        s = db.get_user_settings_raw(user_id)
        return {
            "gemini_key": (s.get("gemini_api_key") or settings.GEMINI_API_KEY or "").strip(),
            "gemini_model": (s.get("gemini_model") or "").strip(),
            "groq_key": (s.get("groq_api_key") or settings.GROQ_API_KEY or "").strip(),
            "groq_model": (s.get("groq_model") or "llama-3.3-70b-versatile").strip(),
        }

    async def list_gemini_models(self, api_key: str) -> List[Dict[str, Any]]:
        if not api_key:
            return []
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(f"{self.GEMINI_BASE}/models", params={"key": api_key})
            if resp.status_code != 200:
                err = resp.text
                try:
                    err = resp.json().get("error", {}).get("message", err)
                except Exception:
                    pass
                raise ValueError(f"Gemini API error ({resp.status_code}): {err}")
            data = resp.json()

        models: List[Dict[str, Any]] = []
        for m in data.get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            if "flash" in name.lower() or "gemini" in name.lower():
                models.append(
                    {
                        "id": name,
                        "display_name": m.get("displayName", name),
                        "description": m.get("description", ""),
                        "input_token_limit": m.get("inputTokenLimit"),
                        "is_flash": "flash" in name.lower(),
                    }
                )
        # Prioritize latest free-tier Flash models first
        def sort_key(item: Dict[str, Any]) -> tuple:
            mid = item["id"].lower()
            is_flash = 0 if "flash" in mid else 1
            is_lite = 1 if "lite" in mid else 0
            is_exp = 1 if ("exp" in mid or "preview" in mid or "thinking" in mid) else 0
            # Higher version numbers first
            ver = 0.0
            match = re.search(r"gemini-(\d+(?:\.\d+)?)", mid)
            if match:
                try:
                    ver = -float(match.group(1))
                except ValueError:
                    pass
            return (is_flash, is_exp, is_lite, ver, mid)

        models.sort(key=sort_key)
        return models

    async def pick_best_gemini_model(self, api_key: str, preferred: str = "") -> str:
        cache_key = hashlib.sha256(f"{api_key}|{preferred}".encode("utf-8")).hexdigest()[:16]
        cached = self._MODEL_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < 600.0:
            return cached[1]
        models = await self.list_gemini_models(api_key)
        available_ids = [m["id"] for m in models]
        chosen = "gemini-2.5-flash"
        if preferred and preferred in available_ids:
            chosen = preferred
        else:
            flash_models = [m["id"] for m in models if m["is_flash"]]
            if flash_models:
                chosen = flash_models[0]
            elif available_ids:
                chosen = available_ids[0]
        self._MODEL_CACHE[cache_key] = (time.monotonic(), chosen)
        return chosen

    async def generate_text(
        self,
        user_id: str,
        prompt: str,
        system_instruction: str = "",
        json_mode: bool = False,
        temperature: float = 0.3,
    ) -> Dict[str, Any]:
        keys = await self._aget_keys(user_id)
        gemini_key = keys["gemini_key"]
        groq_key = keys["groq_key"]

        if not gemini_key and not groq_key:
            raise LLMNotConfiguredError(
                "No Gemini or Groq API key configured. Add a free Google AI Studio Gemini API key in Settings."
            )

        gemini_error: Optional[str] = None
        if gemini_key:
            try:
                model_id = keys["gemini_model"]
                if not model_id:
                    model_id = await self.pick_best_gemini_model(gemini_key)
                text = await self._call_gemini(
                    api_key=gemini_key,
                    model_id=model_id,
                    prompt=prompt,
                    system_instruction=system_instruction,
                    json_mode=json_mode,
                    temperature=temperature,
                )
                return {"text": text, "provider": "gemini", "model": model_id}
            except LLMQuotaError as q_err:
                gemini_error = q_err.message
                if not groq_key:
                    raise
            except Exception as exc:
                gemini_error = str(exc)
                if not groq_key:
                    raise

        if groq_key:
            text = await self._call_groq(
                api_key=groq_key,
                model_id=keys["groq_model"],
                prompt=prompt,
                system_instruction=system_instruction,
                json_mode=json_mode,
                temperature=temperature,
            )
            return {
                "text": text,
                "provider": "groq",
                "model": keys["groq_model"],
                "fallback_reason": gemini_error,
            }

        raise RuntimeError(gemini_error or "LLM request failed")

    async def generate_json(
        self,
        user_id: str,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.2,
    ) -> Dict[str, Any]:
        res = await self.generate_text(
            user_id=user_id,
            prompt=prompt,
            system_instruction=system_instruction,
            json_mode=True,
            temperature=temperature,
        )
        raw = res["text"].strip()
        # Strip markdown fences if returned
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            # Try to extract first JSON object or array
            m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", raw)
            if not m:
                raise ValueError("Model did not return valid JSON.")
            parsed = json.loads(m.group(1))
        return {"data": parsed, "provider": res["provider"], "model": res["model"]}

    async def _call_gemini(
        self,
        api_key: str,
        model_id: str,
        prompt: str,
        system_instruction: str,
        json_mode: bool,
        temperature: float,
    ) -> str:
        payload: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        url = f"{self.GEMINI_BASE}/models/{model_id}:generateContent"
        async with httpx.AsyncClient(timeout=22.0) as client:
            resp = await client.post(url, params={"key": api_key}, json=payload)

        if resp.status_code == 429:
            raise LLMQuotaError(
                "gemini",
                "Gemini free-tier rate limit or quota reached. Please wait a minute and retry, or add a free Groq backup key in Settings.",
            )
        if resp.status_code >= 400:
            detail = resp.text
            try:
                detail = resp.json().get("error", {}).get("message", detail)
            except Exception:
                pass
            raise RuntimeError(f"Gemini error ({resp.status_code}): {detail}")

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates.")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts)

    async def _call_groq(
        self,
        api_key: str,
        model_id: str,
        prompt: str,
        system_instruction: str,
        json_mode: bool,
        temperature: float,
    ) -> str:
        messages = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        async with httpx.AsyncClient(timeout=22.0) as client:
            resp = await client.post(
                self.GROQ_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
            )

        if resp.status_code == 429:
            raise LLMQuotaError("groq", "Groq free-tier rate limit reached. Please retry shortly.")
        if resp.status_code >= 400:
            raise RuntimeError(f"Groq error ({resp.status_code}): {resp.text}")

        data = resp.json()
        return data["choices"][0]["message"]["content"]


llm_service = LLMService()

