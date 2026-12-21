# VJIT Assistant. Build: docker build -t vjit-chatbot .   Run: see "Deploy with Docker" in README.md
FROM python:3.12-slim

# OpenCV (used by the OCR) needs these libraries.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/opt/models

WORKDIR /app

# The CPU build of PyTorch: the default one bundles GPU libraries worth several gigabytes that the server never uses.
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install -r requirements.txt

# Download the models now, so the container starts without fetching them. RapidOCR keeps its models inside its own package,
# which only root can write, so it goes first.
RUN python -c "from rapidocr import RapidOCR; RapidOCR()"

# Run as an ordinary user. The website text and the question log live in /data, which should be a volume.
RUN useradd --create-home --uid 10001 vjit \
    && mkdir -p /data /opt/models \
    && chown vjit:vjit /data /opt/models
USER vjit

# The search models, downloaded as that user so the server can add another one there if EMBEDDING_MODEL or RERANK_MODEL changes.
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('BAAI/bge-base-en-v1.5'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"

COPY app ./app
COPY static ./static
COPY tools ./tools
ENV VECTOR_DB_PATH=/data/vector_store.db \
    SQLITE_DB_PATH=/data/analytics.db
VOLUME /data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=4)"

# One process only: answer reuse, rate limiting and the refresh schedule are kept in memory.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
