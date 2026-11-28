"""A2A 1.0 over JSON-RPC: the client side, and the shapes both sides share."""

from __future__ import annotations

import uuid

import httpx

A2A_VERSION = "1.0"


def message(text: str, data: dict | None = None) -> dict:
    parts: list[dict] = [{"text": text}]
    if data:
        parts.append({"data": data})
    return {"role": "ROLE_USER", "parts": parts, "messageId": f"msg-{uuid.uuid4()}"}


def _rpc(url: str, bearer: str, method: str, params: dict, timeout: float = 180) -> dict:
    body = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}
    headers = {"Authorization": f"Bearer {bearer}", "A2A-Version": A2A_VERSION}
    r = httpx.post(url, json=body, headers=headers, timeout=timeout)
    r.raise_for_status()
    reply = r.json()
    if "error" in reply:
        raise RuntimeError(f"A2A {method} failed: {reply['error'].get('message')}")
    return reply["result"]


def send_message(url: str, bearer: str, text: str, data: dict | None = None) -> dict:
    """SendMessage (blocking); returns the Task."""
    return _rpc(url, bearer, "SendMessage", {"message": message(text, data)})["task"]


def get_task(url: str, bearer: str, task_id: str) -> dict:
    return _rpc(url, bearer, "GetTask", {"id": task_id})


def list_tasks(url: str, bearer: str) -> list[dict]:
    return _rpc(url, bearer, "ListTasks", {}).get("tasks", [])


def task_text(task: dict) -> str:
    for part in (task.get("status", {}).get("message") or {}).get("parts", []):
        if "text" in part:
            return part["text"]
    return ""


def task_data(task: dict) -> dict:
    for art in task.get("artifacts", []):
        for part in art.get("parts", []):
            if "data" in part:
                return part["data"]
    return {}
