"""Start the Motor Claims POC: python run.py  ->  http://localhost:8000"""
import uvicorn

from src.core.config import settings

if __name__ == "__main__":
    cfg = settings()
    print(f"{cfg['app_name']} on http://localhost:{cfg['port']}")
    uvicorn.run("src.api.app:app", host=cfg["host"], port=cfg["port"])
