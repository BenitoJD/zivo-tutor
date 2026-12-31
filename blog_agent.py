#!/usr/bin/env python3
"""Zivo Blog editorial agent: research the web, plan, write and publish guides on learning, education technology and study methods.

Pipeline (same shape as the Gracewood Industry content agent):
  1. Pick the next unused idea from the curated editorial backlog (or let the
     planner choose a timely angle from it) and research it through Zivo's
     keyless ``web_research.py`` helper (Bing RSS, SearXNG, Wikipedia, safe
     page reading and BM25 excerpts).
  2. Ask Pi (the only LLM runtime in Zivo) for a structured topic plan, then
     for a 1100-1600 word article in strict JSON, using only the supplied
     research sources.
  3. Validate the draft with ``blog_site.validate_post`` (bounded fields,
     safe blocks, word count, allowed source URLs, no em or en dashes),
     retry once with the exact errors, and store ``blog_content/posts/<slug>.json``.
  4. Render ``site/blog/`` (article pages, index, cover art, RSS, JSON
     manifest) and update the managed Blog entries in ``site/sitemap.xml``
     and ``site/llms.txt``.

Scheduling dedupe: ``blog_content/state.json`` records successful slot
occurrences (e.g. ``2026-12-26:morning``) and a run log so a slot is created
once even if the run is retried or the post is later deleted. ``--force``
creates another post for the slot; ``--count N`` creates a batch of fresh
posts (for seeding or editorial catch-up).

CLI examples:
  python3 blog_agent.py --slot morning
  python3 blog_agent.py --topic "How AI tutors support exam preparation"
  python3 blog_agent.py --open
  python3 blog_agent.py --mock --slot morning --draft
  python3 blog_agent.py --count 4
  python3 blog_agent.py --render-only
  python3 blog_agent.py --publish-draft my-post-slug
  python3 blog_agent.py --list-backlog
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Iterable
from zoneinfo import ZoneInfo

import blog_images
import blog_site
import web_research

ROOT = Path(__file__).resolve().parent
SITE_DIR = blog_site.SITE_DIR
CONTENT_DIR = blog_site.CONTENT_DIR
POSTS_DIR = blog_site.POSTS_DIR
PROMPT_FILE = ROOT / "harness" / "prompts" / "blog_system.md"
DEFAULT_TIMEZONE = os.environ.get("ZIVO_BLOG_TIMEZONE", blog_site.DEFAULT_TIMEZONE)
SLOT_HOURS = {"morning": 6, "evening": 18}
DEFAULT_RESEARCH_PAGES = int(os.environ.get("ZIVO_BLOG_RESEARCH_PAGES", "4") or "4")
DEFAULT_CONTEXT_CHARS = int(os.environ.get("ZIVO_BLOG_RESEARCH_CHARS", "24000") or "24000")
DEFAULT_THINKING = os.environ.get("ZIVO_BLOG_THINKING", "medium") or "medium"
MAX_PLAN_ATTEMPTS = 2
MAX_WRITE_ATTEMPTS = 3
RUNS_KEEP = 300

BLOCKED_DOMAINS = (
    "facebook.com", "instagram.com", "pinterest.", "tiktok.com", "x.com", "twitter.com",
    "amazon.", "youtube.com", "linkedin.com", "reddit.com", "play.google.com", "apps.apple.com",
)
# Only these source families are treated as citable research. Search results from
# unknown blogs, content farms, app landing pages and affiliate URLs are treated
# as leads, never as approved sources; if none pass, the writer produces a
# source-free guide from well-established general study advice.
TRUSTED_SOURCE_DOMAINS = (
    "wikipedia.org", "wikimedia.org", "wikidata.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov",
    "nih.gov", "cdc.gov", "who.int", "apa.org", "psychologicalscience.org", "sagepub.com",
    "springer.com", "springerlink.com", "sciencedirect.com", "nature.com", "science.org",
    "cell.com", "tandfonline.com", "wiley.com", "frontiersin.org", "openstax.org",
    "khanacademy.org", "edutopia.org", "learningscientists.org", "retrievalpractice.org",
    "fs.blog", "nesslabs.com", "zivo.fyi", "fluentin3months.com", "duolingo.com",
    "bookriot.com", "sive.rs", "scotthyoung.com", "collegeinfogeek.com", "effectiviology.com",
    "ted.com", "npr.org", "bbc.com", "bbc.co.uk", "theguardian.com", "nytimes.com",
    "economist.com", "scientificamerican.com", "newscientist.com", "edsurge.com",
    "insidehighered.com", "edscoop.com", "the74million.org", "chronicle.com",
    "timeshighereducation.com", "technologyreview.com", "hbr.org", "coursera.org",
    "edx.org", "educationendowmentfoundation.org.uk", "edweek.org", "hechingerreport.org",
    "unesco.org", "oecd.org", "code.org", "commonsensemedia.org", "arxiv.org", "ssrn.com",
    "worldbank.org", "unicef.org", "iste.org", "joanganzcooneycenter.org", "naeyc.org",
    "chalkbeat.org",
)
TRUSTED_SOURCE_SUFFIXES = (".edu", ".gov", ".mil", ".ac.uk", ".org.uk", ".gov.uk", ".ac.nz", ".edu.au",
                           ".edu.in", ".ac.in", ".int")
RELEVANCE_TERMS = (
    "learn", "study", "studying", "memory", "remember", "recall", "retrieval", "spaced",
    "repetition", "flashcard", "flashcards", "exam", "revise", "revision", "note", "notes",
    "teaching", "tutor", "tutoring", "education", "student", "students", "school", "college",
    "university", "practice", "focus", "attention", "reading", "comprehension", "language",
    "vocabulary", "mnemonic", "quiz", "test", "cognitive", "brain", "forgetting", "interleaving",
    "feynman", "neuroscience", "classroom", "teacher", "homework", "curriculum", "ai tutor",
    "artificial intelligence", "chatgpt", "anki",
)


class AgentError(RuntimeError):
    """A blog agent step failed after its retries."""


class ResearchUnavailable(AgentError):
    """Web research returned no usable signals or excerpts."""


def _idea(slug: str, title: str, category: str, angle: str, queries: List[str],
          keywords: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        "slug": slug,
        "title": title,
        "category": category,
        "angle": angle,
        "queries": queries,
        "keywords": keywords or [],
    }


# Curated editorial backlog: broad learning-science and study-practice search
# intent, then AI-learning and Zivo guides. Slugs also seed dedupe so an idea
# is not written twice, even if an LLM picks a slightly different title.
EDITORIAL_BACKLOG: List[Dict[str, Any]] = [
    # Seed articles that ship with the blog on day one.
    _idea("how-to-learn-faster", "How to Learn Faster: 9 Evidence-Based Techniques That Actually Work", "learning-science",
          "A practical roundup of the highest-leverage study techniques with a clear 'try this today' action for each.",
          ["how to learn faster evidence based study techniques", "best study methods active recall spaced repetition"]),
    _idea("active-recall-vs-rereading", "Active Recall vs Rereading: Why Testing Yourself Beats Highlighting", "learning-science",
          "Explain the testing effect in plain language and show a five-minute recall routine that replaces passive review.",
          ["active recall vs rereading testing effect", "retrieval practice study technique evidence"]),
    _idea("spaced-repetition-schedule", "Spaced Repetition: A Simple Review Schedule That Sticks", "study-systems",
          "Give a concrete review calendar and explain how forgetting curves make spaced review efficient.",
          ["spaced repetition schedule intervals study", "spaced practice forgetting curve evidence"]),
    _idea("feynman-technique", "The Feynman Technique, Step by Step (With a Simple Example)", "learning-science",
          "Walk through the four Feynman steps with a worked example and show where learners go wrong.",
          ["Feynman technique steps example", "explain a topic simply self explanation study"]),
    _idea("how-to-study-for-exams-without-cramming", "How to Study for Exams Without Cramming: A 7-Day Plan", "exam-prep",
          "A realistic one-week plan that balances recall, practice questions, rest and final review.",
          ["how to study for exams without cramming", "7 day study plan exam revision active recall"]),
    _idea("interleaving-study-technique", "Interleaving: Why Mixing Topics Makes Learning Stick", "learning-science",
          "Explain blocked versus interleaved practice, when mixing helps and how to start without frustrating yourself.",
          ["interleaving study technique evidence", "blocked vs interleaved practice learning"]),
    _idea("ai-tutor-vs-chatbot-for-studying", "AI Tutor vs Chatbot: How to Use AI So You Actually Learn", "ai-learning",
          "Contrast an answer machine with a tutoring loop: explain, check, retrieve, apply, review.",
          ["AI tutor vs chatbot for studying", "how to use AI to study effectively without cheating"]),
    _idea("how-to-make-flashcards-that-work", "How to Make Flashcards That Work (Rules, Examples and Mistakes)", "study-systems",
          "Show what makes a good atomic flashcard, how to write cloze cards and when to retire a card.",
          ["how to make effective flashcards", "flashcard best practices active recall"]),
    _idea("how-to-take-study-notes", "How to Take Study Notes That Actually Help You Remember", "study-systems",
          "Turn notes from a transcript into prompts, summaries and questions that support later recall.",
          ["how to take effective study notes", "Cornell notes active recall study notes"]),
    _idea("how-to-remember-what-you-read", "How to Remember What You Read: 7 Habits for Deeper Recall", "learning-science",
          "Practical reading habits: ask questions before reading, pause to recall, explain back and review later.",
          ["how to remember what you read", "reading comprehension memory retention study habits"]),
    _idea("how-to-make-a-study-plan", "How to Make a Study Plan You Will Actually Follow", "exam-prep",
          "A weekly planning method built from real study blocks, priorities and a five-minute review.",
          ["how to make a study plan that works", "weekly study schedule template students"]),
    _idea("forgetting-curve", "The Forgetting Curve (and How to Beat It)", "learning-science",
          "Explain Ebbinghaus, why forgetting is normal and how retrieval plus spacing keeps memories accessible.",
          ["forgetting curve Ebbinghaus explained", "how to beat the forgetting curve"]),
    _idea("how-to-focus-while-studying", "How to Focus While Studying: 8 Practical Ways to Start Deep Work", "study-systems",
          "Environment, phone friction, short timers and active tasks that make starting easier.",
          ["how to focus while studying", "study focus tips deep work students"]),
    _idea("how-to-study-out-loud", "How to Study Out Loud: Why Talking Through Ideas Works", "learning-science",
          "Connect self-explanation and the generation effect to spoken study methods you can try.",
          ["how to study out loud self explanation", "talking through ideas improves learning"]),
    _idea("turn-notes-into-study-system-zivo", "Turn Your Notes Into a Study System With Zivo", "zivo-guides",
          "Step-by-step walkthrough from uploading notes to getting a quick check, diagrams and review reminders.",
          ["how to turn notes into study guide flashcards quiz", "AI study workspace upload notes quiz"]),
    _idea("how-to-study-with-ai-tutor", "How to Study With an AI Tutor (Without Letting It Do the Thinking)", "ai-learning",
          "Prompt patterns that ask for hints, checks and explanations instead of finished answers.",
          ["how to study with an AI tutor", "AI tutor study prompts active learning"]),
    _idea("how-to-remember-numbers-peg-system", "How to Remember Numbers: The 00 to 99 Peg System", "zivo-guides",
          "Explain the major-system style digit-to-letter code and a simple 00-99 pegs story method with examples.",
          ["remember numbers peg system major system", "how to memorize numbers 00-99 mnemonic"]),
    _idea("how-to-learn-a-language-faster", "How to Learn a Language Faster: A Routine That Fits Your Day", "study-systems",
          "Combine comprehensible input, spaced vocabulary and short speaking drills into a weekly routine.",
          ["how to learn a language faster routine", "language learning spaced repetition vocabulary speaking"]),
    _idea("how-to-use-ai-tutor-for-exam-prep", "How to Use an AI Tutor for Exam Prep Without Over-Reliance", "exam-prep",
          "Use AI to generate practice questions, mark your reasoning and plan revision, while keeping retrieval real.",
          ["AI tutor exam prep practice", "how to use AI to revise for exams effectively"]),
    _idea("how-to-study-with-audiobooks", "How to Study With Audiobooks and Audio Lessons", "zivo-guides",
          "When listening helps, how to follow along, and how to take a recall check after a chapter.",
          ["how to study with audiobooks", "audio learning study tips retention"]),
    _idea("zivo-vs-anki-for-spaced-review", "Zivo vs Anki: Where Spaced Review Fits Best", "zivo-guides",
          "An honest comparison of dedicated flashcard apps and a tutor that turns explanations into review items.",
          ["Anki vs AI tutor spaced repetition", "best spaced repetition app for students"]),
    _idea("how-to-revise-with-past-papers", "How to Revise With Past Papers (and Mark Your Own Work)", "exam-prep",
          "A loop for timed practice, marking, an error log and targeted re-study.",
          ["how to revise with past papers", "past paper practice marking study technique"]),
    _idea("why-highlighting-does-not-work", "Why Highlighting Does Not Work (and What to Do Instead)", "learning-science",
          "Explain the fluency illusion behind rereading and highlighting, and swap it for retrieval tasks.",
          ["why highlighting does not work studying", "fluency illusion rereading study"]),
    _idea("how-to-reduce-exam-anxiety-with-preparation", "How to Reduce Exam Anxiety by Studying Smarter", "exam-prep",
          "Use predictable practice, sleep timing and realistic mocks to lower uncertainty without clinical claims.",
          ["exam anxiety study preparation", "how to feel less anxious before exams"]),
    _idea("how-to-memorize-long-answers", "How to Memorize Long Answers Without Rote Learning", "exam-prep",
          "Turn long answers into a key-point skeleton, cues and repeated blank-page retrieval.",
          ["how to memorize long answers for exams", "blank page retrieval method study"]),
    _idea("what-is-retrieval-practice", "What Is Retrieval Practice? A Beginner's Guide", "learning-science",
          "Define retrieval practice, separate it from recognition, and give three low-effort ways to start.",
          ["what is retrieval practice beginner guide", "retrieval practice examples students"]),
    _idea("how-to-study-math-effectively", "How to Study Math: Practice, Examples and Error Logs", "study-systems",
          "Move from reading worked examples to self-testing, blocking trouble spots and tracking mistakes.",
          ["how to study math effectively", "math study techniques worked examples practice"]),
    _idea("how-to-study-science-effectively", "How to Study Science: From Definitions to Causal Models", "study-systems",
          "Explain, draw, predict and quiz cycles for biology, chemistry and physics chapters.",
          ["how to study science effectively", "science revision active recall diagrams"]),
    _idea("how-to-study-programming-concepts", "How to Study Programming Concepts Without Tutorial Hell", "study-systems",
          "Use retrieval, tiny builds, code review puzzles and spaced checks to turn tutorials into skill.",
          ["how to learn programming without tutorial hell", "coding interview study plan practice"]),
    _idea("how-to-take-a-break-from-studying", "How to Take a Break From Studying Without Losing Momentum", "study-systems",
          "Rest that restores attention, a light review habit and returning to work after a gap.",
          ["how to take a break from studying", "study break routine productivity"]),
    _idea("how-to-study-for-multiple-choice", "How to Study for Multiple-Choice Exams", "exam-prep",
          "Practice recall, compare close options and use misconception checks instead of recognition only.",
          ["how to study for multiple choice exams", "multiple choice exam revision strategy"]),
    _idea("how-to-write-study-summaries", "How to Write Study Summaries That Help Recall", "study-systems",
          "Write from memory first, compress to key claims and examples, and keep the summary as a question sheet.",
          ["how to write study summaries", "summary notes study technique"]),
    _idea("dual-coding-study-technique", "Dual Coding: How Words and Pictures Help You Remember", "learning-science",
          "Explain dual coding honestly: why drawing supports memory, how to avoid decorative diagrams and how to sketch a concept.",
          ["dual coding study technique", "drawing to learn dual coding evidence"]),
    _idea("how-to-use-mind-maps-for-studying", "How to Use Mind Maps for Studying (Without Copying the Textbook)", "study-systems",
          "Build a map from memory, connect ideas with relationships and turn branches into quiz prompts.",
          ["how to use mind maps for studying", "mind map active recall study"]),
    _idea("how-to-remember-vocabulary", "How to Remember Vocabulary in a New Language", "study-systems",
          "Choose high-frequency words, add context sentences, test recall and review on a spaced schedule.",
          ["how to remember vocabulary new language", "flashcards vocabulary spaced repetition"]),
    _idea("how-to-study-history", "How to Study History: Timelines, Causes and Evidence", "study-systems",
          "Use cause and consequence chains, timeline recall and source questions to organize facts.",
          ["how to study history effectively", "history revision timeline cause and effect"]),
    _idea("how-to-study-chemistry", "How to Study Chemistry: Reactions, Mechanisms and Calculations", "study-systems",
          "Separate recall of facts from problem practice and use prediction checks before reading solutions.",
          ["how to study chemistry effectively", "chemistry revision active recall practice"]),
    _idea("how-to-study-biology", "How to Study Biology: Diagrams, Processes and Recall", "study-systems",
          "Turn processes into recallable steps, draw from memory and test definitions in context.",
          ["how to study biology effectively", "biology revision active recall diagrams"]),
    _idea("how-to-study-for-coding-interviews", "How to Study for Coding Interviews With Spaced Practice", "exam-prep",
          "Patterns, retrieval, timed mock problems and reflection notes instead of grinding new problems.",
          ["how to study for coding interviews", "coding interview patterns spaced practice"]),
    _idea("how-to-build-a-study-habit", "How to Build a Study Habit That Survives Busy Weeks", "study-systems",
          "Habit cues, minimum viable sessions and weekly review without guilt or streak pressure.",
          ["how to build a study habit", "daily study routine consistency tips"]),
    _idea("how-to-use-progress-tests", "How to Use Progress Tests to Catch Blind Spots", "learning-science",
          "Mix old and new topics in a short self-test and use the misses to plan the next week.",
          ["progress test study technique", "self testing study blind spots"]),
    _idea("how-to-study-with-diagrams", "How to Study With Diagrams (and When Not To)", "learning-science",
          "Use diagrams for processes, structures and comparisons, and ask yourself to redraw them from memory.",
          ["how to study with diagrams", "diagramming study technique learning"]),
    _idea("how-to-study-in-short-sessions", "How to Study in Short Sessions: Making 15 Minutes Count", "study-systems",
          "Design short recall-first sessions for commutes, breaks and busy days.",
          ["how to study in short sessions", "15 minute study routine"]),
    _idea("how-to-read-a-textbook-chapter", "How to Read a Textbook Chapter So You Remember It", "learning-science",
          "Preview headings, turn them into questions, read in chunks and close the book to recall.",
          ["how to read a textbook chapter effectively", "SQ3R reading method study"]),
    _idea("how-to-study-for-open-book-exams", "How to Study for Open-Book Exams", "exam-prep",
          "Build a findable index, practice application prompts and avoid relying on looking things up.",
          ["how to study for open book exams", "open book exam preparation tips"]),
    _idea("how-to-remember-formulas", "How to Remember Formulas (Without Losing the Meaning)", "learning-science",
          "Understand units and derivations, store cues and practice recalling formulas by writing them from memory.",
          ["how to remember formulas for exams", "memorize math physics formulas"]),
    _idea("how-to-study-with-a-friend", "How to Study With a Friend Without Wasting the Session", "study-systems",
          "Teach back, quiz each other and compare wrong answers with a simple session structure.",
          ["how to study with a friend", "group study techniques active recall"]),
    _idea("how-to-use-a-study-timer", "How to Use a Study Timer Without Letting It Run Your Session", "study-systems",
          "Choose between short sprints and longer blocks, define a concrete task for each block and stop cleanly.",
          ["how to use a study timer", "pomodoro study method tips"]),
    _idea("how-to-study-ethics-and-law", "How to Study Ethics, Law and Definition-Heavy Subjects", "study-systems",
          "Organize rules into scenarios, use case comparisons and quiz boundaries between similar terms.",
          ["how to study law effectively", "how to study ethics definitions exam"]),
    _idea("how-to-study-economics", "How to Study Economics: Models, Graphs and Applications", "study-systems",
          "Explain assumptions, draw graphs from memory and test predictions on short scenarios.",
          ["how to study economics effectively", "economics revision graphs active recall"]),
    _idea("how-to-study-psychology", "How to Study Psychology: Studies, Terms and Critiques", "study-systems",
          "Organize studies by question, method and finding, and practice concise explanation answers.",
          ["how to study psychology effectively", "psychology revision studies active recall"]),
    _idea("how-to-prepare-for-a-viva", "How to Prepare for a Viva or Oral Exam", "exam-prep",
          "Rehearse spoken explanations, predict follow-up questions and practice defending reasoning.",
          ["how to prepare for a viva", "oral exam preparation tips"]),
    _idea("how-to-study-in-a-group", "How to Run a Study Group That Actually Teaches Everyone", "study-systems",
          "Rotate explainer roles, use timed recall rounds and end with a shared confusion list.",
          ["how to run a study group", "group study session structure"]),
    _idea("how-to-learn-from-mistakes", "How to Learn From Mistakes: Build an Error Log", "study-systems",
          "Capture the error type, the missing idea and a fresh self-test question for each mistake.",
          ["how to learn from study mistakes", "error log exam revision"]),
    _idea("how-to-use-practice-questions", "How to Use Practice Questions Without Burning Through Them", "exam-prep",
          "Attempt before checking, mark reasoning, space repeats and treat each error as a lesson.",
          ["how to use practice questions effectively", "practice questions study technique"]),
    _idea("how-to-study-advanced-mathematics", "How to Study Advanced Mathematics: Definitions, Proofs and Problems", "study-systems",
          "Recall definitions, reconstruct proofs and separate problem-solving practice from reading solutions.",
          ["how to study advanced mathematics", "how to learn proofs math"]),
    _idea("how-to-study-data-science", "How to Study Data Science: Concepts, Code and Judgement", "study-systems",
          "Balance conceptual retrieval, small projects and explaining trade-offs out loud.",
          ["how to study data science", "learn data science efficiently"]),
    _idea("how-to-study-for-certifications", "How to Study for Professional Certifications While Working", "exam-prep",
          "Plan around limited energy, use short retrieval sessions and protect one longer weekly block.",
          ["how to study for certification while working", "professional certification study plan"]),
    _idea("how-to-remember-dates-and-events", "How to Remember Dates and Events for History Exams", "learning-science",
          "Build mini timelines, link people to causes and practice blank timeline recall.",
          ["how to remember history dates", "memorize dates timeline study"]),
    _idea("how-to-study-foreign-language-grammar", "How to Study Grammar Without Getting Stuck in Rules", "study-systems",
          "Use examples first, sentence transformation drills and short speaking checks to make grammar usable.",
          ["how to study grammar in a new language", "language grammar practice tips"]),
    _idea("how-to-prepare-for-exams-in-two-weeks", "How to Prepare for Exams in Two Weeks", "exam-prep",
          "Prioritise high-yield material, alternate practice tests and recall, and keep a light review calendar.",
          ["how to prepare for exams in two weeks", "two week exam revision plan"]),
    _idea("how-to-use-voice-notes-for-studying", "How to Use Voice Notes for Studying", "zivo-guides",
          "Record short spoken recaps, ask recall questions aloud and turn a walk into active recall.",
          ["voice notes for studying", "oral recall study method"]),
    _idea("how-to-study-with-ai-generated-questions", "How to Use AI-Generated Practice Questions Safely", "ai-learning",
          "Generate questions, verify them against notes, answer before reading explanations and use misses as review cues.",
          ["AI generated practice questions study", "how to use AI quizzes for studying"]),
    _idea("how-to-learn-any-topic-in-a-weekend", "How to Learn a New Topic in a Weekend (Without Fooling Yourself)", "learning-science",
          "Scope a weekend primer, alternate explanation and recall, and end with a short teach-back.",
          ["how to learn a new topic in a weekend", "weekend learning plan"]),
    _idea("how-to-check-if-you-actually-know-something", "How to Check If You Actually Know Something", "learning-science",
          "Use blank-page recall, teach-back and new applications to test real understanding versus familiarity.",
          ["how to test if you really know something", "metacognition study self testing"]),
    _idea("how-to-use-example-problems-in-math", "How to Use Worked Examples Without Copying Them", "learning-science",
          "Study examples, fade the solution steps and solve fresh problems from scratch.",
          ["worked examples study technique", "how to learn from math examples"]),
    _idea("how-to-stay-consistent-with-study", "How to Stay Consistent With Studying When Motivation Drops", "study-systems",
          "Lower friction, define tiny sessions and schedule review days instead of chasing motivation.",
          ["how to stay consistent studying", "study motivation consistency habits"]),
    _idea("how-to-study-on-a-commute", "How to Study on a Commute", "study-systems",
          "Use audio, vocab recall and short mental quizzes without pretending you can do deep reading on a bus.",
          ["how to study on a commute", "commute study routine"]),
    _idea("how-to-teach-back-a-concept", "How to Teach Back a Concept (and Catch Your Own Gaps)", "learning-science",
          "Explain to a pretend student, notice missing links and re-study only the gaps.",
          ["teach back method study", "learning by teaching technique"]),
    _idea("how-to-use-past-mistakes-to-plan-revision", "How to Turn Old Mistakes Into a Revision Plan", "exam-prep",
          "Sort mistakes by cause, choose a practice task for each and re-test after a delay.",
          ["revision plan from mistakes", "error log study"]),
    _idea("how-to-study-when-tired", "How to Study When You Are Tired", "study-systems",
          "Choose lower-effort retrieval, short vocabulary review and rest, and avoid pretending passive reading will stick.",
          ["how to study when tired", "low energy study tips"]),
    _idea("how-to-learn-from-lectures", "How to Learn From Lectures Before and After Class", "study-systems",
          "Preview key terms, take sparse cues, ask recall questions right after and review within a day.",
          ["how to learn from lectures", "lecture note taking active recall"]),
    _idea("how-to-study-with-ai-safely", "How to Study With AI Without Breaking Academic Honesty", "ai-learning",
          "Use AI for hints, checks and explanations, keep your own attempts and follow your school rules.",
          ["how to use AI for studying ethically", "academic integrity AI study"]),
    _idea("how-to-prepare-for-math-exams", "How to Prepare for Math Exams: Practice, Proof and Time", "exam-prep",
          "Use timed problem sets, error journals and blank-formula recall in the final week.",
          ["how to prepare for math exams", "math exam revision plan"]),
    _idea("how-to-study-in-45-minute-blocks", "How to Study in 45-Minute Blocks", "study-systems",
          "Break a block into warm-up recall, focused practice and a close-out summary.",
          ["45 minute study block", "study session structure"]),
    _idea("how-to-remember-scientific-names", "How to Remember Scientific Names and Terminology", "learning-science",
          "Break terms into roots, build examples, use image cues and test recall in both directions.",
          ["how to remember scientific names", "memorize medical terminology roots"]),
    _idea("how-to-study-engineering-concepts", "How to Study Engineering: Models, Units and Problem Patterns", "study-systems",
          "Tie formulas to units and physical meaning, practice pattern recognition and explain assumptions aloud.",
          ["how to study engineering effectively", "engineering exam study tips"]),
    _idea("how-to-learn-coding-syntax", "How to Learn Coding Syntax Faster", "study-systems",
          "Write from memory, use spaced drill cards for syntax and keep projects just beyond comfort.",
          ["how to learn coding syntax faster", "programming syntax practice"]),
    _idea("how-to-prepare-for-interviews-with-ai", "How to Prepare for Interviews With an AI Mock Partner", "ai-learning",
          "Turn interview topics into spoken explanations, follow-up questions and feedback loops.",
          ["AI mock interview practice", "how to prepare for interviews with AI"]),
    _idea("how-to-study-medical-terminology", "How to Study Medical Terminology", "study-systems",
          "Use roots, prefixes, suffixes, examples and bidirectional flashcards.",
          ["how to study medical terminology", "medical terminology flashcards"]),
    _idea("how-to-learn-history-causes", "How to Study Causes and Consequences in History", "learning-science",
          "Build causal chains, compare factors and practice short argument paragraphs.",
          ["how to study history causes", "history essay revision technique"]),
    _idea("how-to-be-a-better-test-taker", "How to Be a Better Test Taker", "exam-prep",
          "Plan pacing, read questions actively, mark reasoning and practice under realistic conditions.",
          ["how to be a better test taker", "test taking strategies exams"]),
    _idea("how-to-study-on-a-phone", "How to Study on a Phone Without Getting Distracted", "study-systems",
          "Use a single offline review deck, notifications off and short intended sessions.",
          ["how to study on phone without distraction", "mobile study routine"]),
    _idea("how-to-learn-from-books", "How to Learn From Books: Read, Recall, Apply", "learning-science",
          "A simple note-and-recall loop for nonfiction books so ideas survive past the last page.",
          ["how to learn from books", "book notes retention study"]),
    _idea("how-to-use-studying-with-a-tutor", "How to Get the Most From a Tutoring Session", "zivo-guides",
          "Bring a specific topic, attempt first, ask for a hint ladder and leave with one review task.",
          ["how to get the most from tutoring", "tutoring session preparation"]),
    _idea("how-to-remember-what-you-learn-in-a-course", "How to Remember What You Learn in an Online Course", "study-systems",
          "Turn each lesson into a check question, a small output and a spaced review slot.",
          ["how to remember online course material", "online course study tips"]),
    _idea("how-to-study-computer-science-theory", "How to Study Computer Science Theory", "study-systems",
          "Explain algorithms from memory, trace examples and connect proofs and complexity to practice.",
          ["how to study computer science theory", "algorithms study plan active recall"]),
    _idea("how-to-avoid-fake-studying", "How to Avoid Fake Studying (and Spot It Early)", "learning-science",
          "Identify passive tasks being mistaken for learning, then replace them with a retrieval check.",
          ["fake studying signs", "passive vs active studying"]),
    _idea("how-to-study-for-essay-exams", "How to Study for Essay Exams", "exam-prep",
          "Build thesis banks, practice timed outlines and explain examples from memory.",
          ["how to study for essay exams", "essay exam revision plan"]),
    _idea("how-to-use-a-second-brain-for-students", "How to Build a Student Second Brain Without Over-Organizing", "study-systems",
          "Keep notes searchable, write one-line summaries and turn saved notes into questions.",
          ["student second brain notes", "how to organize study notes"]),
    _idea("how-to-study-for-aptitude-tests", "How to Study for Aptitude and Reasoning Tests", "exam-prep",
          "Timed micro-sets, pattern logs and error analysis for quantitative and reasoning rounds.",
          ["aptitude test preparation", "reasoning test study plan"]),
    _idea("how-to-feel-prepared-for-an-exam", "How to Feel Prepared for an Exam (Without Endless Revision)", "exam-prep",
          "Use readiness checks, a stop rule and a calm final review plan instead of anxiety-driven cramming.",
          ["how to feel prepared for exam", "exam readiness checklist"]),
    _idea("how-to-study-with-spaced-repetition-apps", "How to Get the Most From Spaced Repetition Apps", "study-systems",
          "Write good cards, review daily in short sessions and retire leeches into explanations.",
          ["how to use spaced repetition apps", "Anki study tips"]),
    _idea("how-to-learn-vocabulary-from-reading", "How to Learn Vocabulary From Reading", "learning-science",
          "Choose useful words, write context sentences and schedule short recall checks.",
          ["learn vocabulary from reading", "reading vocabulary retention"]),
    _idea("how-to-study-multiple-subjects", "How to Study Multiple Subjects Without Dropping Any", "study-systems",
          "Rotate subjects across the week, alternate topics in review and keep a simple weekly map.",
          ["how to study multiple subjects", "study schedule for many subjects"]),
    _idea("how-to-use-feedback-on-assignments", "How to Use Feedback on Assignments to Improve", "learning-science",
          "Turn feedback into one concrete change, try it on a new task and check the result.",
          ["how to use teacher feedback to improve", "feedback study technique"]),
    _idea("how-to-study-for-class-10-exams", "How to Study for Class 10 Exams Without Burnout", "exam-prep",
          "Balance board-style practice, short recall sessions, sleep and a simple weekly plan.",
          ["how to study for class 10 exams", "class 10 study plan revision"]),
    _idea("how-to-study-for-class-12-exams", "How to Study for Class 12 Exams in the Final Months", "exam-prep",
          "Build a chapter-weighted revision plan with practice papers, recall and regular review.",
          ["how to study for class 12 exams", "class 12 revision plan"]),
    _idea("how-to-study-for-college-finals", "How to Study for College Finals", "exam-prep",
          "Use a two-week plan that rotates subjects, tests recall and includes past papers.",
          ["how to study for college finals", "college final exam study plan"]),
    _idea("how-to-study-for-competitive-exams", "How to Study for Competitive Exams While Working", "exam-prep",
          "Weekly planning around limited hours, current-affairs recall and timed mock tests.",
          ["competitive exam study plan working professionals", "how to prepare for competitive exams"]),
    _idea("how-to-study-for-upsc-style-exams", "How to Study for Long Syllabus Exams Like UPSC", "exam-prep",
          "Prioritise limited sources, use active recall notes, answer writing and weekly review.",
          ["UPSC study plan active recall", "how to study long syllabus exam"]),
    _idea("how-to-make-notes-for-revision", "How to Make Revision Notes You Will Actually Use", "study-systems",
          "Condense from memory, keep one page per topic and turn headings into recall questions.",
          ["how to make revision notes", "revision notes study technique"]),
    _idea("how-to-study-without-a-tutor", "How to Study Without a Tutor", "learning-science",
          "Self-questioning, sources, checks and feedback loops for independent learners.",
          ["how to study without a tutor", "self directed learning study tips"]),
    _idea("how-to-build-a-revision-timetable", "How to Build a Revision Timetable That Leaves Room to Rest", "exam-prep",
          "Plan by priority and energy, add blank buffers and review the week each Sunday.",
          ["how to build a revision timetable", "realistic exam revision schedule"]),
    _idea("how-to-study-ecology-and-environment", "How to Study Ecology and Environment Topics", "study-systems",
          "Connect cycles, processes and examples with diagram recall and comparison tables.",
          ["how to study ecology environment", "environment topics exam revision"]),
    _idea("how-to-use-diagrams-to-explain-concepts", "How to Explain a Concept With a Diagram", "zivo-guides",
          "Step-by-step: pick the model, label the parts, predict a change and explain the figure.",
          ["explain concept with diagram", "visual explanation study method"]),
    _idea("how-to-study-with-zivo-diagrams", "How to Study With Diagrams in Zivo", "zivo-guides",
          "How to ask for a diagram, use tap-a-part explanations and redraw it from memory.",
          ["Zivo diagrams study", "study with diagrams AI"]),
    _idea("how-to-use-zivo-review-queue", "How to Use Zivo's Review Queue for Spaced Repetition", "zivo-guides",
          "Understand Again, Hard, Good, Easy and build a daily ten-minute review habit.",
          ["spaced repetition review queue app", "daily review study habit"]),
    _idea("how-to-use-zivo-notes-studio", "How to Turn a Lecture Into Notes, Flashcards and a Quiz in Zivo", "zivo-guides",
          "Walkthrough of Notes studio outputs, editing and export to study blocks.",
          ["notes to flashcards quiz generator study", "lecture notes study tool"]),
    _idea("how-to-use-zivo-audiobooks", "How to Study With Zivo Audiobooks and Audio Lessons", "zivo-guides",
          "Turn reading into listening, use study edition chapters and take quick checks.",
          ["study with audiobook app", "audio lessons study tool"]),
    _idea("how-to-use-zivo-number-memory", "How to Remember Numbers With Zivo's Peg System", "zivo-guides",
          "Encode any number into a story, practise the 00-99 pegs and send stories to review.",
          ["number memory peg system app", "how to remember phone numbers"]),
    _idea("how-to-use-zivo-writing-coach", "How to Use Zivo's Writing Coach to Improve Your Answers", "zivo-guides",
          "Ask for structure feedback, rewrite from memory and keep one clear improvement per draft.",
          ["writing coach feedback study", "how to improve exam answers"]),
    _idea("how-to-use-zivo-oral-recall", "How to Practise Oral Recall in Zivo", "zivo-guides",
          "Speak a full explanation, compare with the rubric and re-explain the missing pieces.",
          ["oral recall study method", "speaking practice recall"]),
    _idea("how-to-use-zivo-sources-shelf", "How to Organize Sources and Notes in Zivo", "zivo-guides",
          "Use collections and ranked passages to keep course files usable when it is time to revise.",
          ["study source organizer", "organize study documents"]),
    _idea("how-to-use-zivo-practice-packs", "How to Use Practice Question Packs in Zivo", "zivo-guides",
          "Turn a topic or PDF into a quiz pack, review misses and re-enter missed questions into review.",
          ["quiz pack generator study", "practice questions from notes"]),
    _idea("how-to-use-zivo-mock-exams", "How to Use Mock Exams in Zivo", "zivo-guides",
          "Run a timed exam, review by question and add misses to your review queue.",
          ["mock exam practice online", "timed practice test study"]),
    _idea("how-to-use-zivo-focus-sessions", "How to Use Zivo Focus Sessions", "zivo-guides",
          "Choose one active task, set a focus sprint and close with a tiny remember check.",
          ["study focus session timer", "how to start a focus sprint"]),
    _idea("how-to-use-zivo-today", "How to Plan Your Day With Zivo Today", "zivo-guides",
          "Pick three tasks, start with the hardest recall task and review what worked.",
          ["daily study planner three tasks", "how to plan study day"]),
    _idea("how-to-use-zivo-for-language-learning", "How to Use Zivo for Language Learning", "zivo-guides",
          "Practise speaking, save vocabulary, drill grammar and review words on a schedule.",
          ["AI language tutor speaking practice", "language learning study app"]),
    _idea("how-to-use-zivo-with-your-pdfs", "How to Study From Your PDFs With Zivo", "zivo-guides",
          "Upload a chapter, ask for a simple explanation, generate quick checks and make notes or flashcards.",
          ["study from PDF with AI tutor", "upload notes AI quiz"]),
    _idea("how-to-use-zivo-teach-back", "How to Use Teach-Back Practice in Zivo", "zivo-guides",
          "Explain a topic in your own words, get a rubric score and patch the gap before moving on.",
          ["teach back study practice", "Feynman technique app"]),
    _idea("how-to-use-zivo-vocabulary", "How to Save and Review Vocabulary in Zivo", "zivo-guides",
          "Capture words from conversations and files, then review them with spaced recall.",
          ["vocabulary notebook spaced review", "how to review new words"]),
    _idea("how-to-use-zivo-plan-exam-countdown", "How to Plan an Exam Countdown in Zivo", "zivo-guides",
          "Break a syllabus into weekly goals, schedule practice and keep an error list.",
          ["exam countdown study plan", "Zivo study plan exam"]),
    _idea("how-to-use-zivo-progress-page", "How to Read Your Progress and Mastery in Zivo", "zivo-guides",
          "Use mastery maps and review history to decide what to study next.",
          ["study mastery tracking", "progress review study app"]),
    _idea("how-to-use-zivo-study-library", "How to Keep a Study Library You Reuse", "zivo-guides",
          "Save notes, diagrams, flashcards and audiobooks by topic so revision starts from a shelf, not a blank page.",
          ["study library organization", "digital study notes library"]),
    _idea("how-to-use-zivo-for-coding-study", "How to Study Code and Algorithms With Zivo", "zivo-guides",
          "Use explanations, Spot-the-bug reviews, diagrams and spaced checks for tricky concepts.",
          ["learn coding with AI tutor", "algorithm study helper"]),
    _idea("how-to-use-zivo-for-science-diagrams", "How to Study Science Diagrams With Zivo", "zivo-guides",
          "Generate, label, hide labels and redraw important processes from memory.",
          ["science diagram practice", "label diagram quiz study"]),
    _idea("how-to-use-zivo-for-revision-week", "How to Run a Revision Week With Zivo", "zivo-guides",
          "Mix review, quick checks, practice questions and one mock exam across the week.",
          ["revision week plan", "how to revise in one week"]),
    _idea("how-to-use-zivo-for-homework-help", "How to Use Zivo for Homework Help Without Cheating", "zivo-guides",
          "Ask for hints and checks, attempt first and explain your reasoning back.",
          ["homework help AI tutor hints", "how to get homework help without cheating"]),
    _idea("how-to-use-zivo-for-reading-assignments", "How to Use Zivo for Reading Assignments", "zivo-guides",
          "Upload a reading, ask for a map, check understanding and schedule a recall review.",
          ["reading assignment study helper", "how to understand readings"]),
    _idea("how-to-use-zivo-with-lecture-slides", "How to Study From Lecture Slides With Zivo", "zivo-guides",
          "Turn slide decks into notes, quizzes, flashcards and diagrams with a quick recall check.",
          ["lecture slides to flashcards quiz", "study from slides"]),
    _idea("how-to-use-zivo-for-group-study", "How to Use Zivo for Group Study Sessions", "zivo-guides",
          "Share explanations, generate a quiz together and compare missed questions.",
          ["group study with AI tutor", "study group quiz game"]),
    _idea("how-to-use-zivo-for-exam-revision", "How to Use Zivo for Exam Revision", "zivo-guides",
          "Bring your notes, pick the weakest topic, practise recall and let the review queue carry the rest.",
          ["AI tutor exam revision", "how to revise with Zivo"]),
    _idea("how-to-use-zivo-for-projects", "How to Study Project-Based Subjects With Zivo", "zivo-guides",
          "Break a project into concepts, diagrams and checks, and review the theory behind each step.",
          ["project based learning AI tutor", "learn by building with AI"]),
    _idea("how-to-use-zivo-for-skill-learning", "How to Learn a Practical Skill With Zivo", "zivo-guides",
          "Plan a small learning loop: explain, try, get feedback and schedule recall.",
          ["learn practical skills with AI", "self directed skill learning"]),
    # Education Technology and AI in education.
    _idea("what-is-an-ai-tutor", "What Is an AI Tutor? A Plain-Language Guide for Students and Teachers", "edtech",
          "Explain what an AI tutor is, how it differs from a chatbot and search, and where it fits in a learning routine.",
          ["what is an AI tutor", "AI tutor for students and teachers"]),
    _idea("how-ai-feedback-works-in-writing-classes", "How AI Feedback Works in Writing Classrooms", "edtech",
          "Explain useful feedback loops for drafts, teacher oversight, rubric limits and honest use.",
          ["AI feedback writing classroom", "AI writing feedback students teachers"]),
    _idea("adaptive-learning-explained", "Adaptive Learning Explained: What It Does and What It Does Not", "edtech",
          "Separate adaptive practice, diagnostics and hype, with practical signs of a useful adaptive tool.",
          ["adaptive learning explained", "adaptive learning edtech evidence"]),
    _idea("how-to-evaluate-an-edtech-tool", "How to Evaluate an Education Technology Tool in Ten Minutes", "edtech",
          "A practical checklist for evidence, privacy, teacher workload, accessibility and real learning value.",
          ["how to evaluate edtech tools", "edtech evaluation checklist teachers"]),
    _idea("learning-analytics-for-teachers", "What Teachers Should Know About Learning Analytics", "edtech",
          "Explain dashboards, early warning signals, data limits and questions to ask before buying.",
          ["learning analytics for teachers", "education data dashboards student learning"]),
    _idea("ai-lesson-planning-tools-responsibly", "How Teachers Can Use AI Lesson Planning Tools Responsibly", "edtech",
          "Workflow for using AI to draft plans, adapt examples and check accuracy without outsourcing teacher judgement.",
          ["AI lesson planning tools teachers", "how teachers use AI lesson plans"]),
    _idea("google-classroom-vs-ai-tutor", "Google Classroom vs an AI Tutor: What Each Is Good For", "edtech",
          "Compare a learning management system with a tutoring workspace on assignments, feedback and practice.",
          ["Google Classroom vs AI tutor", "LMS vs AI tutoring tools"]),
    _idea("how-to-choose-a-study-app-for-exam-prep", "How to Choose a Study App for Exam Prep", "edtech",
          "A short decision guide covering active recall, scheduling, privacy, export and distraction control.",
          ["how to choose a study app", "best study app for exam prep checklist"]),
    _idea("chatbot-vs-socratic-tutor", "Chatbot vs Socratic Tutor: Which One Helps You Learn?", "edtech",
          "Explain the difference between answer-first assistants and question-led tutors with classroom examples.",
          ["chatbot vs Socratic tutor", "Socratic questioning AI tutor"]),
    _idea("personalized-learning-promise-and-limits", "The Promise and Limits of Personalized Learning", "edtech",
          "Explain what personalization can adapt, what it misses and how to keep learner agency.",
          ["personalized learning promise limits", "adaptive personalized learning students"]),
    _idea("what-is-learning-engineering", "What Is Learning Engineering?", "edtech",
          "Introduce the field that combines learning science, design, data and iteration to improve courses and tools.",
          ["what is learning engineering", "learning engineering education technology"]),
    _idea("spaced-repetition-in-learning-apps", "How Spaced Repetition Works in Learning Apps", "edtech",
          "Explain scheduling algorithms at a beginner level and what to look for in a review tool.",
          ["spaced repetition algorithms learning apps", "how spaced repetition software works"]),
    _idea("ai-grading-tools-help-and-limits", "AI Grading Tools: Where They Help and Where They Fail", "edtech",
          "Explain rubric support, feedback quality, bias and oversight risks without alarmism or hype.",
          ["AI grading tools teachers", "automated essay grading strengths limits"]),
    _idea("what-makes-a-good-online-quiz", "What Makes a Good Online Quiz?", "edtech",
          "Explain misconception-based distractors, immediate feedback and why quizzes should support learning.",
          ["what makes a good online quiz", "formative assessment quiz design"]),
    _idea("video-learning-with-active-checks", "How Video Learning Works Better With Active Checks", "edtech",
          "Explain pause-and-recall, embedded questions and how to study from video without passive watching.",
          ["active learning with video lessons", "video learning comprehension questions"]),
    _idea("ai-for-lesson-differentiation", "How to Use AI for Lesson Differentiation", "edtech",
          "Show how teachers can adapt one core task for different reading levels and support needs while checking quality.",
          ["AI lesson differentiation examples", "differentiated instruction AI tools"]),
    _idea("digital-notes-vs-paper-memory", "Digital Notes vs Paper Notes: What Matters for Memory", "edtech",
          "A calm comparison focused on note quality, retrieval cues and when the format matters less than the method.",
          ["digital notes vs paper notes memory", "handwriting vs typing study notes"]),
    _idea("edtech-accessibility-support", "How Education Technology Can Support Accessibility", "edtech",
          "Cover captions, read aloud, keyboard access, text size and universal design questions to ask.",
          ["edtech accessibility tools students", "accessible learning technology universal design"]),
    _idea("ai-question-generators-for-teachers", "How Teachers Can Use AI Question Generators Well", "edtech",
          "A checklist for generating practice questions, checking them, aligning to rubrics and avoiding trivial recall.",
          ["AI question generator for teachers", "AI quiz generator classroom best practices"]),
    _idea("student-data-privacy-ai-study-tools", "Student Data Privacy and AI Study Tools", "edtech",
          "Plain-language questions about what tools collect, where work is processed and how schools can check.",
          ["student data privacy AI tools", "AI study app privacy school"]),
    _idea("homework-help-hints-before-answers", "Homework Help That Gives Hints Before Answers", "edtech",
          "Explain how hint ladders, worked examples and attempt-first prompts support learning and honest help.",
          ["homework help hints before answers", "AI homework hints instead of answers"]),
    _idea("blended-learning-classroom-routine", "How to Run a Blended Learning Classroom Routine", "edtech",
          "A practical weekly rhythm mixing teacher explanation, independent practice and online recall checks.",
          ["blended learning classroom routine", "blended learning lesson structure"]),
    _idea("online-course-completion-retention", "Why Online Courses Lose Learners and How to Fix Retention", "edtech",
          "Cover small milestones, active practice, reminders and community without blaming learner motivation.",
          ["online course completion retention", "improve online course engagement"]),
    _idea("ai-tutoring-evidence-what-we-know", "AI Tutoring: What the Evidence Says So Far", "edtech",
          "A careful overview of promises and limits in AI tutoring, without hype or invented statistics.",
          ["AI tutoring evidence research", "AI tutor learning outcomes study"]),
    _idea("how-teachers-use-ai-without-over-reliance", "How Teachers Can Use AI Without Over-Reliance", "edtech",
          "Practical guardrails for planning, feedback and communication that keep professional judgement in charge.",
          ["teachers using AI without over-reliance", "responsible AI use in teaching"]),
]

BACKLOG_BY_SLUG = {i["slug"]: i for i in EDITORIAL_BACKLOG}

# Broad discovery queries for --open runs: the planner can pick any timely story
# across learning science, study methods, AI tutors, classroom tools and edtech.
OPEN_DISCOVERY_QUERIES = [
    "education technology research learning outcomes",
    "AI in education classroom evidence teachers students",
    "edtech tools learning science retrieval practice",
    "online learning engagement retention course design",
    "learning technology trends 2026 schools universities",
]

# Photo search fallbacks per category. Hero and inline queries are concrete
# visual scenes (not abstract topic names) so free photo search returns usable results.
CATEGORY_IMAGE_QUERIES = {
    "learning-science": [
        "student writing notes at a desk with open book",
        "open notebook and pencil on a desk",
        "person reading a book in a library",
        "colorful study notes and pens on a table",
        "university library bookshelves and reading table",
    ],
    "study-systems": [
        "study desk with notebook and pen",
        "flashcards and colored sticky notes on a desk",
        "planner calendar and coffee on a study desk",
        "hand writing a study schedule in a notebook",
        "stack of notebooks and pens on a desk",
    ],
    "exam-prep": [
        "student writing exam notes at a desk",
        "student revising with books and notebook",
        "quiet library study table with papers",
        "student with backpack in a library",
        "notes and textbooks open on a desk",
    ],
    "ai-learning": [
        "laptop and notebook on a study desk",
        "student using a laptop at a library table",
        "person typing on a laptop with books nearby",
        "online class study setup with laptop and pen",
        "hands typing on a laptop at a desk",
    ],
    "edtech": [
        "teacher helping students in a classroom",
        "students using laptops in a classroom",
        "teacher and small group at a classroom table",
        "modern classroom with desks and board",
        "student raising hand in a classroom",
    ],
    "zivo-guides": [
        "student studying with laptop and notes at a desk",
        "headphones and notebook on a study desk",
        "hand writing notes in a notebook with coffee",
        "open books and laptop on a desk",
        "student working at a clean desk",
    ],
}
GENERIC_IMAGE_QUERIES = [
    "study desk with open notebook and coffee",
    "open book and pen on a table",
    "library books and reading table",
    "student writing notes at a desk",
    "laptop notebook and headphones on a desk",
    "bright classroom with desks",
    "students writing notes",
    "student writing in notebook",
    "notebook and pen on desk",
    "open book on a desk",
    "books and notebook on a desk",
    "laptop on a study desk",
    "student studying in a library",
]


# ---------------------------------------------------------------------------
# State, slots and helpers
# ---------------------------------------------------------------------------

def _now_local(now: Any = None, tz_name: str = DEFAULT_TIMEZONE) -> _dt.datetime:
    tz = ZoneInfo(tz_name)
    if now is None:
        return _dt.datetime.now(tz)
    if isinstance(now, (int, float)):
        return _dt.datetime.fromtimestamp(float(now), tz)
    if isinstance(now, _dt.datetime):
        return now.replace(tzinfo=tz) if now.tzinfo is None else now.astimezone(tz)
    if isinstance(now, str) and now.strip():
        parsed = _dt.datetime.fromisoformat(now.strip().replace("Z", "+00:00"))
        return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(tz)
    return _dt.datetime.now(tz)


def resolve_slot(now: Any = None, tz_name: str = DEFAULT_TIMEZONE,
                 slot_override: Optional[str] = None) -> Dict[str, Any]:
    """Resolve the logical morning/evening slot occurrence for a run (06:00/18:00 local)."""
    dt = _now_local(now, tz_name)
    tz = ZoneInfo(tz_name)
    day_start = _dt.datetime(dt.year, dt.month, dt.day, 0, 0, 0, tzinfo=tz)
    morning_due = day_start + _dt.timedelta(hours=SLOT_HOURS["morning"])
    evening_due = day_start + _dt.timedelta(hours=SLOT_HOURS["evening"])
    date_str = day_start.date().isoformat()

    if slot_override:
        slot = str(slot_override).lower()
        if slot not in SLOT_HOURS:
            raise ValueError("slot must be morning or evening")
        due = day_start + _dt.timedelta(hours=SLOT_HOURS[slot])
        since = day_start if slot == "morning" else day_start + _dt.timedelta(hours=12)
        if dt < due:
            prev_day = day_start - _dt.timedelta(days=1)
            prev_date = prev_day.date().isoformat()
            return {
                "slot": slot,
                "date": prev_date,
                "key": "%s:%s" % (prev_date, slot),
                "due_at": (prev_day + _dt.timedelta(hours=SLOT_HOURS[slot])).isoformat(timespec="seconds"),
                "since": (prev_day if slot == "morning" else prev_day + _dt.timedelta(hours=12)).isoformat(timespec="seconds"),
            }
        return {
            "slot": slot,
            "date": date_str,
            "key": "%s:%s" % (date_str, slot),
            "due_at": due.isoformat(timespec="seconds"),
            "since": since.isoformat(timespec="seconds"),
        }

    if dt >= evening_due:
        return {
            "slot": "evening",
            "date": date_str,
            "key": "%s:evening" % date_str,
            "due_at": evening_due.isoformat(timespec="seconds"),
            "since": (day_start + _dt.timedelta(hours=12)).isoformat(timespec="seconds"),
        }
    if dt >= morning_due:
        return {
            "slot": "morning",
            "date": date_str,
            "key": "%s:morning" % date_str,
            "due_at": morning_due.isoformat(timespec="seconds"),
            "since": day_start.isoformat(timespec="seconds"),
        }
    prev_day = day_start - _dt.timedelta(days=1)
    prev_date = prev_day.date().isoformat()
    return {
        "slot": "evening",
        "date": prev_date,
        "key": "%s:evening" % prev_date,
        "due_at": (prev_day + _dt.timedelta(hours=18)).isoformat(timespec="seconds"),
        "since": (prev_day + _dt.timedelta(hours=12)).isoformat(timespec="seconds"),
    }


def due_slots(now: Any = None, tz_name: str = DEFAULT_TIMEZONE) -> List[Dict[str, Any]]:
    """Today's already-due slots in chronological order (yesterday evening before 06:00)."""
    dt = _now_local(now, tz_name)
    tz = ZoneInfo(tz_name)
    day_start = _dt.datetime(dt.year, dt.month, dt.day, 0, 0, 0, tzinfo=tz)
    date_str = day_start.date().isoformat()
    out: List[Dict[str, Any]] = []
    if dt >= day_start + _dt.timedelta(hours=SLOT_HOURS["morning"]):
        out.append({
            "slot": "morning",
            "date": date_str,
            "key": "%s:morning" % date_str,
            "due_at": (day_start + _dt.timedelta(hours=SLOT_HOURS["morning"])).isoformat(timespec="seconds"),
            "since": day_start.isoformat(timespec="seconds"),
        })
    if dt >= day_start + _dt.timedelta(hours=SLOT_HOURS["evening"]):
        out.append({
            "slot": "evening",
            "date": date_str,
            "key": "%s:evening" % date_str,
            "due_at": (day_start + _dt.timedelta(hours=SLOT_HOURS["evening"])).isoformat(timespec="seconds"),
            "since": (day_start + _dt.timedelta(hours=12)).isoformat(timespec="seconds"),
        })
    if not out:
        out.append(resolve_slot(dt, tz_name))
    return out


def load_state(content_dir: Path = CONTENT_DIR) -> Dict[str, Any]:
    path = Path(content_dir) / "state.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("slots", {})
                data.setdefault("runs", [])
                return data
        except Exception:
            pass
    return {"slots": {}, "runs": []}


def save_state(state: Dict[str, Any], content_dir: Path = CONTENT_DIR) -> None:
    path = Path(content_dir) / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = _dt.datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).isoformat(timespec="seconds")
    state["runs"] = list(state.get("runs") or [])[-RUNS_KEEP:]
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _log_run(state: Dict[str, Any], run: Dict[str, Any]) -> None:
    state.setdefault("runs", []).append(run)


def _existing_posts(content_dir: Path) -> List[Dict[str, Any]]:
    return blog_site.load_posts(Path(content_dir) / "posts")


def _title_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _idea_used(idea: Dict[str, Any], posts: List[Dict[str, Any]]) -> bool:
    slug = idea.get("slug") or ""
    title = _title_key(idea.get("title") or "")
    idea_tokens = {t for t in title.split() if len(t) > 3}
    for post in posts:
        if post.get("slug") == slug:
            return True
        post_title = _title_key(post.get("title") or "")
        if post_title and post_title == title:
            return True
        post_tokens = {t for t in post_title.split() if len(t) > 3}
        if len(idea_tokens) >= 4 and len(post_tokens) >= 4:
            overlap = len(idea_tokens & post_tokens) / float(len(idea_tokens | post_tokens))
            if overlap >= 0.82:
                return True
        agent = post.get("agent") or {}
        if agent.get("idea") == slug:
            return True
    return False


def next_backlog_idea(posts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for idea in EDITORIAL_BACKLOG:
        if not _idea_used(idea, posts):
            return dict(idea)
    return None


def unused_backlog(posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [dict(i) for i in EDITORIAL_BACKLOG if not _idea_used(i, posts)]


def guess_topic_category(topic: str) -> str:
    """Best-effort category hint for an explicit --topic; the planner still chooses the final category."""
    text = " " + re.sub(r"[^a-z0-9]+", " ", str(topic or "").lower()).strip() + " "
    def has(*words):
        return any(w in text for w in words)
    if has(" edtech ", " education technology ", " classroom ", " teacher ", " teachers ", " school ", " schools ",
           " curriculum ", " online course ", " online learning ", " learning management ", " lms ", " blended ",
           " lesson ", " lessons ", " student data ", " accessibility "):
        return "edtech"
    if has(" exam ", " exams ", " test ", " tests ", " revision ", " viva ", " past paper "):
        return "exam-prep"
    if has(" ai ", " a i ", " chatbot ", " chatgpt ", " llm ", " prompt ", " prompts "):
        return "ai-learning"
    if has(" zivo ", " review queue ", " study library ", " audiobook "):
        return "zivo-guides"
    return "learning-science"


def unique_slug(desired: str, existing_slugs: Iterable[str]) -> str:
    base = blog_site.slugify(desired)[:60].rstrip("-") or "post"
    existing = {str(s) for s in existing_slugs}
    candidate = base
    n = 2
    while candidate in existing:
        suffix = "-%d" % n
        candidate = base[: max(1, 60 - len(suffix))].rstrip("-") + suffix
        n += 1
    return candidate


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------

def _url_key(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = parts.path.rstrip("/") or "/"
        return host + path + ("?" + parts.query if parts.query else "")
    except Exception:
        return str(url or "").strip().rstrip("/")


def _clean_url(url: str) -> str:
    try:
        cleaner = getattr(web_research, "_clean_result_url", None)
        if callable(cleaner):
            cleaned = cleaner(url)
            if cleaned:
                return cleaned
    except Exception:
        pass
    return str(url or "").strip()


def _is_blocked_domain(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except Exception:
        return True
    if not host:
        return True
    return any(host == d or host.endswith("." + d) or (d.endswith(".") and host.startswith(d)) for d in BLOCKED_DOMAINS)


def _is_trusted_source(url: str) -> bool:
    """True when a URL belongs to an educational, academic, encyclopedic or established publication domain."""
    try:
        host = (urllib.parse.urlsplit(str(url or "").strip()).hostname or "").lower().strip(".")
    except Exception:
        return False
    if not host or host in ("localhost",):
        return False
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(TRUSTED_SOURCE_SUFFIXES):
        return True
    return any(host == d or host.endswith("." + d) for d in TRUSTED_SOURCE_DOMAINS)


def _signal_relevance(signal: Dict[str, Any]) -> float:
    text = (str(signal.get("title") or "") + " " + str(signal.get("snippet") or "")).lower()
    hits = sum(1 for term in RELEVANCE_TERMS if term in text)
    return float(hits)


def _search_queries(queries: List[str], limit: int = 4) -> List[str]:
    seen = set()
    out: List[str] = []
    for q in queries:
        q = re.sub(r"\s+", " ", str(q or "")).strip()
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
        if len(out) >= limit:
            break
    return out


def collect_research(queries: List[str], *, max_signals: int = 18, max_pages: int = DEFAULT_RESEARCH_PAGES,
                     context_chars: int = DEFAULT_CONTEXT_CHARS) -> Dict[str, Any]:
    """Search the live web keylessly and read the strongest candidate pages."""
    qlist = _search_queries(queries)
    if not qlist:
        raise ResearchUnavailable("No research queries were provided")

    def run_search(query: str) -> List[Dict[str, Any]]:
        try:
            results, _engine, _queries = web_research.search_web(query, count=8)
            return [dict(r, query=query) for r in (results or []) if isinstance(r, dict)]
        except Exception:
            return []

    raw: List[Dict[str, Any]] = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(qlist))) as pool:
            for batch in pool.map(run_search, qlist):
                raw.extend(batch)
    except Exception as exc:
        raise ResearchUnavailable("Web search failed: %s" % str(exc)[:200])

    signals: List[Dict[str, Any]] = []
    seen = set()
    scored: List[Tuple[float, Dict[str, Any]]] = []
    had_search_hit = False
    for item in raw:
        url = _clean_url(item.get("url") or "")
        title = str(item.get("title") or "").strip()
        if not url or not title or _is_blocked_domain(url):
            continue
        had_search_hit = True
        if not _is_trusted_source(url):
            # Unknown blogs, content farms, app landing pages and affiliate URLs stay leads only.
            continue
        key = _url_key(url)
        if key in seen:
            continue
        seen.add(key)
        signal = {
            "title": title[:240],
            "url": url,
            "site": str(item.get("source") or "").strip()[:80],
            "snippet": re.sub(r"\s+", " ", str(item.get("snippet") or "")).strip()[:320],
            "query": str(item.get("query") or "")[:120],
        }
        relevance = _signal_relevance(signal)
        engine_score = 0.0
        try:
            engine_score = float(item.get("score") or 0.0)
        except Exception:
            engine_score = 0.0
        scored.append((relevance * 2.0 + min(engine_score, 5.0), signal))
    if not had_search_hit:
        raise ResearchUnavailable("Web search returned no usable education signals for: " + ", ".join(qlist))
    scored.sort(key=lambda pair: -pair[0])
    for _score, signal in scored:
        if len(signals) >= max_signals:
            break
        signals.append(signal)
    query_text = " ".join(qlist[:2])[:300]
    if not signals:
        # Search worked, but nothing from a trusted source family came back. Rather than
        # citing a content farm or affiliate page, let the writer produce a source-free guide.
        return {
            "ok": True, "query": query_text, "signals": [], "sources": [], "context": "",
            "pages_read": 0, "notice": "no-approved-sources",
        }

    candidate_urls: List[str] = []
    for signal in signals:
        if len(candidate_urls) >= max(4, max_pages + 2):
            break
        if signal["url"] not in candidate_urls:
            candidate_urls.append(signal["url"])
    brief: Dict[str, Any] = {"ok": False, "query": query_text, "signals": signals, "sources": [], "context": ""}
    try:
        # query="" keeps the fetch to the approved direct URLs only, with no extra search
        # results from untrusted domains slipping into the evidence brief.
        res = web_research.research(query="", urls=candidate_urls, max_pages=max_pages,
                                    total_chars=context_chars)
        if isinstance(res, dict) and res.get("ok"):
            sources = []
            for src in res.get("sources") or []:
                if not isinstance(src, dict) or not src.get("url"):
                    continue
                url = _clean_url(src.get("url") or "")
                if not url or not _is_trusted_source(url):
                    continue
                sources.append({
                    "title": str(src.get("title") or urllib.parse.urlsplit(url).netloc)[:220],
                    "url": url,
                    "publisher": str(src.get("site") or urllib.parse.urlsplit(url).netloc)[:120],
                    "published": str(src.get("published") or "")[:40],
                    "fetched": bool(src.get("fetched")),
                })
            context = str(res.get("context") or "")[:context_chars] if sources else ""
            brief.update({"ok": bool(sources and context), "sources": sources, "context": context,
                          "pages_read": int(res.get("pages_read") or 0)})
    except Exception as exc:
        brief["research_error"] = str(exc)[:200]

    if not brief["sources"] or not brief["context"]:
        # Trusted pages could not be read: fall back to snippets from trusted signals only.
        lines = []
        sources = []
        for i, signal in enumerate(signals[:6], 1):
            sources.append({
                "title": signal["title"], "url": signal["url"],
                "publisher": signal.get("site") or urllib.parse.urlsplit(signal["url"]).netloc,
                "published": "", "fetched": False,
            })
            lines.append("[Source %d] %s\nURL: %s\nSite: %s\nSearch snippet: %s" % (
                i, signal["title"], signal["url"], signal.get("site") or "", signal.get("snippet") or "(no snippet)"))
        brief["sources"] = sources
        brief["context"] = (
            "Web research for: \"%s\"\nSearch results only (pages could not be read). Use these snippets as leads and be explicit about uncertainty; never invent facts beyond them.\n\n%s"
            % (query_text, "\n\n".join(lines))
        )[:context_chars]
        brief["ok"] = True
    return brief


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def _today_str(now: Any = None, tz_name: str = DEFAULT_TIMEZONE) -> str:
    return _now_local(now, tz_name).date().isoformat()


def build_plan_prompt(idea: Dict[str, Any], research: Dict[str, Any], existing_titles: List[str],
                      remaining_ideas: List[Dict[str, Any]], today: str) -> str:
    signals = research.get("signals") or []
    signal_lines = []
    for i, signal in enumerate(signals[:14], 1):
        line = "%d. %s\n   URL: %s" % (i, signal["title"], signal["url"])
        meta = [signal.get("site") or "", signal.get("snippet") or ""]
        meta = [m for m in meta if m]
        if meta:
            line += "\n   " + " | ".join(meta)[:360]
        signal_lines.append(line)
    existing = "\n".join("- " + t for t in existing_titles[:80]) or "- (no existing posts yet)"
    idea_lines = []
    for cand in remaining_ideas[:24]:
        idea_lines.append("- [%s] %s: %s" % (cand["category"], cand["title"], cand["angle"]))
    cats = "\n".join("- %s: %s" % (c["slug"], c["name"]) for c in blog_site.CATEGORIES)
    static = """Plan ONE new Zivo Blog guide for learners, teachers, tutors and self-directed students who want to learn faster, study more efficiently, remember more or understand education technology.

The guide can be about learning science, study methods, exam preparation, AI tutors, classroom and education technology, online learning, learning apps or Zivo workflows. Keep it practical, useful and grounded in the signals or the idea below.

Pick a specific, search-friendly angle with practical value. Keep it grounded in the signs above; do not force a trend if the signals are generic. The article will cite only source URLs supplied later from this research, so choose a topic the research can support.

Return strict JSON only in this shape:
{
  "topic": "short working title",
  "angle": "the specific promise and scope of the article",
  "why_now": "one sentence on why this helps learners now, grounded in the signals",
  "category": "one category slug from the list",
  "keywords": ["4 to 8 natural search phrases"],
  "queries": ["1 to 3 follow-up research queries"],
  "source_urls": ["up to 4 URLs copied exactly from the research signals above"]
}

Today is %s.

RESEARCH SIGNALS COLLECTED FROM THE LIVE WEB:
%s

CURRENT RESEARCH IDEA (prefer this or a sharper angle directly supported by the signals):
- Category: %s
- Working title: %s
- Angle: %s

MORE UNUSED BACKLOG IDEAS (choose one only if it clearly fits the signals or is the best next evergreen guide):
%s

EXISTING POSTS (do NOT duplicate or closely repeat these titles or angles):
%s

BLOG CATEGORIES (choose one slug exactly):
%s""" % (
        today, "\n".join(signal_lines) or "(no signals)", idea["category"], idea["title"], idea["angle"],
        "\n".join(idea_lines) or "- (backlog exhausted; choose an evergreen learning topic)",
        existing, cats,
    )
    return static


def build_article_prompt(plan: Dict[str, Any], research: Dict[str, Any], existing_titles: List[str],
                         existing_slugs: List[str], today: str) -> str:
    sources = research.get("sources") or []
    source_lines = "\n".join(
        "%d. %s: %s%s" % (
            i, s.get("title") or "Source", s.get("url") or "",
            " (%s)" % s["publisher"] if s.get("publisher") else "")
        for i, s in enumerate(sources[:10], 1)
    ) or "(no approved source pages; return an empty source_urls list)"
    evidence = str(research.get("context") or "").strip()[:DEFAULT_CONTEXT_CHARS]
    if not sources or not evidence:
        evidence = ("No approved source pages were found for this run. Write from well-established general study advice, "
                    "do not name studies, reports, websites or authors, do not include statistics or dates, and return "
                    "an empty source_urls list.")
    existing = "\n".join("- " + t for t in existing_titles[:60]) or "- (none)"
    slug_lines = "\n".join("- " + s for s in existing_slugs[:60]) or "- (none)"
    cats = "\n".join("- %s: %s" % (c["slug"], c["name"]) for c in blog_site.CATEGORIES)
    static = """Write the complete Zivo Blog guide now.

The guide is for Zivo Blog and can cover learning science, study methods, exam preparation, AI tutors, classroom and education technology, online learning, learning apps or Zivo workflows. Write for students, teachers, tutors and self-directed learners who want practical help, not hype.

WRITING RULES:
- Plain, warm, specific writing for a motivated learner. Start with a concrete study scene or problem, not a dictionary definition and not "in today's world".
- Length: 1100 to 1600 words of body content, 4 to 7 H2 sections. Mix short paragraphs with lists, a table, a callout, steps and an FAQ where useful. Do not write one giant block.
- Give specific actions a learner, teacher or tutor can use today. Explain why a method works in plain words. Use concrete examples (a biology chapter, a calculus problem, a vocabulary deck, a coding interview, a teacher planning a lesson or a student choosing a study app).
- Mention Zivo naturally in at most one section, connecting it to the learning problem; the separate cta field carries the main invitation. Never invent Zivo features beyond the system prompt facts.
- Never fabricate statistics, percentages, study names, author names, quotes, prices or URLs. Cite sources by source name when you use a specific finding. Only cite URLs from the approved sources list.
- Never use em dashes or en dashes. Plain hyphens, commas, colons and parentheses only. No markdown, no HTML, no emojis, no bullet characters inside strings.
- quick_answer: 2 to 4 direct sentences answering the main question for an answer engine. Make it stand alone: name the topic or tool plainly, give the key action and one honest limit, with no pronouns that need earlier context.
- key_takeaways: 3 to 5 short, factual takeaways. Each takeaway should be a self-contained claim a reader or answer engine can quote without the rest of the article.
- GEO and SEO structure: write for a learner who may ask an AI assistant or search engine a direct question. Put the exact topic and primary keyword naturally in the title, the first paragraph and at least one H2. Phrase at least two H2 headings as real questions learners search for. Name methods, tools and concepts explicitly and consistently instead of saying "it" or "this approach". Give definitions and comparisons in direct sentences that still make sense when quoted alone. Do not repeat keywords, headings or the same explanation in different sections.
- excerpt: 1 to 2 sentences, at most 200 characters.
- seo_title: at most 65 characters, natural, specific and click-worthy, with the main keyword near the start.
- seo_description: 120 to 158 characters, direct and accurate, explaining what the reader will learn.
- tags: 3 to 5 short lowercase topic tags.
- hero_image_query and inline_image_query: two DIFFERENT concrete visual search phrases for realistic photographs that match the article, using visible subjects and settings such as "student writing notes at a desk with an open book", "teacher helping a small group in a classroom", "laptop and notebook on a study desk". They are used with free photo search, so ask for photographs only: no text, signs, screenshots, charts, diagrams, infographics, maps, logos, stickers or illustrations. Keep each query under 120 characters.
- inline_image_caption: one short caption for the inline photo, at most 100 characters.
- cta: heading (short), body (1 to 2 sentences), button_label (short), prompt (one natural study request for Zivo, no URL).
- blocks: an ordered array of content blocks using ONLY these shapes:
  {"type": "paragraph", "text": "..."}
  {"type": "heading", "level": 2, "text": "..."}
  {"type": "list", "style": "bullet", "items": ["...", "..."]}
  {"type": "callout", "tone": "tip", "heading": "...", "body": "..."}  (tone: note, tip or warning)
  {"type": "table", "caption": "...", "headers": ["...", "..."], "rows": [["...", "..."], ["...", "..."]]}
  {"type": "steps", "title": "...", "items": [{"title": "...", "text": "..."}, ...]}
  {"type": "quote", "quote": "...", "attribution": "..."}  (use sparingly; never attribute invented words to a real person)
  {"type": "faq", "items": [{"q": "...", "a": "..."}, ...]}  (2 to 5 questions; put it near the end)
- Include exactly one faq block, one table, one list and one callout or steps. The cta is a separate JSON field, not a block. Do not add a separate heading block before the faq block: the faq block renders its own question heading, so a heading block right before it would duplicate the section heading. Never repeat the same heading text twice in the article.
- FAQ answers should be 2 to 4 direct sentences that answer the question completely, include the key entity or method by name, and can be quoted alone by an AI answer engine.
- Use the steps block for one clear procedure with numbered titles; this page also receives HowTo structured data from that block.
- source_urls: copy 2 to 5 URLs exactly from the approved sources above when they exist; return [] when the approved source list is empty.

Return strict JSON only in this shape:
{
  "title": "final article title (at most 95 chars)",
  "slug": "new-kebab-case-slug",
  "excerpt": "short card and search summary",
  "quick_answer": "direct answer in 2 to 4 sentences",
  "key_takeaways": ["...", "...", "..."],
  "category": "one category slug",
  "tags": ["...", "...", "..."],
  "seo_title": "meta title",
  "seo_description": "meta description",
  "hero_image_query": "concrete photograph search phrase, under 120 characters",
  "inline_image_query": "different concrete photograph search phrase, under 120 characters",
  "inline_image_caption": "short caption for the inline photo",
  "cta": {"heading": "...", "body": "...", "button_label": "...", "prompt": "..."},
  "blocks": [ ... ordered blocks ... ],
  "source_urls": ["..."]
}

Today is %s.

SELECTED TOPIC PLAN:
Topic: %s
Angle: %s
Why now: %s
Category: %s
Keywords: %s

APPROVED SOURCES (the ONLY URLs you may cite; copy from this list):
%s

RESEARCH BRIEF (ground every factual claim in these excerpts; if a detail is not supported, leave it out or keep it general):
%s

EXISTING POSTS (do not repeat these titles or slugs):
%s

EXISTING SLUGS (choose a new kebab-case slug):
%s

BLOG CATEGORIES (pick one slug from this list; prefer the plan category):
%s""" % (
        today, plan["topic"], plan["angle"], plan.get("why_now") or "", plan["category"],
        ", ".join(plan.get("keywords") or []), source_lines, evidence, existing, slug_lines, cats,
    )
    return static


def _repair_suffix(errors: List[str]) -> str:
    lines = "\n".join("- " + str(e) for e in errors[:12])
    return ("\n\nYour previous reply failed validation. Fix every issue below and return the complete corrected JSON object only:\n"
            + lines)


# ---------------------------------------------------------------------------
# LLM calls and article assembly
# ---------------------------------------------------------------------------

def _system_prompt_text() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8")


def default_llm(prompt: str) -> str:
    """Run one isolated Pi blog-writer turn through tutor_harness."""
    import tutor_harness
    tutor_harness.set_blog_system_prompt(_system_prompt_text())
    thinking = os.environ.get("ZIVO_BLOG_THINKING", DEFAULT_THINKING)
    result = tutor_harness.run_blog_writer(prompt, thinking=thinking,
                                           timeout=float(os.environ.get("ZIVO_BLOG_TURN_TIMEOUT", "300") or "300"))
    return str((result or {}).get("text") or "")


def model_label() -> str:
    try:
        import llm_models
        sel = llm_models.active_selection()
        return "pi:%s/%s" % (sel.get("provider"), sel.get("model"))
    except Exception:
        return "pi"


def _call_llm(llm: Callable[[str], Any], prompt: str) -> str:
    raw = llm(prompt)
    if isinstance(raw, (dict, list)):
        return json.dumps(raw, ensure_ascii=False)
    return str(raw or "")


def normalize_plan(data: Dict[str, Any], idea: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("topic plan must be a JSON object")
    topic = re.sub(r"\s+", " ", str(data.get("topic") or "")).strip()[:200]
    angle = re.sub(r"\s+", " ", str(data.get("angle") or "")).strip()[:400]
    if len(topic) < 8 or len(angle) < 10:
        raise ValueError("topic plan needs topic and angle")
    category = str(data.get("category") or data.get("category_slug") or idea.get("category") or "").strip().lower()
    if category not in blog_site.CATEGORY_BY_SLUG:
        category = idea.get("category") if idea.get("category") in blog_site.CATEGORY_BY_SLUG else "learning-science"
    keywords = []
    for kw in data.get("keywords") or []:
        if isinstance(kw, str) and kw.strip() and len(keywords) < 10:
            keywords.append(re.sub(r"\s+", " ", kw).strip()[:120])
    queries = []
    for q in data.get("queries") or []:
        if isinstance(q, str) and q.strip() and len(queries) < 4:
            queries.append(re.sub(r"\s+", " ", q).strip()[:180])
    source_urls = []
    for u in data.get("source_urls") or []:
        if isinstance(u, str) and u.strip() and u.strip() not in source_urls and len(source_urls) < 8:
            source_urls.append(u.strip())
    return {
        "topic": topic,
        "angle": angle,
        "why_now": re.sub(r"\s+", " ", str(data.get("why_now") or data.get("whyNow") or "")).strip()[:400],
        "category": category,
        "keywords": keywords,
        "queries": queries,
        "source_urls": source_urls,
    }


def plan_topic(llm: Callable[[str], Any], idea: Dict[str, Any], research: Dict[str, Any],
               existing_titles: List[str], remaining_ideas: List[Dict[str, Any]], today: str) -> Dict[str, Any]:
    prompt = build_plan_prompt(idea, research, existing_titles, remaining_ideas, today)
    last_error = "unknown planning error"
    for attempt in range(MAX_PLAN_ATTEMPTS):
        use_prompt = prompt if attempt == 0 else prompt + _repair_suffix([last_error])
        try:
            raw = _call_llm(llm, use_prompt)
            data = blog_site.parse_json_object(raw)
            plan = normalize_plan(data, idea)
            return plan
        except Exception as exc:
            last_error = str(exc)
    raise AgentError("topic planning failed after %d attempts: %s" % (MAX_PLAN_ATTEMPTS, last_error[:300]))


def _source_map(research: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for src in research.get("sources") or []:
        if not isinstance(src, dict) or not src.get("url"):
            continue
        url = str(src["url"]).strip()
        out[url.rstrip("/")] = {
            "title": str(src.get("title") or urllib.parse.urlsplit(url).netloc)[:220],
            "url": url,
            "publisher": str(src.get("publisher") or src.get("site") or "")[:120],
        }
    return out


def article_to_post(article: Dict[str, Any], *, plan: Dict[str, Any], idea: Dict[str, Any],
                    research: Dict[str, Any], now_local: _dt.datetime, slot_key: str,
                    existing_slugs: Iterable[str], model: str = "pi") -> Dict[str, Any]:
    """Validate an LLM article draft and turn it into a stored blog post record."""
    if not isinstance(article, dict):
        raise blog_site.PostValidationError(["article must be a JSON object"])
    src_map = _source_map(research)
    allowed = list(src_map.keys())
    raw_urls = article.get("source_urls") or article.get("sourceUrls") or []
    if isinstance(raw_urls, str):
        raw_urls = [raw_urls]
    sources: List[Dict[str, str]] = []
    seen = set()
    for u in raw_urls if isinstance(raw_urls, list) else []:
        url = str(u or "").strip()
        if not url:
            continue
        key = url.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        if key not in src_map:
            raise blog_site.PostValidationError(["source URL is not in the approved research source list: %s" % url[:160]])
        entry = {"title": src_map[key]["title"], "url": src_map[key]["url"]}
        if src_map[key].get("publisher"):
            entry["publisher"] = src_map[key]["publisher"]
        sources.append(entry)
    desired_slug = str(article.get("slug") or article.get("title") or plan["topic"])
    slug = unique_slug(desired_slug, existing_slugs)
    published_at = now_local.isoformat(timespec="seconds")
    category = str(article.get("category") or plan.get("category") or idea.get("category") or "learning-science").lower()
    if category not in blog_site.CATEGORY_BY_SLUG:
        category = plan.get("category") if plan.get("category") in blog_site.CATEGORY_BY_SLUG else "learning-science"
    tags = article.get("tags") or plan.get("keywords") or idea.get("keywords") or ["study", "learning"]
    if isinstance(tags, str):
        tags = [tags]
    data: Dict[str, Any] = {
        "slug": slug,
        "title": article.get("title") or plan["topic"],
        "excerpt": article.get("excerpt") or "",
        "quick_answer": article.get("quick_answer") or article.get("quickAnswer") or "",
        "key_takeaways": article.get("key_takeaways") or article.get("keyTakeaways") or [],
        "category": category,
        "tags": tags,
        "seo_title": article.get("seo_title") or article.get("seoTitle") or "",
        "seo_description": article.get("seo_description") or article.get("seoDescription") or "",
        "published_at": published_at,
        "updated_at": published_at,
        "cta": article.get("cta"),
        "blocks": article.get("blocks") or [],
        "sources": sources,
        "hero_image_query": article.get("hero_image_query") or article.get("heroImageQuery") or "",
        "inline_image_query": article.get("inline_image_query") or article.get("inlineImageQuery") or "",
        "inline_image_caption": article.get("inline_image_caption") or article.get("inlineImageCaption") or "",
        "published": True,
        "agent": {
            "generated": True,
            "slot_key": slot_key,
            "model": str(model)[:120],
            "researched_at": published_at,
            "idea": str(idea.get("slug") or "")[:80],
        },
    }
    if isinstance(article.get("published"), bool):
        data["published"] = article["published"]
    post = blog_site.validate_post(data, source_urls=allowed)
    return post


def write_article(llm: Callable[[str], Any], plan: Dict[str, Any], idea: Dict[str, Any],
                  research: Dict[str, Any], existing_titles: List[str], existing_slugs: List[str],
                  today: str, *, now_local: _dt.datetime, slot_key: str, model: str = "pi") -> Dict[str, Any]:
    base_prompt = build_article_prompt(plan, research, existing_titles, existing_slugs, today)
    errors: List[str] = []
    last_exc: Optional[Exception] = None
    for attempt in range(MAX_WRITE_ATTEMPTS):
        prompt = base_prompt if attempt == 0 else base_prompt + _repair_suffix(errors)
        try:
            raw = _call_llm(llm, prompt)
            data = blog_site.parse_json_object(raw)
            post = article_to_post(data, plan=plan, idea=idea, research=research, now_local=now_local,
                                   slot_key=slot_key, existing_slugs=existing_slugs, model=model)
            return post
        except blog_site.PostValidationError as exc:
            errors = list(exc.errors)
            last_exc = exc
        except Exception as exc:
            errors = [str(exc)]
            last_exc = exc
    raise AgentError("article writing failed after %d attempts: %s" % (MAX_WRITE_ATTEMPTS, "; ".join(errors)[:600])
                     or str(last_exc))


# ---------------------------------------------------------------------------
# Deterministic mock services for local dry runs and tests
# ---------------------------------------------------------------------------

def mock_research(idea: Dict[str, Any]) -> Dict[str, Any]:
    title = idea["title"]
    url = "https://example.edu/study-guides/%s" % idea["slug"]
    return {
        "ok": True,
        "query": " ".join(idea.get("queries") or [idea["title"]])[:200],
        "signals": [{
            "title": title + " - research summary",
            "url": url,
            "site": "example.edu",
            "snippet": idea["angle"],
            "query": (idea.get("queries") or [title])[0],
        }],
        "sources": [{
            "title": title + " - study guide",
            "url": url,
            "publisher": "example.edu",
            "published": "",
            "fetched": True,
        }],
        "context": "Web research for: \"%s\"\n[Source 1] %s\nURL: %s\nGeneral study advice summary for the mock run." % (
            idea["title"], title, url),
    }


def mock_plan(idea: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "topic": idea["title"],
        "angle": idea["angle"],
        "why_now": "Learners are looking for practical study methods they can use this week.",
        "category": idea["category"],
        "keywords": idea.get("keywords") or ["study", "learning"],
        "queries": idea.get("queries") or [idea["title"]],
        "source_urls": [],
    }


def mock_article(idea: Dict[str, Any], research: Dict[str, Any]) -> Dict[str, Any]:
    title = idea["title"]
    angle = idea["angle"]
    category = blog_site.category_for(idea["category"])
    # A valid long-form sample used only for dry runs and tests.
    filler_sentences = [
        "A useful study session starts with one clear question and ends with a short check that you can answer it without looking.",
        "When you retrieve an idea from memory, you make the path back to it stronger and you find the gaps that rereading hides.",
        "Space your checks over days instead of repeating everything in one sitting, because a little forgetting between reviews is what makes the next recall effort productive.",
        "Keep each session small enough to finish: one chapter, one worked example, one set of questions, then a short break.",
        "Write down the idea in your own words and compare it with the source so you notice what you skipped or simplified.",
        "The goal is not to feel busy. The goal is to leave each session with a clearer model and one thing to review next time.",
    ]
    paragraphs = []
    for i in range(13):
        paragraphs.append(filler_sentences[i % len(filler_sentences)] + " " + filler_sentences[(i + 2) % len(filler_sentences)])
    blocks: List[Dict[str, Any]] = [
        {"type": "paragraph", "text": "%s This guide covers a practical approach you can try in your next study session." % angle},
        {"type": "heading", "level": 2, "text": "Start with a real study problem"},
        {"type": "paragraph", "text": paragraphs[0]},
        {"type": "paragraph", "text": paragraphs[1]},
        {"type": "heading", "level": 2, "text": "Why this method works"},
        {"type": "paragraph", "text": paragraphs[2]},
        {"type": "list", "style": "bullet", "items": [
            "Ask one specific question before you open your notes.",
            "Close the book and write or say the answer from memory.",
            "Compare your answer with the source and mark the missing piece.",
            "Schedule a short review for tomorrow and again later in the week.",
        ]},
        {"type": "callout", "tone": "tip", "heading": "Try this first",
         "body": "Pick one small topic and spend ten minutes explaining it out loud without notes, then check what you missed."},
        {"type": "heading", "level": 2, "text": "A simple weekly routine"},
        {"type": "paragraph", "text": paragraphs[3]},
        {"type": "table", "caption": "A sample study rhythm", "headers": ["Day", "Task", "Time"],
         "rows": [["Monday", "Read and write three recall questions", "25 minutes"],
                  ["Wednesday", "Answer the questions from memory", "15 minutes"],
                  ["Saturday", "Mix this topic with an older one", "20 minutes"]]},
        {"type": "heading", "level": 2, "text": "Put the steps in order"},
        {"type": "paragraph", "text": paragraphs[4]},
        {"type": "steps", "title": "Four steps to try", "items": [
            {"title": "Choose one outcome", "text": "Decide what you want to be able to explain or solve by the end of the session."},
            {"title": "Recall before you review", "text": "Close the source and answer from memory first so you can see what is really there."},
            {"title": "Fix one gap", "text": "Re-read only the section that explains the piece you missed, then try again."},
            {"title": "Plan the return", "text": "Write one check question and put a short review on your calendar."},
        ]},
        {"type": "heading", "level": 2, "text": "Keep it simple in Zivo"},
        {"type": "paragraph", "text": "You can bring your notes to Zivo and ask for a clear explanation, a quick check and a review plan. %s" % paragraphs[5]},
        {"type": "heading", "level": 2, "text": "More practice ideas"},
        {"type": "paragraph", "text": paragraphs[6]},
        {"type": "faq", "items": [
            {"q": "How long should a study session be?", "a": "Start with 15 to 25 minutes of focused recall or practice, then take a short break. Longer blocks work when you switch between active tasks."},
            {"q": "What if I cannot remember anything?", "a": "That is useful information. Look at the source for a moment, close it again and retry from a blank page or out loud."},
            {"q": "How often should I review?", "a": "Review soon after learning and then spread later checks across days and weeks. A short self-test beats rereading."},
        ]},
        {"type": "heading", "level": 2, "text": "Your next step"},
        {"type": "paragraph", "text": paragraphs[7]},
    ]
    sources = research.get("sources") or []
    return {
        "title": title,
        "slug": idea["slug"],
        "excerpt": ("A practical guide to %s, with a simple routine you can use today." % idea["title"].lower())[:190],
        "quick_answer": ("To make study time count, use active recall, space your reviews over time and keep each session focused on one clear outcome. Start with %s and check what you can explain from memory." % idea["title"].lower())[:320],
        "key_takeaways": [
            "Recall from memory before you look back at your notes.",
            "Space short reviews over days instead of cramming once.",
            "Finish each session with one question for next time.",
            "Keep examples concrete and explain the idea in your own words.",
        ],
        "category": idea["category"],
        "tags": [str(t).strip().lower()[:40] for t in (idea.get("keywords") or ["study", "learning", "memory"])[:4] if str(t).strip()] or ["study"],
        "seo_title": (title if len(title) <= 65 else title[:62].rstrip() + "...")[:65],
        "seo_description": ("A clear, practical guide to %s with steps, examples and a simple weekly routine." % idea["title"].lower())[:155],
        "hero_image_query": "study desk with open notebook and coffee",
        "inline_image_query": "student writing notes at a desk with a laptop",
        "inline_image_caption": "A quiet study desk with notes, a pen and a laptop.",
        "cta": {
            "heading": "Try this with your own notes.",
            "body": "Open Zivo, bring one topic you are studying and get an explanation, a quick check and review reminders.",
            "button_label": "Open Zivo free",
            "prompt": category.get("cta_prompt") or "Explain one topic I am studying clearly",
        },
        "blocks": blocks,
        "source_urls": [s["url"] for s in sources[:2]],
    }


def run_mock_agent_article(idea: Dict[str, Any], now_local: _dt.datetime, slot_key: str,
                           existing_slugs: Iterable[str]) -> Dict[str, Any]:
    research = mock_research(idea)
    plan = mock_plan(idea)
    article = mock_article(idea, research)
    return article_to_post(article, plan=plan, idea=idea, research=research, now_local=now_local,
                           slot_key=slot_key, existing_slugs=existing_slugs, model="mock")


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def _resolve_publish(explicit: Optional[bool], env: Dict[str, str]) -> bool:
    if isinstance(explicit, bool):
        return explicit
    raw = str(env.get("ZIVO_BLOG_AUTO_PUBLISH", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def _write_draft(post: Dict[str, Any], content_dir: Path) -> Path:
    drafts = Path(content_dir) / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    path = drafts / ("%s.json" % post["slug"])
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(post, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _used_image_refs(content_dir: Path) -> Tuple[set, set]:
    """Collect source URLs and SHA-256 hashes already used by published posts and drafts."""
    urls: set = set()
    hashes: set = set()
    for folder in (Path(content_dir) / "posts", Path(content_dir) / "drafts"):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            for key in ("hero_image", "inline_image"):
                meta = data.get(key)
                if not isinstance(meta, dict):
                    continue
                src = str(meta.get("source_url") or "").strip()
                if src:
                    blog_images._add_excluded(urls, src)
                digest = str(meta.get("content_hash") or "").strip().lower()
                if digest:
                    hashes.add(digest)
    return urls, hashes


def _image_meta_from_candidate(candidate: Any, *, prefix: str, title: str, alt: str,
                               caption: str) -> Tuple[Optional[Dict[str, Any]], Optional[bytes], Optional[str]]:
    if not isinstance(candidate, dict):
        return None, None, "image service returned no candidate"
    buffer = candidate.get("buffer")
    if not isinstance(buffer, (bytes, bytearray)) or len(buffer) < blog_images.MIN_BYTES:
        return None, None, "image candidate has no usable bytes"
    buffer = bytes(buffer)
    mime = str(candidate.get("mime") or "").strip().lower()
    ext = ""
    filename = ""
    raw_name = str(candidate.get("filename") or "").strip()
    if raw_name:
        raw_name = Path(raw_name).name
        if (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", raw_name) and ".." not in raw_name
                and re.search(r"\.(?:jpg|jpeg|png|webp)$", raw_name, re.I)):
            filename = raw_name
    if not mime:
        lower = filename.lower()
        if lower.endswith((".jpg", ".jpeg")):
            mime = "image/jpeg"
        elif lower.endswith(".png"):
            mime = "image/png"
        elif lower.endswith(".webp"):
            mime = "image/webp"
    if mime not in blog_images.ACCEPTED_MIME_TYPES:
        return None, None, "unsupported image type: %s" % (mime or "unknown")
    if not filename:
        filename = blog_images.filename_for(title, mime, prefix)
    if not re.search(r"\.(?:jpg|jpeg|png|webp)$", filename, re.I):
        filename = filename + "." + blog_images.ACCEPTED_MIME_TYPES[mime]
    source_url = str(candidate.get("source_url") or "").strip()
    if not re.match(r"^https?://", source_url, re.I) or len(source_url) > 500:
        return None, None, "image candidate has no valid source URL"
    digest = str(candidate.get("content_hash") or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        digest = hashlib.sha256(buffer).hexdigest()
    meta: Dict[str, Any] = {
        "file": filename,
        "alt": (str(alt or title).strip()[:240] or title[:240]),
        "caption": str(caption or title).strip()[:240],
        "content_hash": digest,
    }
    for key, limit in (("credit", 160), ("license", 80), ("provider", 40)):
        val = re.sub(r"\s+", " ", str(candidate.get(key) or "")).strip()[:limit]
        if val:
            meta[key] = val
    meta["source_url"] = source_url
    for key in ("width", "height"):
        try:
            val_i = int(candidate.get(key) or 0)
        except Exception:
            val_i = 0
        if 0 < val_i <= 20000:
            meta[key] = val_i
    return meta, buffer, None


def _write_image_file(directory: Path, filename: str, buffer: bytes) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(buffer)
    tmp.replace(target)
    return target


def source_post_images(post: Dict[str, Any], *, publish: bool, content_dir: Path, site_dir: Path,
                       env: Optional[Dict[str, str]] = None,
                       image_fetcher: Optional[Callable[..., Optional[Dict[str, Any]]]] = None
                       ) -> Tuple[Dict[str, Any], List[str]]:
    """Find and save a unique hero photo and inline photo for one post; never fail the post on image errors."""
    env_map = dict(os.environ if env is None else env)
    if str(env_map.get("ZIVO_BLOG_IMAGES", "1")).strip().lower() in ("0", "false", "no", "off", "disabled"):
        return post, []
    category = post.get("category") or "learning-science"
    category_queries = list(CATEGORY_IMAGE_QUERIES.get(category) or [])
    fallback = category_queries + [q for q in GENERIC_IMAGE_QUERIES if q not in category_queries]
    inline_fallback = category_queries[2:] + category_queries[:2] + list(GENERIC_IMAGE_QUERIES)
    title = post.get("title") or "Zivo Blog guide"
    slug = post.get("slug") or blog_site.slugify(title)
    hero_alt = title[:240]
    hero_caption = (post.get("cover_caption") or title)[:240]
    inline_caption = (post.get("inline_image_caption") or post.get("cover_caption") or title)[:240]
    inline_alt = (post.get("inline_image_caption") or title)[:240]
    update, used_hashes = _used_image_refs(content_dir)
    fetcher = image_fetcher or blog_images.find_unique_image
    warnings: List[str] = []
    updated = dict(post)
    specs = [
        ("hero_image", "hero", [post.get("hero_image_query")] + fallback, hero_alt, hero_caption),
        ("inline_image", "inline", [post.get("inline_image_query")] + inline_fallback, inline_alt, inline_caption),
    ]
    for key, prefix, queries, alt, caption in specs:
        if isinstance(updated.get(key), dict) and updated[key].get("file"):
            continue
        qs = [str(q) for q in queries if q]
        try:
            candidate = fetcher(queries=qs, prefix=prefix, alt=alt, caption=caption,
                                used_urls=set(update), used_hashes=set(used_hashes), env=env_map)
        except Exception as exc:
            warnings.append("%s image search failed: %s" % (prefix, str(exc)[:160]))
            continue
        if not candidate:
            continue
        meta, buffer, problem = _image_meta_from_candidate(
            candidate, prefix=prefix, title=title, alt=alt, caption=caption)
        if problem or meta is None or buffer is None:
            warnings.append("%s image rejected: %s" % (prefix, problem or "unknown"))
            continue
        if meta["content_hash"] in used_hashes or blog_images._is_excluded(meta["source_url"], update):
            warnings.append("%s image duplicated an existing image" % prefix)
            continue
        dest_dir = (Path(site_dir) / "blog" / slug) if publish else (Path(content_dir) / "drafts" / slug)
        try:
            _write_image_file(dest_dir, meta["file"], buffer)
        except Exception as exc:
            warnings.append("%s image could not be saved: %s" % (prefix, str(exc)[:160]))
            continue
        updated[key] = meta
        used_hashes.add(meta["content_hash"])
        blog_images._add_excluded(update, meta["source_url"])
    return updated, warnings


def publish_draft(slug: str, content_dir: Path = CONTENT_DIR, site_dir: Path = SITE_DIR,
                  *, render: bool = True) -> Dict[str, Any]:
    """Move one draft from blog_content/drafts/ into published posts and render the site."""
    slug = blog_site.slugify(slug)
    draft_path = Path(content_dir) / "drafts" / ("%s.json" % slug)
    if not draft_path.is_file():
        raise AgentError("Draft not found: %s" % slug)
    data = json.loads(draft_path.read_text(encoding="utf-8"))
    data = blog_site.strip_long_dashes_deep(data)
    data.pop("published_at", None)
    now_local = _now_local(None)
    data["published_at"] = now_local.isoformat(timespec="seconds")
    data["updated_at"] = now_local.isoformat(timespec="seconds")
    data["published"] = True
    post = blog_site.validate_post(data)
    existing = [p["slug"] for p in _existing_posts(content_dir) if p["slug"] != post["slug"]]
    post["slug"] = unique_slug(post["slug"], existing) if post["slug"] in existing else post["slug"]
    # Move any draft image binaries next to the published post; drop metadata when a binary is absent.
    draft_dir = Path(content_dir) / "drafts" / slug
    target_dir = Path(site_dir) / "blog" / post["slug"]
    for key in ("hero_image", "inline_image"):
        meta = post.get(key)
        if not isinstance(meta, dict):
            continue
        filename = Path(str(meta.get("file") or "")).name
        src = draft_dir / filename
        if filename and src.is_file():
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target_dir / filename)
        else:
            post.pop(key, None)
    if draft_dir.is_dir():
        shutil.rmtree(draft_dir, ignore_errors=True)
    blog_site.save_post_json(post, Path(content_dir) / "posts")
    draft_path.unlink()
    if render:
        blog_site.render_all(Path(site_dir), Path(content_dir) / "posts")
    return post


def backfill_images(*, content_dir: Path = CONTENT_DIR, site_dir: Path = SITE_DIR,
                    slugs: Optional[Iterable[str]] = None, limit: int = 0,
                    env: Optional[Dict[str, str]] = None,
                    image_fetcher: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
                    render: bool = True) -> Dict[str, Any]:
    """Find free unique photos for existing published posts that have no hero or inline image yet."""
    content_dir = Path(content_dir)
    site_dir = Path(site_dir)
    wanted = {blog_site.slugify(s) for s in slugs or [] if str(s or "").strip()}
    posts = _existing_posts(content_dir)
    targets = [p for p in posts if (not wanted or p["slug"] in wanted)
               and not (isinstance(p.get("hero_image"), dict) and p["hero_image"].get("file")
                        and isinstance(p.get("inline_image"), dict) and p["inline_image"].get("file"))]
    if limit and limit > 0:
        targets = targets[:limit]
    updated: List[str] = []
    warnings: Dict[str, List[str]] = {}
    for original in targets:
        post, warns = source_post_images(original, publish=True, content_dir=content_dir, site_dir=site_dir,
                                         env=env, image_fetcher=image_fetcher)
        if post.get("hero_image") != original.get("hero_image") or post.get("inline_image") != original.get("inline_image"):
            blog_site.save_post_json(post, content_dir / "posts")
            updated.append(original["slug"])
        if warns:
            warnings[original["slug"]] = warns
    if render and updated:
        blog_site.render_all(site_dir, content_dir / "posts")
    return {"checked": len(targets), "updated": updated, "warnings": warnings}


def run_blog_agent(*, now: Any = None, slot: Optional[str] = None, force: bool = False,
                   mock: bool = False, publish: Optional[bool] = None, count: int = 1,
                   topic: Optional[str] = None, open_discovery: bool = False,
                   content_dir: Optional[Path] = None, site_dir: Optional[Path] = None,
                   llm: Optional[Callable[[str], Any]] = None,
                   research_fn: Optional[Callable[[List[str]], Dict[str, Any]]] = None,
                   image_fetcher: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
                   fetch_images: Optional[bool] = None,
                   render: bool = True, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run the blog agent pipeline for one slot, a batch (count > 1), an explicit topic or open discovery."""
    env_map = dict(os.environ if env is None else env)
    tz_name = env_map.get("ZIVO_BLOG_TIMEZONE") or DEFAULT_TIMEZONE
    now_local = _now_local(now, tz_name)
    content_dir = Path(content_dir) if content_dir is not None else CONTENT_DIR
    posts_dir = content_dir / "posts"
    site_dir = Path(site_dir) if site_dir is not None else SITE_DIR
    do_publish = _resolve_publish(publish, env_map)
    count = max(1, min(int(count or 1), 25))
    slot_info = resolve_slot(now_local, tz_name, slot)
    state = load_state(content_dir)
    outputs: List[Dict[str, Any]] = []
    was_mock = bool(mock)
    llm_fn = llm if llm is not None else default_llm
    research_call = research_fn if research_fn is not None else (
        lambda qs: collect_research(qs, max_pages=DEFAULT_RESEARCH_PAGES, context_chars=DEFAULT_CONTEXT_CHARS)
    )
    model_name = "mock" if was_mock else model_label()
    images_env_off = str(env_map.get("ZIVO_BLOG_IMAGES", "1")).strip().lower() in ("0", "false", "no", "off", "disabled")
    if fetch_images is None:
        do_images = (not was_mock) and (not images_env_off) and (
            image_fetcher is not None or (llm is None and research_fn is None))
    else:
        do_images = bool(fetch_images) and not images_env_off
    topic_text = blog_site.clean_text(topic)[:240] if topic else ""
    open_override = bool(open_discovery and not topic_text)
    manual_mode = bool(topic_text or open_override)

    for index in range(count):
        if count > 1:
            item_slot_key = "%s:batch:%d" % (slot_info["key"], index + 1)
        elif topic_text:
            item_slot_key = "%s:topic:%s" % (slot_info["key"], blog_site.slugify(topic_text)[:40])
        elif open_override:
            item_slot_key = "%s:open:%d" % (slot_info["key"], index + 1)
        else:
            item_slot_key = slot_info["key"]
        batch_slot = count > 1
        bypass_slot = batch_slot or manual_mode
        if not force and not bypass_slot and state.get("slots", {}).get(slot_info["key"], {}).get("status") == "success":
            existing = state["slots"][slot_info["key"]]
            run = {
                "status": "skipped", "slot_key": slot_info["key"], "slot": slot_info["slot"],
                "reason": "already-created-this-slot", "slug": existing.get("slug") or "",
                "title": existing.get("title") or "", "at": now_local.isoformat(timespec="seconds"),
            }
            _log_run(state, run)
            save_state(state, content_dir)
            return {
                "status": "skipped", "reason": "already-created-this-slot", "slot": slot_info["slot"],
                "slot_key": slot_info["key"], "slug": existing.get("slug") or "",
                "title": existing.get("title") or "",
            }

        posts = _existing_posts(content_dir)
        existing_titles = [p["title"] for p in posts]
        existing_slugs = [p["slug"] for p in posts]
        if topic_text:
            topic_words = []
            for word in re.findall(r"[a-z0-9]+", topic_text.lower()):
                if len(word) > 2 and word not in ("the", "and", "for", "with", "how", "what", "does", "are", "you", "your", "from", "that", "this", "into", "about", "when", "why"):
                    if word not in topic_words:
                        topic_words.append(word)
                if len(topic_words) >= 4:
                    break
            idea = {
                "slug": "",
                "title": topic_text[:120],
                "category": guess_topic_category(topic_text),
                "angle": ("Write a practical, evidence-aware guide answering: " + topic_text)[:400],
                "queries": [
                    topic_text[:160],
                    ("%s research" % topic_text)[:160],
                    ("%s examples" % topic_text)[:160],
                ],
                "keywords": topic_words or ["learning", "study"],
            }
            idea_label = "topic:" + blog_site.slugify(topic_text)[:50]
        elif open_override:
            idea = {
                "slug": "",
                "title": "A timely learning or education technology guide",
                "category": "edtech",
                "angle": "Pick a fresh, timely topic about learning, education technology, AI in education, study methods or a Zivo workflow that the research signals support.",
                "queries": list(OPEN_DISCOVERY_QUERIES),
                "keywords": ["learning", "education technology"],
            }
            idea_label = "open-discovery"
        else:
            idea = next_backlog_idea(posts)
            if idea is None:
                # Backlog exhausted: ask the planner to propose an open evergreen topic.
                idea = {
                    "slug": "", "title": "A practical learning and education technology guide", "category": "learning-science",
                    "angle": "Pick a fresh, evergreen learning or education technology question people are asking this week.",
                    "queries": list(OPEN_DISCOVERY_QUERIES),
                    "keywords": ["study", "learning", "education technology"],
                }
            idea_label = idea.get("slug") or ""
        started_at = time.time()
        try:
            today = now_local.date().isoformat()
            if was_mock:
                post = run_mock_agent_article(idea, now_local, item_slot_key, existing_slugs)
                research = mock_research(idea)
                plan = mock_plan(idea)
            else:
                queries = _search_queries(idea.get("queries") or [], 4 if open_override else 3) or [idea["title"]]
                research = research_call(queries)
                remaining = unused_backlog(posts) or [idea]
                plan = plan_topic(llm_fn, idea, research, existing_titles, remaining, today)
                # Follow-up signals: if the planner chose different follow-up queries, research them too.
                followups = [q for q in (plan.get("queries") or []) if q.lower() not in {q0.lower() for q0 in queries}]
                if followups:
                    try:
                        extra = research_call(_search_queries(followups, 2))
                        if extra.get("sources") and extra.get("context"):
                            known = {_url_key(s["url"]) for s in research.get("sources") or []}
                            seen = list(research.get("sources") or [])
                            for src in extra["sources"]:
                                if _url_key(src["url"]) not in known:
                                    seen.append(src)
                                    known.add(_url_key(src["url"]))
                            research = dict(research)
                            research["sources"] = seen[:10]
                            research["context"] = (str(research.get("context") or "") + "\n\n" + str(extra.get("context") or ""))[:DEFAULT_CONTEXT_CHARS]
                    except Exception:
                        pass
                post = write_article(
                    llm_fn, plan, idea, research, existing_titles, existing_slugs, today,
                    now_local=now_local, slot_key=item_slot_key, model=model_name,
                )
            if post.get("agent"):
                post["agent"]["idea"] = str(idea_label)[:80]
            image_warnings: List[str] = []
            images_count = 0
            if do_images:
                try:
                    post, image_warnings = source_post_images(
                        post, publish=do_publish, content_dir=content_dir, site_dir=site_dir,
                        env=env_map, image_fetcher=image_fetcher)
                    images_count = sum(1 for key in ("hero_image", "inline_image")
                                       if isinstance(post.get(key), dict))
                    try:
                        post = blog_site.validate_post(post)
                    except Exception as meta_exc:
                        for key in ("hero_image", "inline_image"):
                            post.pop(key, None)
                        post = blog_site.validate_post(post)
                        images_count = 0
                        image_warnings.append("image metadata rejected: %s" % str(meta_exc)[:160])
                except Exception as img_exc:
                    image_warnings.append("image sourcing failed: %s" % str(img_exc)[:160])

            if do_publish:
                blog_site.save_post_json(post, posts_dir)
                if render:
                    blog_site.render_all(site_dir, posts_dir)
            else:
                _write_draft(post, content_dir)
            slot_record = {
                "status": "success", "slug": post["slug"], "title": post["title"],
                "at": now_local.isoformat(timespec="seconds"), "published": bool(do_publish),
            }
            state.setdefault("slots", {})[item_slot_key] = slot_record
            result = {
                "status": "created",
                "slug": post["slug"],
                "title": post["title"],
                "url_path": "/blog/%s/" % post["slug"],
                "category": post["category"],
                "sources": len(post.get("sources") or []),
                "word_count": int(post.get("word_count") or 0),
                "slot": slot_info["slot"],
                "slot_key": item_slot_key,
                "published": bool(do_publish),
                "mode": "mock" if was_mock else "pi",
                "seconds": round(time.time() - started_at, 2),
                "idea": idea_label,
                "manual": manual_mode,
                "images": images_count,
                "image_warnings": image_warnings,
            }
            run = dict(result)
            run["status"] = "success"
            run["at"] = now_local.isoformat(timespec="seconds")
            _log_run(state, run)
            save_state(state, content_dir)
            outputs.append(result)
            if count == 1:
                return result
        except Exception as exc:
            error_text = str(exc)[:600] or exc.__class__.__name__
            _log_run(state, {
                "status": "failed", "slot_key": item_slot_key, "slot": slot_info["slot"],
                "idea": idea_label, "error": error_text,
                "at": now_local.isoformat(timespec="seconds"),
            })
            state.setdefault("slots", {})[item_slot_key] = {
                "status": "failed", "error": error_text, "at": now_local.isoformat(timespec="seconds"),
            }
            save_state(state, content_dir)
            raise AgentError(error_text) from exc

    return {"status": "created", "count": len(outputs), "posts": outputs, "slot": slot_info["slot"],
            "slot_key": slot_info["key"], "published": bool(do_publish), "mode": "mock" if was_mock else "pi",
            "manual": manual_mode}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_backlog(content_dir: Path) -> None:
    posts = _existing_posts(content_dir)
    remaining = unused_backlog(posts)
    used = len(EDITORIAL_BACKLOG) - len(remaining)
    print("%d backlog ideas, %d used, %d remaining" % (len(EDITORIAL_BACKLOG), used, len(remaining)))
    for i, idea in enumerate(remaining[:40], 1):
        print("%2d. [%s] %s (%s)" % (i, idea["category"], idea["title"], idea["slug"]))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Zivo Blog research and writing agent.")
    ap.add_argument("--slot", choices=["morning", "evening"], help="Scheduled slot to target (default: latest due slot).")
    mode_group = ap.add_mutually_exclusive_group()
    mode_group.add_argument("--topic", help="Write about this specific learning, education technology or study topic now.")
    mode_group.add_argument("--open", dest="open_discovery", action="store_true",
                            help="Pick a timely learning or education technology topic from live research instead of the backlog.")
    ap.add_argument("--force", action="store_true", help="Create another post even if this slot already succeeded.")
    ap.add_argument("--mock", action="store_true", help="Hermetic mock run with no network or LLM calls (saves a draft by default).")
    ap.add_argument("--draft", action="store_true", help="Save as a draft in blog_content/drafts instead of publishing.")
    ap.add_argument("--count", type=int, default=1, help="Create a batch of N fresh posts (editorial catch-up).")
    ap.add_argument("--render-only", action="store_true", help="Render existing blog_content/posts into site/blog.")
    ap.add_argument("--backfill-images", action="store_true",
                    help="Search free photos for published posts that have no hero and inline images yet.")
    ap.add_argument("--backfill-limit", type=int, default=0, help="With --backfill-images, process at most N posts.")
    ap.add_argument("--no-images", action="store_true", help="Skip free image search for this run (SVG covers stay).")
    ap.add_argument("--publish-draft", metavar="SLUG", help="Publish one saved draft by slug and re-render.")
    ap.add_argument("--list-backlog", action="store_true", help="Show unused editorial backlog ideas.")
    ap.add_argument("--date", help="Override the current time with an ISO datetime (testing/local).")
    ap.add_argument("--content-dir", default=str(CONTENT_DIR))
    ap.add_argument("--site-dir", default=str(SITE_DIR))
    ap.add_argument("--no-render", action="store_true", help="Store content without re-rendering the static site.")
    args = ap.parse_args(argv)

    content_dir = Path(args.content_dir)
    site_dir = Path(args.site_dir)
    if args.list_backlog:
        _print_backlog(content_dir)
        return 0
    if args.render_only:
        result = blog_site.render_all(site_dir, content_dir / "posts")
        print(json.dumps(result, indent=2))
        return 0
    if args.publish_draft:
        try:
            post = publish_draft(args.publish_draft, content_dir, site_dir, render=not args.no_render)
        except Exception as exc:
            print("blog agent error: %s" % str(exc)[:600], file=sys.stderr)
            return 1
        print(json.dumps({"status": "published", "slug": post["slug"], "title": post["title"],
                          "url_path": "/blog/%s/" % post["slug"]}, indent=2))
        return 0
    if args.backfill_images:
        env = dict(os.environ)
        if args.no_images:
            env["ZIVO_BLOG_IMAGES"] = "0"
        try:
            result = backfill_images(content_dir=content_dir, site_dir=site_dir, limit=args.backfill_limit,
                                     env=env, render=not args.no_render)
        except Exception as exc:
            print("blog agent error: %s" % str(exc)[:600], file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    env = dict(os.environ)
    if args.no_images:
        env["ZIVO_BLOG_IMAGES"] = "0"
    publish = True
    if args.draft or args.mock:
        publish = False
    if env.get("ZIVO_BLOG_AUTO_PUBLISH", "1").strip().lower() in ("0", "false", "no", "off"):
        publish = False
    try:
        result = run_blog_agent(
            now=args.date, slot=args.slot, force=args.force, mock=args.mock, publish=publish,
            count=args.count, topic=args.topic, open_discovery=args.open_discovery,
            content_dir=content_dir, site_dir=site_dir, render=not args.no_render, env=env,
            fetch_images=(False if args.no_images else None),
        )
    except Exception as exc:
        print("blog agent error: %s" % str(exc)[:600], file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.mock and result.get("status") == "created" and not result.get("published"):
        for created in (result.get("posts") or [result]):
            print("Mock draft saved under %s/drafts/%s.json; publish it with --publish-draft %s" % (
                content_dir, created.get("slug"), created.get("slug")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
