#!/usr/bin/env python3
"""India-focused English-medium exam directory and autonomous exam discovery.

The MCQ catalog starts with a curated directory of Indian competitive, entrance,
teaching, defence, banking, railway, professional and school-board exams. The
directory is synced into ``catalog.exam_directory`` and ``catalog.exams`` so every
exam appears in the practice area and feeds the previous-year paper crawler.

During crawl cycles, search result titles and snippets are scanned for new exam
names. Unrecognised names enter ``catalog.exam_directory`` as candidates; once
the same exam is seen across independent results it is promoted to an active
English-medium exam, added to ``catalog.exams`` with inferred subjects and a
MCQ profile, and picked up by the next query-seeding pass.
"""
from __future__ import annotations

import os
import re
import threading
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import exam_blueprints
import exam_profiles
import history_db

_LOCK = threading.Lock()
_SYNCED: set = set()

GENERIC_SUBJECTS = {
    "civil": ("polity", "history", "geography", "economy", "science", "current-affairs"),
    "ssc": ("reasoning", "mathematics", "history", "geography", "polity", "economy", "science",
            "verbal-ability", "current-affairs"),
    "banking": ("reasoning", "mathematics", "economy", "verbal-ability", "current-affairs"),
    "railways": ("reasoning", "mathematics", "science", "history", "geography", "current-affairs"),
    "engineering": ("science", "mathematics"),
    "medical": ("science",),
    "entrance": ("polity", "history", "geography", "economy", "science", "mathematics",
                 "verbal-ability", "current-affairs"),
    "school": ("science", "mathematics", "history", "geography", "polity", "economy", "verbal-ability"),
    "teaching": ("reasoning", "mathematics", "science", "polity", "verbal-ability"),
    "defence": ("reasoning", "mathematics", "history", "geography", "polity", "science",
                "current-affairs"),
    "gate": ("science", "mathematics", "programming", "computer-fundamentals", "sql", "data-structures"),
    "management": ("verbal-ability", "reasoning", "mathematics", "economy"),
    "law": ("verbal-ability", "reasoning", "polity", "history"),
    "design": ("reasoning", "mathematics", "verbal-ability", "science"),
    "professional": ("economy", "mathematics", "verbal-ability", "reasoning"),
    "aptitude": ("mathematics", "reasoning", "verbal-ability"),
}
DEFAULT_PROFILE = {
    "civil": "psc-general",
    "ssc": "ssc-cgl-chsl-tier1",
    "banking": "banking-po-prelims",
    "railways": "rrb-ntpc",
    "engineering": "jee-main",
    "medical": "neet-ug",
    "entrance": "cuet-ug",
    "school": "school-9-10",
    "teaching": "teaching-ctet-tet",
    "defence": "defence-cds-nda",
    "gate": "gate",
    "management": "cat",
    "law": "clat",
    "design": "uceed",
    "professional": "professional-cert",
    "aptitude": "ssc-cgl-chsl-tier1",
}
DEFAULT_CATEGORY = {
    "civil": "Civil services",
    "ssc": "SSC",
    "banking": "Banking",
    "railways": "Railways",
    "engineering": "Engineering",
    "medical": "Medical",
    "entrance": "Entrance",
    "school": "School",
    "teaching": "Teaching",
    "defence": "Defence",
    "gate": "Engineering",
    "management": "Management",
    "law": "Law",
    "design": "Design",
    "professional": "Professional",
    "aptitude": "Aptitude",
}
DEFAULT_YEARS_BACK = {
    "civil": 6, "ssc": 6, "banking": 5, "railways": 5, "engineering": 5, "medical": 5,
    "entrance": 5, "school": 5, "teaching": 5, "defence": 5, "gate": 5, "management": 4,
    "law": 4, "design": 4, "professional": 3, "aptitude": 5,
}
_CATEGORY_GROUP_TO_KEY = {
    "Civil services": "civil", "SSC": "ssc", "Banking": "banking", "Railways": "railways",
    "Engineering": "engineering", "Medical": "medical", "Entrance": "entrance", "School": "school",
    "Teaching": "teaching", "Defence": "defence", "Management": "management", "Law": "law",
    "Design": "design", "Professional": "professional", "Tech & software": "gate",
    "Aptitude": "aptitude",
}

# ── Curated India exam directory ─────────────────────────────────────────────


def _exam(slug: str, title: str, group: str, aliases: Sequence[str], *,
          official_domains: Sequence[str] = (), profile: str = "",
          kind: str = "exam", description: str = "", priority: int = 50,
          years_back: Optional[int] = None, subjects: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    key = group if group in GENERIC_SUBJECTS else "entrance"
    fallback_profile = profile or DEFAULT_PROFILE.get(group, "custom")
    blueprint = exam_blueprints.load_blueprint(slug) if exam_blueprints.has_blueprint(slug) else None
    profile_id = (
        str((blueprint or {}).get("profile_id") or "")
        or exam_blueprints.profile_for_exam(slug, fallback_profile)
        or fallback_profile
    )
    return {
        "slug": slug,
        "title": title,
        "category": DEFAULT_CATEGORY.get(group, "Entrance"),
        "kind": kind,
        "description": description or ("%s practice, previous year papers and exam-style MCQs." % title),
        "aliases": tuple(a for a in aliases if a),
        "subjects": tuple(subjects or GENERIC_SUBJECTS[key]),
        "official_domains": tuple(official_domains),
        "profile_id": profile_id,
        "language": "en",
        "priority": int(priority),
        "years_back": int(years_back if years_back is not None else DEFAULT_YEARS_BACK.get(key, 4)),
        "group": key,
        "blueprint": blueprint,
    }


def _curated_exams() -> Tuple[Dict[str, Any], ...]:
    rows: List[Dict[str, Any]] = []

    # Core exams already in the product catalog.
    rows.extend([
        _exam("upsc-cse-prelims", "UPSC Civil Services - Prelims", "civil",
              ("UPSC CSE Prelims", "UPSC Prelims"), official_domains=("upsc.gov.in",),
              profile="upsc-cse-prelims", priority=100, years_back=9,
              subjects=("polity", "history", "geography", "economy", "science",
                        "verbal-ability", "reasoning", "mathematics", "current-affairs")),
        _exam("state-psc", "State PSC - General Studies", "civil",
              ("State PSC", "State Public Service Commission"), profile="psc-general", priority=92),
        _exam("ssc-cgl", "SSC CGL / CHSL", "ssc", ("SSC CGL", "SSC Combined Graduate Level"),
              official_domains=("ssc.gov.in",), profile="ssc-cgl-chsl-tier1", priority=95, years_back=8),
        _exam("banking-po", "Banking - IBPS / SBI PO & Clerk", "banking",
              ("IBPS PO", "Banking PO Prelims"), official_domains=("ibps.in",),
              profile="banking-po-prelims", priority=95, years_back=7),
        _exam("rrb-ntpc", "RRB NTPC", "railways", ("RRB NTPC",),
              official_domains=("rrbcdg.gov.in", "indianrailways.gov.in"), profile="rrb-ntpc", priority=90),
        _exam("jee-main", "JEE Main", "engineering", ("JEE Main", "JEE Mains"),
              official_domains=("nta.ac.in",), profile="jee-main", priority=95),
        _exam("neet-ug", "NEET UG", "medical", ("NEET UG", "NEET"),
              official_domains=("nta.ac.in",), profile="neet-ug", priority=95),
        _exam("cuet-ug", "CUET UG", "entrance", ("CUET UG", "CUET"),
              official_domains=("nta.ac.in",), profile="cuet-ug", priority=88),
        _exam("school-boards", "School Boards (6-12)", "school",
              ("CBSE Board", "ICSE Board", "State Board", "School Boards"),
              official_domains=("cbseacademic.nic.in", "cbse.gov.in"), kind="board",
              profile="school-9-10", priority=85),
        _exam("ctet-tet", "Teaching - CTET / TET", "teaching", ("CTET", "TET"),
              official_domains=("ctet.nic.in",), profile="teaching-ctet-tet", priority=88),
        _exam("defence-cds-nda", "Defence - CDS / NDA / AFCAT", "defence",
              ("Defence CDS NDA AFCAT", "Defence exams"), official_domains=("upsc.gov.in",),
              profile="defence-cds-nda", priority=88),
        _exam("gate", "GATE", "gate", ("GATE",), official_domains=("gate.iitb.ac.in",),
              profile="gate", priority=85),
        _exam("cat", "CAT", "management", ("CAT exam", "Common Admission Test"),
              official_domains=("iimcat.ac.in",), profile="cat", priority=82),
    ])

    rows.append(_exam("upsc-csat", "UPSC CSAT (Paper II)", "civil",
                      ("UPSC CSAT", "UPSC Prelims CSAT"), official_domains=("upsc.gov.in",),
                      profile="upsc-csat", priority=85,
                      subjects=("reasoning", "mathematics", "verbal-ability", "current-affairs")))

    # State Public Service Commissions (English medium papers/queries).
    state_pscs = (
        ("uppsc", "Uttar Pradesh PSC", "UPPSC PCS", "uppsc.up.nic.in"),
        ("bpsc", "Bihar PSC", "BPSC", ""),
        ("mppsc", "Madhya Pradesh PSC", "MPPSC", ""),
        ("rpsc", "Rajasthan PSC", "RPSC RAS", ""),
        ("mpsc", "Maharashtra PSC", "MPSC", ""),
        ("wbpsc", "West Bengal PSC", "WBPSC", ""),
        ("tnpsc", "Tamil Nadu PSC", "TNPSC Group 1", "tnpsc.gov.in"),
        ("kpsc", "Karnataka PSC", "KPSC KAS", ""),
        ("appsc", "Andhra Pradesh PSC", "APPSC Group 1", ""),
        ("tgpsc", "Telangana PSC", "TGPSC Group 1", ""),
        ("gpsc", "Gujarat PSC", "GPSC", ""),
        ("hpsc", "Haryana PSC", "HPSC", ""),
        ("ppsc", "Punjab PSC", "PPSC", ""),
        ("ukpsc", "Uttarakhand PSC", "UKPSC", ""),
        ("opsc", "Odisha PSC", "OPSC", ""),
        ("jpsc", "Jharkhand PSC", "JPSC", ""),
        ("apsc", "Assam PSC", "APSC", ""),
        ("keralapsc", "Kerala PSC", "Kerala PSC", ""),
        ("hppsc", "Himachal PSC", "HPPSC", ""),
        ("cgpsc", "Chhattisgarh PSC", "CGPSC", ""),
        ("jkpsc", "Jammu and Kashmir PSC", "JKPSC", ""),
    )
    for slug, title, alias, domain in state_pscs:
        rows.append(_exam(
            slug, title, "civil", (alias, title),
            official_domains=(domain,) if domain else (), profile="psc-general",
            priority=72, years_back=4,
            description="%s previous year papers, syllabus analysis and exam-style MCQs in English." % title,
        ))

    # Staff Selection Commission exams.
    for slug, title, alias in (
        ("ssc-chsl", "SSC CHSL", "SSC CHSL"),
        ("ssc-mts", "SSC MTS", "SSC MTS"),
        ("ssc-cpo", "SSC CPO", "SSC CPO"),
        ("ssc-gd", "SSC GD Constable", "SSC GD Constable"),
        ("ssc-stenographer", "SSC Stenographer", "SSC Stenographer"),
        ("ssc-je", "SSC Junior Engineer", "SSC JE"),
    ):
        rows.append(_exam(slug, title, "ssc", (alias,), official_domains=("ssc.gov.in",),
                          profile="ssc-cgl-chsl-tier1", priority=78, years_back=5))

    # Banking and insurance.
    for slug, title, alias, profile in (
        ("ibps-clerk", "IBPS Clerk", "IBPS Clerk", "banking-clerk-prelims"),
        ("ibps-so", "IBPS Specialist Officer", "IBPS SO", "banking-po-prelims"),
        ("sbi-po", "SBI PO", "SBI PO", "banking-po-prelims"),
        ("sbi-clerk", "SBI Clerk", "SBI Clerk", "banking-clerk-prelims"),
        ("rbi-grade-b", "RBI Grade B", "RBI Grade B", "banking-po-prelims"),
        ("rbi-assistant", "RBI Assistant", "RBI Assistant", "banking-clerk-prelims"),
        ("nabard-grade-a", "NABARD Grade A", "NABARD Grade A", "banking-po-prelims"),
        ("lic-aao", "LIC AAO", "LIC AAO", "banking-po-prelims"),
        ("nicl-ao", "NICL AO", "NICL AO", "banking-po-prelims"),
        ("sebi-grade-a", "SEBI Grade A", "SEBI Grade A", "banking-po-prelims"),
    ):
        rows.append(_exam(slug, title, "banking", (alias,), profile=profile,
                          priority=75, years_back=4))

    # Railways.
    for slug, title, alias in (
        ("rrb-group-d", "RRB Group D", "RRB Group D"),
        ("rrb-alp", "RRB ALP", "RRB ALP"),
        ("rrb-je", "RRB JE", "RRB JE"),
        ("rrb-technician", "RRB Technician", "RRB Technician"),
    ):
        rows.append(_exam(slug, title, "railways", (alias,), official_domains=("indianrailways.gov.in",),
                          profile="rrb-ntpc", priority=75, years_back=4))

    # Defence and paramilitary.
    for slug, title, alias, profile in (
        ("upsc-cds", "UPSC CDS", "UPSC CDS", "defence-cds-nda"),
        ("upsc-nda", "UPSC NDA", "UPSC NDA", "defence-cds-nda"),
        ("afcat", "AFCAT", "AFCAT", "defence-cds-nda"),
        ("capf-ac", "CAPF Assistant Commandant", "CAPF AC", "defence-cds-nda"),
        ("territorial-army", "Territorial Army", "Territorial Army", "defence-cds-nda"),
        ("indian-coast-guard", "Indian Coast Guard", "Indian Coast Guard", "defence-cds-nda"),
        ("agniveer", "Agniveer", "Agniveer", "defence-cds-nda"),
    ):
        rows.append(_exam(slug, title, "defence", (alias,), profile=profile,
                          priority=72, years_back=4))

    # Teaching and research eligibility.
    for slug, title, alias, profile in (
        ("ugc-net", "UGC NET", "UGC NET", "teaching-ctet-tet"),
        ("csir-net", "CSIR NET", "CSIR NET", "teaching-ctet-tet"),
        ("state-tet", "State TET", "State TET", "teaching-ctet-tet"),
        ("kvs-prt-tgt", "KVS PRT / TGT", "KVS PRT TGT", "teaching-ctet-tet"),
        ("dsssb", "DSSSB", "DSSSB", "teaching-ctet-tet"),
    ):
        rows.append(_exam(slug, title, "teaching", (alias,), profile=profile,
                          priority=70, years_back=4))

    # Engineering entrance exams.
    for slug, title, alias, profile in (
        ("jee-advanced", "JEE Advanced", "JEE Advanced", "jee-advanced"),
        ("bitsat", "BITSAT", "BITSAT", "jee-main"),
        ("viteee", "VITEEE", "VITEEE", "jee-main"),
        ("mht-cet", "MHT CET", "MHT CET", "jee-main"),
        ("kcet", "KCET", "KCET", "jee-main"),
        ("wbjee", "WBJEE", "WBJEE", "jee-main"),
        ("ts-eamcet", "TS EAMCET", "TS EAMCET", "jee-main"),
        ("ap-eamcet", "AP EAMCET", "AP EAMCET", "jee-main"),
        ("comedk", "COMEDK UGET", "COMEDK", "jee-main"),
    ):
        rows.append(_exam(slug, title, "engineering", (alias,), profile=profile,
                          priority=68, years_back=4))

    # Medical and allied entrance exams.
    for slug, title, alias, profile in (
        ("neet-pg", "NEET PG", "NEET PG", "neet-ug"),
        ("ini-cet", "INI CET", "INI CET", "neet-ug"),
        ("aiims-nursing", "AIIMS Nursing", "AIIMS Nursing", "neet-ug"),
        ("pgimer", "PGIMER", "PGIMER", "neet-ug"),
    ):
        rows.append(_exam(slug, title, "medical", (alias,), profile=profile,
                          priority=66, years_back=4))

    # Management, law, design and other entrance tests.
    for slug, title, alias, group, profile in (
        ("cuet-pg", "CUET PG", "CUET PG", "entrance", "cuet-ug"),
        ("mat", "MAT", "MAT exam", "management", "cat"),
        ("xat", "XAT", "XAT exam", "management", "cat"),
        ("cmat", "CMAT", "CMAT", "management", "cat"),
        ("nmat", "NMAT", "NMAT", "management", "cat"),
        ("snap", "SNAP", "SNAP exam", "management", "cat"),
        ("clat", "CLAT", "CLAT", "law", "custom"),
        ("ailet", "AILET", "AILET", "law", "custom"),
        ("nid", "NID DAT", "NID DAT", "design", "custom"),
        ("nift", "NIFT", "NIFT", "design", "custom"),
        ("uceed", "UCEED", "UCEED", "design", "custom"),
        ("nata", "NATA", "NATA", "design", "custom"),
        ("nchm-jee", "NCHM JEE", "NCHM JEE", "entrance", "custom"),
        ("icar-ug", "ICAR UG", "ICAR UG", "entrance", "neet-ug"),
    ):
        rows.append(_exam(slug, title, group, (alias,), profile=profile,
                          priority=62, years_back=3))

    # School boards (English medium).
    for slug, title, alias, profile in (
        ("cbse-class-10", "CBSE Class 10", "CBSE Class 10", "school-9-10"),
        ("cbse-class-12", "CBSE Class 12", "CBSE Class 12", "school-11-12"),
        ("icse-class-10", "ICSE Class 10", "ICSE Class 10", "school-9-10"),
        ("isc-class-12", "ISC Class 12", "ISC Class 12", "school-11-12"),
        ("up-board", "UP Board", "UP Board", "school-9-10"),
        ("bihar-board", "Bihar Board", "Bihar Board", "school-9-10"),
        ("maharashtra-board", "Maharashtra Board", "Maharashtra Board", "school-9-10"),
        ("tamilnadu-board", "Tamil Nadu Board", "Tamil Nadu Board", "school-9-10"),
        ("karnataka-board", "Karnataka Board", "Karnataka Board", "school-9-10"),
        ("kerala-board", "Kerala Board", "Kerala Board", "school-9-10"),
        ("west-bengal-board", "West Bengal Board", "West Bengal Board", "school-9-10"),
        ("rajasthan-board", "Rajasthan Board", "Rajasthan Board", "school-9-10"),
        ("mp-board", "Madhya Pradesh Board", "MP Board", "school-9-10"),
        ("gujarat-board", "Gujarat Board", "Gujarat Board", "school-9-10"),
        ("ap-board", "Andhra Pradesh Board", "AP Board", "school-9-10"),
        ("telangana-board", "Telangana Board", "Telangana Board", "school-9-10"),
        ("punjab-board", "Punjab Board", "Punjab Board", "school-9-10"),
        ("haryana-board", "Haryana Board", "Haryana Board", "school-9-10"),
    ):
        rows.append(_exam(slug, title, "school", (alias,), official_domains=("cbseacademic.nic.in",) if slug.startswith("cbse") else (),
                          profile=profile, kind="board", priority=70, years_back=4))

    # State police and government recruitment.
    for slug, title, alias in (
        ("up-police", "UP Police Constable", "UP Police Constable"),
        ("upsi", "UP Sub Inspector", "UP SI"),
        ("bihar-police", "Bihar Police", "Bihar Police Constable"),
        ("maharashtra-police", "Maharashtra Police", "Maharashtra Police Constable"),
        ("delhi-police", "Delhi Police Constable", "Delhi Police Constable"),
    ):
        rows.append(_exam(slug, title, "defence", (alias,), profile="defence-cds-nda",
                          priority=64, years_back=3))

    # Professional certifications.
    for slug, title, alias, profile in (
        ("ca-foundation", "CA Foundation", "CA Foundation", "professional-cert"),
        ("cs-executive", "CS Executive", "CS Executive", "professional-cert"),
        ("cma-foundation", "CMA Foundation", "CMA Foundation", "professional-cert"),
    ):
        rows.append(_exam(slug, title, "professional", (alias,), profile=profile,
                          priority=55, years_back=3))

    return tuple(rows)


CURATED_EXAMS: Tuple[Dict[str, Any], ...] = _curated_exams()
CURATED_BY_SLUG: Dict[str, Dict[str, Any]] = {e["slug"]: e for e in CURATED_EXAMS}

# Discovery search queries that surface new Indian exams and their papers.
DISCOVERY_QUERIES: Tuple[Dict[str, Any], ...] = (
    {"query": '"India" "previous year question paper" English medium pdf answer key 2025',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
    {"query": '"state PSC" previous year question paper English pdf answer key 2025',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
    {"query": '"government exam" India syllabus English medium pdf 2025',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
    {"query": '"entrance exam" India previous year question paper English 2025 pdf',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
    {"query": '"board exam" India previous year question paper English medium 2025 pdf',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
    {"query": '"recruitment exam" India previous year question paper English pdf answer key 2025',
     "exam_slug": "", "year": 2025, "template": "exam_discovery"},
)

# ── Directory persistence ────────────────────────────────────────────────────


def _jsonb(value: Any):
    return history_db._jsonb(value)


def reset_cache() -> None:
    with _LOCK:
        _SYNCED.clear()


def ensure_directory_tables(conn: Any) -> None:
    """Defensive no-op helper for environments where migrations already ran."""
    return None


def sync_static_exams(conn: Any = None, *, force: bool = False) -> Dict[str, int]:
    """Upsert the curated directory into exam_directory and catalog.exams."""
    url = history_db.database_url()
    if not force and conn is None and url in _SYNCED:
        return {"exams": len(CURATED_EXAMS), "created": 0, "cached": 1}
    if not force and conn is not None and url in _SYNCED:
        try:
            present = int(conn.execute(
                "SELECT count(*) AS c FROM catalog.exam_directory WHERE source = 'curated'"
            ).fetchone()["c"] or 0)
            if present >= len(CURATED_EXAMS):
                return {"exams": len(CURATED_EXAMS), "created": 0, "cached": 1}
        except Exception:
            pass

    def _work(active: Any) -> Dict[str, int]:
        subject_rows = active.execute("SELECT id, slug FROM catalog.subjects").fetchall()
        subject_ids = {str(r["slug"]): int(r["id"]) for r in subject_rows}
        existing = {
            str(r["slug"]): r for r in active.execute(
                "SELECT slug FROM catalog.exams"
            ).fetchall()
        }
        max_ord = int(active.execute(
            "SELECT COALESCE(MAX(ord), 0) AS m FROM catalog.exams"
        ).fetchone()["m"] or 0)
        created = 0
        updated = 0
        for idx, exam in enumerate(CURATED_EXAMS, 1):
            slug = exam["slug"]
            ord_value = idx if slug in existing and slug in _CORE_ORDER else 200 + idx
            row = active.execute(
                "INSERT INTO catalog.exam_directory (slug, title, category, kind, description, aliases, "
                "subjects, official_domains, profile_id, language, source, status, seen_count, confidence, "
                "priority, years_back) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'en', 'curated', 'active', 100, 100, %s, %s) "
                "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, category = EXCLUDED.category, "
                "kind = EXCLUDED.kind, description = EXCLUDED.description, aliases = EXCLUDED.aliases, "
                "subjects = EXCLUDED.subjects, official_domains = EXCLUDED.official_domains, "
                "profile_id = EXCLUDED.profile_id, language = 'en', priority = EXCLUDED.priority, "
                "years_back = EXCLUDED.years_back, "
                "status = CASE WHEN catalog.exam_directory.status = 'disabled' THEN 'disabled' ELSE 'active' END, "
                "updated_at = now() RETURNING id, (xmax = 0) AS inserted",
                (
                    slug, exam["title"], exam["category"], exam["kind"], exam["description"],
                    _jsonb(list(exam["aliases"])), _jsonb(list(exam["subjects"])),
                    _jsonb(list(exam["official_domains"])), exam["profile_id"],
                    int(exam.get("priority") or 50), int(exam.get("years_back") or 4),
                ),
            ).fetchone()
            if row and row.get("inserted"):
                created += 1
            else:
                updated += 1
            if ord_value > max_ord:
                max_ord = ord_value
            erow = active.execute(
                "INSERT INTO catalog.exams (slug, title, category, kind, description, ord) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, category = EXCLUDED.category, "
                "kind = EXCLUDED.kind, description = EXCLUDED.description "
                "WHERE catalog.exams.slug = %s RETURNING id",
                (slug, exam["title"], exam["category"], exam["kind"], exam["description"], ord_value, slug),
            ).fetchone()
            if not erow:
                erow = active.execute("SELECT id FROM catalog.exams WHERE slug = %s", (slug,)).fetchone()
            exam_id = int(erow["id"])
            active.execute("DELETE FROM catalog.exam_subjects WHERE exam_id = %s", (exam_id,))
            for i, sub_slug in enumerate(exam["subjects"]):
                sid = subject_ids.get(sub_slug)
                if sid:
                    active.execute(
                        "INSERT INTO catalog.exam_subjects (exam_id, subject_id, weight, ord) "
                        "VALUES (%s, %s, 1, %s) ON CONFLICT (exam_id, subject_id) DO NOTHING",
                        (exam_id, sid, i),
                    )
        return {"exams": len(CURATED_EXAMS), "created": created, "updated": updated}

    if conn is not None:
        result = _work(conn)
    else:
        with history_db._raw_connect("public") as active:
            with active.transaction():
                result = _work(active)
    with _LOCK:
        _SYNCED.add(url)
    return result


_CORE_ORDER = {slug: i for i, slug in enumerate((
    "upsc-cse-prelims", "state-psc", "ssc-cgl", "banking-po", "rrb-ntpc", "jee-main", "neet-ug",
    "cuet-ug", "school-boards", "ctet-tet", "defence-cds-nda", "gate", "cat",
))}


def row_to_exam(row: Any) -> Dict[str, Any]:
    data = dict(row)
    aliases = data.get("aliases")
    if isinstance(aliases, str):
        try:
            aliases = __import__("json").loads(aliases)
        except Exception:
            aliases = []
    subjects = data.get("subjects")
    if isinstance(subjects, str):
        try:
            subjects = __import__("json").loads(subjects)
        except Exception:
            subjects = []
    domains = data.get("official_domains")
    if isinstance(domains, str):
        try:
            domains = __import__("json").loads(domains)
        except Exception:
            domains = []
    slug = str(data.get("slug") or "")
    profile = str(data.get("profile_id") or "")
    if not profile:
        profile = profile_for_group(_category_group(str(data.get("category") or ""), slug, str(data.get("title") or "")))
    return {
        "slug": slug,
        "title": str(data.get("title") or slug),
        "category": str(data.get("category") or ""),
        "kind": str(data.get("kind") or "exam"),
        "description": str(data.get("description") or ""),
        "aliases": [str(a) for a in (aliases if isinstance(aliases, list) else []) if str(a).strip()],
        "subjects": [str(s) for s in (subjects if isinstance(subjects, list) else []) if str(s).strip()],
        "official_domains": [str(d) for d in (domains if isinstance(domains, list) else []) if str(d).strip()],
        "profile_id": profile,
        "language": str(data.get("language") or "en"),
        "priority": int(data.get("priority") or 50) if data.get("priority") is not None else 50,
        "years_back": int(data.get("years_back") or 4) if data.get("years_back") is not None else 4,
        "status": str(data.get("status") or "active"),
        "source": str(data.get("source") or "curated"),
        "seen_count": int(data.get("seen_count") or 1),
        "confidence": int(data.get("confidence") or 100),
    }


def list_exams(conn: Any, *, active_only: bool = True, include_discovered: bool = True) -> List[Dict[str, Any]]:
    where = []
    if active_only:
        where.append("status = 'active'")
    if not include_discovered:
        where.append("source = 'curated'")
    sql = "SELECT * FROM catalog.exam_directory"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE WHEN source = 'curated' THEN 0 ELSE 1 END, updated_at DESC, id ASC"
    rows = conn.execute(sql).fetchall()
    return [row_to_exam(r) for r in rows]


def exams_for_queries(conn: Any) -> List[Dict[str, Any]]:
    """Active directory exams in a paper-crawler friendly shape."""
    out = []
    for exam in list_exams(conn, active_only=True):
        if exam["language"] != "en":
            continue
        out.append(exam)
    return out


def exam_by_slug(conn: Any, slug: str) -> Optional[Dict[str, Any]]:
    clean = str(slug or "").strip().lower()
    if not clean:
        return None
    row = conn.execute("SELECT * FROM catalog.exam_directory WHERE slug = %s", (clean,)).fetchone()
    if row:
        return row_to_exam(row)
    curated = CURATED_BY_SLUG.get(clean)
    return dict(curated) if curated else None


def profile_for_slug(conn: Any, slug: str) -> str:
    clean = str(slug or "").strip().lower()
    if not clean:
        return ""
    curated = CURATED_BY_SLUG.get(clean)
    if curated:
        return str(curated.get("profile_id") or "")
    try:
        row = conn.execute(
            "SELECT profile_id FROM catalog.exam_directory WHERE slug = %s", (clean,)
        ).fetchone()
        if row and row.get("profile_id"):
            return str(row["profile_id"])
    except Exception:
        pass
    row = conn.execute(
        "SELECT category, title FROM catalog.exams WHERE slug = %s", (clean,)
    ).fetchone()
    if not row:
        return "custom"
    return profile_for_group(_category_group(str(row.get("category") or ""), clean, str(row.get("title") or "")))


def profile_for_group(group: str) -> str:
    return DEFAULT_PROFILE.get(str(group or ""), "custom")


def blueprint_for_slug(conn: Any, slug: str) -> Optional[Dict[str, Any]]:
    """Return the validated exam blueprint merged with its profile summary."""
    clean = str(slug or "").strip().lower()
    if not clean or not exam_blueprints.has_blueprint(clean):
        return None
    try:
        bp = exam_blueprints.load_blueprint(clean)
        prof = exam_profiles.load_profile(bp.get("profile_id") or "")
        merged = exam_blueprints.apply_to_profile(prof, clean)
    except Exception:
        return None
    return {
        "exam_slug": clean,
        "title": bp.get("title") or "",
        "profile_id": merged.get("id") or bp.get("profile_id") or "",
        "paper": merged.get("paper") or {},
        "formats": merged.get("formats") or {},
        "options_count": merged.get("options_count") or 4,
        "question_types": (merged.get("paper") or {}).get("question_types") or [],
        "question_styles": merged.get("question_styles") or [],
        "directives": merged.get("directives") or [],
        "notes": bp.get("notes") or merged.get("notes") or "",
        "source_urls": bp.get("source_urls") or [],
    }


# ── Query generation support ─────────────────────────────────────────────────


def syllabus_queries_for(exam: Dict[str, Any]) -> List[str]:
    alias = (exam.get("aliases") or [exam.get("title") or exam.get("slug") or ""])[0]
    out = [
        '"%s" syllabus pdf English medium' % alias,
        '"%s" exam pattern syllabus English' % alias,
    ]
    for domain in (exam.get("official_domains") or ())[:1]:
        out.append('site:%s "%s" syllabus pdf English' % (domain, alias))
    return out


# ── Inference for discovered exams ───────────────────────────────────────────

_GROUP_KEYWORDS = (
    ("civil", ("psc", "civil service", "prelims", "mains", "ras", "kas", "upsc", "state service")),
    ("ssc", ("ssc", "cgl", "chsl", "mts", "cpo", "stenographer", "gd constable")),
    ("banking", ("ibps", "sbi", "rbi", "nabard", "sebi", "lic", "nicl", "bank", "clerk", "aao", "po")),
    ("railways", ("rrb", "railway", "ntpc", "alp", "group d")),
    ("defence", ("cds", "nda", "afcat", "capf", "army", "navy", "air force", "coast guard",
                 "agniveer", "police", "constable", "si", "territorial army")),
    ("teaching", ("ctet", "tet", "ugc net", "csir net", "net", "teacher", "kvs", "dsssb", "prt", "tgt")),
    ("medical", ("neet", "aiims", "pgimer", "ini cet", "nursing", "medical")),
    ("engineering", ("jee", "bitsat", "viteee", "cet", "kcet", "wbjee", "eamcet", "comedk", "engineering")),
    ("gate", ("gate",)),
    ("management", ("cat", "mat", "xat", "cmat", "nmat", "snap", "management")),
    ("law", ("clat", "ailet", "law")),
    ("design", ("nid", "nift", "uceed", "nata", "design", "architecture")),
    ("professional", ("ca foundation", "cs executive", "cma foundation", "chartered accountant")),
    ("aptitude", ("aptitude", "quantitative aptitude", "reasoning ability", "verbal ability")),
    ("school", ("cbse", "icse", "isc", "board", "class 10", "class 12", "class x", "class xii")),
    ("entrance", ("cuet", "icar", "nchm", "entrance")),
)


def _has_keyword(text: str, keywords: Iterable[str]) -> bool:
    probe = str(text or "").lower()
    for keyword in keywords:
        word = str(keyword or "").strip().lower()
        if not word:
            continue
        if re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", probe):
            return True
    return False


def _category_group(category: str, slug: str, title: str) -> str:
    probe = " ".join([str(category or ""), str(slug or "").replace("-", " "), str(title or "")]).lower()
    mapped = _CATEGORY_GROUP_TO_KEY.get(str(category or ""))
    if mapped:
        return mapped
    for group, words in _GROUP_KEYWORDS:
        if _has_keyword(probe, words):
            return group
    return "entrance"


def infer_group(text: str) -> str:
    for group, words in _GROUP_KEYWORDS:
        if _has_keyword(text, words):
            return group
    return ""


def infer_subjects(group: str) -> Tuple[str, ...]:
    return GENERIC_SUBJECTS.get(group, GENERIC_SUBJECTS["entrance"])


def _slugify(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return text[:70].strip("-")


def _norm_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _known_names(conn: Any) -> set:
    names = set()
    for exam in CURATED_EXAMS:
        names.add(_norm_name(exam["title"]))
        for alias in exam.get("aliases") or ():
            names.add(_norm_name(alias))
        names.add(_norm_name(exam["slug"].replace("-", " ")))
    try:
        for row in conn.execute(
            "SELECT title, aliases FROM catalog.exam_directory WHERE status = 'active'"
        ).fetchall():
            names.add(_norm_name(row["title"]))
            raw = row.get("aliases")
            if isinstance(raw, list):
                for alias in raw:
                    names.add(_norm_name(alias))
    except Exception:
        pass
    return {n for n in names if n}


# Noise phrases that are NOT exam names.
_DISCOVERY_NOISE = frozenset((
    "previous year", "previous years", "question paper", "question papers", "answer key", "answer keys",
    "sample paper", "sample papers", "mock test", "mock tests", "exam pattern", "exam patterns",
    "syllabus", "eligibility", "exam date", "exam dates", "result", "results", "admit card",
    "cut off", "cutoff", "best books", "preparation tips", "important questions", "practice set",
    "practice sets", "free pdf", "pdf download", "download pdf", "solved paper", "solved papers",
    "paper pdf", "question bank", "study material", "online test", "test series", "previous paper",
    "previous papers", "last year", "model paper", "model papers", "guess paper", "exam analysis",
    "expected questions", "exam syllabus", "official website", "apply online", "exam notification",
    "admit cards", "exam result", "answer sheet", "response sheet", "question paper pdf",
    "previous year question", "previous year question paper", "previous year question papers",
    "class 10", "class 12", "class 10th", "class 12th", "cbse class 10", "cbse class 12",
    "sample question paper", "marking scheme", "question paper with solution",
))
_DISCOVERY_KEYWORDS = (
    "exam", "psc", "ssc", "tet", "net", "cet", "neet", "jee", "gate", "cat", "mat", "xat", "cmat",
    "nmat", "snap", "clat", "ailet", "nift", "nid", "uceed", "nata", "rrb", "ibps", "sbi", "rbi",
    "lic", "nabard", "sebi", "cds", "nda", "afcat", "capf", "police", "board", "prelims", "mains",
    "patwari", "lekhpal", "clerk", "constable", "teacher", "assistant", "officer", "group d",
    "alp", "je", "mts", "chsl", "cgl", "cpo", "gd", "po", "so", "aao", "si", "prt", "tgt", "pgt",
    "cuet", "icar", "nchm", "bitsat", "viteee", "kcet", "wbjee", "eamcet", "comedk", "dsssb",
    "kvs", "nvs", "ugc", "csir", "aiims", "pgimer", "ini cet", "agniveer", "coast guard",
)
_DISCOVERY_BLOCK = frozenset((
    "pdf", "download", "question", "paper", "papers", "answer", "key", "syllabus", "result",
    "results", "admit", "card", "cutoff", "cut", "off", "mock", "test", "tests", "online", "free",
    "best", "books", "book", "tips", "preparation", "important", "practice", "set", "sets",
    "study", "material", "sample", "model", "guess", "expected", "analysis", "notification",
    "apply", "website", "official", "date", "dates", "pattern", "scheme", "solution", "solutions",
    "solved", "previous", "year", "years", "last", "class", "th", "st", "nd", "rd", "board",
    "cbse", "icse", "isc", "state", "india", "indian", "all", "new", "latest", "check", "here",
    "direct", "link", "links", "news", "update", "updates", "exam", "exams",
))
_BROAD_SINGLE_ACRONYMS = frozenset((
    "ssc", "ibps", "sbi", "rbi", "rrb", "ctet", "ugc", "csir", "jee", "neet", "cuet", "cat",
    "gate", "cds", "nda", "afcat", "nta", "tet", "net", "cet", "mat", "xat", "nift", "nid",
    "clat", "nata", "uceed", "csir", "kvs", "nvs", "dsssb", "capf", "agniveer", "bitsat",
))
_ACRONYM_RE = re.compile(r"\b([A-Z]{2,9}(?:\s+[A-Z]{1,5}){0,3})\b")
_TITLE_PHRASE_RE = re.compile(
    r"\b((?:[A-Z][a-z]{2,14}\s+){0,3}(?:Exam|Examination|Test|Board|Council|Commission|University|Institute|Service|Services)"
    r"(?:\s+[A-Z][a-z]{2,12}){0,2})\b"
)
_STRONG_ACRONYM_RE = re.compile(r"^(?:UPSC|UPPSC|BPSC|MPPSC|RPSC|MPSC|WBPSC|TNPSC|KPSC|APPSC|TGPSC|GPSC|HPSC|PPSC|UKPSC|OPSC|JPSC|APSC|HPPSC|CGPSC|JKPSC|SSC|IBPS|SBI|RBI|NABARD|SEBI|LIC|NICL|RRB|NTA|CTET|UGC|CSIR|KVS|NVS|DSSSB|JEE|NEET|CUET|GATE|CAT|MAT|XAT|CMAT|NMAT|SNAP|CLAT|AILET|NID|NIFT|UCEED|NATA|ICAR|CDS|NDA|AFCAT|CAPF|MHT|KCET|WBJEE|TS|AP|COMEDK|BITSAT|VITEEE|AIIMS|PGIMER|INI|UPTET|REET|MPTET|HTET|BTET|UPTU|NCHM|UPSSSC|HSSC|OSSSC|PSSSB|DSSSB|ESIC|CGVYAPAM|MPESB|RSMSSB|BSSC|UKSSSC)\b")
_CANDIDATE_TRIM_WORDS = frozenset((
    "pdf", "download", "downloads", "free", "best", "top", "previous", "year", "years", "last",
    "question", "questions", "paper", "papers", "answer", "answers", "key", "keys", "sample",
    "model", "mock", "test", "tests", "syllabus", "result", "results", "admit", "card", "cards",
    "cut", "off", "official", "website", "english", "medium", "hindi", "class", "book", "books",
    "tips", "preparation", "guide", "notification", "update", "updates", "news", "online",
    "solved", "solution", "solutions", "practice", "set", "sets", "expected", "important",
    "study", "material", "exam", "exams", "recruitment", "vacancy", "notice", "pattern",
    "scheme", "analysis", "link", "links", "direct", "check", "here", "india", "indian",
))


def _clean_candidate_name(raw: str) -> str:
    words = [w for w in re.split(r"\s+", str(raw or "").strip()) if w]
    while words and words[0].lower().strip(".,:-") in _CANDIDATE_TRIM_WORDS:
        words.pop(0)
    while words and words[-1].lower().strip(".,:-") in _CANDIDATE_TRIM_WORDS:
        words.pop()
    return " ".join(words).strip(" -:,.")


def extract_exam_candidates(results: Sequence[Dict[str, Any]], *, limit: int = 8) -> List[Dict[str, Any]]:
    """Find plausible English-medium Indian exam names in search results."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for result in results or []:
        if not isinstance(result, dict):
            continue
        title = str(result.get("title") or "")
        snippet = str(result.get("snippet") or "")
        url = str(result.get("url") or "")
        text = " ".join([title, snippet])
        candidates: List[str] = []
        for m in _STRONG_ACRONYM_RE.finditer(text):
            token = m.group(0).strip()
            if token in ("UPSC", "NTA", "CBSE", "ICSE", "NID", "NIFT", "TS", "AP"):
                continue
            if token.lower() in _BROAD_SINGLE_ACRONYMS:
                continue
            candidates.append(token)
        for m in _ACRONYM_RE.finditer(text):
            phrase = re.sub(r"\s+", " ", m.group(1)).strip()
            low = phrase.lower()
            if low in _DISCOVERY_NOISE:
                continue
            words = low.split()
            if len(words) == 1 and low not in ("ssc", "rrb", "ibps", "sbi", "rbi", "neet", "jee", "gate", "clat", "ctet"):
                if not any(k in low for k in ("psc", "tet", "net", "cet", "board")):
                    continue
            if low in _BROAD_SINGLE_ACRONYMS:
                continue
            if any(w in _DISCOVERY_BLOCK for w in words[1:]) and len(words) == 1:
                continue
            if low in _DISCOVERY_BLOCK:
                continue
            if not _has_keyword(low, _DISCOVERY_KEYWORDS):
                continue
            if len(words) == 1 and low in _BROAD_SINGLE_ACRONYMS:
                continue
            if len(words) > 4:
                continue
            candidates.append(phrase)
        for m in _TITLE_PHRASE_RE.finditer(title):
            phrase = re.sub(r"\s+", " ", m.group(1)).strip()
            low = phrase.lower()
            if low in _DISCOVERY_NOISE or any(w in _DISCOVERY_NOISE for w in (low,)):
                continue
            if infer_group(phrase):
                candidates.append(phrase)
        for raw_name in candidates:
            name = _clean_candidate_name(re.sub(r"\s+", " ", str(raw_name or "").strip()))
            if len(name) < 3 or len(name) > 55:
                continue
            low = name.lower()
            if low in _DISCOVERY_NOISE or low in seen or low in _DISCOVERY_BLOCK:
                continue
            words = re.findall(r"[a-z0-9]+", low)
            if not words or all(w in _DISCOVERY_BLOCK for w in words):
                continue
            if len(words) == 1 and len(words[0]) < 3:
                continue
            group = infer_group(name + " " + title)
            if not group:
                continue
            if group == "entrance" and not any(k in low for k in ("exam", "test", "cet", "cuet", "entrance")):
                continue
            seen.add(low)
            out.append({
                "name": name,
                "slug": _slugify(name),
                "group": group,
                "category": DEFAULT_CATEGORY.get(group, "Entrance"),
                "profile_id": DEFAULT_PROFILE.get(group, "custom"),
                "subjects": list(infer_subjects(group)),
                "source_title": title[:200],
                "source_url": url[:500],
                "snippet": snippet[:300],
            })
            if len(out) >= limit:
                return out
    return out


def discover_from_results(conn: Any, results: Sequence[Dict[str, Any]],
                          *, min_seen: Optional[int] = None,
                          max_promote: Optional[int] = None) -> Dict[str, Any]:
    """Record candidate exams from search results and promote repeat sightings."""
    threshold = int(min_seen if min_seen is not None else _env_int("ZIVO_EXAM_DISCOVERY_MIN_SEEN", 2, 1, 10))
    promote_cap = int(max_promote if max_promote is not None else _env_int("ZIVO_EXAM_DISCOVERY_MAX_PROMOTE", 4, 0, 20))
    known = _known_names(conn)
    found = extract_exam_candidates(results, limit=12)
    out: Dict[str, Any] = {"candidates": 0, "promoted": [], "seen": []}
    subject_ids = {str(r["slug"]): int(r["id"]) for r in conn.execute(
        "SELECT id, slug FROM catalog.subjects").fetchall()}
    for cand in found:
        norm = _norm_name(cand["name"])
        if not norm or norm in known:
            continue
        existing = conn.execute(
            "SELECT * FROM catalog.exam_directory WHERE slug = %s OR lower(title) = lower(%s) LIMIT 1",
            (cand["slug"], cand["name"]),
        ).fetchone()
        if existing is not None:
            if str(existing.get("source")) == "curated" or str(existing.get("status")) == "active":
                continue
            seen_count = int(existing.get("seen_count") or 1) + 1
            evidence = existing.get("evidence") if isinstance(existing.get("evidence"), dict) else {}
            titles = list(evidence.get("titles") or [])[:8]
            if cand.get("source_title") and cand["source_title"] not in titles:
                titles.append(cand["source_title"])
            evidence["titles"] = titles
            evidence["last_url"] = cand.get("source_url") or ""
            status = "active" if (seen_count >= threshold and len(out["promoted"]) < promote_cap) else "candidate"
            confidence = min(95, 50 + 15 * seen_count)
            conn.execute(
                "UPDATE catalog.exam_directory SET seen_count = %s, status = %s, confidence = %s, "
                "evidence = %s, updated_at = now() WHERE id = %s",
                (seen_count, status, confidence, _jsonb(evidence), int(existing["id"])),
            )
            out["seen"].append(cand["slug"])
            if status == "active":
                _activate_discovered_exam(conn, {**row_to_exam(existing), "status": "active"}, subject_ids)
                out["promoted"].append(cand["slug"])
                known.add(norm)
            continue
        evidence = {"titles": [cand["source_title"]] if cand.get("source_title") else [],
                    "last_url": cand.get("source_url") or ""}
        status = "active" if (threshold <= 1 and len(out["promoted"]) < promote_cap) else "candidate"
        conn.execute(
            "INSERT INTO catalog.exam_directory (slug, title, category, kind, description, aliases, "
            "subjects, official_domains, profile_id, language, source, status, seen_count, confidence, evidence) "
            "VALUES (%s, %s, %s, 'exam', %s, %s, %s, '[]'::jsonb, %s, 'en', 'discovered', %s, 1, %s, %s) "
            "ON CONFLICT (slug) DO NOTHING",
            (
                cand["slug"], cand["name"], cand["category"],
                "%s practice, previous year papers and exam-style MCQs." % cand["name"],
                _jsonb([cand["name"]]), _jsonb(list(cand["subjects"])), cand["profile_id"],
                status, 55 if status == "active" else 40, _jsonb(evidence),
            ),
        )
        out["candidates"] += 1
        if status == "active" and len(out["promoted"]) < promote_cap:
            _promote_discovered(conn, cand, subject_ids, status="active")
            out["promoted"].append(cand["slug"])
            known.add(norm)
        else:
            out["seen"].append(cand["slug"])
            # A brand-new candidate counts its first sighting; promote on later cycles.
            if threshold <= 1 and len(out["promoted"]) >= promote_cap:
                conn.execute(
                    "UPDATE catalog.exam_directory SET status = 'candidate' WHERE slug = %s",
                    (cand["slug"],),
                )
    return out


def _promote_discovered(conn: Any, cand: Dict[str, Any], subject_ids: Dict[str, int], *, status: str) -> None:
    row = conn.execute("SELECT * FROM catalog.exam_directory WHERE slug = %s", (cand["slug"],)).fetchone()
    if not row:
        return
    exam = row_to_exam(row)
    _activate_discovered_exam(conn, {**exam, "status": status}, subject_ids)


def _activate_discovered_exam(conn: Any, exam: Dict[str, Any], subject_ids: Dict[str, int]) -> None:
    slug = exam["slug"]
    max_ord = int(conn.execute(
        "SELECT COALESCE(MAX(ord), 0) AS m FROM catalog.exams"
    ).fetchone()["m"] or 0)
    erow = conn.execute(
        "INSERT INTO catalog.exams (slug, title, category, kind, description, ord) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, category = EXCLUDED.category, "
        "description = EXCLUDED.description RETURNING id",
        (slug, exam["title"], exam["category"], exam.get("kind") or "exam",
         exam.get("description") or "", max_ord + 1),
    ).fetchone()
    exam_id = int(erow["id"])
    conn.execute("DELETE FROM catalog.exam_subjects WHERE exam_id = %s", (exam_id,))
    for i, sub_slug in enumerate(exam.get("subjects") or ()):
        sid = subject_ids.get(str(sub_slug))
        if sid:
            conn.execute(
                "INSERT INTO catalog.exam_subjects (exam_id, subject_id, weight, ord) "
                "VALUES (%s, %s, 1, %s) ON CONFLICT (exam_id, subject_id) DO NOTHING",
                (exam_id, sid, i),
            )


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def profile_map(conn: Any = None) -> Dict[str, str]:
    """Exam slug -> MCQ profile id for every directory exam."""
    out = {slug: str(exam.get("profile_id") or "custom") for slug, exam in CURATED_BY_SLUG.items()}
    if conn is not None:
        try:
            for row in conn.execute(
                "SELECT slug, profile_id FROM catalog.exam_directory WHERE status = 'active'"
            ).fetchall():
                if row.get("profile_id"):
                    out[str(row["slug"])] = str(row["profile_id"])
        except Exception:
            pass
    return out
