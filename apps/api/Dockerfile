FROM python:3.11-slim
WORKDIR /app
COPY apps/api/requirements.txt .
COPY packages/ packages/
COPY apps/api/main.py apps/api/
ENV TIKTOKEN_CACHE_DIR=/opt/tokenizer
COPY apps/api/tokenizer/ tokenizer/
RUN --mount=type=secret,id=ca_bundle if [ -f /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi; pip install --no-cache-dir -r requirements.txt && python - <<'PY'
from pathlib import Path
from hashlib import sha1, sha256
import tiktoken
source = Path("/app/tokenizer/cl100k_base")
if source.exists():
    data = source.read_bytes()
    if sha256(data).hexdigest() != "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7":
        raise ValueError("Unexpected tokenizer digest")
    cache = Path("/opt/tokenizer")
    cache.mkdir(exist_ok=True)
    url = b"https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
    (cache / sha1(url).hexdigest()).write_bytes(data)
tiktoken.get_encoding("cl100k_base")
PY
CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
