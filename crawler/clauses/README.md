Clause Extraction Engine V1

Usage (quick):

from crawler.clauses.engine import ClauseExtractor, extract_clauses

# Extract from full text
clauses = extract_clauses(text=full_text)

# Extract using page metadata returned by extractor.extract_pdf
clauses = extract_clauses(pages=extraction.pages)

Output per clause includes: `clause_type`, `confidence`, `matched_text`, `source_page`, `risk_level`, and legacy keys `type`, `text`, `page` for compatibility.
