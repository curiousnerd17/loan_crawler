# Loan Document Intelligence Crawler

Production-oriented Scrapy + Playwright acquisition layer for Indian loan disclosure documents.

The platform discovers, downloads, versions, extracts, OCRs, classifies, risk-scores, indexes, and exposes documents such as KFS, MITC, loan agreements, schedules of charges, fair practices codes, recovery policies, digital lending disclosures, grievance policies, privacy policies, and terms.

## Architecture

Institution Registry -> Crawler Engine -> Document Discovery -> Downloader -> Hashing -> Version Tracking -> OCR Pipeline -> Text Extraction -> Document Classification -> Product Classification -> Clause Detection -> Risk Classification -> Vector Indexing -> API Layer

## Main Components

- `crawler/institution_registry.json`: registry for public banks, private banks, small finance banks, payment banks, NBFCs, and digital lenders.
- `crawler/spiders/discovery_spider.py`: shared Playwright-aware spider with URL normalization, same-domain traversal, priority scoring, trap filtering, and page caps.
- `crawler/pipelines.py`: download, SHA256, duplicate/version tracking, extraction, OCR fallback, classification, clause/risk storage, and best-effort Qdrant indexing.
- `database/models.py`: SQLAlchemy ORM models for institutions, documents, document_versions, extracted_text, clauses, risk_assessments, crawl_jobs, and crawl_logs.
- `alembic/versions/0001_initial.py`: PostgreSQL migration with foreign keys, timestamps, unique constraints, and indexes.
- `api/main.py`: FastAPI service with crawl, institution, document, clause, risk, search, and health endpoints.
- `worker.py`: DB-backed worker for pending crawl jobs.

## Setup

```bash
pip install -r requirements.txt
playwright install chromium
```

Set the database URL:

```bash
$env:DATABASE_URL="postgresql://postgres:postgres@localhost:5432/loan_crawler"
```

Run migrations:

```bash
alembic upgrade head
```

## Run Locally

Crawl the full registry:

```bash
python main.py --max-pages 250
```

Crawl one URL:

```bash
python main.py --start-url https://www.sbi.co.in --max-pages 100
```

Start the API:

```bash
uvicorn api.main:app --reload
```

Start the DB-backed worker:

```bash
python worker.py
```

## API

- `POST /crawl`
- `GET /institutions`
- `GET /documents`
- `GET /documents/{id}`
- `GET /clauses`
- `GET /risks`
- `GET /search?q=...`
- `GET /health`

OpenAPI docs are available at `/docs` when the API is running.

## Docker

```bash
docker-compose up --build
```

Services:

- `db`: PostgreSQL
- `qdrant`: vector index
- `redis`: queue/distributed crawling support service
- `api`: FastAPI backend
- `crawler`: registry crawler service
- `worker`: pending crawl job worker

## Testing

```bash
python -m pytest -q
python -m pytest --cov=crawler --cov=api --cov=database --cov=vector
```

The included tests focus on deterministic rules: document detection, product classification, URL normalization, clause extraction, and risk scoring. Integration tests should be run with PostgreSQL, Qdrant, Playwright browsers, and OCR dependencies available.

## Notes

- OCR uses PaddleOCR when installed and falls back to Tesseract when available.
- Qdrant indexing is best-effort. Crawl ingestion continues if the embedding model or Qdrant service is unavailable.
- Document duplicates are tracked by SHA256 first and text fingerprint second.
- `DATABASE_URL` can point to SQLite for lightweight local smoke checks, but PostgreSQL is the production target.
