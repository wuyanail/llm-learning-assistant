"""开发环境启动入口：在 backend 目录下执行  python run.py 即可。

如需代码改动后自动重载，可设环境变量 RELOAD=1 后再运行。
"""
import os

import uvicorn

if __name__ == "__main__":
    reload = os.getenv("RELOAD", "0") == "1"
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=reload)
