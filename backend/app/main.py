"""FastAPI 应用入口。"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth import install_auth_middleware
from app.config import get_settings
from app.job_store import get_job_store
from app.routes import auth as auth_routes
from app.routes import async_uploads, chats, documents, exams, explain, graph, health, jobs, monitoring, profile, qa, question_bank

app = FastAPI(title=get_settings().app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_routes.router, prefix="/api", tags=["auth"])
app.include_router(chats.router, prefix="/api", tags=["chats"])
app.include_router(profile.router, prefix="/api", tags=["profile"])
app.include_router(monitoring.router, prefix="/api", tags=["monitoring"])
app.include_router(health.router, tags=["health"])
app.include_router(documents.router, prefix="/api", tags=["documents"])
app.include_router(qa.router, prefix="/api", tags=["qa"])
app.include_router(graph.router, prefix="/api", tags=["graph"])
app.include_router(explain.router, prefix="/api", tags=["explain"])
app.include_router(exams.router, prefix="/api", tags=["exams"])
app.include_router(question_bank.router, prefix="/api", tags=["question_bank"])
app.include_router(async_uploads.router, prefix="/api", tags=["async_uploads"])
app.include_router(jobs.router, prefix="/api", tags=["jobs"])

# 初始化任务库并恢复上次异常中断的任务状态（单进程本地服务）
get_job_store()

install_auth_middleware(app)


@app.get("/")
def root() -> dict:
    return {"message": get_settings().app_name, "docs": "/docs"}
