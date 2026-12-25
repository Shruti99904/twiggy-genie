import os
import socket
import tempfile
import threading
import time

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("LLM_API_KEY", None)

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
os.environ["PORT"] = str(PORT)

import httpx2
import pytest
import uvicorn

from app.main import create_app


@pytest.fixture(scope="session")
def base():
    server = uvicorn.Server(uvicorn.Config(create_app(), port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{PORT}"
    server.should_exit = True


@pytest.fixture
def client(base):
    def make(diet="veg", allergens=(), city="Bengaluru", budget=500):
        token = httpx2.post(f"{base}/api/eval/token", json={
            "diet": diet, "allergens": list(allergens), "city": city, "budget": budget}).json()["token"]
        return httpx2.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    return make
