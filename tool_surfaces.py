#!/usr/bin/env python3
"""Standalone product surfaces for Zivo's tool family.

Every product gets one canonical address ``/<slug>/``:

* Signed-out visitors with hosted auth enabled see a public landing page with
  SEO metadata, JSON-LD and FAQ.
* Signed-in learners and guests get the standalone app shell. ``?preview=landing``
  forces the landing for previews, mirroring /notes/ and /mcq/.
* ``/tools/`` is the public product directory listing every standalone product.

Apps that already have a self-contained browser module (diagrams, numbers,
code-sense, whiteboard) mount that module in the standalone shell. Workspace
pages whose UI lives in web/index.html (writing, speaking, review, practice,
vocabulary, plan, library, sources) run inside the standalone shell through the
workspace embed mode, keeping full feature parity without duplicating code.
Audio lessons, the SQL playground and the sharing center use the shared
standalone app script.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web" / "tools"
ASSET_DIR = WEB_DIR / "assets"

# Public assets served under /tools/assets/. Keys are URL paths.
TOOL_ASSETS: Dict[str, Tuple[str, str]] = {
    "/tools/assets/tool-landing.css": ("tool-landing.css", "text/css; charset=utf-8"),
    "/tools/assets/tool-app.css": ("tool-app.css", "text/css; charset=utf-8"),
    "/tools/assets/tool-apps.css": ("tool-apps.css", "text/css; charset=utf-8"),
    "/tools/assets/tool-surface.js": ("tool-surface.js", "application/javascript; charset=utf-8"),
    "/tools/assets/tool-apps.js": ("tool-apps.js", "application/javascript; charset=utf-8"),
    "/tools/assets/tool-embed.css": ("tool-embed.css", "text/css; charset=utf-8"),
}

EXISTING_PRODUCTS: List[Dict[str, str]] = [
    {
        "slug": "notes", "name": "Zivo Notes", "label": "NOTES", "href": "/notes/",
        "icon": "/site/assets/tools/notes.svg",
        "desc": "Turn any lecture, PDF or text into editable handwritten notes, revision sheets, flashcards and quizzes, then download a PDF or PNG.",
        "group": "Study",
    },
    {
        "slug": "mcq", "name": "Zivo MCQ", "label": "MCQ", "href": "/mcq/",
        "icon": "/site/assets/tools/practice.webp",
        "desc": "Focused exam practice with one question at a time, instant answer notes, current affairs, previous-year papers and the public explainer library.",
        "group": "Practice",
    },
    {
        "slug": "audiobooks", "name": "Zivo Audiobooks", "label": "AUDIOBOOKS", "href": "/audiobooks/",
        "icon": "/site/assets/tools/audiobooks.svg",
        "desc": "Turn a document or pasted text into a chapterized narrated audiobook with Study edition, AI clean-up and M4B or ZIP downloads.",
        "group": "Listen",
    },
    {
        "slug": "file-share", "name": "Zivo File share", "label": "FILE SHARE", "href": "/file-share/",
        "icon": "/site/assets/tools/fileshare.svg",
        "desc": "Anonymous temporary file sharing: any file type up to 1 GB total, one link that expires and deletes itself after 2 hours.",
        "group": "Tools",
    },
]

PRODUCTS: Dict[str, Dict[str, Any]] = {
    "diagrams": {
        "slug": "diagrams", "name": "Zivo Diagrams", "label": "DIAGRAMS", "group": "Create",
        "icon": "/site/assets/tools/diagrams.webp",
        "title": "Zivo Diagrams | Clear diagrams and cartoon explainers",
        "description": "Turn an idea, a note or a source into a clear interactive diagram or a friendly cartoon explainer. Ten diagram types, presets, refine and export. Free to start.",
        "eyebrow": "Zivo Diagrams · visual studio",
        "headline": "Turn any idea into <em>a clear visual.</em>",
        "lede": "Describe a system, process or concept and Zivo draws an interactive diagram. Pick from ten diagram types and nine visual presets, refine it in words, or turn it into a friendly cartoon explainer.",
        "note": "Free to start · Notes and sources welcome · Export HTML or JSON",
        "points": [
            ("10 types", "Architecture, workflow, sequence, ERD, timeline and more"),
            ("9 presets", "Classic, signal flow, blueprint, editorial, cartoon and more"),
            ("Refine in words", "Ask for one change and Zivo redraws the diagram"),
        ],
        "features": [
            {"title": "Ten diagram types", "body": "Pick the shape that matches the idea: architecture, workflow, sequence, dataflow, lifecycle, ERD, tree, class, timeline or waterfall.",
             "items": ["Descriptive labels and clean arrows", "Structured specs you can inspect", "Scrollable interactive viewer"]},
            {"title": "Nine visual presets", "body": "Set the look before or after you generate: Classic, Signal flow, Blueprint, Editorial, Sketch, Pastel, Playbook, Notebook and cartoon explainers.",
             "items": ["Light and Dark friendly", "Cartoon mode for friendly explainers", "Refine without starting over"]},
            {"title": "From notes or sources", "body": "Start from a prompt, a saved Notes sheet or a document on your Sources shelf. Zivo reads the material and picks out the key pieces to draw.",
             "items": ["Prompt or source tab", "Open the full-size view", "Download HTML or JSON, or save SVG"]},
        ],
        "steps": [
            ("Describe it", "Write what the diagram should show, or choose a saved note or source document."),
            ("Pick a type and preset", "Choose the diagram structure and the visual style that fits the idea."),
            ("Generate and refine", "Zivo builds the diagram; ask for one focused change until it reads clearly."),
            ("Use it", "Open the full view, download HTML or JSON, or save the diagram to your study library."),
        ],
        "faq": [
            ("What diagram types can I make?", "Zivo Diagrams supports architecture, workflow, sequence, dataflow, lifecycle, ERD, tree, class, timeline and waterfall diagrams, each with nine visual presets including a cartoon explainer style."),
            ("Can I start from my notes or a document?", "Yes. Choose a note from Notes studio or a document on your Sources shelf, or describe the diagram in your own words, and Zivo uses that material as the source."),
            ("Can I change a diagram after it is drawn?", "Yes. Ask for a focused refinement, such as renaming a component or changing the layout, and Zivo redraws it while keeping the rest of the diagram."),
            ("Can I export or save a diagram?", "Yes. Open the full view, download it as HTML or JSON, or save it to your study library so you can revisit it later."),
        ],
        "cta": "Open Diagrams", "app_kind": "module", "page_attr": "diagrams",
        "styles": ["/diagrams.css"], "scripts": ["/diagrams.js"], "app_label": "Zivo Diagrams",
    },
    "numbers": {
        "slug": "numbers", "name": "Zivo Number memory", "label": "NUMBER MEMORY", "group": "Study",
        "icon": "/site/assets/tools/numbers.webp",
        "title": "Zivo Number memory | Turn numbers into memorable stories",
        "description": "A 00-99 peg system that turns any number into a vivid story. Encode and decode numbers, edit pegs, drill, export and seed spaced review. Free to use.",
        "eyebrow": "Zivo Number memory · peg system",
        "headline": "Remember any number with <em>a story.</em>",
        "lede": "Map every two-digit pair to a character and an action, then chain the images into a story. Encode any number, decode a story back to digits, drill the peg table and send cards into spaced review.",
        "note": "Free to use · Guests welcome · CSV, XLSX and JSON export",
        "points": [
            ("100 pegs", "A character and action for every slot from 00 to 99"),
            ("Any number", "Leading zeros, long numbers and custom chunk sizes"),
            ("Drills and review", "Practice pegs locally or seed cards for the Review room"),
        ],
        "features": [
            {"title": "Peg table", "body": "Search the 00-99 grid, tap any slot to edit its character, action and note, or start a custom set from the default table or from scratch.",
             "items": ["Secret digit-letter code strip", "Import CSV, XLSX or JSON", "Export your table in three formats"]},
            {"title": "Encode and decode", "body": "Type a number and get chunk cards with the peg characters, actions and a linked story. Paste a story, character list or initials to decode it back.",
             "items": ["Chunk sizes from 2 to 8 digits", "Save stories and open them later", "Polish a story with Zivo"]},
            {"title": "Practice and review", "body": "Run fast number, peg or digit-letter drills, then seed forward or reverse peg cards into your spaced review queue.",
             "items": ["Local drills with instant feedback", "Seed review cards from any set", "Saved stories stay editable"]},
        ],
        "steps": [
            ("Open the peg table", "Start with the default 100-slot character and action table, or build your own set."),
            ("Encode a number", "Enter any digit string and choose a chunk size to get scenes and a story skeleton."),
            ("Practice the pegs", "Drill number to peg, peg to number or digit to letter until each slot is automatic."),
            ("Keep it in review", "Seed peg cards or story scenes into spaced review so they come back at the right time."),
        ],
        "faq": [
            ("What is the 00-99 peg system?", "The peg system maps every two-digit number from 00 to 99 to a character and an action, using a digit-to-letter code, so a long number becomes a sequence of vivid images."),
            ("Does it keep leading zeros?", "Yes. Numbers are stored and split as digit strings, so 007 stays 007 and a trailing odd digit becomes a slot such as 03."),
            ("Can I use my own peg characters?", "Yes. Edit any slot in the peg table, create custom sets, or import a CSV, XLSX or JSON file, and export your table at any time."),
            ("Can I turn pegs into flashcards?", "Yes. Seed forward, reverse or both peg cards into spaced review, and saved story chunks can become scene-to-digits review cards."),
        ],
        "cta": "Open Number memory", "app_kind": "module", "page_attr": "numbers",
        "styles": ["/numbers.css"], "scripts": ["/numbers.js"], "app_label": "Zivo Number memory",
    },
    "code-sense": {
        "slug": "code-sense", "name": "Zivo Code Sense", "label": "CODE SENSE", "group": "Verify",
        "icon": "/site/assets/tools/writing.svg",
        "title": "Zivo Code Sense | Check the AI and verify code",
        "description": "A five-minute review drill for code, plus paste-AI-output checks across six domains and signed proofs. Learn to spot real bugs and sound code. Free to start.",
        "eyebrow": "Zivo Code Sense · check the AI",
        "headline": "Spot the real bug. <em>Trust the proof.</em>",
        "lede": "Practice five-minute Code Sense drills in Python, JavaScript and SQL, paste AI output to audit claims, math, charts, policy or agent steps, and collect signed proofs of what you verified.",
        "note": "Free to use · No timer · Local progress, signed proofs",
        "points": [
            ("5-minute drills", "Five snippets per session with instant misconception feedback"),
            ("6 verify domains", "Code, claims, math, charts, policy and agent output"),
            ("Signed proofs", "Ed25519 signed records for verified non-option checks"),
        ],
        "features": [
            {"title": "Code Sense drill", "body": "Look at a short snippet and its contract, then choose the review finding that is true. Both sound code and buggy code appear, so you learn to catch false alarms too.",
             "items": ["Python, JavaScript, SQL or mixed", "Starter, Standard and Challenge levels", "Hints, reporting and session summary"]},
            {"title": "Check pasted AI output", "body": "Paste an answer, calculation, chart summary, policy clause or agent trace. Deterministic oracles check what they can without relying on a model.",
             "items": ["Verdict first, then localize the issue", "Causal explanation and repair", "No code execution needed"]},
            {"title": "Proofs and audit", "body": "Solved non-option checks can mint signed proofs with a public verification page and JWKS endpoint, so you can share what you proved.",
             "items": ["Attempt hash chain", "Shareable verification links", "Progress saved with your workspace"]},
        ],
        "steps": [
            ("Start a drill", "Choose a language and level, then read the contract and the code snippet."),
            ("Pick the review finding", "Decide whether the code is sound or flawed, and why. Wrong choices explain the misconception."),
            ("Review the summary", "See first-try catches, false alarms and the bug family to practice next."),
            ("Verify more", "Switch to paste mode for AI outputs, or open Proofs to see signed verification records."),
        ],
        "faq": [
            ("What is Code Sense?", "Code Sense is a fast recognition drill for code review judgments. Each five-snippet session mixes sound and buggy code and asks you to pick the review finding that is actually true."),
            ("Does Code Sense execute my code?", "No. Snippets are reviewed as carefully curated cards with a verified answer key, and witness checks are declarative input and output strings, never executed."),
            ("What can I verify in paste mode?", "Paste mode covers code, claim and citation grounding, math derivations, chart numbers, contract and policy clauses, and agent output steps."),
            ("How do signed proofs work?", "Solved non-option checks can mint Ed25519 signed proofs with a public verification page and JWKS endpoint; the Code Sense option drill does not mint a proof from one tap."),
        ],
        "cta": "Open Code Sense", "app_kind": "module", "page_attr": "code-sense",
        "styles": ["/features/agi_verify.css"], "scripts": ["/features/agi_verify.js"], "app_label": "Zivo Code Sense",
    },
    "whiteboard": {
        "slug": "whiteboard", "name": "Zivo Whiteboard", "label": "WHITEBOARD", "group": "Create",
        "icon": "/site/assets/tools/diagrams.webp",
        "title": "Zivo Whiteboard | Draw your working and check it",
        "description": "A clean dot-grid whiteboard for math, physics and chemistry working. Draw with pen or touch, undo, export a PNG and check your steps with Zivo. Free to use.",
        "eyebrow": "Zivo Whiteboard · working paper",
        "headline": "Show your working on <em>clean paper.</em>",
        "lede": "Open a quiet dot-grid whiteboard for Math, Physics or Chemistry. Write or draw with a mouse, finger or pen, switch colours and erasers, undo mistakes and save a clean PNG of your working.",
        "note": "Free to use · Works with touch and pen · Light and Dark paper",
        "points": [
            ("Pens and eraser", "Four pen colours, eraser, undo and clear with restore"),
            ("Clean PNG export", "A white 1280x860 page with no grid or chrome"),
            ("Check your work", "Send the drawing to Zivo for a hint on the first slip"),
        ],
        "features": [
            {"title": "Quiet paper", "body": "A pure white dot-grid canvas that stays readable in Light and Dark. Strokes stay sharp on high-density screens and survive resizing.",
             "items": ["Mouse, finger and pen input", "Four pen colours and eraser", "Undo and clear restore"]},
            {"title": "Export and keep", "body": "Export your board as a clean white PNG named whiteboard.png, ready to attach to a chat or keep with your notes.",
             "items": ["No screen grid in the export", "Works on desktop and phones", "Drawing stays when you close and reopen"]},
            {"title": "Coaching, not answers", "body": "Check my work asks Zivo to say what is right, point at the first slip or gap and give one hint, without dumping the final answer.",
             "items": ["Works for math, physics and chemistry", "Focused feedback on your steps", "Great for exam practice"]},
        ],
        "steps": [
            ("Pick a subject", "The board opens ready for general working, or names Math, Physics or Chemistry."),
            ("Write your steps", "Use a pen or your finger to lay out equations, diagrams and calculations."),
            ("Check the working", "Tap Check my work to export the board and ask for one focused hint."),
            ("Save or clear", "Download the PNG when you are done, or clear the page and start again."),
        ],
        "faq": [
            ("What can I use the whiteboard for?", "Use it for Math, Physics and Chemistry working: equations, diagrams, calculations and step-by-step reasoning before you write a final answer."),
            ("Does it work on a phone or tablet?", "Yes. The canvas supports mouse, finger and pen input, and adapts to phones, tablets and desktop windows."),
            ("What does Check my work do?", "It exports a clean white PNG of your board and asks Zivo to say what is right, point to the first slip or gap and give one hint without giving the final answer."),
            ("Can I save my drawing?", "Yes. Download a clean white PNG named whiteboard.png from the board, and the drawing stays available while you keep the page open."),
        ],
        "cta": "Open Whiteboard", "app_kind": "module", "page_attr": "whiteboard",
        "styles": ["/features/whiteboard.css"], "scripts": ["/features/eta_client.js", "/features/whiteboard.js"], "app_label": "Zivo Whiteboard",
    },
    "writing": {
        "slug": "writing", "name": "Zivo Writing coach", "label": "WRITING", "group": "Create",
        "icon": "/site/assets/tools/writing.svg",
        "title": "Zivo Writing coach | Grammar fixes and clearer wording",
        "description": "Review your writing for grammar, spelling and clarity. Get a corrected version, a clearer rewrite, short explanations and practical tips. Free to start.",
        "eyebrow": "Zivo Writing coach · clearer writing",
        "headline": "Write clearer. <em>Learn why.</em>",
        "lede": "Zivo reviews what you wrote and shows each grammar or wording fix, a corrected version, a clearer rewrite and a short tip for next time, so the lesson stays with you.",
        "note": "Free to start · Reviews your messages · No markdown needed",
        "points": [
            ("Grammar fixes", "Exact wrong and right excerpts with a plain reason"),
            ("Corrected and clearer", "Keep your voice, or see a more natural version"),
            ("Practical tips", "One useful habit to practice next"),
        ],
        "features": [
            {"title": "Every fix explained", "body": "Each change names the exact words that were wrong or awkward, shows the fix and explains the rule in one simple sentence.",
             "items": ["No invented mistakes for style", "Meaning and facts stay intact", "Up to six fixes per message"]},
            {"title": "Two rewrites", "body": "Get a corrected version that preserves your wording and an improved version that makes the same point more clearly and concisely.",
             "items": ["Keep your own voice", "Compare corrected and clearer", "Copy what you need"]},
            {"title": "Tips that stick", "body": "Short, specific writing tips on structure, word choice and concision, chosen for the message you actually wrote.",
             "items": ["No generic praise", "Plain text feedback", "Overall strength and next step"]},
        ],
        "steps": [
            ("Write in Zivo", "Send a message in the tutor workspace so the Writing coach has real writing to review."),
            ("Open Writing coach", "Your recent messages appear here with a badge when they are ready to review."),
            ("Read the review", "See each fix, the corrected and improved versions, and the tips for that message."),
            ("Review again", "Ask for a fresh look whenever you want new feedback on your latest writing."),
        ],
        "faq": [
            ("What does the Writing coach review?", "It reviews the messages you wrote to Zivo and checks grammar, spelling, punctuation and clarity without answering the questions inside them."),
            ("Will it change my meaning?", "No. The corrected version keeps your meaning, facts and voice where possible, and the improved version makes the same point more clearly without adding new ideas."),
            ("What do I get for each message?", "You get a grammar and wording list with short reasons, a corrected version, a clearer version when it helps, and up to two practical tips. There is also one overall next step."),
            ("How many messages can it review?", "It reviews up to 30 of your newest messages, with long messages reviewed from their first 4,000 characters and a batch limit of 24,000 characters."),
        ],
        "cta": "Open Writing coach", "app_kind": "embed", "embed_page": "writing",
        "styles": [], "scripts": [], "app_label": "Zivo Writing coach",
    },
    "speaking": {
        "slug": "speaking", "name": "Zivo Speaking lab", "label": "SPEAKING", "group": "Create",
        "icon": "/site/assets/tools/speaking.svg",
        "title": "Zivo Speaking lab | Pace, reading coach and voice quiz",
        "description": "Track your speaking pace in words per minute, read passages aloud for pronunciation feedback, run audio quizzes and practice listening. Free to start.",
        "eyebrow": "Zivo Speaking lab · spoken fluency",
        "headline": "Speak clearly. <em>Hear the difference.</em>",
        "lede": "Measure your speaking pace, practice reading aloud with on-device speech recognition, take a voice-only quiz and keep a log of how clearly you speak over time.",
        "note": "Free to start · On-device speech in your browser · Works on phones",
        "points": [
            ("Words per minute", "Latest, average and best pace with a 12-turn chart"),
            ("Reading coach", "See missed or misread words and accuracy"),
            ("Voice-only quiz", "Hear questions and answers without looking"),
        ],
        "features": [
            {"title": "Pace and pace zone", "body": "Every spoken turn adds words per minute to your log, with a clear 110 to 160 wpm natural zone and gentle tips for slow or fast turns.",
             "items": ["12-turn pace chart", "Latest, average and best stats", "Recent turns with timestamps"]},
            {"title": "Pronunciation and reading coach", "body": "Read a passage aloud while on-device TinyASR listens in your browser and compares each word with the text, showing missed words, accuracy and words per minute.",
             "items": ["Built-in passages or custom text", "Per-word feedback", "No audio leaves your browser"]},
            {"title": "Voice-only quiz and extras", "body": "Questions and options are spoken aloud; answer by voice or tap an option. Turn a spoken recap into notes and review dictation vocabulary.",
             "items": ["Due or all quiz modes", "Spoken recap to notes", "Dictation vocabulary list"]},
        ],
        "steps": [
            ("Start speaking", "Tap Start speaking and say one sentence. On-device speech recognition runs in your browser."),
            ("Read the lab", "See your pace zone, chart and tips for the latest turn."),
            ("Practice reading", "Choose a passage and read aloud to get word-by-word accuracy feedback."),
            ("Try a voice quiz", "Start a spoken quiz and answer by voice or by choosing an option on screen."),
        ],
        "faq": [
            ("How is my speaking pace measured?", "Each spoken turn is timed and its transcript is counted to give words per minute. Your latest, average and best pace appear with a chart of the last 12 turns."),
            ("Does my microphone audio leave my device?", "No. Live speech recognition runs on-device in your browser with TinyASR WebAssembly, so microphone audio stays on your device."),
            ("What is the reading coach?", "Pick a passage and read it aloud. The reading coach compares what it hears with the expected text and shows missed or misread words, accuracy and words per minute."),
            ("What is the voice-only quiz?", "Questions and options are spoken aloud so you can practice without looking at the screen. Answer by saying A, B, C or D, or tap an option."),
        ],
        "cta": "Open Speaking lab", "app_kind": "embed", "embed_page": "speaking",
        "styles": [], "scripts": [], "app_label": "Zivo Speaking lab",
    },
    "review": {
        "slug": "review", "name": "Zivo Review", "label": "REVIEW", "group": "Study",
        "icon": "/site/assets/tools/review.webp",
        "title": "Zivo Review | Spaced repetition for what you learned",
        "description": "Review due quick checks, flashcards, vocabulary and mnemonic cards with a simple spaced schedule, mastery map and weak-spot practice. Free to start.",
        "eyebrow": "Zivo Review · spaced repetition",
        "headline": "Review before <em>you forget.</em>",
        "lede": "A calm queue of the quick checks, flashcards and vocabulary you have saved, scheduled by a deterministic SM-2-lite planner so each idea comes back at the right moment.",
        "note": "Free to start · Due queue and learning map · Works with guest preview",
        "points": [
            ("Due queue", "Mixed review across topics with a due badge and summary"),
            ("Learning map", "Mastery and accuracy by topic with recent attempts"),
            ("Weak spots", "Practice wobbly and leech items from your ledger"),
        ],
        "features": [
            {"title": "A simple schedule", "body": "Again returns in 10 minutes; Hard and Good grow the interval gradually; Easy grows it faster. Intervals clamp from 0 to 3,650 days with ease from 1.3 to 2.8.",
             "items": ["Due, new, learning, familiar and mastered buckets", "Round-robin mixing across topics", "Server-graded quiz answers"]},
            {"title": "Quick checks and flashcards", "body": "Answer multiple-choice checks with immediate feedback and explanations, or flip flashcards and rate yourself Again, Hard, Good or Easy.",
             "items": ["Flashcards and quizzes in one room", "Mnemonics and vocabulary cards included", "Spoken review option"]},
            {"title": "Mastery by topic", "body": "The learning map shows due and strong counts, accuracy, a mastery bar per topic and recent attempts so you know where to spend your next session.",
             "items": ["Weekly mastery snapshot", "Recent attempt history", "Practice weak spots directly"]},
        ],
        "steps": [
            ("Save something to remember", "Quick checks, flashcards, vocabulary words and peg cards from Zivo tools become review items."),
            ("Open the due queue", "Review mixes what is due across your topics, one card at a time."),
            ("Answer or rate yourself", "Quizzes are graded on the server; flashcards use Again, Hard, Good or Easy."),
            ("Come back later", "The schedule decides the next due date and the mastery map tracks progress."),
        ],
        "faq": [
            ("What is Zivo Review?", "Zivo Review is a spaced repetition queue for quick checks, flashcards, vocabulary and mnemonic cards saved in your workspace. It brings each item back at a growing interval."),
            ("How does the schedule work?", "The deterministic SM-2-lite scheduler returns Again in 10 minutes, grows Hard and Good intervals gradually and grows Easy faster, with ease from 1.3 to 2.8 and intervals up to 3,650 days."),
            ("What can I review?", "Multiple-choice quick checks, flip flashcards, vocabulary entries and number memory cards appear in the same queue and are mixed across topics."),
            ("Does review work in a guest preview?", "Yes. Guest previews use the same workspace schema and migrations, so review items and the review room work for guests too."),
        ],
        "cta": "Open Review", "app_kind": "embed", "embed_page": "review",
        "styles": [], "scripts": [], "app_label": "Zivo Review",
    },
    "practice": {
        "slug": "practice", "name": "Zivo Practice", "label": "PRACTICE", "group": "Practice",
        "icon": "/site/assets/tools/practice.webp",
        "title": "Zivo Practice | Question bank, quiz packs and mock exams",
        "description": "Practice with a question bank, reusable quiz packs, timed mock exams and Anki export, all in one focused study desk. Free to start.",
        "eyebrow": "Zivo Practice · practice desk",
        "headline": "Practice until it <em>sticks.</em>",
        "lede": "Collect quiz questions and flashcards in one question bank, bundle them into quiz packs, sit timed mock exams and export decks to Anki when you want them on another device.",
        "note": "Free to start · Question bank, packs, mock exams and Anki export",
        "points": [
            ("Question bank", "Quiz and flashcard items with filters and progress"),
            ("Quiz packs", "Build, reuse and share themed sets of questions"),
            ("Mock exams", "Timed sets from the bank or a mix of topics"),
        ],
        "features": [
            {"title": "Question bank", "body": "Every saved quiz and flashcard lives in one searchable bank with attempt counts, correctness and wrong-answer counts.",
             "items": ["Filter by quiz or flashcard and topic", "See attempts and accuracy", "Practice a quick five-question set"]},
            {"title": "Quiz packs and mock exams", "body": "Group bank items into reusable quiz packs, start a timed mock exam from the bank or a topic, and review the results when time is up.",
             "items": ["Reusable quiz packs", "Timed mock exam sessions", "Duplicate or share packs"]},
            {"title": "Anki export and import", "body": "Download your bank as an Anki deck or a TSV file, or import a quiz pack JSON file into another workspace.",
             "items": ["APKG and TSV export", "Quiz pack JSON import", "Works with the Review queue"]},
        ],
        "steps": [
            ("Open the question bank", "See every quiz and flashcard saved from your chats and tools."),
            ("Filter or search", "Narrow by kind, topic or pack, or start a quick five-question set."),
            ("Sit a mock exam", "Create a timed exam from the bank or a topic and answer one question at a time."),
            ("Export or share", "Export to Anki, or wrap items in a quiz pack and share or import it."),
        ],
        "faq": [
            ("What is in the question bank?", "The question bank holds the quiz questions and flashcards you save while studying, with topic, pack, attempt count and accuracy details."),
            ("Can I make a timed exam?", "Yes. Create a mock exam from the question bank or a topic, choose a count and time limit, and review your answers when the timer ends."),
            ("What are quiz packs?", "Quiz packs are reusable bundles of questions from your bank. You can build packs, start them together, export them as JSON and import packs from other workspaces."),
            ("Can I export my questions to Anki?", "Yes. The Practice hub can export your bank as an Anki APKG deck or a TSV file, and import quiz packs from JSON."),
        ],
        "cta": "Open Practice", "app_kind": "embed", "embed_page": "practice",
        "styles": [], "scripts": [], "app_label": "Zivo Practice",
    },
    "vocabulary": {
        "slug": "vocabulary", "name": "Zivo Vocabulary", "label": "VOCABULARY", "group": "Study",
        "icon": "/site/assets/tools/vocabulary.svg",
        "title": "Zivo Vocabulary | Save words, meanings and spaced review",
        "description": "Save words and phrases with meanings and context, grade them with spaced repetition and link back to where you met them. Free to start.",
        "eyebrow": "Zivo Vocabulary · word notebook",
        "headline": "Keep the words <em>you meet.</em>",
        "lede": "Save a word or phrase with its meaning and the context you found it in, mark it for spaced review, and grade yourself as it comes back. Works with English and other languages.",
        "note": "Free to start · Translations and context · Spaced review built in",
        "points": [
            ("Save with context", "Term, meaning, language and the sentence where you found it"),
            ("Spaced grading", "Again, Hard, Good or Easy with a due count"),
            ("Source links", "Jump back to the lesson or document that inspired it"),
        ],
        "features": [
            {"title": "Quick capture", "body": "Add a word, phrase or expression with a meaning, language and context. When you save it from a chat or reply, the coach can gloss the meaning for you.",
             "items": ["Term and meaning", "Language tag", "Source and context kept"]},
            {"title": "Spaced practice", "body": "Each entry gets a due date and a review card. Grading an entry updates both the notebook and the Review queue so your progress stays in sync.",
             "items": ["Due-only filter", "Grade with Again, Hard, Good or Easy", "Mirrors the Review queue"]},
            {"title": "Search and clean up", "body": "Browse your saved words, mark only the due ones, delete words you no longer need, and translate text with the built-in transliteration helper.",
             "items": ["Search terms and meanings", "Delete stale words", "Transliteration helper"]},
        ],
        "steps": [
            ("Save a word", "Type a term and meaning, or save one from a reply with its context."),
            ("Practice the due words", "Switch to the due filter and grade each word honestly."),
            ("Check the schedule", "Your grade sets the next due date and keeps the Review queue in sync."),
            ("Revisit the source", "Open the linked source to see the word in its original sentence."),
        ],
        "faq": [
            ("How do I save a word?", "Open the Vocabulary tool and enter a term and meaning, or save a word from a reply with the Save word action, which can gloss the meaning from context."),
            ("Does vocabulary use spaced repetition?", "Yes. Each entry is pushed into spaced review and graded with Again, Hard, Good or Easy, and the vocabulary notebook and Review queue stay in sync."),
            ("Can I save words in other languages?", "Yes. Every entry has a language tag, and the transliteration helper can suggest transliterations for text you paste."),
            ("Can I delete a word?", "Yes. Delete any entry from the notebook; its linked review card is removed at the same time."),
        ],
        "cta": "Open Vocabulary", "app_kind": "embed", "embed_page": "vocabulary",
        "styles": [], "scripts": [], "app_label": "Zivo Vocabulary",
    },
    "plan": {
        "slug": "plan", "name": "Zivo Plan", "label": "PLAN", "group": "Study",
        "icon": "/site/assets/tools/plan.webp",
        "title": "Zivo Plan | Study sessions, deadlines and calendar feed",
        "description": "Plan study sessions and deadlines, generate a seven-day study plan around your reviews, and subscribe to your calendar feed. Free to start.",
        "eyebrow": "Zivo Plan · study schedule",
        "headline": "A study plan that <em>fits your week.</em>",
        "lede": "Add sessions and deadlines, generate a realistic seven-day plan around your due reviews, see imported calendar deadlines and subscribe to a private calendar feed.",
        "note": "Free to start · Sessions and deadlines · Private calendar feed",
        "points": [
            ("7-day plans", "Generated from your reviews, topics and available minutes"),
            ("Deadlines", "Add due dates or import an iCalendar or LMS feed"),
            ("Calendar feed", "Subscribe once and see plan items in your calendar"),
        ],
        "features": [
            {"title": "Study sessions and deadlines", "body": "Add a session or deadline with a title, topic, duration and due date. Completed items move out of the way so the open list stays calm.",
             "items": ["Sessions, reviews, exams and reading", "Mark done in one tap", "Delete with confirmation"]},
            {"title": "Seven-day plan generation", "body": "Choose minutes per day and a start date, and Zivo builds a plan that balances due reviews with the topics you are studying.",
             "items": ["Minutes per day control", "Balances reviews and topics", "Re-generate whenever your week changes"]},
            {"title": "Calendar feed", "body": "Subscribe to a private calendar link to see your plan sessions and deadlines alongside your other events, or import an iCalendar or Canvas feed.",
             "items": ["Private tokenized feed", "iCalendar and LMS feeds", "Upcoming deadlines list"]},
        ],
        "steps": [
            ("Add what matters", "Add study sessions, deadlines and exam dates, or import a calendar feed."),
            ("Generate a plan", "Ask Zivo for a seven-day plan using the minutes you actually have each day."),
            ("Tick things off", "Mark sessions done as you finish them and keep the open list focused."),
            ("Subscribe", "Copy the private calendar link so plan sessions appear in your calendar."),
        ],
        "faq": [
            ("How is the study plan generated?", "You choose minutes per day, a number of days and an optional start date. Zivo builds study blocks around your due reviews and current topics."),
            ("Can I import my calendar or school deadlines?", "Yes. Zivo Plan supports iCalendar and Canvas or LMS feeds, and shows upcoming imported deadlines beside your own plan items."),
            ("What is the calendar feed?", "It is a private tokenized link that lets your calendar app subscribe to your study plan and see sessions and deadlines as events."),
            ("Can I mark a session done?", "Yes. Tap the check beside any item to mark it done or not done, and delete items you no longer need."),
        ],
        "cta": "Open Plan", "app_kind": "embed", "embed_page": "plan",
        "styles": [], "scripts": [], "app_label": "Zivo Plan",
    },
    "library": {
        "slug": "library", "name": "Zivo Library", "label": "LIBRARY", "group": "Study",
        "icon": "/site/assets/tools/library.webp",
        "title": "Zivo Library | Every saved quiz, card, diagram and review",
        "description": "One study library for saved flashcards, quizzes, diagrams, timelines, code reviews and vocab, with search, filters and quick review actions. Free to start.",
        "eyebrow": "Zivo Library · study shelf",
        "headline": "Everything you saved, <em>one quiet shelf.</em>",
        "lede": "Find the flashcards, quick checks, diagrams, code reviews and study blocks you made across Zivo, filter by kind or search by text, and reopen the ones worth another pass.",
        "note": "Free to start · Search and filters · Works with your review queue",
        "points": [
            ("One shelf", "Flashcards, quizzes, diagrams, timelines and code reviews"),
            ("Search and filter", "Find anything by kind or keyword"),
            ("Quick actions", "Open, practice, save to review or delete"),
        ],
        "features": [
            {"title": "Every saved study aid", "body": "Library collects what you saved from chats and tools: quick checks, flashcard decks, diagrams, timelines, compare tables and code reviews.",
             "items": ["Filter by kind and topic", "Search text in prompts and titles", "Counts by type"]},
            {"title": "Open and practice", "body": "Open a saved item to see it in full, replay a quiz or flashcard, or turn it into a review item so it comes back later.",
             "items": ["Replay quizzes and cards", "Save to spaced review", "Open the original chat"]},
            {"title": "Clean and organised", "body": "Delete items you no longer need, inspect diagram previews and keep only the material that helps you learn.",
             "items": ["Two-step delete", "Diagram preview cards", "Works on mobile and desktop"]},
        ],
        "steps": [
            ("Study as usual", "Quizzes, flashcards, diagrams and blocks you save appear in the Library automatically."),
            ("Search or filter", "Use the kind filters or search box to find a specific card or topic."),
            ("Reopen and practice", "Open a saved item, replay it, or push it into your review queue."),
            ("Tidy up", "Remove items you no longer need so the shelf stays useful."),
        ],
        "faq": [
            ("What is saved in the Library?", "The Library keeps the quick checks, flashcards, diagrams, timelines, comparison tables and code reviews you save while studying in Zivo."),
            ("Can I search my saved items?", "Yes. Filter by kind such as quiz, flashcard, diagram, timeline or code review, or search by keyword across titles and prompts."),
            ("Can I practice from the Library?", "Yes. Open a card or quiz to replay it, or push saved items into spaced review so they return at the right time."),
            ("Does the Library work with the Review queue?", "Yes. Items saved to review appear in Zivo Review, and deleting a library item removes its saved copy from the shelf."),
        ],
        "cta": "Open Library", "app_kind": "embed", "embed_page": "library",
        "styles": [], "scripts": [], "app_label": "Zivo Library",
    },
    "sources": {
        "slug": "sources", "name": "Zivo Sources", "label": "SOURCES", "group": "Study",
        "icon": "/site/assets/tools/sources.webp",
        "title": "Zivo Sources | Your document shelf with search and previews",
        "description": "Keep PDFs, slides, notes and web pages on one shelf. Extract text, search every document, organise collections and open a clean preview. Free to start.",
        "eyebrow": "Zivo Sources · document shelf",
        "headline": "Your documents, <em>ready to study.</em>",
        "lede": "Upload PDFs, Word files, slides, spreadsheets, text and photos once. Zivo extracts the text, keeps them on your shelf, and lets you search, organise and preview every source.",
        "note": "Free to start · Local extraction and OCR · Search your shelf",
        "points": [
            ("One shelf", "PDFs, slides, notes, images and saved text in collections"),
            ("Full search", "Search extracted text across every document"),
            ("Clean preview", "Read the extracted text and edit mistakes"),
        ],
        "features": [
            {"title": "Upload and extract", "body": "Drop in a PDF, DOCX, slide deck, spreadsheet, HTML, Markdown, CSV, JSON, text file or photo. Zivo extracts the text and uses local OCR for images.",
             "items": ["Up to 1 GB uploads", "Local OCR for photos", "Paste or import links"]},
            {"title": "Organise with collections", "body": "Group sources into collections, pin the ones you use often, rename them and search inside a single collection or across the whole shelf.",
             "items": ["Collections and pinning", "Rename and edit text", "Mastery by source"]},
            {"title": "Connected to your tools", "body": "Your shelf documents feed Notes studio, Diagrams, Audiobooks, Practice, Writing and the tutor, so one upload works everywhere.",
             "items": ["Use a source in Notes or Diagrams", "Search passages on demand", "Delete removes every copy"]},
        ],
        "steps": [
            ("Add a source", "Upload a file, paste text or add a link, and wait for extraction to finish."),
            ("Check the text", "Open the document to preview the extracted text and fix any OCR slips."),
            ("Organise it", "Put sources in collections, pin favourites and search across the shelf."),
            ("Use it", "Pick the source in Notes, Diagrams, Audiobooks, Practice or a tutor chat."),
        ],
        "faq": [
            ("What file types can I upload?", "Zivo extracts PDF, DOCX, TXT, Markdown, CSV, JSON, HTML and images such as PNG or JPG. Slides and spreadsheets are supported through the upload path, and images use local Tesseract OCR."),
            ("Where is my extracted text stored?", "Extracted text is stored in your workspace PostgreSQL Source shelf and processed on the Zivo server. Uploads are not sent to a remote vector store."),
            ("Can I organise documents into folders?", "Yes. Create collections, move documents between them, pin important sources and filter the shelf by collection."),
            ("Can I delete a source?", "Yes. Deleting a source removes it from the shelf along with its extracted text; ask before removing anything you still need."),
        ],
        "cta": "Open Sources", "app_kind": "embed", "embed_page": "sources",
        "styles": [], "scripts": [], "app_label": "Zivo Sources",
    },
    "audio-lessons": {
        "slug": "audio-lessons", "name": "Zivo Audio lessons", "label": "AUDIO LESSONS", "group": "Listen",
        "icon": "/site/assets/tools/audiobooks.svg",
        "title": "Zivo Audio lessons | Turn study text into a two-voice lesson",
        "description": "Paste study text and get a two-voice audio lesson with chapters, a transcript and exit questions. Listen, retry and keep your lessons. Free to start.",
        "eyebrow": "Zivo Audio lessons · listen and learn",
        "headline": "Study text in. <em>A lesson to hear.</em>",
        "lede": "Paste lecture notes or a short chapter and Zivo turns it into a two-host audio lesson with chapters, a readable transcript and exit questions to check what stuck.",
        "note": "Free to start · Two-voice narration · Transcript and exit questions",
        "points": [
            ("Any study text", "Paste notes or a short chapter and pick a language"),
            ("Chapters and transcript", "Follow along or jump to a section"),
            ("Exit questions", "Quick checks after the lesson"),
        ],
        "features": [
            {"title": "Two-voice lessons", "body": "Host and guest voices explain the material in a natural back-and-forth, with chapters you can jump between while you listen.",
             "items": ["English, Spanish, Hindi and Marathi", "Chapter markers", "Play, pause and stop controls"]},
            {"title": "Transcript and questions", "body": "Every lesson keeps a transcript you can read along with and a few exit questions with answers to check understanding.",
             "items": ["Chapter transcript", "Exit questions with answers", "Replay any segment"]},
            {"title": "Retry and keep", "body": "Lessons are saved to your workspace. Retry a failed synthesis or delete lessons you no longer need; ready lessons stay available.",
             "items": ["Background synthesis with progress", "Retry failed lessons", "Saved lesson list"]},
        ],
        "steps": [
            ("Paste your material", "Add a few paragraphs of study text and an optional lesson title."),
            ("Pick a language", "Choose English, Spanish, Hindi or Marathi for the narration."),
            ("Create the lesson", "Zivo builds the script and audio in the background while you wait."),
            ("Listen and check", "Play the lesson with its transcript and answer the exit questions."),
        ],
        "faq": [
            ("What is an Audio lesson?", "An Audio lesson turns pasted study text into a short two-voice lesson with chapters, a transcript and exit questions, so you can listen and check what you understood."),
            ("Which languages are supported?", "English, Spanish, Hindi and Marathi are available for audio lesson narration."),
            ("How long does a lesson take to build?", "The script and audio are synthesized in the background after you create the lesson. You can watch progress and play each segment as it becomes ready."),
            ("Can I retry a failed lesson?", "Yes. If synthesis fails, use Retry to rebuild the lesson, or check the transcript and try again."),
        ],
        "cta": "Open Audio lessons", "app_kind": "custom", "page_attr": "audio-lessons",
        "styles": [], "scripts": ["/tools/assets/tool-apps.js"], "app_label": "Zivo Audio lessons",
    },
    "sql": {
        "slug": "sql", "name": "Zivo SQL playground", "label": "SQL PLAYGROUND", "group": "Practice",
        "icon": "/site/assets/tools/practice.webp",
        "title": "Zivo SQL playground | Practice SELECT queries on sample data",
        "description": "Write and run SELECT queries against sample school and business datasets, inspect the schema and see result tables with row counts. Free to use.",
        "eyebrow": "Zivo SQL playground · query practice",
        "headline": "Learn SQL by <em>running queries.</em>",
        "lede": "Pick a sample dataset, read its schema and sample rows, then write a SELECT query and see the result table instantly, with a clear error message when something needs fixing.",
        "note": "Free to use · Read-only SELECT queries · Results in seconds",
        "points": [
            ("Sample datasets", "Ready schemas with rows to explore"),
            ("Safe queries", "Only SELECT statements are allowed"),
            ("Instant results", "Tables with row counts and truncation notes"),
        ],
        "features": [
            {"title": "Schemas and sample rows", "body": "Choose a dataset and inspect its tables, columns and sample rows before you write a query, so you can plan joins and filters with confidence.",
             "items": ["Dataset picker", "Schema and sample rows", "Clear error messages"]},
            {"title": "SELECT only", "body": "Run read-only SQL against small in-memory datasets. Ctrl or Cmd and Enter runs the query, and results come back as a clean table.",
             "items": ["Read-only safety", "Keyboard shortcut to run", "Row count and truncation note"]},
            {"title": "Start with a query", "body": "New to SQL? Start with a simple SELECT from one table, then add WHERE, GROUP BY, ORDER BY and joins as you get comfortable.",
             "items": ["Starter queries", "Reset button", "Works on desktop and mobile"]},
        ],
        "steps": [
            ("Choose a dataset", "Pick a sample database and read its schema and sample rows."),
            ("Write a query", "Start with SELECT and the columns you need from one table."),
            ("Run it", "Press Run query or Ctrl or Cmd and Enter to see the result table."),
            ("Iterate", "Add filters, grouping, ordering or joins and run again."),
        ],
        "faq": [
            ("What SQL can I run?", "Only read-only SELECT statements are allowed. Write a query, run it, and see the result table with row counts; write operations are blocked."),
            ("Which datasets are available?", "The playground includes small sample datasets such as a school database with students, courses and grades. Pick one to see its schema and sample rows."),
            ("Does it work on my phone?", "Yes. The query box and result table work on desktop, tablet and phone, and the Run button is always one tap away."),
            ("Can I lose data?", "No. Queries are read-only and run against disposable sample datasets, so you can experiment freely."),
        ],
        "cta": "Open SQL playground", "app_kind": "custom", "page_attr": "sql",
        "styles": [], "scripts": ["/tools/assets/tool-apps.js"], "app_label": "Zivo SQL playground",
    },
    "sharing": {
        "slug": "sharing", "name": "Zivo Sharing", "label": "SHARING", "group": "Tools",
        "icon": "/site/assets/tools/fileshare.svg",
        "title": "Zivo Sharing | Share study notes, diagrams, reports and proofs",
        "description": "Create and manage link shares for notes, diagrams, learning reports and signed proofs. Copy a link, see views, revoke access and open public share pages.",
        "eyebrow": "Zivo Sharing · share your work",
        "headline": "Share a study artifact with <em>one clean link.</em>",
        "lede": "One place for the links you create from Zivo: share a note or diagram, a learning report or a signed proof, see how often it was viewed and revoke any link when you are done.",
        "note": "Free to start · Revocable links · Public verification pages",
        "points": [
            ("Notes and diagrams", "Share a public page with a clean preview"),
            ("Reports and proofs", "Parent, teacher and verification links"),
            ("Revoke anytime", "Turn any share link off in one step"),
        ],
        "features": [
            {"title": "Artifact links", "body": "Create a public link for a saved note or diagram, with an optional expiry, then copy, open or revoke it from one list.",
             "items": ["Notes and diagrams", "Optional expiry window", "View counts and last viewed time"]},
            {"title": "Reports and proofs", "body": "Share a learning report with a parent or teacher, or share a signed understanding proof with a public verification page.",
             "items": ["Redacted report links", "Signed proof verification", "Public share pages"]},
            {"title": "Open and control", "body": "See every active and expired link, open the public page, copy the URL, or revoke access immediately without deleting the original.",
             "items": ["Active and revoked states", "Copy link or open page", "One-tap revoke"]},
        ],
        "steps": [
            ("Choose what to share", "Pick a note, diagram, learning report or a signed proof from your workspace."),
            ("Create the link", "Zivo creates a public URL with an expiry window you choose."),
            ("Copy and send", "Copy the link or open the public page to check how it looks."),
            ("Revoke when done", "Turn the link off whenever you want; the original artifact stays in your workspace."),
        ],
        "faq": [
            ("What can I share with Zivo Sharing?", "You can create public links for saved notes and diagrams, learning reports for a parent or teacher, and signed understanding proofs with a verification page."),
            ("Can I revoke a share link?", "Yes. Every link has a Revoke action that turns it off immediately, while the original note, diagram or report stays in your workspace."),
            ("Do share links expire?", "You choose the expiry window when you create a link. Expired or revoked links stop working and show a friendly public error page."),
            ("Are shared pages indexed by search engines?", "No. Public share pages send noindex headers and are meant for people you send the link to, not for search engines."),
        ],
        "cta": "Open Sharing", "app_kind": "custom", "page_attr": "sharing",
        "styles": [], "scripts": ["/tools/assets/tool-apps.js"], "app_label": "Zivo Sharing",
    },
}

# Stable display order for /tools/.
PRODUCT_ORDER = [
    "notes", "mcq", "audiobooks", "file-share",
    "diagrams", "numbers", "whiteboard", "writing", "speaking",
    "review", "practice", "vocabulary", "plan", "library", "sources",
    "audio-lessons", "code-sense", "sql", "sharing",
]


def product_href(slug: str) -> str:
    if slug in PRODUCTS:
        return "/%s/" % slug
    for item in EXISTING_PRODUCTS:
        if item["slug"] == slug:
            return item["href"]
    return "/tools/"


def all_directory_products() -> List[Dict[str, Any]]:
    """Merged catalog for the /tools/ directory in stable order."""
    by_slug: Dict[str, Dict[str, Any]] = {}
    for item in EXISTING_PRODUCTS:
        by_slug[item["slug"]] = {
            "slug": item["slug"], "name": item["name"], "label": item["label"],
            "href": item["href"], "icon": item["icon"], "desc": item["desc"],
            "group": item["group"], "external": True,
        }
    for slug, product in PRODUCTS.items():
        by_slug[slug] = {
            "slug": slug, "name": product["name"], "label": product["label"],
            "href": product_href(slug), "icon": product["icon"],
            "desc": product["description"], "group": product.get("group", "Tools"),
            "external": False,
        }
    return [by_slug[s] for s in PRODUCT_ORDER if s in by_slug]


def surface_for(*, authenticated: bool, guest: bool = False, auth_enabled: bool,
                auth_unconfigured: bool, force_landing: bool = False) -> str:
    """Pick the page served at /<slug>/: standalone app or public landing."""
    if force_landing:
        return "landing"
    if not auth_enabled:
        return "landing" if auth_unconfigured else "app"
    if authenticated or guest:
        return "app"
    return "landing"


def start_url_for(*, auth_enabled: bool = True, guest_enabled: bool = True,
                  auth_unconfigured: bool = False, next_path: str = "/tools/") -> str:
    target = quote(str(next_path or "/tools/"), safe="")
    if auth_enabled and guest_enabled and not auth_unconfigured:
        return "/auth/guest?next=" + target
    return "/login?next=" + target


def sign_in_url(slug: str) -> str:
    return "/login?next=" + quote("/%s/" % slug, safe="")


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _bases(app_base: str, site_base: str) -> Tuple[str, str]:
    return (str(app_base or "").rstrip("/"), str(site_base or "").rstrip("/"))


def _jsonld_script(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).replace("</", "<\\/")
    return '<script type="application/ld+json">\n%s\n</script>' % raw


def _entity_nodes(app_base: str) -> List[Dict[str, Any]]:
    return [
        {
            "@type": "Organization",
            "@id": app_base + "/#organization",
            "name": "Zivo",
            "alternateName": "Zivo Tutor",
            "url": app_base + "/",
            "description": "Zivo is a voice-first, documents-first AI tutor hosted at zivo.fyi.",
            "logo": {"@type": "ImageObject", "url": app_base + "/logo-512.png", "width": 512, "height": 512},
            "sameAs": ["https://github.com/BenitoJD/zivo-tutor"],
            "contactPoint": {
                "@type": "ContactPoint", "contactType": "customer support",
                "url": "https://github.com/BenitoJD/zivo-tutor/issues",
                "availableLanguage": ["en"],
            },
            "founder": {"@type": "Person", "@id": app_base + "/#author", "name": "BenitoJD", "url": "https://github.com/BenitoJD"},
        },
        {"@type": "Person", "@id": app_base + "/#author", "name": "BenitoJD", "url": "https://github.com/BenitoJD"},
        {
            "@type": "WebSite", "@id": app_base + "/#website", "name": "Zivo", "alternateName": "Zivo Tutor",
            "url": app_base + "/", "description": "A calm tutor you can type to or talk with at zivo.fyi.",
            "inLanguage": "en", "publisher": {"@id": app_base + "/#organization"},
        },
    ]


def _landing_jsonld(product: Dict[str, Any], app_base: str, site_base: str) -> Dict[str, Any]:
    slug = product["slug"]
    url = app_base + "/" + slug + "/"
    graph = _entity_nodes(app_base)
    feature_list = [f["title"] + ": " + f["body"] for f in product.get("features", [])]
    graph.append({
        "@type": "WebApplication",
        "@id": url + "#app",
        "name": product["name"],
        "alternateName": product["name"],
        "url": url,
        "description": product["description"],
        "applicationCategory": "EducationalApplication" if product.get("group") in ("Study", "Practice", "Create", "Verify") else "UtilitiesApplication",
        "applicationSubCategory": product.get("label", "Study tool").title(),
        "operatingSystem": "Modern web browser",
        "browserRequirements": "Requires a modern web browser such as Google Chrome",
        "inLanguage": "en",
        "isAccessibleForFree": True,
        "offers": {
            "@type": "Offer", "price": "0", "priceCurrency": "USD",
            "availability": "https://schema.org/InStock",
            "description": "Free to use during early access at zivo.fyi; no card is required.",
        },
        "featureList": feature_list,
        "isPartOf": {"@id": app_base + "/#website"},
        "publisher": {"@id": app_base + "/#organization"},
    })
    graph.append({
        "@type": "WebPage",
        "@id": url + "#page",
        "name": product["title"],
        "url": url,
        "description": product["description"],
        "inLanguage": "en",
        "dateModified": "2027-01-01",
        "isPartOf": {"@id": app_base + "/#website"},
        "about": {"@id": url + "#app"},
        "publisher": {"@id": app_base + "/#organization"},
        "breadcrumb": {"@id": url + "#breadcrumb"},
        "mainEntity": {"@id": url + "#faq"},
        "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["h1", ".tl-lede"]},
    })
    graph.append({
        "@type": "BreadcrumbList",
        "@id": url + "#breadcrumb",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Zivo", "item": app_base + "/"},
            {"@type": "ListItem", "position": 2, "name": "Tools", "item": app_base + "/tools/"},
            {"@type": "ListItem", "position": 3, "name": product["name"], "item": url},
        ],
    })
    graph.append({
        "@type": "FAQPage",
        "@id": url + "#faq",
        "isPartOf": {"@id": url + "#page"},
        "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
            for q, a in product.get("faq", [])
        ],
    })
    return {"@context": "https://schema.org", "@graph": graph}


def _product_nav(base: str = "", extra_class: str = "") -> str:
    """Compact product switcher links used by landing and app shells."""
    links = [
        ("/tools/", "All tools"),
        ("/notes/", "Notes"),
        ("/mcq/", "MCQ"),
        ("/audiobooks/", "Audiobooks"),
        ("/file-share/", "File share"),
    ]
    return "".join('<a href="%s">%s</a>' % (href, label) for href, label in links[:5])


def render_landing(slug: str, *, app_base: str, site_base: str,
                   start_url: str | None = None, sign_in: str | None = None) -> str:
    product = PRODUCTS[slug]
    app_base, site_base = _bases(app_base, site_base)
    url = app_base + "/" + slug + "/"
    start = start_url or start_url_for(next_path="/" + slug + "/")
    signin = sign_in or sign_in_url(slug)
    title = _esc(product["title"])
    desc = _esc(product["description"])
    points = "".join(
        '<li><b>%s</b><span>%s</span></li>' % (_esc(b), _esc(s)) for b, s in product.get("points", [])
    )
    features = "".join(
        '<article class="tl-card tone-%s"><span class="tl-card-no">%02d</span><h3>%s</h3><p>%s</p><ul>%s</ul></article>' % (
            ("clay", "green", "ochre", "blue")[i % 4], i + 1, _esc(f["title"]), _esc(f["body"]),
            "".join("<li>%s</li>" % _esc(x) for x in f.get("items", [])),
        )
        for i, f in enumerate(product.get("features", []))
    )
    steps = "".join(
        '<article class="tl-step"><span class="tl-step-no">%d</span><h3>%s</h3><p>%s</p></article>' % (
            i + 1, _esc(t), _esc(b),
        )
        for i, (t, b) in enumerate(product.get("steps", []))
    )
    faq_html = "".join(
        '<details%s><summary>%s</summary><p>%s</p></details>' % (
            " open" if i == 0 else "", _esc(q), _esc(a),
        )
        for i, (q, a) in enumerate(product.get("faq", []))
    )
    jsonld = _jsonld_script(_landing_jsonld(product, app_base, site_base))
    others = [p for p in PRODUCT_ORDER if p in PRODUCTS and p != slug][:5]
    foot_products = "".join(
        '<a href="/%s/">%s</a>' % (s, _esc(PRODUCTS[s]["name"])) for s in others
    )
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f6f5f0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111310" media="(prefers-color-scheme: dark)">
<title>%(title)s</title>
<meta name="description" content="%(desc)s">
<meta name="robots" content="index,follow,max-image-preview:large,max-snippet:-1,max-video-preview:-1">
<meta name="application-name" content="Zivo">
<meta name="author" content="Zivo Learning Team">
<link rel="canonical" href="%(url)s">
<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="%(site_base)s/llms.txt">
<link rel="alternate" type="application/rss+xml" title="Zivo Blog RSS" href="%(site_base)s/blog/feed.xml">
<link rel="icon" href="/site/assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/site/assets/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/site/assets/apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Zivo">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(desc)s">
<meta property="og:url" content="%(url)s">
<meta property="og:image" content="%(app_base)s/site/assets/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="%(name)s by Zivo">
<meta property="og:locale" content="en_US">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="%(title)s">
<meta name="twitter:description" content="%(desc)s">
<meta name="twitter:image" content="%(app_base)s/site/assets/og-image.png">
<meta name="twitter:image:alt" content="%(name)s by Zivo">
<script>
(function () {
  var pref = 'auto';
  try { var saved = localStorage.getItem('zivo-theme'); if (saved === 'auto' || saved === 'light' || saved === 'dark') pref = saved; } catch (e) {}
  var sys = !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  var dark = pref === 'dark' || (pref === 'auto' && sys);
  var root = document.documentElement;
  root.dataset.themePref = pref;
  root.dataset.theme = dark ? 'dark' : 'light';
  var meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', dark ? '#111310' : '#f6f5f0');
})();
</script>
%(jsonld)s
<link rel="stylesheet" href="/tools/assets/tool-landing.css">
<script src="/tools/assets/tool-surface.js"></script>
</head>
<body class="tl-land" data-product="%(slug)s">
<a class="tl-skip" href="#main">Skip to content</a>
<header class="tl-top">
  <div class="tl-wrap tl-top-in">
    <button class="tl-menu-btn" type="button" data-tool-menu-toggle aria-label="Open menu" aria-expanded="false" aria-controls="tlMenu">
      <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M5 8.5h14M5 12h14M5 15.5h9"/></svg>
    </button>
    <a class="tl-brand" href="/%(slug)s/" aria-label="%(name)s home">
      <span class="tl-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="24" height="24"></span>
      <span class="tl-brand-zivo">zivo<i>.</i></span>
      <span class="tl-brand-prod">%(label)s</span>
    </a>
    <nav class="tl-nav" id="tlMenu" aria-label="%(name)s">
      <a href="#features">Features</a>
      <a href="#how-it-works">How it works</a>
      <a href="#faq">FAQ</a>
      <a href="/tools/">All tools</a>
      <a href="%(site_base)s/">Zivo</a>
      <div class="tl-nav-extra">
        <a class="tl-nav-cta" href="%(start)s">%(cta)s</a>
        <a href="%(signin)s">Sign in</a>
        <button class="tl-nav-theme" type="button" data-tool-theme-toggle aria-label="Appearance: Auto">Appearance: <span data-tool-theme-label>Auto</span></button>
      </div>
    </nav>
    <div class="tl-top-actions">
      <button class="tl-iconbtn" type="button" data-tool-theme-toggle aria-label="Appearance: Auto" title="Appearance: Auto">
        <svg class="tl-glyph tl-glyph-sun" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="3.6"/><path d="M12 3.2v2.2M12 18.6v2.2M3.2 12h2.2M18.6 12h2.2M5.8 5.8l1.6 1.6M16.6 16.6l1.6 1.6M18.2 5.8l-1.6 1.6M7.4 16.6l-1.6 1.6"/></svg>
        <svg class="tl-glyph tl-glyph-moon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19.2 14.4A7.6 7.6 0 0 1 9.6 4.8a7.8 7.8 0 1 0 9.6 9.6Z"/></svg>
        <span class="tl-theme-label" data-tool-theme-label>Auto</span>
      </button>
      <a class="tl-btn is-primary tl-top-cta" href="%(start)s">%(cta)s <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
    </div>
  </div>
</header>
<main id="main">
  <section class="tl-hero" aria-labelledby="tool-hero-title">
    <div class="tl-wrap tl-hero-grid">
      <div class="tl-hero-copy">
        <p class="tl-eyebrow"><span class="tl-eyebrow-dot" aria-hidden="true"></span> %(eyebrow)s</p>
        <h1 id="tool-hero-title">%(headline)s</h1>
        <p class="tl-lede">%(lede)s</p>
        <div class="tl-hero-cta">
          <a class="tl-btn is-primary is-big" href="%(start)s">%(cta)s <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
          <a class="tl-btn is-ghost is-big" href="#how-it-works">See how it works</a>
        </div>
        <p class="tl-hero-note">%(note)s</p>
        <ul class="tl-hero-points">%(points)s</ul>
      </div>
      <div class="tl-hero-art">
        <div class="tl-art-wrap">
          <div class="tl-art-card" aria-hidden="true">
            <div class="tl-art-meta"><span class="tl-art-pill">%(label)s</span><span>ZIVO TOOL</span><span class="tl-art-ready">READY</span></div>
            <div class="tl-art-icon"><img src="%(icon)s" alt="" width="120" height="90"></div>
            <div class="tl-art-title">%(name)s</div>
            <div class="tl-art-sub">%(cta)s</div>
            <div class="tl-art-lines"><span></span><span></span><span></span></div>
          </div>
          <div class="tl-art-badge tl-art-badge-a"><b>Free to start</b><span>No card needed</span></div>
          <div class="tl-art-badge tl-art-badge-b"><b>Standalone tool</b><span>Opens on its own</span></div>
        </div>
      </div>
    </div>
  </section>
  <section class="tl-section" id="features" aria-labelledby="tool-features-title">
    <div class="tl-wrap">
      <div class="tl-sec-head">
        <span class="tl-kicker">What is inside</span>
        <h2 id="tool-features-title">Everything you need, <em>nothing extra.</em></h2>
        <p>%(name)s is a focused standalone tool in the Zivo family. Open it directly from its own address and get straight to work.</p>
      </div>
      <div class="tl-cards">%(features)s</div>
    </div>
  </section>
  <section class="tl-section tl-band" id="how-it-works" aria-labelledby="tool-how-title">
    <div class="tl-wrap">
      <div class="tl-sec-head">
        <span class="tl-kicker">How it works</span>
        <h2 id="tool-how-title">Simple to start. <em>Useful every time.</em></h2>
      </div>
      <div class="tl-steps">%(steps)s</div>
    </div>
  </section>
  <section class="tl-section tl-faq" id="faq" aria-labelledby="tool-faq-title">
    <div class="tl-wrap">
      <div class="tl-sec-head">
        <span class="tl-kicker">Questions, answered</span>
        <h2 id="tool-faq-title">%(name)s <em>FAQ.</em></h2>
      </div>
      <div class="tl-faq-grid">%(faq)s</div>
    </div>
  </section>
  <section class="tl-final" aria-labelledby="tool-final-title">
    <div class="tl-wrap tl-final-in">
      <div>
        <span class="tl-kicker">Open the tool</span>
        <h2 id="tool-final-title">Start with %(name)s.</h2>
        <p>Open the standalone workspace for this tool. Your Zivo workspace and other tools stay one click away.</p>
      </div>
      <div class="tl-final-actions">
        <a class="tl-btn is-light is-big" href="%(start)s">%(cta)s <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
        <a class="tl-btn is-glass is-big" href="/tools/">Browse all tools</a>
      </div>
    </div>
  </section>
</main>
<footer class="tl-foot">
  <div class="tl-wrap tl-foot-in">
    <div class="tl-foot-brand">
      <span class="tl-foot-lockup"><img src="/site/assets/favicon.svg" alt="" width="20" height="20"><span>zivo<i>.</i></span> <b>/</b> %(label)s</span>
      <p>%(name)s</p>
    </div>
    <nav class="tl-foot-links" aria-label="%(name)s footer">
      <a href="/%(slug)s/">%(name)s</a>
      %(foot_products)s
      <a href="/tools/">All tools</a>
      <a href="%(site_base)s/">Zivo</a>
      <a href="%(site_base)s/privacy/">Privacy</a>
      <a href="%(site_base)s/terms/">Terms</a>
    </nav>
    <span class="tl-foot-note">A Zivo tool</span>
  </div>
</footer>
</body>
</html>
""" % {
        "title": title, "desc": desc, "url": url, "app_base": app_base, "site_base": _esc(site_base),
        "name": _esc(product["name"]), "label": _esc(product["label"]), "slug": _esc(slug),
        "eyebrow": _esc(product["eyebrow"]), "headline": product["headline"],
        "lede": _esc(product["lede"]), "note": _esc(product["note"]),
        "points": points, "features": features, "steps": steps, "faq_html": "",
        "faq": faq_html, "jsonld": jsonld, "start": _esc(start), "signin": _esc(signin),
        "cta": _esc(product["cta"]), "icon": _esc(product["icon"]),
        "foot_products": foot_products,
    }


def _app_scripts(product: Dict[str, Any]) -> str:
    return "".join('<script src="%s"></script>\n' % _esc(s) for s in product.get("scripts", []))


def _app_styles(product: Dict[str, Any]) -> str:
    links = ['<link rel="stylesheet" href="/tools/assets/tool-app.css">']
    for s in product.get("styles", []):
        links.append('<link rel="stylesheet" href="%s">' % _esc(s))
    links.append('<link rel="stylesheet" href="/tools/assets/tool-apps.css">')
    return "\n".join(links)


def _app_mount(product: Dict[str, Any]) -> str:
    slug = product["slug"]
    kind = product.get("app_kind")
    name = _esc(product["name"])
    if slug == "diagrams":
        return '<section id="pageDiagrams" class="app-page tool-page" data-page="diagrams" tabindex="-1" aria-label="%s"></section>' % name
    if slug == "numbers":
        return '<section id="pageNumbers" class="app-page tool-page" data-page="numbers" tabindex="-1" aria-label="%s"></section>' % name
    if slug == "code-sense":
        return '<section id="codeSenseApp" class="tool-page tool-code-sense" data-page="code-sense" aria-label="%s"></section>' % name
    if slug == "whiteboard":
        return '<section id="whiteboardApp" class="tool-page tool-whiteboard" data-page="whiteboard" tabindex="-1" aria-label="%s"></section>' % name
    if kind == "embed":
        page = _esc(product.get("embed_page") or slug)
        return '<iframe class="tool-embed-frame" src="/?page=%s&amp;tool_embed=1" title="%s" allow="microphone; clipboard-write; autoplay"></iframe>' % (page, name)
    return '<section id="toolApp" class="tool-page tool-page-pad" data-page="%s" tabindex="-1" aria-label="%s"></section>' % (_esc(slug), name)


def render_app(slug: str, *, app_base: str, site_base: str) -> str:
    product = PRODUCTS[slug]
    app_base, site_base = _bases(app_base, site_base)
    slug = product["slug"]
    page_attr = product.get("page_attr", slug)
    title = _esc(product["app_label"] + " | " + product["name"]) if product.get("app_label") else _esc(product["name"])
    # Keep the title compact and product-led.
    if not product["app_label"].startswith(product["name"]):
        title = _esc(product["name"])
    head_title = _esc(product["name"] + (" | Zivo" if not product["name"].startswith("Zivo") else ""))
    embeds = product.get("app_kind") == "embed"
    body_class = "tool-body tool-surface" + (" tool-embed-body" if embeds else "")
    mount = _app_mount(product)
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, interactive-widget=resizes-content">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f6f5f0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111310" media="(prefers-color-scheme: dark)">
<title>%(head_title)s</title>
<meta name="description" content="%(desc)s">
<meta name="robots" content="noindex,nofollow">
<link rel="canonical" href="%(app_base)s/%(slug)s/">
<link rel="icon" href="/site/assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/site/assets/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/site/assets/apple-touch-icon.png">
%(styles)s
<script src="/tools/assets/tool-surface.js"></script>
</head>
<body class="%(body_class)s" data-page="%(page_attr)s" data-surface="%(slug)s">
<a class="tool-skip" href="#toolMain">Skip to %(name)s</a>
<header class="tool-top">
  <div class="tool-top-in">
    <button class="tool-menu-btn" type="button" data-tool-menu-toggle aria-label="Open menu" aria-expanded="false" aria-controls="toolNav">
      <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M5 8.5h14M5 12h14M5 15.5h9"/></svg>
    </button>
    <a class="tool-brand" href="/%(slug)s/" aria-label="%(name)s home">
      <span class="tool-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="22" height="22"></span>
      <span class="tool-brand-zivo">zivo<i>.</i></span>
      <span class="tool-brand-prod">%(label)s</span>
    </a>
    <nav class="tool-nav" id="toolNav" aria-label="%(name)s">
      <a href="/%(slug)s/" class="is-current" aria-current="page">%(short_label)s</a>
      <a href="/tools/">All tools</a>
      <a href="/notes/">Notes</a>
      <a href="/mcq/">MCQ</a>
      <a href="%(app_base)s/">Workspace</a>
      <a href="%(site_base)s/">Zivo</a>
    </nav>
    <div class="tool-top-actions">
      <button class="tool-theme-btn" type="button" data-tool-theme-toggle aria-label="Appearance: Auto" title="Appearance: Auto">
        <svg class="tool-glyph tool-glyph-sun" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="3.6"/><path d="M12 3.2v2.2M12 18.6v2.2M3.2 12h2.2M18.6 12h2.2M5.8 5.8l1.6 1.6M16.6 16.6l1.6 1.6M18.2 5.8l-1.6 1.6M7.4 16.6l-1.6 1.6"/></svg>
        <svg class="tool-glyph tool-glyph-moon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19.2 14.4A7.6 7.6 0 0 1 9.6 4.8a7.8 7.8 0 1 0 9.6 9.6Z"/></svg>
        <span class="tool-theme-label" data-tool-theme-label>Auto</span>
      </button>
      <div class="tool-account" data-tool-account></div>
    </div>
  </div>
</header>
<main class="tool-main" id="toolMain">
  %(mount)s
</main>
<footer class="tool-foot">
  <div class="tool-foot-in">
    <div class="tool-foot-brand">
      <span class="tool-foot-lockup"><img src="/site/assets/favicon.svg" alt="" width="20" height="20"><span>zivo<i>.</i></span> <b>/</b> %(label)s</span>
      <p>%(name)s is a standalone Zivo tool.</p>
    </div>
    <nav class="tool-foot-links" aria-label="%(name)s footer">
      <a href="/%(slug)s/">%(name)s</a>
      <a href="/tools/">All tools</a>
      <a href="/notes/">Notes</a>
      <a href="/mcq/">MCQ</a>
      <a href="/audiobooks/">Audiobooks</a>
      <a href="/file-share/">File share</a>
      <a href="%(site_base)s/">Zivo</a>
      <a href="%(site_base)s/privacy/">Privacy</a>
      <a href="%(site_base)s/terms/">Terms</a>
    </nav>
    <span class="tool-foot-note">A Zivo tool</span>
  </div>
</footer>
<div id="toast" role="status" aria-live="polite"></div>
%(scripts)s</body>
</html>
""" % {
        "head_title": head_title, "desc": _esc(product["description"]),
        "app_base": _esc(app_base), "site_base": _esc(site_base), "slug": _esc(slug),
        "styles": _app_styles(product), "body_class": body_class, "page_attr": _esc(page_attr),
        "name": _esc(product["name"]), "label": _esc(product["label"]),
        "short_label": _esc(product["name"].replace("Zivo ", "")),
        "mount": mount, "scripts": _app_scripts(product),
    }


def render_directory(*, app_base: str, site_base: str) -> str:
    """Public /tools/ directory listing every standalone Zivo product."""
    app_base, site_base = _bases(app_base, site_base)
    url = app_base + "/tools/"
    products = all_directory_products()
    groups: List[str] = []
    for item in products:
        if item["group"] not in groups:
            groups.append(item["group"])
    sections = []
    for group in groups:
        cards = "".join(
            '<a class="tl-card tl-dir-card" href="%s">'
            '<span class="tl-dir-art"><img src="%s" alt="" width="160" height="120"></span>'
            '<span class="tl-card-no">%s</span><h3>%s</h3><p>%s</p><span class="tl-dir-go">Open %s &rarr;</span></a>' % (
                _esc(p["href"]), _esc(p["icon"]), _esc(p["label"]), _esc(p["name"]), _esc(p["desc"]),
                _esc(p["name"].replace("Zivo ", "")),
            )
            for p in products if p["group"] == group
        )
        sections.append(
            '<section class="tl-section" id="%s" aria-labelledby="group-%s"><div class="tl-wrap">'
            '<div class="tl-sec-head"><span class="tl-kicker">%s</span><h2 id="group-%s">%s <em>tools.</em></h2></div>'
            '<div class="tl-cards tl-dir-grid">%s</div></div></section>' % (
                _esc(group.lower().replace(" ", "-")), _esc(group.lower().replace(" ", "-")),
                _esc(group), _esc(group.lower().replace(" ", "-")), _esc(group), cards,
            )
        )
    title = "Zivo Tools | Every standalone study and creation tool"
    desc = "Browse every standalone Zivo tool: Notes, MCQ, Audiobooks, File share, Diagrams, Number memory, Whiteboard, Writing coach, Speaking lab, Review, Practice, Vocabulary, Plan, Library, Sources, Audio lessons, Code Sense, SQL playground and Sharing."
    faq_items = [
        ("What is a standalone Zivo tool?", "A standalone Zivo tool opens at its own address with its own landing page and focused app shell, so you can use it without the full tutor workspace and jump between tools whenever you want."),
        ("Do I need a Zivo account?", "Free tools can be opened in a guest preview, and signing in with Google keeps your saved work in your own private workspace across every Zivo tool."),
        ("Are these tools connected?", "Yes. Notes, diagrams, audiobooks, sources, practice, review and the other tools share the same workspace data, so a source or card you save in one place can be used in another."),
        ("Which tool should I start with?", "Try Notes or Diagrams for creating study material, Practice or MCQ for questions, Review for spaced repetition, or File share when you just need to send a file."),
    ]
    faq_html = "".join(
        '<details%s><summary>%s</summary><p>%s</p></details>' % (" open" if i == 0 else "", _esc(q), _esc(a))
        for i, (q, a) in enumerate(faq_items)
    )
    json_graph = _entity_nodes(app_base) + [
        {
            "@type": "WebPage", "@id": url + "#page", "name": title, "url": url,
            "description": desc, "inLanguage": "en", "dateModified": "2027-01-01",
            "isPartOf": {"@id": app_base + "/#website"},
            "breadcrumb": {"@id": url + "#breadcrumb"},
            "mainEntity": {"@id": url + "#faq"},
            "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["h1", ".tl-lede"]},
        },
        {
            "@type": "BreadcrumbList", "@id": url + "#breadcrumb",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Zivo", "item": app_base + "/"},
                {"@type": "ListItem", "position": 2, "name": "Tools", "item": url},
            ],
        },
        {
            "@type": "FAQPage", "@id": url + "#faq", "isPartOf": {"@id": url + "#page"},
            "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in faq_items
            ],
        },
        {
            "@type": "ItemList", "@id": url + "#tools",
            "name": "Standalone Zivo tools",
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "name": p["name"], "url": app_base + p["href"]}
                for i, p in enumerate(products)
            ],
        },
    ]
    jsonld = _jsonld_script({"@context": "https://schema.org", "@graph": json_graph})
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f6f5f0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111310" media="(prefers-color-scheme: dark)">
<title>%(title)s</title>
<meta name="description" content="%(desc)s">
<meta name="robots" content="index,follow,max-image-preview:large,max-snippet:-1,max-video-preview:-1">
<meta name="application-name" content="Zivo">
<meta name="author" content="Zivo Learning Team">
<link rel="canonical" href="%(url)s">
<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="%(site_base)s/llms.txt">
<link rel="alternate" type="application/rss+xml" title="Zivo Blog RSS" href="%(site_base)s/blog/feed.xml">
<link rel="icon" href="/site/assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/site/assets/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/site/assets/apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Zivo">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(desc)s">
<meta property="og:url" content="%(url)s">
<meta property="og:image" content="%(app_base)s/site/assets/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="Zivo Tools - every standalone study and creation tool">
<meta property="og:locale" content="en_US">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="%(title)s">
<meta name="twitter:description" content="%(desc)s">
<meta name="twitter:image" content="%(app_base)s/site/assets/og-image.png">
<meta name="twitter:image:alt" content="Zivo Tools by Zivo">
<script>
(function () {
  var pref = 'auto';
  try { var saved = localStorage.getItem('zivo-theme'); if (saved === 'auto' || saved === 'light' || saved === 'dark') pref = saved; } catch (e) {}
  var sys = !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  var dark = pref === 'dark' || (pref === 'auto' && sys);
  var root = document.documentElement;
  root.dataset.themePref = pref;
  root.dataset.theme = dark ? 'dark' : 'light';
  var meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', dark ? '#111310' : '#f6f5f0');
})();
</script>
%(jsonld)s
<link rel="stylesheet" href="/tools/assets/tool-landing.css">
<script src="/tools/assets/tool-surface.js"></script>
</head>
<body class="tl-land" data-product="tools">
<a class="tl-skip" href="#main">Skip to content</a>
<header class="tl-top">
  <div class="tl-wrap tl-top-in">
    <button class="tl-menu-btn" type="button" data-tool-menu-toggle aria-label="Open menu" aria-expanded="false" aria-controls="tlMenu">
      <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M5 8.5h14M5 12h14M5 15.5h9"/></svg>
    </button>
    <a class="tl-brand" href="/tools/" aria-label="Zivo Tools home">
      <span class="tl-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="24" height="24"></span>
      <span class="tl-brand-zivo">zivo<i>.</i></span>
      <span class="tl-brand-prod">TOOLS</span>
    </a>
    <nav class="tl-nav" id="tlMenu" aria-label="Zivo Tools">
      <a href="#study">Study</a>
      <a href="#create">Create</a>
      <a href="#practice">Practice</a>
      <a href="#faq">FAQ</a>
      <a href="%(site_base)s/">Zivo</a>
      <div class="tl-nav-extra">
        <a class="tl-nav-cta" href="%(app_base)s/">Open Zivo</a>
        <button class="tl-nav-theme" type="button" data-tool-theme-toggle aria-label="Appearance: Auto">Appearance: <span data-tool-theme-label>Auto</span></button>
      </div>
    </nav>
    <div class="tl-top-actions">
      <button class="tl-iconbtn" type="button" data-tool-theme-toggle aria-label="Appearance: Auto" title="Appearance: Auto">
        <svg class="tl-glyph tl-glyph-sun" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="3.6"/><path d="M12 3.2v2.2M12 18.6v2.2M3.2 12h2.2M18.6 12h2.2M5.8 5.8l1.6 1.6M16.6 16.6l1.6 1.6M18.2 5.8l-1.6 1.6M7.4 16.6l-1.6 1.6"/></svg>
        <svg class="tl-glyph tl-glyph-moon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19.2 14.4A7.6 7.6 0 0 1 9.6 4.8a7.8 7.8 0 1 0 9.6 9.6Z"/></svg>
        <span class="tl-theme-label" data-tool-theme-label>Auto</span>
      </button>
      <a class="tl-btn is-primary tl-top-cta" href="%(app_base)s/">Open Zivo <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
    </div>
  </div>
</header>
<main id="main">
  <section class="tl-hero" aria-labelledby="tools-hero-title">
    <div class="tl-wrap">
      <div class="tl-hero-copy tl-hero-copy-wide">
        <p class="tl-eyebrow"><span class="tl-eyebrow-dot" aria-hidden="true"></span> Zivo Tools &#183; standalone study and creation tools</p>
        <h1 id="tools-hero-title">Every Zivo tool, <em>one address at a time.</em></h1>
        <p class="tl-lede">Notes, diagrams, audiobooks, review, practice, writing, speaking, whiteboard and more. Each tool opens on its own page with a focused shell, while sharing the same Zivo workspace when you need it.</p>
        <div class="tl-hero-cta">
          <a class="tl-btn is-primary is-big" href="#study">Browse tools <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
          <a class="tl-btn is-ghost is-big" href="%(app_base)s/">Open Zivo workspace</a>
        </div>
        <p class="tl-hero-note">Free to start &#183; Guest preview available &#183; Everything stays in your workspace</p>
      </div>
    </div>
  </section>
  %(sections)s
  <section class="tl-section tl-band" id="faq" aria-labelledby="tools-faq-title">
    <div class="tl-wrap">
      <div class="tl-sec-head"><span class="tl-kicker">Questions, answered</span><h2 id="tools-faq-title">Zivo Tools <em>FAQ.</em></h2></div>
      <div class="tl-faq-grid">%(faq)s</div>
    </div>
  </section>
  <section class="tl-final" aria-labelledby="tools-final-title">
    <div class="tl-wrap tl-final-in">
      <div>
        <span class="tl-kicker">Open Zivo</span>
        <h2 id="tools-final-title">Start with any tool.</h2>
        <p>Pick a tool above, or open the Zivo workspace to bring your sources, notes, review queue and tutor together.</p>
      </div>
      <div class="tl-final-actions">
        <a class="tl-btn is-light is-big" href="%(app_base)s/">Open Zivo workspace <span class="tl-btn-chip" aria-hidden="true">&rarr;</span></a>
        <a class="tl-btn is-glass is-big" href="/notes/">Explore Notes</a>
      </div>
    </div>
  </section>
</main>
<footer class="tl-foot">
  <div class="tl-wrap tl-foot-in">
    <div class="tl-foot-brand">
      <span class="tl-foot-lockup"><img src="/site/assets/favicon.svg" alt="" width="20" height="20"><span>zivo<i>.</i></span> <b>/</b> TOOLS</span>
      <p>Standalone tools by Zivo.</p>
    </div>
    <nav class="tl-foot-links" aria-label="Zivo Tools footer">
      <a href="/tools/">All tools</a>
      <a href="/notes/">Zivo Notes</a>
      <a href="/mcq/">Zivo MCQ</a>
      <a href="/audiobooks/">Zivo Audiobooks</a>
      <a href="/file-share/">File share</a>
      <a href="%(site_base)s/">Zivo</a>
      <a href="%(site_base)s/privacy/">Privacy</a>
      <a href="%(site_base)s/terms/">Terms</a>
    </nav>
    <span class="tl-foot-note">A Zivo family</span>
  </div>
</footer>
</body>
</html>
""" % {
        "title": _esc(title), "desc": _esc(desc), "url": _esc(url), "app_base": _esc(app_base),
        "site_base": _esc(site_base), "jsonld": jsonld, "sections": "\n".join(sections),
        "faq": faq_html,
    }


if __name__ == "__main__":
    print(render_landing("diagrams", app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
