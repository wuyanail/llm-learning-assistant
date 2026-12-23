"""应用配置：从环境变量 / backend/.env 读取，未配置时使用安全的模拟回退默认值。"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent  # backend/


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "LLM 学习助手"

    data_dir: Path = BACKEND_DIR / "data"
    store_dir: Path = BACKEND_DIR / "data" / "store"

    # 大模型（OpenAI 兼容接口）
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_mock: bool = True

    # 向量化（OpenAI 兼容接口）
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_mock: bool = True
    embedding_dim: int = 384

    # 监控与成本统计（仅超级管理员可看）；单价：每百万 token 的费用，币种自定义
    llm_input_price_per_million: float = 0.0
    llm_output_price_per_million: float = 0.0
    embedding_price_per_million: float = 0.0
    cost_currency: str = "¥"

    # 可选 Redis L2 缓存：自动探测本机 Redis；不可用时回退 SQLite，冷却后自动重试（热启动）
    redis_enabled: bool = True
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_connect_timeout_seconds: float = 0.35
    redis_retry_cooldown_seconds: float = 15.0
    redis_cache_ttl_seconds: int = 300
    redis_explain_ttl_seconds: int = 21600
    redis_key_namespace: str = "llm"

    # AI 回答缓存：相似问题直接复用成功回答，命中时不调用外部 API
    qa_cache_enabled: bool = True
    qa_cache_ttl_days: int = 14
    qa_cache_similarity_threshold: float = 0.92

    # 后台上传/解析任务线程池并发数（任务排队不阻塞请求）
    job_max_workers: int = 2

    # 账号与权限（登录默认开启；测试/本地演示可设 AUTH_REQUIRED=false 跳过登录）
    auth_required: bool = True
    admin_username: str = "admin"
    admin_password: str = "admin123456"
    # 账号统一由管理员创建：默认关闭公开注册；如需临时开放可设 ALLOW_REGISTRATION=true
    allow_registration: bool = False

    # 检索参数
    chunk_size: int = 500
    chunk_overlap: int = 80
    top_k: int = 4

    def ensure_dirs(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()
