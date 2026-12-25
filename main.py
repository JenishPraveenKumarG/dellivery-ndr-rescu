"""Start the local Dellivery admin demo backend."""

import os

import uvicorn


if __name__ == "__main__":
    os.environ.setdefault("ENABLE_OPS_API", "1")
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
