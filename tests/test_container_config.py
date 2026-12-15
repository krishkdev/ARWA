"""Static checks of docker-compose.yml and the Dockerfiles (Docker itself is not needed)."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())


def _dockerfile(service):
    build = COMPOSE["services"][service]["build"]
    context = ROOT / build["context"]
    return context, context / build.get("dockerfile", "Dockerfile")


def _copy_sources(dockerfile):
    for line in dockerfile.read_text().splitlines():
        if line.startswith("COPY"):
            yield [p for p in line.split()[1:-1] if not p.startswith("--")]


def test_build_contexts_dockerfiles_and_copy_sources_exist():
    for service in ("api", "web"):
        context, dockerfile = _dockerfile(service)
        assert context.is_dir() and dockerfile.is_file(), service
        for sources in _copy_sources(dockerfile):
            for src in sources:
                assert (context / src).exists(), f"{service}: COPY source {src} missing"


def test_ignored_paths_do_not_hide_copied_sources():
    ignored = [l.strip() for l in (ROOT / ".dockerignore").read_text().splitlines() if l.strip()]
    _, dockerfile = _dockerfile("api")
    for sources in _copy_sources(dockerfile):
        for src in sources:
            assert not any(src.rstrip("/") == pat or src.startswith(pat + "/") for pat in ignored), src


def test_ports_health_and_urls_are_consistent():
    api, web = COMPOSE["services"]["api"], COMPOSE["services"]["web"]
    api_cmd = _dockerfile("api")[1].read_text()
    assert '"--port", "8000"' in api_cmd and "apps.api.main:app" in api_cmd
    assert api["ports"] == ["127.0.0.1:8000:8000"] and web["ports"] == ["127.0.0.1:3000:3000"]

    main_py = (ROOT / "apps/api/main.py").read_text()
    health = re.search(r"urlopen\('http://localhost:8000(/[^']+)'\)", api["healthcheck"]["test"][-1]).group(1)
    assert f'@app.get("{health}")' in main_py

    # Browser-side URL must reach the published API port and route prefix; CORS must allow the web origin.
    assert web["build"]["args"]["NEXT_PUBLIC_API_URL"] == "http://localhost:8000/api/v1"
    assert 'allow_origins=["http://localhost:3000"]' in main_py
    assert web["depends_on"]["api"]["condition"] == "service_healthy"


def test_persistent_paths_live_on_the_data_volume():
    api = COMPOSE["services"]["api"]
    assert "./data:/app/data" in api["volumes"]
    assert api["environment"]["FAISS_INDEX_PATH"].startswith("/app/data/")
    # main.py derives DB_PATH from the repository root, which is /app inside the image.
    assert 'DB_PATH = str(_ROOT / "data" / "arwa.db")' in (ROOT / "apps/api/main.py").read_text()
    env_file = api["env_file"][0]
    assert env_file == {"path": "./apps/api/.env", "required": False}
    assert (ROOT / "apps/api/.env.example").is_file()
