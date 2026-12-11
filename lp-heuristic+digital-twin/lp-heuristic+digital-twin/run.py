# -*- coding: utf-8 -*-
"""启动后端（等价于 uvicorn backend.main:app）。"""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=False)
