# Monitoring Checklist

## Endpoints
- [ ] `GET /metrics` (api) returns Prometheus exposition format (internal only).
- [ ] Prometheus target `loan-api` (`api:8000`) is **UP** (Status → Targets).
- [ ] Grafana datasource "Prometheus" provisioned; "Loan Document Intelligence"
      dashboard loads with data.

## Application metrics (from `monitoring.py`)
| Metric | Type | Meaning |
|---|---|---|
| `loancrawler_documents_processed_total` | counter | documents through the pipeline |
| `loancrawler_processing_latency_seconds` | histogram | per-document pipeline latency |
| `loancrawler_crawl_failures_total{reason}` | counter | crawl failures |
| `loancrawler_ocr_failures_total{reason}` | counter | OCR failures |
| `loancrawler_extraction_failures_total{component}` | counter | extraction failures |
| `loancrawler_extraction_counts_total{field_name}` | counter | financial fields extracted |
| `loancrawler_institutions_total` | gauge | known institutions |
| `loancrawler_institution_coverage_pct` | gauge | last-crawl coverage |
| `loancrawler_document_types_found_total` | gauge | doc types in last crawl |
| `loancrawler_product_types_found_total` | gauge | product types in last crawl |

## Suggested alerts (wire in Alertmanager / Grafana)
- [ ] `up{job="loan-api"} == 0` for 2m → **API down**.
- [ ] `histogram_quantile(0.95, sum(rate(loancrawler_processing_latency_seconds_bucket[5m])) by (le)) > 30` → **latency high**.
- [ ] `rate(loancrawler_ocr_failures_total[10m]) > 0` sustained → **OCR degraded**.
- [ ] `rate(loancrawler_crawl_failures_total[10m])` spike → **crawl failures**.
- [ ] Probe `GET /health/ready` != 200 → **not ready** (DB/dependency issue).

## Logs
- [ ] Container logs shipping/retained (json-file driver, 10 MB × 5 by default).
- [ ] Crawler structured events present in `crawl_logs` table and Grafana/loki if wired.

## Capacity
- [ ] Disk usage of `pgdata`, `qdrantdata`, `promdata` volumes monitored.
