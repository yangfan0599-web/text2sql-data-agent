"""FastAPI 应用：单页界面 + /api/chat。

Agent 通过参数注入，测试里可以替换成假实现，不联网。
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from session import SessionStore

BASE_DIR = Path(__file__).resolve().parent


def create_app(agent, store: SessionStore, replay_mode: bool = False, web_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Text2SQL DataAgent")
    mode = "replay" if replay_mode else "live"
    web_dir = Path(web_dir) if web_dir else BASE_DIR.parent / "web"

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "mode": mode}

    @app.post("/api/chat")
    def chat(payload: dict) -> dict:
        session_id = str(payload.get("session_id") or "default")
        message = str(payload.get("message") or "").strip()
        if not message:
            raise HTTPException(status_code=400, detail="message 不能为空")

        history = store.get(session_id)
        # 先落用户消息：即使模型调用失败，页面上的历史与下一轮上下文也一致
        store.append(session_id, {"role": "user", "content": message})
        try:
            result = agent.run(history, message)
        except Exception as exc:
            store.append(session_id, {"role": "assistant", "content": "（本次请求失败）"})
            raise HTTPException(
                status_code=502, detail=f"{type(exc).__name__}: {exc}"
            ) from exc

        store.append(session_id, {"role": "assistant", "content": result.get("answer", "")})

        return {
            "answer": result.get("answer", ""),
            "sql": result.get("sql"),
            "rows": result.get("rows"),
            "columns": result.get("columns"),
            "queries": result.get("queries", []),
            "rounds": result.get("rounds"),
            "mode": mode,
        }

    @app.post("/api/reset")
    def reset(payload: dict) -> dict:
        store.reset(str(payload.get("session_id") or "default"))
        return {"ok": True}

    if (web_dir / "index.html").exists():
        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(web_dir / "index.html")

    return app
