# MCQ question paper research and authoring prompt

Research date: 2026-12-31.

This note records the official question papers and exam documents used to study Indian exam MCQ style, the patterns that matter for authoring, and the prompt and blueprint changes made in `mcq_studio.py`, `mcq_formats.py` and `exam_profiles/catalog.json`.

Downloaded PDFs and OCR text were kept outside the repository in `/tmp/mcq_papers` because they are third-party copyrighted papers and some are 30 MB scans. The source URLs below are the authoritative references.

## Official sources studied

### UPSC Civil Services and defence

| Paper | Official source | Structure observed |
|---|---|---|
| UPSC CSE Prelims 2026 GS Paper I | https://www.upsc.gov.in/uploads/2026/07/QP_CSP_2026_GENERAL_STUDIES_PAPER-I_25052026.pdf | 100 questions, 200 marks, 2 hours, 4 options (a) to (d), one-third negative marking |
| UPSC CSE Prelims 2026 CSAT Paper II | https://www.upsc.gov.in/uploads/2026/07/QP_CSP_2026_GENERAL_STUDIES_PAPER-II_25052026.pdf | 80 questions, 200 marks, 2 hours, 4 options, one-third negative marking |
| UPSC CSE Prelims 2025 GS Paper I | https://www.upsc.gov.in/uploads/2026/07/QP-CSP-25-GENERAL-STUDIES-PAPER-I-26052025.pdf | 100 questions, 200 marks, 2 hours, 4 options, one-third negative marking |
| UPSC CSE Prelims 2025 CSAT Paper II | https://www.upsc.gov.in/uploads/2026/07/QP-CSP-25-GENERAL-STUDIES-PAPER-II-26052025-1.pdf | 80 questions, 200 marks, 2 hours, 4 options, one-third negative marking |
| UPSC CDS I 2026 General Knowledge | https://www.upsc.gov.in/uploads/2026/07/QP-CDS-I-26-GENERAL-KNOWLEDGE-130426.pdf | 120 questions, 100 marks, 2 hours, 4 options, one-third negative marking |
| UPSC CDS I 2026 Elementary Mathematics | https://www.upsc.gov.in/uploads/2026/07/QP-CDS-I-26-ELEMENTARY-MATHEMATICS-130426.pdf | 100 questions, 100 marks, 2 hours, 4 options, one-third negative marking |
| UPSC NDA and NA I 2026 General Ability Test | https://www.upsc.gov.in/uploads/2026/07/QP-NDA-NA-I-26-GENERAL-ABILITY-TEST-130426.pdf | 150 questions, 600 marks, 2 hours 30 minutes, 4 options, one-third negative marking |

The UPSC PDFs are scanned bilingual booklets. English pages were OCRed with Tesseract and inspected alongside page images. Phrase counts below are counts in the OCRed English text and are used as directional evidence, not as a clean parsed question count.

| UPSC paper | "Consider the following" | "Which of the following statements" / "which of the statements given above" | Match List / Match the following | "How many of the above" | Code-based answer cue | NOT / except |
|---|---:|---:|---:|---:|---:|---:|
| CSE Prelims 2026 GS I | 23 | 36 | 4 | 2 | 55 | 5 |
| CSE Prelims 2025 GS I | 69 | 29 | 0 | 18 | 8 | 4 |
| CSE Prelims 2026 CSAT II | 2 | 11 | 3 | 0 | 28 | 4 |
| CSE Prelims 2025 CSAT II | 2 | 6 | 0 | 0 | 3 | 5 |
| CDS I 2026 General Knowledge | 26 | 35 | 6 | 1 | 21 | 5 |
| CDS I 2026 Elementary Mathematics | 2 | 5 | 0 | 0 | 13 | 3 |
| NDA and NA I 2026 General Ability Test | 32 | 18 | 1 | 8 | 11 | 5 |

Key UPSC findings:

- GS Paper I is dominated by statement sets and code-combination options. The mix changes sharply by year: 2026 GS I is close to a 50:50 split between direct items and statement or match items, while 2025 GS I is overwhelmingly statement-based. The prompt and profile must support both rather than coding one year's ratio.
- Statement stems often use numbered or Roman statements followed by "Which of the statements given above is/are correct?", "How many of the above ...", or "Select the answer using the code given below". Options are standard combinations such as "1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2" or code pairs such as "1 and 3 only".
- Match-list items use List-I and List-II with four pairs and four code combinations. Distractors swap one or two pairs or omit one pair.
- CSAT is a different paper: comprehension, logical reasoning, data interpretation and basic numeracy with four options and one-third negative marking. Statement sets are rare.
- CDS GK and NDA GAT mix direct factual items, statement sets, match lists, order questions and a small number of NOT or exception items. They are short, single-concept items rather than long reading passages.
- UPSC calculations must state every quantity and unit and use calculation-slip traps. Outside facts and unsupported dates are never allowed.

### School boards: CBSE 2025-26 sample papers

Official CBSE Academic sample question papers downloaded:

- Class X Science: https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Science-SQP.pdf
- Class X Mathematics Standard: https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/MathsStandard-SQP.pdf
- Class X Social Science: https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/SocialScience-SQP.pdf
- Class X English Language and Literature: https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/EnglishL-SQP.pdf
- Class XII Physics: https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/Physics-SQP.pdf
- Class XII Accountancy: https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/Accountancy-SQP.pdf
- Class XII Business Studies: https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/BusinessStudies-SQP.pdf
- Class XII History: https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/History-SQP.pdf

CBSE 2026 actual board question papers were also downloaded from the official CBSE previous year question paper page at https://www.cbse.gov.in/CBSENEW/question-paper.html:

- Class X Science 31/2/1: https://www.cbse.gov.in/CBSENEW/question-paper/2026/X/Science.zip
  - 39 questions, 3 hours, 80 marks, 15 minutes reading time. The paper includes assertion-reason items, match items and "Read the following" case prompts, confirming the sample paper formats in a live board paper.
- Class X Social Science 32/1/3: https://www.cbse.gov.in/CBSENEW/question-paper/2026/X/Social_Science.zip
  - The PDF is image based; the official sample paper text and the downloaded paper archive were checked for paper structure.
- Class XII Physics 55/1/1: https://www.cbse.gov.in/CBSENEW/question-paper/2026/XII/Physics.zip
  - 33 questions, 3 hours, 70 marks. Assertion-reason items and a case study appear in the paper.
- Class XII History 61/1/1: https://www.cbse.gov.in/CBSENEW/question-paper/2026/XII/History.zip
  - 34 questions, 3 hours, 80 marks. The paper includes assertion-reason, match-the-list, source-based and MCQ sections.

CBSE patterns observed:

- All objective items use four options (A to D), typically 1 mark each, with no negative marking.
- Assertion-reason is a standard board format. Examples: Class X Science Q8, Q9, Q24 and Q32; Class X Mathematics Q19 and Q20; Class XII Physics Q13 to Q16; Class XII Business Studies Q3; Class XII History Q10. The canonical four options are:
  - Both A and R are true and R is the correct explanation of A.
  - Both A and R are true but R is not the correct explanation of A.
  - A is true but R is false.
  - A is false but R is true.
- Match-list items appear in Social Science Q1, Business Studies Q13 and History Q4 and Q19. They use Column I and Column II or List I and List II with four pairs and combination options.
- Case, source and passage sets are common: Class X Mathematics Section E Q36 to Q38, Class XII Physics Section D case studies, Social Science case-based questions and map questions, History source-based questions Q31 to Q33, and English reading passages with sub-questions. Each item still has a clear single-best answer.
- Stems are often competency-based mini scenarios: a transaction, a laboratory setup, a historical source or a real-life situation, followed by a crisp application question.
- Board papers print internal choice OR questions. Our generator emits independent atomic items, so internal choice is deliberately not copied into one item.
- Options are parallel in grammar and length; explanations are not printed in board papers, so our explanations must teach the underlying source rule and distractor errors without referring to printed option letters.

### State PSC and teaching exams

- UPPSC Prelims 2025 General Studies official booklets (TUKU-13 and TUKU-14):
  - https://uppsc.up.nic.in/Upload_QuestionPaper/s91frfkh5dOIY8xmJJgOYLwuQ4nMc7_prvpr.pdf
  - https://uppsc.up.nic.in/Upload_QuestionPaper/TQhfwGmebbABGkx1h86OzmmsubuI5l_prvpr.pdf
  - Each booklet contains 120 questions, four options (a) to (d), bilingual English and Hindi, and one-third negative marking. English blocks show statement sets, match lists, assertion-reason pairs, chronological or sequence items and direct factual questions. State-specific facts must come from the source only.
- CTET December 2024 Paper I official booklet (Paper 1 Set H, English and Hindi):
  - https://drive.google.com/file/d/17kvon5hwlXZiJyOaOHaFUO3zY_Gg6kn5/view
  - Linked from https://ctet.nic.in/question-paper-dec-2024
  - 150 compulsory questions, 2 hours 30 minutes, 1 mark each, no negative marking. Parts: Child Development and Pedagogy 1 to 30, Mathematics 31 to 60, Environmental Studies 61 to 90, Language I 91 to 120, Language II 121 to 150. Four options numbered (1) to (4).
  - Question style is strongly applied and classroom-based: "A teacher ...", observation and assessment tools, inclusive education, child development principles, and statement or assertion-reason sets. Assertion (A) and Reason (R) appears in multiple variants and the option order can differ from UPSC, so the CTET profile standardizes one clear option order.
  - No negative marking. Pedagogy items test application of concepts to teacher practice, not recall of scheme names.

### Banking, SSC, railways and entrance exams

- IBPS PO/MT XVI Prelims 2026 Information Handout with official sample questions:
  - https://www.ibps.in/wp-content/uploads/IBPS-POMT-XVI-IH-Eng-2026.pdf
  - 100 questions, 100 marks, 60 minutes, three separately timed sections: English Language 30 questions, Quantitative Aptitude 35 questions, Reasoning Ability 35 questions. Five options numbered (1) to (5) for every item. One-fourth or 0.25 negative marking.
  - Sample items cover fill in the blank, sentence error, synonym, antonym, odd one out, analogy, coding-decoding, series, seating or puzzle logic, simplification, number series, data interpretation table and general awareness.
- IBPS PO/MT XVI Main 2026 Information Handout:
  - https://www.ibps.in/wp-content/uploads/IBPS-MAIN-PO-MT-XV-IH-Eng-2026.pdf
  - 170 objective questions for 200 marks plus a descriptive paper; 5 options in objective sections; 0.25 negative marking; Data Analysis and Interpretation includes table or chart sets.
- IBPS Customer Service Associate XVI (Clerk) Prelims 2026 Information Handout:
  - https://www.ibps.in/wp-content/uploads/CRP-CSA-PRE-XVI-IH-Eng-2026.pdf
  - 100 questions, 100 marks, 60 minutes: English 30, Numerical Ability 35, Reasoning Ability 35. Five options and 0.25 negative marking.
- SSC CGL 2024 scheme and syllabus:
  - https://ssc.gov.in/api/attachment/uploads/masterData/Syllabus/CGL-syllabus-169635-.pdf
  - Tier I: 100 questions, 4 sections of 25 questions and 50 marks each, 1 hour, objective multiple choice, 0.50 negative marking. Sections: General Intelligence and Reasoning, General Awareness, Quantitative Aptitude, English Comprehension. Tier II has Mathematical Abilities, Reasoning, English and General Awareness modules plus computer knowledge and typing tests.
- SSC CHSL scheme of examination:
  - https://ssc.gov.in/api/attachment/uploads/masterData/Static/CHSL.pdf
  - Tier I: 100 questions in four parts of 25 questions and 50 marks each, 60 minutes, objective MCQs, 0.50 negative marking.
  - Individual SSC question papers are candidate-login gated; the official scheme and syllabus were used for structure and section rules.
- RRB NTPC official syllabus compilation:
  - https://rrb.indianrailways.gov.in/patna/image/1784273269968syllabus_final.pdf/knowledgecenter
  - Covers Mathematics, General Intelligence and Reasoning, and General Awareness for NTPC undergraduate and graduate posts. General Awareness includes current events, games and sports, art and culture, Indian literature, monuments, general science and life science up to Class 10 level, history, geography, economics and Indian polity.
  - RRB candidate question papers are login gated; the official syllabus and CEN scheme were used for structure and section rules.
- NTA JEE Main 2025 official paper metadata (3 April 2025 Shift 2):
  - https://nta.ac.in/Download/ExamPaper/Paper_20250715182051.pdf
  - Duration 180 minutes, total 300 marks, question types MCQ and SA (numeric), correct marks 4, wrong marks 1 for MCQs.
- NTA CUET UG 2025 History official paper metadata (28 June 2025 Shift 1):
  - https://nta.ac.in/Download/ExamPaper/Paper_20250919163543.pdf
  - Four-option MCQ sections with comprehension sets. The file contains both domain and general paper metadata; exact marks vary by section.

## What real papers do differently from a generic MCQ prompt

1. Format is a first-class part of the question. The same fact may appear as a direct single-best item, a numbered statement set, a two-list match, an assertion-reason pair, a chronological sequence, a case or passage item or a numerical/data item. A generic "write MCQs" prompt defaults to direct recall and misses most exam patterns.
2. Statement sets require each statement to be independently true or false from the source. A partly true statement is a bad item, not a hard item.
3. Stems are longer than 400 characters when statements, lists, scenarios or short passages are included. The old 400 character clip silently damaged such items. Stems now allow 700 to 1200 characters depending on format, in line with the 1200 character database prompt limit.
4. Asset rules differ by format. Statement, match and sequence options must keep their authored order and use standard combination wording. Single-best, case, numerical and data options are randomly shuffled at generation and display time.
5. Distractors follow predictable exam traps: near-miss dates, names, articles, institutions, units, signs, percentage versus percentage point, swapped list pairs, missing one statement, and partially valid causal claims.
6. Explanation is a learner feature, not part of the source paper. Because options can be reordered by selection or the session engine, explanations must not say "Option A" or "option 1". They should name the option text or key term and explain why the correct answer is right and why each tempting distractor fails.
7. Exam rules differ: UPSC uses one-third negative marking, SSC uses 0.50, banking uses 0.25 and five options, while CBSE and CTET have no negative marking. Profiles and directives carry these differences.

## Changes made

### Authoring system prompt and task prompt (`mcq_studio.py`)

- Rewrote `MCQ_STUDIO_SYSTEM` as an Indian exam paper setter for competitive exams, government recruitment tests and school boards. It now covers source grounding, exact quotas, format-specific stems, statement-set rules, distractor quality, concept spread, explanation rules and ASCII-only output.
- Added `FORMAT_GUIDANCE` notes for `single_best`, `assertion_reason`, `statement_based`, `match_list`, `sequence_order`, `exception_negative`, `case_passage`, `numerical_calculation` and `data_interpretation`. The task prompt prints only the notes for formats targeted in that batch.
- Added explicit `EXACT FORMAT QUOTA`, `EXACT COGNITIVE QUOTA` and `EXACT DIFFICULTY QUOTA` lines, positive-only target objects, an exam authenticity line, a coverage line and format notes.
- Added rejection for explanations that mention an option letter or zero-based option number, and rejection for negative stems unless the item format is `exception_negative`.
- Fixed blueprint rotation: salt now rotates only the tie-break order of format keys while preserving each format's share. Before, rotating the share values could make a minor format dominate a small batch, for example turning a 16 percent assertion-reason share into 3 of 5 items.

### Format registry (`mcq_formats.py`)

- Enabled real paper formats that share the single-best answer shape: `statement_based`, `match_list`, `sequence_order`, `exception_negative`, `case_passage`, `numerical_calculation` and `data_interpretation`.
- The original research pass kept `multi_select` and `numerical_entry` disabled while the old single-index schema was still in use. Both are now enabled with canonical JSONB answers (option-index arrays for MSQ and value/tolerance objects for NAT/TITA/NCQ) across Studio, Prep, verification, repair and public explainers.
- Set fixed option order for statement, match and sequence formats; shuffleable formats use system-random option order.
- Raised stem limits from 400 to 700-1200 characters by format and explanation limit from 900 to 1500 characters so valid exam-style stems and explanations are not silently truncated.

### Exam profiles (`exam_profiles/catalog.json`)

- Updated UPSC CSE Prelims GS I: statement-based 55 percent, direct single-best 30 percent, match-list 10 percent, sequence 5 percent; directives emphasize statement sets, code combinations, near-miss distractors and one-third negative marking.
- Updated UPSC CSAT: direct 45 percent, case passage 25 percent, numerical calculation 20 percent, data interpretation 10 percent.
- Updated State PSC: direct 42 percent, statement 26 percent, assertion-reason 12 percent, match 12 percent, sequence 8 percent.
- Updated SSC CGL and CHSL: direct 75 percent, numerical 12 percent, sequence 8 percent, statement 5 percent, with official section and 0.50 negative marking directives.
- Updated Banking PO and Clerk: five options, direct, case passage, data interpretation and numerical calculation; 0.25 negative marking and sectional timing directives.
- Updated RRB NTPC: direct, numerical, statement, match and sequence with one-third negative marking and three-section directives.
- Updated School Board Class 9-10 and 11-12: direct, assertion-reason, case passage, match-list and statement-based mixes based on CBSE 2025-26 sample papers; no negative marking and no internal choice OR in atomic items.
- Updated NEET UG to direct single-best plus numerical calculation; JEE Main and Advanced to use the supported objective formats; updated CUET, CAT, GATE, professional certification, school 6-8 and custom profiles. A later pass enabled canonical multi-select and numeric-entry storage and updated JEE Main, JEE Advanced, WBJEE, GATE, UCEED, NATA and CAT to author those formats directly instead of emulating them.
- Added `defence-cds-nda` and `teaching-ctet-tet` profiles so the profile catalog covers the defence and teaching exam cards already present in the product.

### Tests

- Updated `test_mcq_studio.py` for 20 profiles, newly enabled formats, long statement stems, assertion-reason validation, fixed order for statement/match/sequence formats, blueprint share preservation under salt, exception-negative handling and rejection of option-label explanations.
- The text policy still passes over every tracked file.

## Live agent tests

The live Pi MCQ writer was run after the prompt and profile changes. Each run used a fresh source chunk, the real `tutor_harness.run_mcq_chunk` call, server-side `parse_chunk_reply` validation and `select_items` selection.

| Case | Profile | Target | Elapsed | Raw items | Accepted and selected | Format result |
|---|---|---:|---:|---:|---:|---|
| Indian Constitution notes | `upsc-cse-prelims` | 6 | 61.1 s | 6 | 6 | 2 single_best, 3 statement_based, 1 match_list; exact quota met |
| Life processes notes | `school-9-10` | 6 | 30.9 s | 6 | 6 | 4 single_best, 1 assertion_reason, 1 case_passage; exact quota met |
| Child development notes | `teaching-ctet-tet` | 5 | 24.7 s | 5 | 5 | 3 single_best, 1 assertion_reason, 1 case_passage; exact quota met |
| Life processes notes | `banking-po-prelims` | 4 | 42.7 s | 4 | 4 | 2 single_best, 1 case_passage, 1 data_interpretation; five options on every item; exact quota met |

Observed quality:

- All accepted items had grounded source quotes, one unambiguous answer, parallel options and explanations that named the right idea and the tempting distractor errors.
- UPSC items used real formats: a policy scenario, two statement sets with code combinations, a match-list item, a direct Article question and a DPSP statement set.
- CBSE items used a fair guard-cell cause-and-effect item, an assertion-reason item where the reason was true but not explanatory and a case item on lactic acid cramps.
- CTET items used a classroom observation scenario, an assertion-reason scaffolding item and a direct pedagogy question. The first live run exposed two real defects: option-index wording such as "option 1" in explanations and a rotated blueprint that gave 3 of 5 items to assertion-reason. Both were fixed and the second CTET run met the 3 single_best, 1 assertion_reason and 1 case_passage quota with content-based explanations.
- Banking items used exactly five options and included a limiting-reagent data interpretation item with calculation-slip distractors.

## Verification commands

```bash
.venv/bin/python qa_text_policy.py
.venv/bin/python -m unittest test_mcq_studio test_text_policy -q
```

The live agent test script is kept in `/tmp/mcq_live_test.py` during development because it uses the local Pi provider and is not a deterministic unit test.
