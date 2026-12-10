"""Reusable Internal AI Service Facade (Phase 8) for all VDart Companion modules."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from ...database import SessionLocal
from .inference_engine import inference_engine
from .model_registry_service import model_registry_service
from .runtime_manager import model_runtime_manager


class UniversalAIService:
    """
    Stable internal Python API allowing HR, Companion, Question Engine, Sentiment,
    and future enterprise modules to consume locally registered AI models without
    importing Hugging Face or PyTorch directly.
    """

    def list_available_models(
        self,
        *,
        task: Optional[str] = None,
        loaded_only: bool = False,
        db: Optional[Session] = None,
    ) -> List[Dict[str, Any]]:
        owns_db = db is None
        session = db or SessionLocal()
        try:
            models = model_registry_service.list_models(
                session,
                task_filter=task,
                installed_only=True,
            )
            if loaded_only:
                models = [m for m in models if m.get("runtime") is not None]
            return models
        finally:
            if owns_db:
                session.close()

    def get_loaded_model_for_task(self, task: str) -> Optional[int]:
        target = (task or "").strip().lower()
        for handle in model_runtime_manager.list_loaded_handles():
            if handle.unloading:
                continue
            tasks = {t.lower() for t in (handle.supported_tasks or [])}
            if handle.pipeline_task:
                tasks.add(handle.pipeline_task.lower())
            if target in tasks:
                return handle.model_id
        return None

    def run_inference(
        self,
        *,
        task: str,
        inputs: Any = None,
        text: Optional[str] = None,
        texts: Optional[List[str]] = None,
        image_base64: Optional[str] = None,
        audio_base64: Optional[str] = None,
        model_id: Optional[int] = None,
        repo_id: Optional[str] = None,
        parameters: Optional[Dict[str, Any]] = None,
        caller_module: str = "internal_module",
        employee_id: Optional[int] = None,
        store_input: bool = False,
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        owns_db = db is None
        session = db or SessionLocal()
        try:
            resolved_id = model_id
            if resolved_id is None and not repo_id:
                resolved_id = self.get_loaded_model_for_task(task)
                if resolved_id is None:
                    raise RuntimeError(
                        f"No loaded model currently serves task '{task}'. Load a compatible model in AI Model Console."
                    )
            return inference_engine.execute(
                session,
                model_id=resolved_id,
                repo_id=repo_id,
                task=task,
                inputs=inputs,
                text=text,
                texts=texts,
                image_base64=image_base64,
                audio_base64=audio_base64,
                parameters=parameters,
                caller_module=caller_module,
                employee_id=employee_id,
                store_input=store_input,
            )
        finally:
            if owns_db:
                session.close()


universal_ai_service = UniversalAIService()
