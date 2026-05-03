import base64
import json
import os
import re
from typing import Optional

from anthropic import Anthropic

from .prompts import SYSTEM_PROMPT


class ClaudeClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: int = 8000,
    ):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY não configurada")
        self.client = Anthropic(api_key=self.api_key)
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")
        self.max_tokens = max_tokens

    def chamar(
        self,
        user_prompt: str,
        edital_cacheado: Optional[str] = None,
        temperatura: float = 0.3,
    ) -> str:
        system_blocks = [
            {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
        ]
        if edital_cacheado:
            system_blocks.append(
                {
                    "type": "text",
                    "text": f"# Edital do concurso (ground truth):\n\n{edital_cacheado}",
                    "cache_control": {"type": "ephemeral"},
                }
            )

        messages = [{"role": "user", "content": user_prompt}]
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=temperatura,
            system=system_blocks,
            messages=messages,
        )
        return resp.content[0].text

    def chamar_json(
        self,
        user_prompt: str,
        edital_cacheado: Optional[str] = None,
        temperatura: float = 0.2,
    ) -> dict:
        user_prompt_forcando_json = (
            user_prompt
            + "\n\nIMPORTANTE: Responda APENAS com JSON válido, sem texto antes ou depois."
        )
        resposta = self.chamar(user_prompt_forcando_json, edital_cacheado, temperatura)
        return _extrair_json(resposta)

    def chamar_vision_json(
        self,
        prompt: str,
        imagens_png: list[bytes],
        temperatura: float = 0.0,
    ) -> dict:
        """Envia uma ou mais imagens PNG ao modelo e exige resposta em JSON.
        Usado para extrair gabaritos de PDFs escaneados."""
        content_blocks: list[dict] = []
        for img_bytes in imagens_png:
            content_blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                },
            })
        content_blocks.append({
            "type": "text",
            "text": prompt + "\n\nIMPORTANTE: Responda APENAS com JSON válido, sem texto antes ou depois.",
        })
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=temperatura,
            messages=[{"role": "user", "content": content_blocks}],
        )
        texto = resp.content[0].text
        return _extrair_json(texto)


def _extrair_json(texto: str) -> dict:
    match = re.search(r"```json\s*(.*?)```", texto, re.DOTALL)
    if match:
        return json.loads(match.group(1))
    match = re.search(r"(\{.*\})", texto, re.DOTALL)
    if match:
        return json.loads(match.group(1))
    return json.loads(texto)
