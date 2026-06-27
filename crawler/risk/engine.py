from typing import List, Dict, Any

# Clause risk mapping: (risk_level, base_score)
CLAUSE_RISK_MAPPING = {
    "INTEREST_RATE": ("CAUTION", 0.6),
    "FLOATING_INTEREST": ("CAUTION", 0.65),
    "PENAL_INTEREST": ("RISKY", 0.8),
    "EMI_RESET": ("RISKY", 0.75),
    "FORECLOSURE": ("CAUTION", 0.55),
    "PREPAYMENT": ("CAUTION", 0.5),
    "RECOVERY": ("RISKY", 0.72),
    "ASSET_SEIZURE": ("DANGEROUS", 1.0),
    "AUCTION": ("DANGEROUS", 1.0),
    "ARBITRATION": ("CAUTION", 0.4),
    "DATA_SHARING": ("RISKY", 0.7),
    "CONSENT": ("CAUTION", 0.45),
    "INSURANCE": ("CAUTION", 0.55),
    "CREDIT_REPORTING": ("CAUTION", 0.5),
    "CROSS_DEFAULT": ("RISKY", 0.82),
    "MARGIN_CALL": ("RISKY", 0.8),
    "LOAN_RECALL": ("RISKY", 0.86),
    "RECOVERY_AGENT": ("RISKY", 0.78),
    "HARASSMENT_PREVENTION": ("SAFE", 0.05),
    "GRIEVANCE_REDRESSAL": ("SAFE", 0.1),
}

LEVEL_RANK = {"SAFE": 0, "CAUTION": 1, "RISKY": 2, "DANGEROUS": 3}


def _clause_score_and_factors(clauses: List[Dict]) -> (float, List[Dict]):
    max_score = 0.0
    factors: List[Dict[str, Any]] = []
    for c in clauses or []:
        ctype = (c.get("type") or c.get("clause_type") or "").upper()
        conf = float(c.get("confidence", 1.0) or 0.0)
        mapping = CLAUSE_RISK_MAPPING.get(ctype)
        if mapping:
            level, base = mapping
            score = base * conf
            if level == "DANGEROUS" and conf >= 0.75:
                score = max(score, 0.9)
            factors.append({
                "kind": "clause",
                "name": ctype,
                "score": score,
                "risk_level": level,
                "source_page": c.get("source_page") or c.get("page"),
                "matched_text": c.get("matched_text") or c.get("text") or "",
            })
            if score > max_score:
                max_score = score
    return max_score, factors


def _financial_score_and_factors(financials: List[Dict]) -> (float, List[Dict]):
    max_score = 0.0
    factors: List[Dict[str, Any]] = []
    for f in financials or []:
        name = f.get("field_name")
        val = f.get("value")
        unit = f.get("unit")
        conf = float(f.get("confidence", 1.0) or 0.0)
        score = 0.0
        message = None

        # Penal interest (percent)
        if name == "penal_interest":
            if val is None:
                score = 0.6
                message = "Penal interest mentioned"
            else:
                # val assumed as percent
                if val >= 12:
                    score = 0.95
                elif val >= 6:
                    score = 0.8
                elif val >= 3:
                    score = 0.65
                else:
                    score = 0.45
                message = f"Penal interest {val}%" if val is not None else message

        # Foreclosure charge (absolute)
        elif name == "foreclosure_charge":
            if val is None:
                score = 0.5
                message = "Foreclosure charge mentioned"
            else:
                if val >= 100000:
                    score = 0.95
                elif val >= 25000:
                    score = 0.8
                elif val >= 5000:
                    score = 0.6
                else:
                    score = 0.4
                message = f"Foreclosure charge {val}{(' ' + unit) if unit else ''}"

        # Processing fee (absolute)
        elif name == "processing_fee":
            if val is None:
                score = 0.4
                message = "Processing fee mentioned"
            else:
                if val >= 10000:
                    score = 0.85
                elif val >= 2000:
                    score = 0.6
                elif val >= 500:
                    score = 0.45
                else:
                    score = 0.2
                message = f"Processing fee {val}{(' ' + unit) if unit else ''}"

        # Prepayment charge
        elif name == "prepayment_charge":
            if val is None:
                score = 0.45
                message = "Prepayment charge mentioned"
            else:
                if unit == '%':
                    if val >= 5:
                        score = 0.9
                    elif val >= 2:
                        score = 0.7
                    else:
                        score = 0.45
                else:
                    if val >= 10000:
                        score = 0.8
                    elif val >= 2000:
                        score = 0.6
                    else:
                        score = 0.4
                message = f"Prepayment charge {val}{(' ' + unit) if unit else ''}"

        # Late payment fee
        elif name == "late_payment_fee":
            if val is None:
                score = 0.5
                message = "Late payment fee mentioned"
            else:
                if val >= 10000:
                    score = 0.85
                elif val >= 2000:
                    score = 0.6
                else:
                    score = 0.45
                message = f"Late payment fee {val}{(' ' + unit) if unit else ''}"

        # Insurance premium
        elif name == "insurance_premium":
            score = 0.7 if val else 0.6
            message = f"Insurance premium {val}{(' ' + unit) if unit else ''}" if val else "Insurance mentioned"

        # Penal / bounce / other fees
        elif name in {"bounce_charge", "documentation_charges", "stamp_duty", "hidden_charges"}:
            if val is None:
                score = 0.45
            else:
                if val >= 5000:
                    score = 0.7
                else:
                    score = 0.45
            message = f"{name.replace('_', ' ').title()} {val}{(' ' + unit) if unit else ''}"

        # Interest rate / APR
        elif name in {"interest_rate", "apr"}:
            if val is None:
                score = 0.3
            else:
                if val >= 20:
                    score = 0.9
                elif val >= 15:
                    score = 0.75
                elif val >= 10:
                    score = 0.55
                else:
                    score = 0.3
            message = f"{name.upper()} {val}{('%' if unit=='%' else '') if val is not None else ''}"

        else:
            # Unknown financial field: low default score if mentioned
            score = 0.35
            message = f"{name} mentioned"

        # adjust by detector confidence
        score = min(0.99, score * (conf or 1.0))
        factors.append({
            "kind": "financial",
            "name": name,
            "value": val,
            "unit": unit,
            "score": score,
            "matched_text": f.get("matched_text"),
        })
        if score > max_score:
            max_score = score

    return max_score, factors


def assess_risk(clauses: List[Dict], financials: List[Dict] | None = None) -> Dict:
    """Assess risk combining clause detections and financial extractions.

    Returns a dict with legacy keys `level`, `score`, `rationale` and extended keys:
    `overall_risk_score` (0..1), `risk_level`, `warnings`, `borrower_alerts`, `risk_factors`.
    """
    clause_max, clause_factors = _clause_score_and_factors(clauses or [])
    fin_max, fin_factors = _financial_score_and_factors(financials or [])

    # Combine conservatively: take the maximum of clause and financial severity
    overall_score = max(clause_max, fin_max)

    # Map overall score to level
    if overall_score >= 0.9:
        level = "DANGEROUS"
    elif overall_score >= 0.75:
        level = "RISKY"
    elif overall_score >= 0.5:
        level = "CAUTION"
    else:
        level = "SAFE"

    # Build human-readable warnings and borrower alerts
    warnings: List[str] = []
    borrower_alerts: List[str] = []
    risk_factors = clause_factors + fin_factors

    for f in risk_factors:
        if f.get("score", 0) >= 0.75:
            warnings.append(f"High risk: {f.get('name')} ({f.get('score'):.2f})")
            borrower_alerts.append(f"{f.get('name').replace('_', ' ').title()} may materially increase cost or risk.")
        elif f.get("score", 0) >= 0.6:
            warnings.append(f"Medium risk: {f.get('name')} ({f.get('score'):.2f})")

    rationale_parts = [f"{f.get('kind')}:{f.get('name')}={f.get('score'):.2f}" for f in risk_factors]
    rationale = "; ".join(rationale_parts) if rationale_parts else "No risk factors detected."

    # legacy keys for compatibility
    legacy_level = level
    legacy_score = overall_score

    return {
        "level": legacy_level,
        "score": legacy_score,
        "rationale": rationale,
        "overall_risk_score": overall_score,
        "risk_level": level,
        "warnings": warnings,
        "borrower_alerts": borrower_alerts,
        "risk_factors": risk_factors,
    }
