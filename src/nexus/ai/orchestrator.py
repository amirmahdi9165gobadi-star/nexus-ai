from __future__ import annotations

import logging
from typing import Any
from google.genai import types
from nexus.ai.gemini_provider import GeminiProvider
from nexus.memory.store import MemoryStore
from nexus.tools.registry import ToolRegistry

logger = logging.getLogger("nexus.ai.orchestrator")


class AIOrchestrator:
    def __init__(
        self,
        provider: GeminiProvider,
        tool_registry: ToolRegistry,
        memory: MemoryStore,
        max_iterations: int = 6,
    ) -> None:
        self.provider = provider
        self.tool_registry = tool_registry
        self.memory = memory
        self.max_iterations = max_iterations

    def _build_initial_contents(self, user_message: str) -> list[types.Content]:
        contents: list[types.Content] = []
        for msg in self.memory.get_recent_messages(limit=16):
            if msg.role in ("user", "assistant"):
                role = "user" if msg.role == "user" else "model"
                contents.append(
                    types.Content(role=role, parts=[types.Part.from_text(text=msg.content)])
                )

        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=user_message)])
        )
        return contents

    async def process_message(self, user_message: str) -> dict[str, Any]:
        cleaned_prompt = user_message.strip()
        if not cleaned_prompt:
            return {"reply": "", "tools_used": []}

        contents = self._build_initial_contents(cleaned_prompt)
        self.memory.add_message("user", cleaned_prompt)

        declarations = self.tool_registry.get_gemini_declarations()
        tools_used: list[str] = []

        for step in range(self.max_iterations):
            response = await self.provider.generate_turn(contents, declarations)

            if not response.candidates or not response.candidates[0].content:
                fallback = "پاسخی از مدل دریافت نشد."
                self.memory.add_message("assistant", fallback)
                return {"reply": fallback, "tools_used": tools_used}

            model_content = response.candidates[0].content
            contents.append(model_content)

            function_calls = [
                part.function_call
                for part in (model_content.parts or [])
                if part.function_call is not None
            ]

            if not function_calls:
                final_text = response.text or "انجام شد."
                self.memory.add_message("assistant", final_text)
                return {"reply": final_text, "tools_used": tools_used}

            response_parts: list[types.Part] = []
            pending_images: list[types.Part] = []

            for fc in function_calls:
                tool_name = fc.name or ""
                args = dict(fc.args) if fc.args else {}
                tools_used.append(tool_name)

                result = await self.tool_registry.execute_tool(tool_name, args)
                response_parts.append(
                    types.Part.from_function_response(
                        name=tool_name,
                        response={
                            "success": result.success,
                            "output": result.output,
                            "data": result.data,
                        },
                    )
                )

                if result.success and result.image_base64:
                    pending_images.append(
                        self.provider.build_image_part(
                            result.image_base64,
                            result.image_mime_type or "image/jpeg",
                        )
                    )

            contents.append(types.Content(role="user", parts=response_parts))
            if pending_images:
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_text(text="این تصویر نتیجه اجرای ابزار است، آن را بررسی کن:"),
                            *pending_images,
                        ],
                    )
                )

        limit_msg = "تعداد مراحل اجرای ابزارها به حداکثر مجاز رسید."
        self.memory.add_message("assistant", limit_msg)
        return {"reply": limit_msg, "tools_used": tools_used}
