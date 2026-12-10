"""Task-Aware Universal Inference Engine (Phase 5)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import time
import uuid
import wave
from datetime import datetime
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from ...config import settings
from ...logging_config import logger
from ...models.ai_platform import AIModel, ModelInferenceRecord, ModelRuntimeSession
from .runtime_manager import LoadedModelHandle, model_runtime_manager

SUPPORTED_TASKS = {
    "text-classification",
    "sentiment-analysis",
    "text-generation",
    "summarization",
    "feature-extraction",
    "text-embeddings",
    "image-classification",
    "automatic-speech-recognition",
}

TASK_COMPATIBILITY_GROUPS = {
    "text-classification": {"text-classification", "sentiment-analysis"},
    "sentiment-analysis": {"sentiment-analysis", "text-classification"},
    "feature-extraction": {"feature-extraction", "text-embeddings"},
    "text-embeddings": {"text-embeddings", "feature-extraction"},
    "text-generation": {"text-generation"},
    "summarization": {"summarization", "text2text-generation"},
    "image-classification": {"image-classification"},
    "automatic-speech-recognition": {"automatic-speech-recognition"},
}


def _resolve_model(db: Session, model_id: Optional[int], repo_id: Optional[str]) -> AIModel:
    if model_id is not None:
        m = db.query(AIModel).filter(AIModel.id == model_id).first()
    elif repo_id:
        m = db.query(AIModel).filter(AIModel.repo_id == repo_id.strip()).first()
    else:
        raise ValueError("Either model_id or repo_id must be specified.")
    if not m:
        raise LookupError("Requested AI model is not registered.")
    return m


def _validate_task_compatibility(handle: LoadedModelHandle, requested_task: Optional[str]) -> str:
    task = (requested_task or handle.pipeline_task or "").strip().lower()
    if not task:
        raise ValueError("Inference task must be specified.")
    if task not in SUPPORTED_TASKS:
        raise ValueError(
            f"Unsupported inference task '{task}'. Supported tasks: {', '.join(sorted(SUPPORTED_TASKS))}"
        )

    allowed_compat = TASK_COMPATIBILITY_GROUPS.get(task, {task})
    model_tasks = {t.lower() for t in (handle.supported_tasks or [])}
    if handle.pipeline_task:
        model_tasks.add(handle.pipeline_task.lower())

    if not model_tasks.intersection(allowed_compat):
        raise ValueError(
            f"Task mismatch: model '{handle.repo_id}' supports {sorted(model_tasks)}, not '{task}'."
        )

    # Also verify loaded model architecture matches task
    cls_name = type(handle.model_obj).__name__.lower()
    if task in ("text-classification", "sentiment-analysis") and "sequenceclassification" not in cls_name:
        raise ValueError(
            f"Loaded model class '{type(handle.model_obj).__name__}' does not expose a sequence classification head for '{task}'."
        )
    if task == "image-classification" and "imageclassification" not in cls_name:
        raise ValueError(
            f"Loaded model class '{type(handle.model_obj).__name__}' is not an image classification model."
        )
    if task == "text-generation" and "causallm" not in cls_name and "seq2seq" not in cls_name:
        raise ValueError(
            f"Loaded model class '{type(handle.model_obj).__name__}' is not a text generation model."
        )
    if task == "automatic-speech-recognition" and not any(x in cls_name for x in ("speech", "whisper", "ctc", "wav2vec")):
        raise ValueError(
            f"Loaded model class '{type(handle.model_obj).__name__}' is not an automatic speech recognition model."
        )
    return task


def _extract_texts(payload: Dict[str, Any]) -> List[str]:
    texts = payload.get("texts")
    if isinstance(texts, list) and texts:
        cleaned = [str(t).strip() for t in texts if str(t).strip()]
        if not cleaned:
            raise ValueError("Batch 'texts' contains no non-empty inputs.")
        if len(cleaned) > 32:
            raise ValueError("Maximum batch size is 32 inputs per request.")
        return cleaned
    raw = payload.get("text") if payload.get("text") is not None else payload.get("inputs")
    if isinstance(raw, list):
        cleaned = [str(t).strip() for t in raw if str(t).strip()]
        if not cleaned:
            raise ValueError("Input list contains no non-empty text.")
        if len(cleaned) > 32:
            raise ValueError("Maximum batch size is 32 inputs per request.")
        return cleaned
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    raise ValueError("Non-empty text input is required for this task.")


def _decode_base64_bytes(raw_b64: str, max_bytes: int = 15 * 1024 * 1024) -> bytes:
    cleaned = (raw_b64 or "").strip()
    if "," in cleaned and cleaned.startswith("data:"):
        cleaned = cleaned.split(",", 1)[1]
    if not cleaned:
        raise ValueError("Empty binary payload")
    data = base64.b64decode(cleaned, validate=True)
    if len(data) > max_bytes:
        raise ValueError(f"Decoded media payload exceeds {max_bytes // (1024 * 1024)} MB limit")
    return data


def _read_wav_pcm(audio_bytes: bytes) -> tuple[list[float], int]:
    with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw_frames = wf.readframes(n_frames)
    import numpy as np

    if sampwidth == 2:
        arr = np.frombuffer(raw_frames, dtype=np.int16).astype("float32") / 32768.0
    elif sampwidth == 1:
        arr = (np.frombuffer(raw_frames, dtype=np.uint8).astype("float32") - 128.0) / 128.0
    elif sampwidth == 4:
        arr = np.frombuffer(raw_frames, dtype=np.int32).astype("float32") / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")
    if n_channels > 1:
        arr = arr.reshape(-1, n_channels).mean(axis=1)
    return arr.tolist(), framerate


class UniversalInferenceEngine:
    """Executes validated real inference against loaded local models with metrics & privacy."""

    def execute(
        self,
        db: Session,
        *,
        model_id: Optional[int] = None,
        repo_id: Optional[str] = None,
        task: Optional[str] = None,
        inputs: Any = None,
        text: Optional[str] = None,
        texts: Optional[List[str]] = None,
        image_base64: Optional[str] = None,
        audio_base64: Optional[str] = None,
        parameters: Optional[Dict[str, Any]] = None,
        caller_module: str = "api",
        employee_id: Optional[int] = None,
        store_input: bool = False,
    ) -> Dict[str, Any]:
        t_req_start = time.monotonic()
        model = _resolve_model(db, model_id, repo_id)
        handle = model_runtime_manager.get_loaded_handle(model.id)
        if handle is None:
            raise RuntimeError(
                f"Model '{model.repo_id}' (id={model.id}) is not currently loaded in runtime. Load the model first."
            )
        if handle.unloading:
            raise RuntimeError(f"Model '{model.repo_id}' is currently unloading; retry once ready.")

        t_prep0 = time.monotonic()
        resolved_task = _validate_task_compatibility(handle, task)
        params = dict(parameters or {})
        payload = {
            "inputs": inputs,
            "text": text,
            "texts": texts,
            "image_base64": image_base64,
            "audio_base64": audio_base64,
        }

        request_id = uuid.uuid4().hex[:16]
        input_repr = ""
        batch_size = 1
        if resolved_task in (
            "text-classification",
            "sentiment-analysis",
            "text-generation",
            "summarization",
            "feature-extraction",
            "text-embeddings",
        ):
            text_list = _extract_texts(payload)
            batch_size = len(text_list)
            total_chars = sum(len(t) for t in text_list)
            if total_chars > 32000:
                raise ValueError("Total input text exceeds 32,000 character safety bound.")
            input_repr = "\n".join(text_list)
        elif resolved_task == "image-classification":
            raw_img = image_base64 or (inputs if isinstance(inputs, str) else "")
            img_bytes = _decode_base64_bytes(raw_img)
            input_repr = f"<image:{len(img_bytes)}_bytes>"
        elif resolved_task == "automatic-speech-recognition":
            raw_aud = audio_base64 or (inputs if isinstance(inputs, str) else "")
            aud_bytes = _decode_base64_bytes(raw_aud)
            input_repr = f"<audio:{len(aud_bytes)}_bytes>"

        input_sha = hashlib.sha256(input_repr.encode("utf-8", errors="replace")).hexdigest()
        preprocess_ms = round((time.monotonic() - t_prep0) * 1000.0, 2)

        acquired = handle.semaphore.acquire(timeout=min(10.0, settings.AI_INFERENCE_TIMEOUT_SEC))
        if not acquired:
            raise TimeoutError(f"Inference concurrency queue busy for '{model.repo_id}'. Please retry.")

        with handle.lock:
            if handle.unloading:
                handle.semaphore.release()
                raise RuntimeError(f"Model '{model.repo_id}' began unloading.")
            handle.active_requests += 1

        t0 = time.monotonic()
        status_str = "success"
        err_msg: Optional[str] = None
        output_data: Any = None
        top_confidence: Optional[float] = None

        try:
            import torch

            with torch.inference_mode():
                if resolved_task in ("text-classification", "sentiment-analysis"):
                    output_data, top_confidence = self._run_classification(handle, text_list, params)
                elif resolved_task == "text-generation":
                    output_data = self._run_generation(handle, text_list, params)
                elif resolved_task == "summarization":
                    output_data = self._run_summarization(handle, text_list, params)
                elif resolved_task in ("feature-extraction", "text-embeddings"):
                    output_data = self._run_embeddings(handle, text_list, params, normalize=(resolved_task == "text-embeddings"))
                elif resolved_task == "image-classification":
                    output_data, top_confidence = self._run_image_classification(handle, img_bytes, params)
                elif resolved_task == "automatic-speech-recognition":
                    output_data = self._run_asr(handle, aud_bytes, params)

            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            with handle.lock:
                handle.inference_count += 1
                handle.latencies_ms.append(duration_ms)
                if len(handle.latencies_ms) > 500:
                    handle.latencies_ms = handle.latencies_ms[-500:]

        except Exception as exc:
            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            status_str = "failed"
            err_msg = f"{type(exc).__name__}: {str(exc)[:350]}"
            with handle.lock:
                handle.failure_count += 1
            logger.warning("Inference failure req=%s model=%s task=%s: %s", request_id, model.repo_id, resolved_task, err_msg)
        finally:
            with handle.lock:
                handle.active_requests = max(0, handle.active_requests - 1)
            handle.semaphore.release()

        # Persist execution record without storing sensitive raw inputs by default
        t_db0 = time.monotonic()
        summary_json = json.dumps(output_data, default=str)[:4000] if output_data is not None else None
        record = ModelInferenceRecord(
            request_id=request_id,
            model_id=model.id,
            repo_id=model.repo_id,
            revision=handle.revision,
            runtime_engine=handle.runtime_engine,
            device=handle.device,
            task=resolved_task,
            caller_module=(caller_module or "api")[:80],
            employee_id=employee_id,
            status=status_str,
            duration_ms=duration_ms,
            batch_size=batch_size,
            input_char_count=len(input_repr),
            input_sha256=input_sha,
            input_preview=(input_repr[:400] if store_input else None),
            output_summary_json=summary_json,
            confidence=top_confidence,
            error_message=err_msg,
        )
        db.add(record)
        db.query(ModelRuntimeSession).filter(
            ModelRuntimeSession.session_uuid == handle.session_uuid
        ).update(
            {
                "inference_count": handle.inference_count,
                "failure_count": handle.failure_count,
            },
            synchronize_session=False,
        )
        db.commit()
        db_ms = round((time.monotonic() - t_db0) * 1000.0, 2)
        total_ms = round((time.monotonic() - t_req_start) * 1000.0, 2)

        if status_str != "success":
            raise RuntimeError(err_msg or "Inference failed")

        return {
            "request_id": request_id,
            "model_id": model.id,
            "repo_id": model.repo_id,
            "revision": handle.revision,
            "runtime_engine": handle.runtime_engine,
            "device": handle.device,
            "task": resolved_task,
            "batch_size": batch_size,
            "duration_ms": duration_ms,
            "timing": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": duration_ms,
                "db_ms": db_ms,
                "total_ms": total_ms,
            },
            "confidence": top_confidence,
            "output": output_data,
            "created_at": datetime.utcnow().isoformat(),
        }

    @staticmethod
    def _run_classification(handle: LoadedModelHandle, texts: List[str], params: Dict[str, Any]):
        import torch

        max_len = int(params.get("max_sequence_length") or handle.max_sequence_length or 512)
        encoded = handle.tokenizer_obj(
            texts,
            padding=True,
            truncation=True,
            max_length=max(16, min(max_len, 4096)),
            return_tensors="pt",
        )
        if handle.device != "cpu":
            encoded = {k: v.to(handle.device) for k, v in encoded.items()}
        outputs = handle.model_obj(**encoded)
        probs = torch.softmax(outputs.logits, dim=-1).detach().cpu()
        id2label = getattr(handle.config_obj, "id2label", None) or {}

        results = []
        top_conf = None
        for row in probs:
            scored = []
            for idx, score in enumerate(row.tolist()):
                lbl = id2label.get(idx) or id2label.get(str(idx)) or f"LABEL_{idx}"
                scored.append({"label": str(lbl), "score": round(float(score), 6)})
            scored.sort(key=lambda x: x["score"], reverse=True)
            if top_conf is None and scored:
                top_conf = scored[0]["score"]
            results.append(
                {
                    "label": scored[0]["label"] if scored else "unknown",
                    "score": scored[0]["score"] if scored else 0.0,
                    "scores": scored,
                }
            )
        return (results[0] if len(results) == 1 else results), top_conf

    @staticmethod
    def _run_generation(handle: LoadedModelHandle, texts: List[str], params: Dict[str, Any]):
        max_len = int(params.get("max_sequence_length") or handle.max_sequence_length or 512)
        max_new = int(params.get("max_new_tokens") or handle.max_new_tokens or 64)
        max_new = max(1, min(max_new, 512))
        temperature = float(params.get("temperature") if params.get("temperature") is not None else handle.temperature)
        top_p = float(params.get("top_p") if params.get("top_p") is not None else handle.top_p)
        do_sample = bool(params.get("do_sample", temperature > 0.05))

        results = []
        for prompt in texts:
            encoded = handle.tokenizer_obj(
                prompt,
                truncation=True,
                max_length=max(16, min(max_len, 4096)),
                return_tensors="pt",
            )
            input_len = encoded["input_ids"].shape[1]
            if handle.device != "cpu":
                encoded = {k: v.to(handle.device) for k, v in encoded.items()}
            gen_kwargs: Dict[str, Any] = {
                "max_new_tokens": max_new,
                "do_sample": do_sample,
                "pad_token_id": handle.tokenizer_obj.pad_token_id or handle.tokenizer_obj.eos_token_id,
            }
            if do_sample:
                gen_kwargs["temperature"] = max(0.05, min(temperature, 2.0))
                gen_kwargs["top_p"] = max(0.05, min(top_p, 1.0))

            out_ids = handle.model_obj.generate(**encoded, **gen_kwargs)
            full_text = handle.tokenizer_obj.decode(out_ids[0], skip_special_tokens=True)
            new_tokens = out_ids[0][input_len:] if "seq2seq" not in type(handle.model_obj).__name__.lower() else out_ids[0]
            generated_only = handle.tokenizer_obj.decode(new_tokens, skip_special_tokens=True)
            results.append(
                {
                    "generated_text": generated_only or full_text,
                    "full_text": full_text,
                    "prompt_tokens": int(input_len),
                    "generated_tokens": int(len(new_tokens)),
                }
            )
        return results[0] if len(results) == 1 else results

    @staticmethod
    def _run_summarization(handle: LoadedModelHandle, texts: List[str], params: Dict[str, Any]):
        is_seq2seq = "seq2seq" in type(handle.model_obj).__name__.lower()
        prompts = texts if is_seq2seq else [f"Summarize concisely:\n\n{t}\n\nSummary:" for t in texts]
        gen = UniversalInferenceEngine._run_generation(handle, prompts, params)
        if isinstance(gen, list):
            return [{"summary_text": g["generated_text"], "generated_tokens": g["generated_tokens"]} for g in gen]
        return {"summary_text": gen["generated_text"], "generated_tokens": gen["generated_tokens"]}

    @staticmethod
    def _run_embeddings(handle: LoadedModelHandle, texts: List[str], params: Dict[str, Any], normalize: bool):
        import torch

        max_len = int(params.get("max_sequence_length") or handle.max_sequence_length or 512)
        encoded = handle.tokenizer_obj(
            texts,
            padding=True,
            truncation=True,
            max_length=max(16, min(max_len, 4096)),
            return_tensors="pt",
        )
        if handle.device != "cpu":
            encoded = {k: v.to(handle.device) for k, v in encoded.items()}

        outputs = handle.model_obj(**encoded)
        token_embeddings = outputs.last_hidden_state
        mask = encoded["attention_mask"].unsqueeze(-1).expand(token_embeddings.size()).float()
        summed = torch.sum(token_embeddings * mask, dim=1)
        counts = torch.clamp(mask.sum(dim=1), min=1e-9)
        pooled = summed / counts
        if normalize:
            pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)

        vecs = pooled.detach().cpu().tolist()
        dims = len(vecs[0]) if vecs else 0
        out: Dict[str, Any] = {
            "dimensions": dims,
            "count": len(vecs),
            "normalized": normalize,
            "embeddings": [[round(float(x), 6) for x in v] for v in vecs],
        }
        if len(vecs) == 2:
            # Exact cosine similarity for 2-text comparison
            dot = sum(a * b for a, b in zip(vecs[0], vecs[1]))
            na = math.sqrt(sum(a * a for a in vecs[0])) or 1.0
            nb = math.sqrt(sum(b * b for b in vecs[1])) or 1.0
            out["cosine_similarity"] = round(dot / (na * nb), 6)
        return out

    @staticmethod
    def _run_image_classification(handle: LoadedModelHandle, img_bytes: bytes, params: Dict[str, Any]):
        import torch
        from PIL import Image

        if handle.processor_obj is None:
            raise RuntimeError("Image processor is not initialized for this model.")
        image = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        inputs = handle.processor_obj(images=image, return_tensors="pt")
        if handle.device != "cpu":
            inputs = {k: v.to(handle.device) for k, v in inputs.items()}
        outputs = handle.model_obj(**inputs)
        probs = torch.softmax(outputs.logits, dim=-1)[0].detach().cpu().tolist()
        id2label = getattr(handle.config_obj, "id2label", None) or {}
        top_k = max(1, min(int(params.get("top_k") or 5), len(probs)))
        scored = [
            {
                "label": str(id2label.get(i) or id2label.get(str(i)) or f"CLASS_{i}"),
                "score": round(float(p), 6),
            }
            for i, p in enumerate(probs)
        ]
        scored.sort(key=lambda x: x["score"], reverse=True)
        top = scored[:top_k]
        return {"predictions": top, "top_label": top[0]["label"] if top else None}, (top[0]["score"] if top else None)

    @staticmethod
    def _run_asr(handle: LoadedModelHandle, audio_bytes: bytes, params: Dict[str, Any]):
        if handle.processor_obj is None:
            raise RuntimeError("Audio processor is not initialized for this ASR model.")
        samples = None
        sr = 16000
        try:
            samples, sr = _read_wav_pcm(audio_bytes)
        except Exception:
            try:
                import soundfile as sf  # type: ignore

                samples, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
            except Exception as exc:
                raise RuntimeError(
                    "Audio decoding requires uncompressed WAV PCM or optional 'soundfile'/'librosa' dependencies."
                ) from exc

        inputs = handle.processor_obj(samples, sampling_rate=sr, return_tensors="pt")
        if handle.device != "cpu":
            inputs = {k: v.to(handle.device) for k, v in inputs.items()}
        if hasattr(handle.model_obj, "generate"):
            pred_ids = handle.model_obj.generate(**inputs, max_new_tokens=int(params.get("max_new_tokens") or 128))
            text = handle.processor_obj.batch_decode(pred_ids, skip_special_tokens=True)[0]
        else:
            import torch

            logits = handle.model_obj(**inputs).logits
            pred_ids = torch.argmax(logits, dim=-1)
            text = handle.processor_obj.batch_decode(pred_ids)[0]
        return {"text": text.strip(), "sampling_rate": sr}


inference_engine = UniversalInferenceEngine()
