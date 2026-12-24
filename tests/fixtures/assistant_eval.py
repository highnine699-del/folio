"""Phase 9 retrieval measurement fixture for Ask for Help.

Generates archived documents with known answer pages, runs the real FTS5
retrieval over ``pages_fts`` and reports the top-6 hit rate. Run it from the
repo root:

    python tests/fixtures/assistant_eval.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import text

from app.db.session import open_database
from app.services.assistant_retrieval import retrieve_pages

DOCUMENTS: list[tuple[str, list[str]]] = [
    (
        "Water Bill Invoice",
        [
            ("Lagos Water Board monthly invoice number WB-2041 for March 2026. "
            "Amount due 45000 naira. Payment deadline 31 March 2026."),
            ("Meter reading notes for the water meter. Previous reading 1200 units "
            "and current reading 1284 units. Consumption is 84 units. Meter is in "
            "the kitchen yard."),
        ],
    ),
    (
        "Staff Leave Policy",
        [
            ("Annual leave entitlement is 21 working days each year. Carry over "
            "limit is 5 days. Supervisor approval is required before leave."),
            ("Sick leave needs a medical certificate after 2 days. Maternity leave "
            "is 16 weeks. Leave request form goes to human resources."),
        ],
    ),
    (
        "School Fees Receipt",
        [
            ("School fees payment receipt number RF-9081 dated 12 March 2026. "
            "Amount 120000 naira paid by bank transfer. Student Ada Obi in "
            "primary four."),
        ],
    ),
    (
        "Rent Agreement",
        [
            ("Tenancy agreement between landlord Musa and tenant Grace for the flat "
            "at 14 Market Road. Monthly rent 85000 naira due on the first day. "
            "Deposit is two months rent."),
        ],
    ),
    (
        "Management Meeting Minutes",
        [
            ("Minutes of the management meeting on 15 January 2026. Decisions: "
            "buy two laptops, repair the generator and review the transport budget."),
        ],
    ),
    (
        "Fire Safety Procedure",
        [
            ("In case of fire leave the building by the nearest exit and gather at "
            "the assembly point. Do not use the lift. Fire warden is Mr James."),
        ],
    ),
    (
        "Vaccination Campaign Report",
        [
            ("Measles vaccination campaign reached 1450 children in Kano community "
            "during October 2025. Cold chain fridge worked well every day."),
        ],
    ),
    (
        "Prepaid Electricity Meter",
        [
            ("Prepaid electricity meter number EM-7732. Recharge token is printed "
            "on the receipt. Tariff band B monthly consumption is recorded."),
        ],
    ),
    (
        "Grant Application Letter",
        [
            ("Letter to the education foundation requesting a grant of 2500000 "
            "naira for library books and computer laboratory equipment."),
        ],
    ),
    (
        "Medical Insurance Policy",
        [
            ("Health insurance policy number HI-5520 covers inpatient treatment up "
            "to 500000 naira and outpatient clinic visits at partner hospitals."),
        ],
    ),
    (
        "Goods Delivery Note",
        [
            ("Delivery note DN-3104 for 40 office chairs delivered to the warehouse "
            "on 2 February 2026 signed by the store keeper."),
        ],
    ),
    (
        "Records Training Attendance",
        [
            ("Staff training on records management held 5 December 2025. Attendance "
            "27 officers. Trainer came from the national archive."),
        ],
    ),
]

# Known-answer questions: (question, document title, page number).
ANSWERABLE_QUESTIONS: list[tuple[str, str, int]] = [
    ("What is the invoice number for the water bill?", "Water Bill Invoice", 1),
    ("What is the payment deadline for the water bill?", "Water Bill Invoice", 1),
    (
        "What is the previous meter reading for the water meter?",
        "Water Bill Invoice",
        2,
    ),
    (
        "What is the consumption in units on the water meter?",
        "Water Bill Invoice",
        2,
    ),
    (
        "How many days of annual leave do staff get?",
        "Staff Leave Policy",
        1,
    ),
    (
        "What is the carry over limit for annual leave?",
        "Staff Leave Policy",
        1,
    ),
    (
        "How many days of sick leave need a medical certificate?",
        "Staff Leave Policy",
        2,
    ),
    ("How many weeks is maternity leave?", "Staff Leave Policy", 2),
    ("What is the receipt number for school fees?", "School Fees Receipt", 1),
    (
        "How much school fees were paid by bank transfer?",
        "School Fees Receipt",
        1,
    ),
    ("Who paid the school fees receipt?", "School Fees Receipt", 1),
    (
        "What is the monthly rent for the flat on Market Road?",
        "Rent Agreement",
        1,
    ),
    (
        "How much deposit is required for the rent agreement?",
        "Rent Agreement",
        1,
    ),
    (
        "What are the decisions from the management meeting?",
        "Management Meeting Minutes",
        1,
    ),
    (
        "Which equipment is repaired according to the meeting minutes?",
        "Management Meeting Minutes",
        1,
    ),
    ("What is the assembly point during a fire?", "Fire Safety Procedure", 1),
    (
        "How many children were reached by the measles vaccination campaign?",
        "Vaccination Campaign Report",
        1,
    ),
    (
        "When did the measles vaccination campaign happen?",
        "Vaccination Campaign Report",
        1,
    ),
    (
        "What is the prepaid electricity meter number?",
        "Prepaid Electricity Meter",
        1,
    ),
    (
        "What is the tariff band for the prepaid meter?",
        "Prepaid Electricity Meter",
        1,
    ),
    (
        "How much grant was requested for library books?",
        "Grant Application Letter",
        1,
    ),
    (
        "What is the health insurance policy number?",
        "Medical Insurance Policy",
        1,
    ),
    (
        "How much inpatient treatment does the health insurance policy cover?",
        "Medical Insurance Policy",
        1,
    ),
    (
        "What is the delivery note number for office chairs?",
        "Goods Delivery Note",
        1,
    ),
    (
        "How many officers attended the records training?",
        "Records Training Attendance",
        1,
    ),
]

# OCR-error documents: dropped or swapped letters in the page text.
OCR_ERROR_DOCUMENTS: list[tuple[str, list[str]]] = [
    (
        "Water Bill Invoice",
        [
            ("Lagos Water Board monthly invioce number WB-5520 for April 2026. "
            "Amount due 52000 naira. Payment deadline 30 April 2026."),
        ],
    ),
    (
        "Staff Leave Policy",
        [
            ("Annual leave entitlemnt is 24 working days each year. Carry over "
            "limit is 6 days. Supervisr approval is needed before leave."),
        ],
    ),
    (
        "School Fees Receipt",
        [
            ("School fees reciept number RF-4410 dated 5 March 2026. Amount 90000 "
            "naira paid by bank trasfer. Student Bola Ade in primary three."),
        ],
    ),
    (
        "Rent Agreement",
        [
            ("Tenancy agreemnt between landlord Sule and tenant Mary for the flate "
            "at 22 Market Road. Monthly rent 95000 naira due on the first day. "
            "Deposit is two months rent."),
        ],
    ),
    (
        "Fire Safety Procedure",
        [
            ("In case of fire leave the buidling by the nearest exit and gather at "
            "the assembly point. Do not use the lift. Fire warden is Ms Grace."),
        ],
    ),
    (
        "Vaccination Campaign Report",
        [
            ("Measles vacination campaign reached 1520 children in Kano community "
            "during October 2025. Cold chain fridge workd well every day."),
        ],
    ),
    (
        "Medical Insurance Policy",
        [
            ("Health insurnce policy number HI-7740 covers inpatient treatment up "
            "to 600000 naira and outpatent clinic visits at partner hospitals."),
        ],
    ),
    (
        "Goods Delivery Note",
        [
            ("Delivry note DN-4102 for 50 office chairs delivered to the warehuse "
            "on 3 February 2026 signed by the store keeper."),
        ],
    ),
]

OCR_ERROR_QUESTIONS: list[tuple[str, str, int]] = [
    (
        "What is the invoice number for the water bill?",
        "Water Bill Invoice",
        1,
    ),
    (
        "How many days of annual leave do staff get?",
        "Staff Leave Policy",
        1,
    ),
    (
        "What is the receipt number for school fees?",
        "School Fees Receipt",
        1,
    ),
    (
        "What is the monthly rent for the flat on Market Road?",
        "Rent Agreement",
        1,
    ),
    (
        "What is the assembly point during a fire?",
        "Fire Safety Procedure",
        1,
    ),
    (
        "How many children were reached by the measles vaccination campaign?",
        "Vaccination Campaign Report",
        1,
    ),
    (
        "What is the health insurance policy number?",
        "Medical Insurance Policy",
        1,
    ),
    (
        "What is the delivery note number for office chairs?",
        "Goods Delivery Note",
        1,
    ),
]

UNANSWERABLE_QUESTIONS: list[str] = [
    "What is the capital city of France?",
    "Who won the football tournament in Brazil?",
    "What is the salary of the chief accountant?",
    "What is the water tariff for the capital city of France?",
    "Which company supplies electricity to the airport?",
    "What is the passport number of the student?",
    "What is the phone number of the landlord?",
    "What colour is the training certificate?",
]


def build_fixture(
    session_factory,
    documents: list[tuple[str, list[str]]] | None = None,
    prefix: str = "eval",
) -> dict[tuple[str, int], int]:
    """Insert the generated archived documents and index their pages."""
    if documents is None:
        documents = DOCUMENTS
    mapping: dict[tuple[str, int], int] = {}
    with session_factory.begin() as session:
        for doc_index, (title, pages) in enumerate(documents, start=1):
            source_id = session.execute(
                text(
                    "INSERT INTO source_files (sha256, original_path, page_count, "
                    "imported_at) VALUES (:sha, :path, :count, :at)"
                ),
                {
                    "sha": f"{prefix}-sha-{doc_index}",
                    "path": f"originals/{prefix}-{doc_index}.pdf",
                    "count": len(pages),
                    "at": "2026-01-01T00:00:00+00:00",
                },
            ).lastrowid
            doc_id = session.execute(
                text(
                    "INSERT INTO documents (title, doc_type, department, doc_date, "
                    "status, created_at) VALUES (:title, 'Other', 'General', "
                    "'2026-01-01', 'ARCHIVED', :at)"
                ),
                {"title": title, "at": "2026-01-01T00:00:00+00:00"},
            ).lastrowid
            for page_no, body in enumerate(pages, start=1):
                page_id = session.execute(
                    text(
                        "INSERT INTO pages (document_id, page_no, source_file_id, "
                        "source_page_no, selected_ocr) VALUES (:doc, :page_no, "
                        ":source, :page_no, 'original')"
                    ),
                    {
                        "doc": doc_id,
                        "page_no": page_no,
                        "source": source_id,
                    },
                ).lastrowid
                session.execute(
                    text(
                        "INSERT INTO page_ocr_results (page_id, variant, text, "
                        "confidence) VALUES (:page_id, 'original', :body, 95.0)"
                    ),
                    {"page_id": page_id, "body": body},
                )
                session.execute(
                    text("INSERT INTO pages_fts (rowid, text) VALUES (:id, :body)"),
                    {"id": page_id, "body": body},
                )
                mapping[(title, page_no)] = page_id
    return mapping


def _top_coverage(session_factory, question: str) -> float:
    pages = retrieve_pages(session_factory, question, min_coverage=0.0, limit=6)
    if not pages:
        return 0.0
    return max(page.coverage for page in pages)


def _measure_thresholds(
    factory, mapping, questions, unanswerable_questions, label: str
) -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    answerable_cov = [
        _top_coverage(factory, question) for question, _title, _page in questions
    ]
    unanswerable_cov = [
        _top_coverage(factory, question) for question in unanswerable_questions
    ]
    print(f"[{label}] Lowest answerable top-page coverage:", min(answerable_cov) if answerable_cov else 0.0)
    print(f"[{label}] Highest unanswerable top-page coverage:", max(unanswerable_cov) if unanswerable_cov else 0.0)
    for threshold in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        hits = 0
        for question, title, page_no in questions:
            expected = mapping[(title, page_no)]
            pages = retrieve_pages(factory, question, min_coverage=threshold, limit=6)
            if expected in [page.page_id for page in pages]:
                hits += 1
        unanswered = 0
        for question in unanswerable_questions:
            if retrieve_pages(factory, question, min_coverage=threshold, limit=6):
                unanswered += 1
        row = {
            "threshold": threshold,
            "hit_rate": hits / len(questions) if questions else 0.0,
            "hits": hits,
            "total": len(questions),
            "unanswerable_retrieved": unanswered,
            "unanswerable_total": len(unanswerable_questions),
        }
        rows.append(row)
        print(
            f"[{label}] threshold={threshold:.1f} hit_rate={row['hit_rate']:.3f} "
            f"({hits}/{row['total']}) "
            f"unanswerable_retrieved={unanswered}/{row['unanswerable_total']}"
        )
    return rows


def evaluate(session_factory, min_coverage: float) -> dict[str, float]:
    """Measure top-6 hit rate and unanswerable retrievals at one threshold."""
    mapping = build_fixture(session_factory)
    hits = 0
    for question, title, page_no in ANSWERABLE_QUESTIONS:
        expected = mapping[(title, page_no)]
        pages = retrieve_pages(
            session_factory, question, min_coverage=min_coverage, limit=6
        )
        if expected in [page.page_id for page in pages]:
            hits += 1
    unanswerable_retrieved = 0
    for question in UNANSWERABLE_QUESTIONS:
        pages = retrieve_pages(
            session_factory, question, min_coverage=min_coverage, limit=6
        )
        if pages:
            unanswerable_retrieved += 1
    total = len(ANSWERABLE_QUESTIONS)
    return {
        "threshold": min_coverage,
        "hit_rate": hits / total if total else 0.0,
        "hits": hits,
        "total": total,
        "unanswerable_retrieved": unanswerable_retrieved,
        "unanswerable_total": len(UNANSWERABLE_QUESTIONS),
    }


def measure() -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    with tempfile.TemporaryDirectory() as tmp:
        database = open_database(Path(tmp) / "folio.db", migrate=True)
        try:
            factory = database.session_factory
            mapping = build_fixture(factory)
            rows.extend(
                _measure_thresholds(
                    factory, mapping, ANSWERABLE_QUESTIONS, UNANSWERABLE_QUESTIONS, "clean"
                )
            )
            ocr_mapping = build_fixture(factory, OCR_ERROR_DOCUMENTS, prefix="ocr")
            ocr_rows = _measure_thresholds(
                factory,
                ocr_mapping,
                OCR_ERROR_QUESTIONS,
                [],
                "ocr-errors",
            )
            rows.extend(ocr_rows)
        finally:
            database.close()
    return rows


if __name__ == "__main__":
    measure()
