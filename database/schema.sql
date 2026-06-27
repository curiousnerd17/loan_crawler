CREATE TABLE institutions (
    id SERIAL PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    category VARCHAR(100) NOT NULL,
    institution_type VARCHAR(100) NOT NULL,
    domain VARCHAR(512) NOT NULL UNIQUE,
    homepage_url TEXT NOT NULL,
    country VARCHAR(8) NOT NULL DEFAULT 'IN',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    crawl_priority INTEGER NOT NULL DEFAULT 100,
    config JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE documents (
    id SERIAL PRIMARY KEY,
    institution_id INTEGER REFERENCES institutions(id) ON DELETE SET NULL,
    url TEXT NOT NULL UNIQUE,
    normalized_url TEXT NOT NULL UNIQUE,
    source_url TEXT,
    source_page_url TEXT,
    document_type VARCHAR(100),
    document_type_confidence DOUBLE PRECISION,
    product_type VARCHAR(100),
    product_confidence DOUBLE PRECISION,
    discovery_score DOUBLE PRECISION,
    status VARCHAR(32) NOT NULL DEFAULT 'discovered',
    downloaded BOOLEAN NOT NULL DEFAULT FALSE,
    current_version_id INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE document_versions (
    id SERIAL PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    sha256 VARCHAR(128) NOT NULL,
    fingerprint VARCHAR(128),
    duplicate_of_version_id INTEGER REFERENCES document_versions(id) ON DELETE SET NULL,
    version_number INTEGER NOT NULL DEFAULT 1,
    source_file_name VARCHAR(255),
    file_path TEXT NOT NULL,
    file_size INTEGER,
    page_count INTEGER,
    mime_type VARCHAR(255),
    is_current BOOLEAN NOT NULL DEFAULT TRUE,
    extracted BOOLEAN NOT NULL DEFAULT FALSE,
    ocr_performed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_document_versions_document_sha256 UNIQUE(document_id, sha256)
);

ALTER TABLE documents
    ADD CONSTRAINT fk_documents_current_version_id
    FOREIGN KEY (current_version_id) REFERENCES document_versions(id) ON DELETE SET NULL;

CREATE TABLE extracted_text (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL UNIQUE REFERENCES document_versions(id) ON DELETE CASCADE,
    raw_text TEXT,
    ocr_text TEXT,
    text_fingerprint VARCHAR(128),
    extraction_method VARCHAR(64),
    metadata JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE clauses (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    clause_type VARCHAR(128) NOT NULL,
    matched_text TEXT NOT NULL,
    confidence DOUBLE PRECISION,
    page_number INTEGER,
    extras JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE risk_assessments (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    risk_level VARCHAR(32) NOT NULL,
    score DOUBLE PRECISION,
    rationale TEXT,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE crawl_jobs (
    id SERIAL PRIMARY KEY,
    institution_id INTEGER REFERENCES institutions(id) ON DELETE SET NULL,
    start_url TEXT,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    pages_crawled INTEGER NOT NULL DEFAULT 0,
    documents_found INTEGER NOT NULL DEFAULT 0,
    request JSONB,
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE crawl_logs (
    id SERIAL PRIMARY KEY,
    crawl_job_id INTEGER REFERENCES crawl_jobs(id) ON DELETE CASCADE,
    event_type VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'INFO',
    component VARCHAR(64) NOT NULL DEFAULT 'crawler',
    message TEXT,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX ix_institutions_category ON institutions(category);
CREATE INDEX ix_institutions_name ON institutions(name);
CREATE INDEX ix_institutions_domain ON institutions(domain);
CREATE INDEX ix_institutions_active_priority ON institutions(active, crawl_priority);
CREATE INDEX ix_documents_institution_id ON documents(institution_id);
CREATE INDEX ix_documents_document_type ON documents(document_type);
CREATE INDEX ix_documents_institution_type ON documents(institution_id, document_type);
CREATE INDEX ix_documents_product_type ON documents(product_type);
CREATE INDEX ix_documents_status ON documents(status);
CREATE INDEX ix_document_versions_document_id ON document_versions(document_id);
CREATE INDEX ix_document_versions_sha256 ON document_versions(sha256);
CREATE INDEX ix_document_versions_fingerprint ON document_versions(fingerprint);
CREATE INDEX ix_document_versions_duplicate_of ON document_versions(duplicate_of_version_id);
CREATE INDEX ix_document_versions_is_current ON document_versions(is_current);
CREATE INDEX ix_extracted_text_document_version_id ON extracted_text(document_version_id);
CREATE INDEX ix_extracted_text_fingerprint ON extracted_text(text_fingerprint);
CREATE INDEX ix_clauses_document_version_id ON clauses(document_version_id);
CREATE INDEX ix_clauses_clause_type ON clauses(clause_type);
CREATE INDEX ix_clauses_type_confidence ON clauses(clause_type, confidence);
CREATE INDEX ix_clauses_document_version_type ON clauses(document_version_id, clause_type);
CREATE INDEX ix_risk_assessments_document_version_id ON risk_assessments(document_version_id);
CREATE INDEX ix_risk_assessments_risk_level ON risk_assessments(risk_level);
CREATE INDEX ix_risk_assessments_level_score ON risk_assessments(risk_level, score);
CREATE INDEX ix_crawl_jobs_institution_id ON crawl_jobs(institution_id);
CREATE INDEX ix_crawl_jobs_status ON crawl_jobs(status);
CREATE INDEX ix_crawl_jobs_status_started ON crawl_jobs(status, started_at);
CREATE INDEX ix_crawl_jobs_institution_status ON crawl_jobs(institution_id, status);
CREATE INDEX ix_crawl_logs_crawl_job_id ON crawl_logs(crawl_job_id);
CREATE INDEX ix_crawl_logs_event_type ON crawl_logs(event_type);
CREATE INDEX ix_crawl_logs_severity ON crawl_logs(severity);
CREATE INDEX ix_crawl_logs_component ON crawl_logs(component);
CREATE INDEX ix_crawl_logs_job_event ON crawl_logs(crawl_job_id, event_type);
CREATE INDEX ix_crawl_logs_created ON crawl_logs(created_at);
