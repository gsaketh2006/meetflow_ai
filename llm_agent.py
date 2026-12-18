import os
import json
import re
from groq import Groq, NotFoundError
from typing import Dict, Any, List, Optional
from utils import get_logger

logger = get_logger(__name__)

DEFAULT_GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
FALLBACK_MODELS: List[str] = [
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
]


class MeetFlowAgent:
    def __init__(self, model: Optional[str] = None):
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ValueError("GROQ_API_KEY is not set.")
        self.client = Groq(api_key=api_key)
        self.model = model or DEFAULT_GROQ_MODEL

    def _create_completion(self, messages: List[Dict[str, str]]):
        """Call Groq chat completions, falling back if a model is unavailable."""
        candidates = [self.model] + [m for m in FALLBACK_MODELS if m != self.model]
        last_error = None
        for idx, candidate in enumerate(candidates):
            try:
                return self.client.chat.completions.create(
                    model=candidate,
                    messages=messages,
                    response_format={"type": "json_object"},
                    temperature=0.3,
                    max_tokens=2048
                )
            except NotFoundError as e:
                last_error = e
                logger.warning(f"Groq model '{candidate}' unavailable ({e}); trying fallback...")
                if idx == len(candidates) - 1:
                    raise
        if last_error:
            raise last_error

    def process_notes(self, notes: str) -> Dict[str, Any]:
        logger.info("Starting processing via direct JSON prompt")

        system_prompt = """You are an expert senior project manager AI. Your job is to analyze meeting notes and extract a structured action plan with extreme precision.

You MUST respond ONLY with a valid JSON object. No markdown, no explanation, just raw JSON.

The JSON must follow this exact structure:
{
  "tasks": [
    {
      "task": "Explicit action item",
      "assignee": "Person responsible (or 'Team' if unclear)",
      "deadline": "Specific date or timeframe (e.g. 'Wednesday', 'April 26', 'Next Week'). Use 'No deadline' only if truly absent.",
      "priority": "High" | "Medium" | "Low",
      "ai_confidence_refinement": 0.0 to 0.1
    }
  ]
}

Extraction Guidelines:
1. Deadlines: Look for phrases like "by [Day]", "due [Date]", "at the latest", "deadline is", "sooner than".
2. Priorities: 
   - High: Use for words like "CRITICAL", "URGENT", "BLOCKING", "ASAP", "IMMEDIATE".
   - Medium: Use for "IMPORTANT", "NEEDS TO", "SOON", "PLANNED".
   - Low: Use for "NICE TO HAVE", "SOMETIME", "IDEALLY".
3. Confidence Refinement (ai_confidence_refinement):
   - 0.1: Task is explicit ("X must do Y by Z").
   - 0.05: Task is implicit or missing one key entity.
   - 0.0: Task is vague or speculative.

Extract EVERY identifiable action item. Be professional and concise."""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Analyze these notes and generate the action plan. Pay close attention to deadlines and high-priority keywords:\n\n{notes}"}
        ]

        try:
            response = self._create_completion(messages)

            content = response.choices[0].message.content or ""
            logger.info("Received response from Groq API")

            # Robust JSON extraction
            match = re.search(r'\{.*\}', content, re.DOTALL)
            if match:
                content = match.group(0)

            result = json.loads(content)
            raw_tasks = result.get("tasks")
            if not isinstance(raw_tasks, list):
                raw_tasks = []

            normalized_tasks = []
            for task in raw_tasks:
                if not isinstance(task, dict):
                    continue
                priority = str(task.get("priority") or "Low").strip().capitalize()
                if priority not in ("High", "Medium", "Low"):
                    priority = "Low"
                try:
                    refinement = float(task.get("ai_confidence_refinement") or 0.0)
                except (ValueError, TypeError):
                    refinement = 0.0
                refinement = max(0.0, min(0.1, refinement))

                normalized_tasks.append({
                    "task": str(task.get("task") or "").strip(),
                    "assignee": str(task.get("assignee") or "Team").strip() or "Team",
                    "deadline": str(task.get("deadline") or "No deadline").strip() or "No deadline",
                    "priority": priority,
                    "ai_confidence_refinement": refinement,
                })

            result["tasks"] = [t for t in normalized_tasks if t["task"]]
            logger.info(f"Successfully extracted {len(result['tasks'])} tasks")
            return result

        except json.JSONDecodeError as e:
            logger.error(f"JSON parse error: {e}")
            return {"tasks": [], "error": "Failed to parse AI response."}
        except Exception as e:
            logger.error(f"Groq API error: {str(e)}")
            raise
