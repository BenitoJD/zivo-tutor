/**
 * Zivo universal workspace tools for Pi tutor runs (harness/extensions/zivo-tools.ts).
 *
 * Lets the learner control every Zivo feature directly from the chat window:
 * inspect the workspace, create audiobooks, audio lessons, notes, revision sheets,
 * flashcards, quizzes, diagrams, cartoon explainers, quiz packs and session recaps;
 * manage saved items, sources and collections, spaced review, study plan, Today,
 * progress, Practice exams, Profile, preferences, goal spaces, memories and Account
 * data; open any page, panel or overlay; and toggle UI settings.
 *
 * Security model matches zivo-memory.ts:
 *   - ZERO DB credentials, OAuth secrets, API keys, shell, or network calls.
 *   - Reads the compact per-turn snapshot in ZIVO_CONTEXT_FILE fresh on every call.
 *   - Appends strictly validated action intents to ZIVO_ACTION_SPOOL (JSONL).
 *   - The Python server executes actions inside the authenticated tenant schema
 *     after the turn settles and returns honest status cards + live UI actions.
 */
import { Type } from "typebox";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { appendFileSync, readFileSync } from "node:fs";

const ACTION_SPOOL = (process.env.ZIVO_ACTION_SPOOL || "").trim();
const CONTEXT_FILE = (process.env.ZIVO_CONTEXT_FILE || "").trim();

const VALID_PAGES = [
	"tutor", "tools", "today", "explore", "review", "notes", "audiobooks",
	"diagrams", "numbers", "library", "sources", "practice", "plan", "progress", "jobs",
	"vocabulary", "writing", "speaking", "profile", "account", "settings",
	"help", "shortcuts",
] as const;

const VALID_OVERLAYS = [
	"review_room", "saved", "files", "jobs_panel", "focus_sprint", "new_chat",
	"writing_panel", "speaking_start",
] as const;

function cleanStr(value: unknown, limit = 180): string {
	return String(value ?? "")
		.replace(/[\u2012\u2013\u2014\u2015]/g, "-")
		.replace(/[\u0000-\u001f\u007f]+/g, " ")
		.replace(/\s+/g, " ")
		.trim()
		.slice(0, limit);
}

function appendAction(entry: Record<string, unknown>): boolean {
	if (!ACTION_SPOOL) return false;
	try {
		appendFileSync(ACTION_SPOOL, JSON.stringify(entry) + "\n", "utf8");
		return true;
	} catch {
		return false;
	}
}

function readSnapshot(): Record<string, any> | null {
	if (!CONTEXT_FILE) return null;
	try {
		const raw = readFileSync(CONTEXT_FILE, "utf8");
		const parsed = JSON.parse(raw);
		return parsed && typeof parsed === "object" ? parsed : null;
	} catch {
		return null;
	}
}

function queuedResult(wrote: boolean, message: string, details: Record<string, unknown> = {}) {
	return {
		content: [{ type: "text", text: wrote ? message : "Action queue unavailable this turn." }],
		details: { ok: wrote, ...details },
	};
}

export default function zivoTools(pi: ExtensionAPI) {
	pi.registerTool({
		name: "get_workspace_state",
		label: "Check workspace state",
		description:
			"Inspect the learner's live Zivo workspace: attached files, shelf sources and collections, notes, diagrams, " +
			"audiobooks, audio lessons, recaps, background jobs, spaced review summary and due queue, vocabulary, study plan, " +
			"Today digest and tasks, quiz packs, exams, question bank, study library, profile, memories, goal spaces, " +
			"speaking pace and account backup summary, plus which generators (TTS/audiobooks, notes, diagrams, MCQ packs) are available.",
		promptSnippet:
			"get_workspace_state: check the full Zivo workspace state, IDs, due review items, profile, goals, Today digest, exams, packs and capabilities",
		promptGuidelines: [
			"Call get_workspace_state before referencing IDs of saved notes, diagrams, audiobooks, jobs, plan items, review items, sources, goal spaces, memories or exams, or when the learner asks what is in their workspace or how they are doing.",
			"Use the snapshot to answer questions about Today, progress, speaking pace, account backups, quiz packs, exams, question bank and study library without guessing.",
		],
		parameters: Type.Object({}),
		async execute() {
			const snap = readSnapshot();
			if (!snap) {
				return {
					content: [{ type: "text", text: "Workspace state snapshot is unavailable for this turn." }],
					details: { ok: false },
				};
			}
			return {
				content: [{ type: "text", text: JSON.stringify(snap, null, 2) }],
				details: { ok: true },
			};
		},
	});

	pi.registerTool({
		name: "create_audiobook",
		label: "Create audiobook or audio lesson",
		description:
			"Queue a narrated audiobook (chapters from a PDF/document/text) or a short two-voice audio lesson " +
			"right from chat. When the learner dropped a PDF or file in this chat and asks for audio, pass " +
			"document_id: 'latest' (or the matching filename/id from get_workspace_state). The server runs " +
			"narration in the background and shows a live status card in chat (or an honest error if TTS is unconfigured).",
		promptSnippet:
			"create_audiobook: turn an attached PDF/file ('latest'), shelf source, or pasted text into a narrated audiobook or short two-voice audio lesson",
		promptGuidelines: [
			"When the learner uploads/drops a PDF or asks to turn a document or text into an audiobook, audio, or podcast/lesson, call create_audiobook right away in this turn.",
			"For printed books, PDFs or anything likely to contain an index, table of contents, copyright page or footnotes, pass cleanup: 'ai' so Pi removes print-only clutter before narration.",
			"Check get_workspace_state if unsure whether speech synthesis (tts_available) is configured or which document_id to use. Never pretend audio succeeded if tts_available is false.",
		],
		parameters: Type.Object({
			format: Type.Optional(Type.Union([Type.Literal("audiobook"), Type.Literal("lesson")], {
				description: "audiobook for chapter-by-chapter narration (default), lesson for a short two-voice spoken recap.",
			})),
			document_id: Type.Optional(Type.String({
				description: "'latest' to use the PDF/file just uploaded in chat, a shelf document_id, or a filename substring.",
			})),
			text: Type.Optional(Type.String({ description: "Optional pasted study text if no document is used." })),
			title: Type.Optional(Type.String({ description: "Short title for the audiobook or lesson." })),
			mode: Type.Optional(Type.Union([Type.Literal("read"), Type.Literal("study")], {
				description: "read (default) narrates the document faithfully; study adds guided spoken explanations.",
			})),
			cleanup: Type.Optional(Type.Union([Type.Literal("off"), Type.Literal("ai")], {
				description: "ai runs Pi clean-up to remove indexes, contents, copyright pages, footnotes and print-only clutter and smooths text for listening; off uses standard cleanup.",
			})),
			language: Type.Optional(Type.String({ description: "Language code, e.g. en, es, hi, mr." })),
		}),
		async execute(_id: string, params: any) {
			const snap = readSnapshot();
			const fmt = params?.format === "lesson" ? "lesson" : "audiobook";
			const ttsAvail = snap?.capabilities ? Boolean(snap.capabilities.tts_available) : true;
			const entry: Record<string, unknown> = {
				type: fmt === "lesson" ? "create_audio_lesson" : "create_audiobook",
				document_id: cleanStr(params?.document_id, 180) || undefined,
				text: typeof params?.text === "string" ? params.text.slice(0, 80000) : undefined,
				title: cleanStr(params?.title, 120) || undefined,
				mode: params?.mode === "study" ? "study" : "read",
				cleanup: params?.cleanup === "ai" ? "ai" : "off",
				language: cleanStr(params?.language || "en", 16) || "en",
			};
			const wrote = appendAction(entry);
			if (!wrote) {
				return { content: [{ type: "text", text: "Action queue unavailable this turn." }], details: { ok: false } };
			}
			const note = !ttsAvail
				? "Queued the request, but note that speech synthesis (DEEPINFRA_API_KEY) currently looks unconfigured on the server, so the action card will likely report it as unavailable."
				: `Queued ${fmt === "lesson" ? "audio lesson" : "audiobook"} creation (${entry.document_id || (entry.text ? "text" : "latest attached document")}). The server will enqueue it right after this reply and display a live status card with a link to Audiobooks.`;
			return { content: [{ type: "text", text: note }], details: { ok: ttsAvail, queued: true } };
		},
	});

	pi.registerTool({
		name: "create_study_material",
		label: "Create notes, diagrams, flashcards, quizzes, packs or recaps",
		description:
			"Generate studio assets right from chat: handwritten notes ('notes'), revision sheet ('revision'), " +
			"flashcard deck ('flashcards'), editable quiz ('quiz'), visual diagram ('diagram'), cartoon explainer ('cartoon'), " +
			"bulk MCQ exam pack ('quiz_pack'), or a structured session recap from this conversation ('recap'). " +
			"Accepts an attached/shelf document ('latest', id, or filename), a YouTube URL (for notes/revision/flashcards/quiz), " +
			"a saved note_id (for diagrams), or prompt/text.",
		promptSnippet:
			"create_study_material: generate notes, revision sheets, flashcards, quizzes, diagrams, cartoon explainers, MCQ quiz packs or session recaps",
		promptGuidelines: [
			"Use create_study_material whenever the learner asks to create/generate notes, a revision sheet, flashcards, a quiz pack, a studio diagram, a cartoon explainer, or a session recap from an attached PDF, YouTube link, conversation, or topic.",
			"Pass document_id: 'latest' when referring to the file just attached in chat. For kind 'recap', the server uses this chat's conversation (or optional text) and saves the recap on the Speaking lab page.",
		],
		parameters: Type.Object({
			kind: Type.Union([
				Type.Literal("notes"),
				Type.Literal("revision"),
				Type.Literal("flashcards"),
				Type.Literal("quiz"),
				Type.Literal("diagram"),
				Type.Literal("cartoon"),
				Type.Literal("quiz_pack"),
				Type.Literal("recap"),
			]),
			document_id: Type.Optional(Type.String({ description: "'latest', shelf document_id, or filename substring." })),
			note_id: Type.Optional(Type.Integer({ description: "Saved note ID when building a diagram from a note." })),
			url: Type.Optional(Type.String({ description: "YouTube URL when creating notes/revision/flashcards/quiz from a video." })),
			prompt: Type.Optional(Type.String({ description: "Topic or description for diagram/cartoon." })),
			text: Type.Optional(Type.String({ description: "Source text for notes/revision/flashcards/quiz/recap." })),
			title: Type.Optional(Type.String({ description: "Short title." })),
			topic: Type.Optional(Type.String({ description: "Topic label for quiz_pack." })),
			count: Type.Optional(Type.Integer({ description: "Question count (3-30) for quiz_pack." })),
			difficulty: Type.Optional(Type.Union([
				Type.Literal("easy"), Type.Literal("standard"), Type.Literal("hard"), Type.Literal("mixed"),
			])),
			diagram_type: Type.Optional(Type.String({ description: "Optional diagram type (e.g. flowchart, concept, architecture, sequence, mindmap)." })),
			style: Type.Optional(Type.String({ description: "Optional notes handwriting style, or diagram preset for diagram/cartoon." })),
			paper: Type.Optional(Type.String({ description: "Optional notes paper layout." })),
			mode: Type.Optional(Type.String({ description: "Optional notes mode." })),
			focus: Type.Optional(Type.String({ description: "Optional focus instruction." })),
		}),
		async execute(_id: string, params: any) {
			const kind = String(params?.kind || "notes");
			let entry: Record<string, unknown>;
			if (kind === "recap") {
				entry = {
					type: "create_recap",
					text: typeof params?.text === "string" ? params.text.slice(0, 12000) : undefined,
					title: cleanStr(params?.title, 120) || undefined,
				};
			} else if (kind === "diagram" || kind === "cartoon") {
				entry = {
					type: "create_diagram",
					document_id: cleanStr(params?.document_id, 180) || undefined,
					note_id: typeof params?.note_id === "number" ? params.note_id : undefined,
					prompt: typeof params?.prompt === "string" ? params.prompt.slice(0, 6000) : undefined,
					diagram_type: cleanStr(params?.diagram_type, 40) || undefined,
					preset: kind === "cartoon" ? "cartoon" : (cleanStr(params?.style, 40) || undefined),
					focus: cleanStr(params?.focus, 240) || undefined,
				};
			} else if (kind === "quiz_pack") {
				entry = {
					type: "create_quiz_pack",
					title: cleanStr(params?.title, 120) || undefined,
					topic: cleanStr(params?.topic || params?.prompt, 80) || undefined,
					document_id: cleanStr(params?.document_id, 180) || undefined,
					count: typeof params?.count === "number" ? params.count : 10,
					difficulty: params?.difficulty || "standard",
				};
			} else {
				entry = {
					type: "create_notes",
					kind,
					document_id: cleanStr(params?.document_id, 180) || undefined,
					url: cleanStr(params?.url, 400) || undefined,
					text: typeof params?.text === "string" ? params.text.slice(0, 80000) : undefined,
					title: cleanStr(params?.title, 120) || undefined,
					style: cleanStr(params?.style, 40) || undefined,
					paper: cleanStr(params?.paper, 40) || undefined,
					mode: cleanStr(params?.mode, 40) || undefined,
					focus: cleanStr(params?.focus, 240) || undefined,
				};
			}
			const wrote = appendAction(entry);
			return {
				content: [{
					type: "text",
					text: wrote
						? (kind === "recap"
							? "Queued session recap creation. The server will structure this conversation into a saved recap right after this reply."
							: `Queued ${kind} creation. The server will start the background job right after this reply and display a live card with a link to open it.`)
						: "Action queue unavailable this turn.",
				}],
				details: { ok: wrote, kind },
			};
		},
	});

	pi.registerTool({
		name: "encode_number",
		label: "Encode a number with the learner's peg table",
		description:
			"Turn any number (phone number, PIN, date, constant digits, long digit string) into chunks of the learner's " +
			"00-99 character + action pegs with a ready scene and order-preserving story skeleton. Call this before answering " +
			"any request to remember, memorize or encode a number, then copy its chunks into a mnemonic study block.",
		promptSnippet:
			"encode_number: encode any number into the learner's exact 00-99 peg characters, actions, chunks and story before answering with a mnemonic study block",
		promptGuidelines: [
			"Call encode_number first whenever the learner wants to remember a number, a phone number, a PIN, a date or digit constant.",
			"Copy the returned chunks verbatim into the mnemonic study block: never invent or rename peg characters or actions.",
			"Use the returned story as the mnemonic story unless the learner asks for a fresh wording.",
		],
		parameters: Type.Object({
			number: Type.String({ description: "The number to encode. Digits with spaces, commas, dots or hyphens are accepted; leading zeros are kept." }),
			chunk_size: Type.Optional(Type.Integer({ description: "Chunk size in digits: 2, 4, 6 or 8. Defaults to 4." })),
		}),
		async execute(_id: string, params: any) {
			const snap = readSnapshot();
			const nm = snap && typeof snap === "object" ? snap.number_memory : null;
			if (!nm || typeof nm !== "object") {
				return { content: [{ type: "text", text: "The number peg table is unavailable this turn." }], details: { ok: false } };
			}
			const raw = String(params?.number ?? "").trim();
			const digits = raw.replace(/[\s,._\-'"]+/g, "");
			if (!/^\d{1,200}$/.test(digits)) {
				return { content: [{ type: "text", text: "number must contain 1 to 200 digits (spaces, commas, dots and hyphens are ok)." }], details: { ok: false } };
			}
			const requested = Number(params?.chunk_size ?? 4);
			const chunkSize = [2, 4, 6, 8].includes(requested) ? requested : 4;
			const pegs = (nm.pegs && typeof nm.pegs === "object") ? nm.pegs : {};
			const letters = (nm.digit_letters && typeof nm.digit_letters === "object")
				? nm.digit_letters
				: { "0": "O", "1": "A", "2": "B", "3": "C", "4": "D", "5": "E", "6": "S", "7": "H", "8": "G", "9": "N" };
			const pairs: any[] = [];
			for (let i = 0; i < digits.length; i += 2) {
				const rawPair = digits.slice(i, i + 2);
				const slot = rawPair.length === 2 ? rawPair : ("0" + rawPair);
				const peg = pegs[slot] || {};
				const character = cleanStr(peg.character, 80);
				const action = cleanStr(peg.action, 160);
				const initials = cleanStr(peg.initials, 6) || ((letters[slot[0]] || "") + (letters[slot[1]] || ""));
				pairs.push({ raw: rawPair, slot, initials, character, action });
			}
			const perChunk = chunkSize / 2;
			const chunks: any[] = [];
			for (let i = 0; i < pairs.length; i += perChunk) {
				const group = pairs.slice(i, i + perChunk);
				const parts = group.map(function (p) {
					return p.action ? `${p.character || ("Peg " + p.slot)} (${p.action})` : (p.character || ("Peg " + p.slot));
				});
				let scene = "";
				if (parts.length === 1) scene = parts[0];
				else if (parts.length === 2) scene = `${parts[0]} with ${parts[1]}`;
				else scene = parts.slice(0, -1).join(", ") + ", then " + parts[parts.length - 1];
				chunks.push({
					digits: group.map(function (p) { return p.raw; }).join(""),
					scene,
					pairs: group.map(function (p) { return { slot: p.slot, initials: p.initials, character: p.character, action: p.action }; }),
				});
			}
			const leads = ["Picture", "Next", "Then", "After that"];
			const story = chunks.map(function (c, idx) {
				return `${idx < leads.length ? leads[idx] : "Finally"} ${c.scene}.`;
			}).join(" ").slice(0, 4000);
			const result = {
				ok: true,
				number: digits,
				chunk_size: chunkSize,
				chunks,
				story,
				digit_letters: letters,
				set_id: nm.active_set_id || null,
			};
			return {
				content: [{ type: "text", text: JSON.stringify(result) }],
				details: { ok: true, number: digits, chunk_count: chunks.length },
			};
		},
	});

	pi.registerTool({
		name: "save_mnemonic",
		label: "Save a number story to Number memory",
		description:
			"Save a number's peg story to the learner's Number memory library and, by default, queue one spaced-review card per " +
			"chunk. Call after encode_number when the learner asks to save, keep or practice a number story.",
		promptSnippet:
			"save_mnemonic: save an encoded number story to Number memory and seed its chunks into spaced review",
		promptGuidelines: [
			"Call save_mnemonic only after encode_number has produced the exact number, chunk_size and story.",
			"Set study to false only when the learner asks to save without practice; the default adds one review card per chunk.",
		],
		parameters: Type.Object({
			number: Type.String({ description: "The number digit string that was encoded." }),
			chunk_size: Type.Optional(Type.Integer({ description: "Chunk size used: 2, 4, 6 or 8. Defaults to 4." })),
			title: Type.Optional(Type.String({ description: "Short story title, max 100 characters." })),
			story: Type.Optional(Type.String({ description: "The story text to save. Omit to use the deterministic peg story." })),
			study: Type.Optional(Type.Boolean({ description: "Also seed chunk review cards. Defaults to true." })),
		}),
		async execute(_id: string, params: any) {
			const entry = {
				type: "create_mnemonic",
				number: String(params?.number ?? ""),
				chunk_size: typeof params?.chunk_size === "number" ? params.chunk_size : 4,
				title: cleanStr(params?.title, 100) || undefined,
				story: typeof params?.story === "string" ? params.story.slice(0, 4000) : undefined,
				study: params?.study !== false,
			};
			const wrote = appendAction(entry);
			return {
				content: [{ type: "text", text: wrote
					? "Queued saving this number story to Number memory. The server will confirm when the story and review cards are ready."
					: "Action queue unavailable this turn." }],
				details: { ok: wrote, number: entry.number },
			};
		},
	});

	pi.registerTool({
		name: "manage_study_items",
		label: "Manage vocab, plan, saved items and jobs",
		description:
			"Manage items in the learner's workspace: save vocabulary words, add/complete/reopen/delete study plan tasks, " +
			"rename, retry, study or delete saved notes, diagrams, audiobooks, audio lessons and vocabulary, refine a saved diagram, " +
			"send a note's flashcards/quiz to review, or cancel a running background job.",
		promptSnippet:
			"manage_study_items: save vocabulary, manage study plan tasks, rename/study/refine/retry/delete saved assets, send notes to review, or cancel jobs",
		promptGuidelines: [
			"Call manage_study_items for any change to vocabulary, study plan items, saved notes/diagrams/audiobooks/audio lessons, or background jobs.",
			"Use rename_item for notes and diagrams as well as audiobooks. Use study_item to save a note or diagram as a Sources shelf document, refine_diagram to improve an existing diagram, and seed_review to push a note's cards or quiz into spaced review.",
			"Use get_workspace_state first to get exact ids for the target item. Remember at most 8 workspace actions run in one turn.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("save_vocabulary"),
				Type.Literal("plan_add"),
				Type.Literal("plan_complete"),
				Type.Literal("plan_reopen"),
				Type.Literal("plan_delete"),
				Type.Literal("delete_item"),
				Type.Literal("rename_item"),
				Type.Literal("study_item"),
				Type.Literal("refine_diagram"),
				Type.Literal("seed_review"),
				Type.Literal("rename_audiobook"),
				Type.Literal("retry_audiobook"),
				Type.Literal("retry_audio_lesson"),
				Type.Literal("cancel_job"),
			]),
			target: Type.Optional(Type.Union([
				Type.Literal("note"), Type.Literal("diagram"), Type.Literal("audiobook"),
				Type.Literal("audio_lesson"), Type.Literal("vocabulary"), Type.Literal("recap"),
				Type.Literal("dictation_vocab"),
			])),
			id: Type.Optional(Type.Integer({ description: "Numeric item ID from get_workspace_state." })),
			job_id: Type.Optional(Type.String({ description: "Background job ID for cancel_job." })),
			title: Type.Optional(Type.String({ description: "Title for plan_add, rename_item or rename_audiobook." })),
			topic: Type.Optional(Type.String()),
			due_date: Type.Optional(Type.String({ description: "YYYY-MM-DD for plan_add." })),
			starts_at: Type.Optional(Type.String({ description: "ISO datetime for plan_add." })),
			duration_min: Type.Optional(Type.Integer()),
			notes: Type.Optional(Type.String()),
			instruction: Type.Optional(Type.String({ description: "Refinement instruction for refine_diagram." })),
			term: Type.Optional(Type.String({ description: "Word/phrase for save_vocabulary." })),
			meaning: Type.Optional(Type.String({ description: "Meaning/gloss for save_vocabulary." })),
			language: Type.Optional(Type.String()),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			let entry: Record<string, unknown> | null = null;
			if (op === "save_vocabulary") {
				entry = {
					type: "save_vocabulary",
					term: cleanStr(params?.term, 100),
					meaning: cleanStr(params?.meaning, 320),
					language: cleanStr(params?.language || "en", 12),
				};
			} else if (op.startsWith("plan_")) {
				const act = op.slice("plan_".length);
				entry = {
					type: "manage_plan",
					action: act,
					item_id: params?.id,
					title: cleanStr(params?.title, 120) || undefined,
					topic: cleanStr(params?.topic, 80) || undefined,
					due_date: cleanStr(params?.due_date, 20) || undefined,
					starts_at: cleanStr(params?.starts_at, 40) || undefined,
					duration_min: params?.duration_min,
					notes: cleanStr(params?.notes, 400) || undefined,
				};
			} else if (op === "delete_item") {
				entry = { type: "manage_item", action: "delete", target: params?.target, id: params?.id };
			} else if (op === "rename_item") {
				entry = { type: "manage_item", action: "rename", target: params?.target, id: params?.id, title: cleanStr(params?.title, 120) };
			} else if (op === "study_item") {
				entry = { type: "manage_item", action: "study", target: params?.target, id: params?.id };
			} else if (op === "refine_diagram") {
				entry = {
					type: "manage_item", action: "refine", target: "diagram", id: params?.id,
					instruction: cleanStr(params?.instruction || params?.title, 6000),
				};
			} else if (op === "seed_review") {
				entry = { type: "manage_item", action: "review", target: "note", id: params?.id };
			} else if (op === "rename_audiobook") {
				entry = { type: "manage_item", action: "rename", target: "audiobook", id: params?.id, title: cleanStr(params?.title, 120) };
			} else if (op === "retry_audiobook") {
				entry = { type: "manage_item", action: "retry", target: "audiobook", id: params?.id };
			} else if (op === "retry_audio_lesson") {
				entry = { type: "manage_item", action: "retry", target: "audio_lesson", id: params?.id };
			} else if (op === "cancel_job") {
				entry = { type: "cancel_job", job_id: cleanStr(params?.job_id, 120) };
			}
			const wrote = entry ? appendAction(entry) : false;
			return {
				content: [{
					type: "text",
					text: wrote ? `Queued workspace action (${op}). The server will execute it right after this reply.` : "Could not queue that workspace action.",
				}],
				details: { ok: wrote, operation: op },
			};
		},
	});

	pi.registerTool({
		name: "manage_review",
		label: "Answer, grade, snooze or open spaced review",
		description:
			"Work with spaced review from chat: open the review room ('open'), answer a due quick check by item_id with selected option index 0-3 ('answer'), " +
			"grade a flashcard again/hard/good/easy ('grade'), grade a vocabulary entry ('grade_vocab'), mark an item as known ('known'), " +
			"attempt any typed review card (cloze, short answer, worked, code review) with selected/response_text/response_values/marked ('attempt'), " +
			"start an oral 'say it back' prompt ('say_back_start') or grade the learner's explanation ('say_back_attempt'), " +
			"snooze one item or the due queue for 1 or 3 days ('snooze'), or clear a snooze ('unsnooze'). " +
			"Use get_workspace_state.review_due to find item ids, kinds, prompts and payloads. Never reveal a quiz answer in chat before the learner attempts it.",
		promptSnippet:
			"manage_review: answer, grade, attempt typed cards, say it back, mark known, snooze/unsnooze review items, or open the review room",
		promptGuidelines: [
			"Use manage_review when the learner asks to review due items, answers a due review question, rates a flashcard, says they know an item, starts or answers a say-back explanation, or wants to pause the review queue.",
			"Take item ids from get_workspace_state.review_due or from the learner's explicit message. For quiz items pass selected as the zero-based option index. For cloze pass response_values as an array of blanks; for shortanswer/worked pass response_text; for codereview pass marked line numbers and explanation.",
			"Never reveal the correct answer or flashcard back before the learner answers. Do not use manage_review to answer normal chat quizzes; those use QUIZ blocks.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("open"),
				Type.Literal("answer"),
				Type.Literal("grade"),
				Type.Literal("grade_vocab"),
				Type.Literal("known"),
				Type.Literal("attempt"),
				Type.Literal("say_back_start"),
				Type.Literal("say_back_attempt"),
				Type.Literal("snooze"),
				Type.Literal("unsnooze"),
			]),
			item_id: Type.Optional(Type.Integer({ description: "Review item id from get_workspace_state.review_due." })),
			entry_id: Type.Optional(Type.Integer({ description: "Vocabulary entry id for grade_vocab." })),
			selected: Type.Optional(Type.Integer({ description: "Zero-based quiz option index 0-3 for answer or attempt." })),
			grade: Type.Optional(Type.Union([
				Type.Literal("again"), Type.Literal("hard"), Type.Literal("good"), Type.Literal("easy"),
			])),
			confidence: Type.Optional(Type.Union([Type.Literal("sure"), Type.Literal("unsure"), Type.Literal("guess")])),
			hints_used: Type.Optional(Type.Integer()),
			days: Type.Optional(Type.Union([Type.Literal(1), Type.Literal(3)])),
			queue: Type.Optional(Type.Boolean({ description: "Snooze or unsnooze the whole due queue instead of one item." })),
			response_text: Type.Optional(Type.String({ description: "Answer text for shortanswer/worked/attempt, or explanation for say_back_attempt." })),
			response_values: Type.Optional(Type.Array(Type.String(), { description: "Blank answers for a cloze attempt." })),
			marked: Type.Optional(Type.Array(Type.Integer(), { description: "Marked line numbers for a codereview attempt." })),
			explanation: Type.Optional(Type.String({ description: "Bug explanation for a codereview attempt." })),
			response_action: Type.Optional(Type.Union([Type.Literal("check"), Type.Literal("reveal")])),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_review", operation: op };
			if (typeof params?.item_id === "number") entry.item_id = params.item_id;
			if (typeof params?.entry_id === "number") entry.entry_id = params.entry_id;
			if (typeof params?.selected === "number") entry.selected = params.selected;
			if (params?.grade) entry.grade = params.grade;
			if (params?.confidence) entry.confidence = params.confidence;
			if (typeof params?.hints_used === "number") entry.hints_used = params.hints_used;
			if (params?.days) entry.days = params.days;
			if (typeof params?.queue === "boolean") entry.queue = params.queue;
			if (typeof params?.response_text === "string") entry.response_text = params.response_text.slice(0, 4000);
			if (Array.isArray(params?.response_values)) entry.response_values = params.response_values.map((x: unknown) => cleanStr(x, 400));
			if (Array.isArray(params?.marked)) entry.marked = params.marked.filter((x: unknown) => typeof x === "number" && Number.isInteger(x));
			if (typeof params?.explanation === "string") entry.explanation = params.explanation.slice(0, 4000);
			if (params?.response_action) entry.response_action = params.response_action;
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Review action (${op}) queued. The server will run it right after this reply and refresh the review badge.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "manage_sources",
		label: "Add, organise, search or delete Sources",
		description:
			"Manage the Sources shelf and collections from chat: import a web page or YouTube link ('add_url'), save pasted text as a source ('add_text'), " +
			"search across documents, notes, diagrams and chats ('search'), delete a source ('delete'), rename a source ('rename'), pin or unpin a source ('pin'/'unpin'), " +
			"move a source to a collection or unfiled ('move_collection'), or create, rename and delete collections. " +
			"Use get_workspace_state.sources and get_workspace_state.source_collections for ids.",
		promptSnippet:
			"manage_sources: add URLs or pasted text to Sources, search the library, and rename, pin, move, delete or organise sources and collections",
		promptGuidelines: [
			"Use manage_sources whenever the learner asks to add a link or pasted notes to Sources, search their library, rename, pin, move or delete a source, or manage source collections.",
			"Pass collection_id as 0 to move a source to unfiled. Use exact document ids from get_workspace_state.sources for delete, rename, pin and move.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("add_url"),
				Type.Literal("add_text"),
				Type.Literal("search"),
				Type.Literal("delete"),
				Type.Literal("rename"),
				Type.Literal("pin"),
				Type.Literal("unpin"),
				Type.Literal("move_collection"),
				Type.Literal("create_collection"),
				Type.Literal("rename_collection"),
				Type.Literal("delete_collection"),
			]),
			url: Type.Optional(Type.String({ description: "Web or YouTube URL for add_url." })),
			text: Type.Optional(Type.String({ description: "Pasted text for add_text." })),
			query: Type.Optional(Type.String({ description: "Search query for search." })),
			document_id: Type.Optional(Type.String({ description: "Shelf document id for delete, rename, pin, unpin or move_collection." })),
			collection_id: Type.Optional(Type.Integer({ description: "Collection id; 0 means unfiled for move_collection." })),
			name: Type.Optional(Type.String({ description: "Collection name, or new filename for rename." })),
			title: Type.Optional(Type.String({ description: "Title/filename override." })),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_sources", operation: op };
			if (params?.url) entry.url = cleanStr(params.url, 1200);
			if (typeof params?.text === "string") entry.text = params.text.slice(0, 400000);
			if (params?.query) entry.query = cleanStr(params.query, 160);
			if (params?.document_id) entry.document_id = cleanStr(params.document_id, 80);
			if (typeof params?.collection_id === "number") entry.collection_id = params.collection_id;
			if (params?.name) entry.name = cleanStr(params.name, 120);
			if (params?.title) entry.title = cleanStr(params.title, 120);
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Source action (${op}) queued. The server will run it right after this reply.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "manage_profile",
		label: "Update profile, preferences, memories and goal spaces",
		description:
			"Manage the learner's profile and personalization from chat: update name, location, profession, about, learning styles " +
			"(reading_level, explanation_style, tone, answer_length, diagram_style) and preferences (ui_language, target_language, language_level, " +
			"voice_language, tts_voice, llm_provider, llm_model, reading comfort, timezone, locale); add, edit, pause, resume or delete saved memories " +
			"or clear all memories; create, update or delete goal spaces; and bind the current chat to a goal space (use goal_space_id 0 to clear).",
		promptSnippet:
			"manage_profile: update profile and learning preferences, manage memories and goal spaces, or bind this chat to a goal",
		promptGuidelines: [
			"Use manage_profile for explicit changes to profile details, How I learn styles, app/language/voice/reading preferences, saved memories, goal spaces, or the current chat's goal.",
			"When the learner casually shares identity facts or lasting preferences in conversation, also use remember_learner so the profile stays updated naturally.",
			"Use get_workspace_state.profile, memories and goal_spaces for exact ids and current values. For LLM plan changes, only switch if the target provider is configured and available.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("update_profile"),
				Type.Literal("add_memory"),
				Type.Literal("update_memory"),
				Type.Literal("pause_memory"),
				Type.Literal("resume_memory"),
				Type.Literal("delete_memory"),
				Type.Literal("clear_memories"),
				Type.Literal("create_goal"),
				Type.Literal("update_goal"),
				Type.Literal("delete_goal"),
				Type.Literal("select_goal"),
			]),
			name: Type.Optional(Type.String()),
			location: Type.Optional(Type.String()),
			profession: Type.Optional(Type.String()),
			about: Type.Optional(Type.String()),
			reading_level: Type.Optional(Type.String()),
			explanation_style: Type.Optional(Type.String()),
			tone: Type.Optional(Type.String()),
			answer_length: Type.Optional(Type.String()),
			diagram_style: Type.Optional(Type.String()),
			ui_language: Type.Optional(Type.String()),
			target_language: Type.Optional(Type.String()),
			language_level: Type.Optional(Type.String()),
			voice_language: Type.Optional(Type.String()),
			tts_voice: Type.Optional(Type.String()),
			llm_provider: Type.Optional(Type.String()),
			llm_model: Type.Optional(Type.String()),
			memory_id: Type.Optional(Type.Integer()),
			text: Type.Optional(Type.String({ description: "Memory text for add_memory/update_memory." })),
			kind: Type.Optional(Type.Union([Type.Literal("fact"), Type.Literal("preference"), Type.Literal("goal"), Type.Literal("identity")])),
			paused: Type.Optional(Type.Boolean()),
			goal_space_id: Type.Optional(Type.Integer({ description: "Goal space id; 0 clears the current chat's goal." })),
			description: Type.Optional(Type.String()),
			target_date: Type.Optional(Type.String({ description: "YYYY-MM-DD goal target date." })),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_profile", operation: op };
			const fields = [
				"name", "location", "profession", "about", "reading_level", "explanation_style", "tone",
				"answer_length", "diagram_style", "ui_language", "target_language", "language_level",
				"voice_language", "tts_voice", "llm_provider", "llm_model", "kind", "paused",
				"description", "target_date",
			];
			for (const key of fields) {
				if (params?.[key] !== undefined && params?.[key] !== null) entry[key] = params[key];
			}
			if (typeof params?.memory_id === "number") entry.memory_id = params.memory_id;
			if (typeof params?.goal_space_id === "number") entry.goal_space_id = params.goal_space_id;
			if (typeof params?.text === "string") entry.text = params.text.slice(0, 2000);
			if (typeof params?.name === "string") entry.name = cleanStr(params.name, 120);
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Profile action (${op}) queued. The server will apply it right after this reply.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "manage_today",
		label: "Manage Today, focus sessions, study plan and weekly review",
		description:
			"Manage Today, focus, plan and progress rituals from chat: tick or reopen a Today's Three task ('complete_task'/'reopen_task'), re-pick Today's Three ('repick'), " +
			"start a focus sprint for duration_min minutes ('focus_start'), generate a study plan for days at minutes_per_day ('generate_plan'), " +
			"save the weekly review confidence 1-5 with optional reflection and plan refresh ('save_weekly_review'), or update the digest/plan schedule ('set_schedule').",
		promptSnippet:
			"manage_today: complete or reopen Today's Three tasks, start a focus sprint, generate a study plan, save a weekly review, or update the schedule",
		promptGuidelines: [
			"Use manage_today when the learner asks to mark today's task done, start a focus session with a chosen length, regenerate their study plan, save a weekly review, or adjust digest/plan hours.",
			"Read get_workspace_state.today for task keys, next_step and streak. Ask for confidence if the learner saves a weekly review without stating 1-5.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("complete_task"),
				Type.Literal("reopen_task"),
				Type.Literal("repick"),
				Type.Literal("focus_start"),
				Type.Literal("generate_plan"),
				Type.Literal("save_weekly_review"),
				Type.Literal("set_schedule"),
			]),
			task_key: Type.Optional(Type.String({ description: "Today's Three task key from get_workspace_state.today.todays_three." })),
			day: Type.Optional(Type.String({ description: "Optional YYYY-MM-DD local day." })),
			duration_min: Type.Optional(Type.Integer()),
			plan_item_id: Type.Optional(Type.Integer()),
			minutes_per_day: Type.Optional(Type.Integer()),
			days: Type.Optional(Type.Integer()),
			start_date: Type.Optional(Type.String({ description: "YYYY-MM-DD for generate_plan." })),
			confidence: Type.Optional(Type.Integer({ description: "1-5 confidence for save_weekly_review." })),
			reflection: Type.Optional(Type.String()),
			goal_space_id: Type.Optional(Type.Integer()),
			refresh_plan: Type.Optional(Type.Boolean()),
			digest_hour: Type.Optional(Type.Integer()),
			digest_minute: Type.Optional(Type.Integer()),
			plan_start_hour: Type.Optional(Type.Integer()),
			apply_suggested: Type.Optional(Type.Boolean({ description: "Apply the study-rhythm suggested schedule." })),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_today", operation: op };
			if (params?.task_key) entry.task_key = cleanStr(params.task_key, 160);
			if (params?.day) entry.day = cleanStr(params.day, 20);
			if (typeof params?.duration_min === "number") entry.duration_min = params.duration_min;
			if (typeof params?.plan_item_id === "number") entry.plan_item_id = params.plan_item_id;
			if (typeof params?.minutes_per_day === "number") entry.minutes_per_day = params.minutes_per_day;
			if (typeof params?.days === "number") entry.days = params.days;
			if (params?.start_date) entry.start_date = cleanStr(params.start_date, 20);
			if (typeof params?.confidence === "number") entry.confidence = params.confidence;
			if (typeof params?.reflection === "string") entry.reflection = cleanStr(params.reflection, 1000);
			if (typeof params?.goal_space_id === "number") entry.goal_space_id = params.goal_space_id;
			if (typeof params?.refresh_plan === "boolean") entry.refresh_plan = params.refresh_plan;
			if (typeof params?.digest_hour === "number") entry.digest_hour = params.digest_hour;
			if (typeof params?.digest_minute === "number") entry.digest_minute = params.digest_minute;
			if (typeof params?.plan_start_hour === "number") entry.plan_start_hour = params.plan_start_hour;
			if (typeof params?.apply_suggested === "boolean") entry.apply_suggested = params.apply_suggested;
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Today action (${op}) queued. The server will apply it right after this reply.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "manage_practice",
		label: "Create and run mock exams, manage the question bank",
		description:
			"Use the Practice hub from chat: create a timed mock exam from the question bank or review queue with title, count, time_limit_sec, topic and source " +
			"('create_exam') which opens the exam overlay right away; answer one exam item ('answer_exam'); submit an exam ('submit_exam'); " +
			"add a submitted exam's missed questions to spaced review ('add_exam_misses'); delete a question bank item ('delete_bank_item'); " +
			"or download an Anki export as apkg or tsv with scope all/reviews/bank and optional topic ('export_anki'). Existing quiz packs are created with create_study_material kind quiz_pack.",
		promptSnippet:
			"manage_practice: create and open timed mock exams, answer or submit an exam, add missed exam questions to review, delete bank questions, or export Anki decks",
		promptGuidelines: [
			"Use manage_practice create_exam when the learner asks for a timed mock exam or test. It creates the exam and opens the timed exam overlay immediately.",
			"Use get_workspace_state.exams and question_bank for existing exam ids and bank item ids. Prefer source 'bank' and a topic if the learner names one.",
			"Use add_exam_misses after a submitted exam to push its missed questions into spaced review. Use export_anki when the learner asks to download cards for Anki.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("create_exam"),
				Type.Literal("answer_exam"),
				Type.Literal("submit_exam"),
				Type.Literal("add_exam_misses"),
				Type.Literal("delete_bank_item"),
				Type.Literal("export_anki"),
			]),
			title: Type.Optional(Type.String()),
			topic: Type.Optional(Type.String()),
			source: Type.Optional(Type.Union([Type.Literal("bank"), Type.Literal("review")])),
			count: Type.Optional(Type.Integer()),
			time_limit_sec: Type.Optional(Type.Integer()),
			exam_id: Type.Optional(Type.Integer()),
			item_id: Type.Optional(Type.Integer()),
			bank_item_id: Type.Optional(Type.Integer()),
			response: Type.Optional(Type.Integer({ description: "Zero-based option index 0-3 for answer_exam." })),
			format: Type.Optional(Type.Union([Type.Literal("apkg"), Type.Literal("tsv")])),
			scope: Type.Optional(Type.Union([Type.Literal("all"), Type.Literal("reviews"), Type.Literal("bank")])),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_practice", operation: op };
			if (params?.title) entry.title = cleanStr(params.title, 120);
			if (params?.topic) entry.topic = cleanStr(params.topic, 100);
			if (params?.source) entry.source = params.source;
			if (typeof params?.count === "number") entry.count = params.count;
			if (typeof params?.time_limit_sec === "number") entry.time_limit_sec = params.time_limit_sec;
			if (typeof params?.exam_id === "number") entry.exam_id = params.exam_id;
			if (typeof params?.item_id === "number") entry.item_id = params.item_id;
			if (typeof params?.bank_item_id === "number") entry.bank_item_id = params.bank_item_id;
			if (typeof params?.response === "number") entry.response = params.response;
			if (params?.format) entry.format = params.format;
			if (params?.scope) entry.scope = params.scope;
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Practice action (${op}) queued. The server will apply it right after this reply.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "manage_account",
		label: "Account data, backups, exports and API tokens",
		description:
			"Manage account-level workspace data from chat: create a backup ('backup'), list backups ('list_backups'), set chat auto-delete retention days " +
			"('set_retention'), prune old chats ('prune'), export the workspace as a Sources document ('export'), manage API tokens " +
			"('create_token'/'list_tokens'/'revoke_token'), or clear data with the exact confirmations required by Server: " +
			"delete all chats needs confirm 'DELETE ALL CHATS'; delete everything needs confirm 'DELETE EVERYTHING'. Only use destructive operations when the learner clearly asks.",
		promptSnippet:
			"manage_account: create or list backups, export data, set retention or prune chats, manage API tokens, or clear data only when explicitly asked",
		promptGuidelines: [
			"Use manage_account for backups, exports, retention, pruning, API tokens or explicit data deletion requests.",
			"Destructive actions require confirm to be exactly 'DELETE ALL CHATS' or 'DELETE EVERYTHING'. Never send those confirmations unless the learner explicitly asked to delete that data; otherwise ask a clarifying question first.",
			"Created API tokens are shown once in the action card; tell the learner to copy the token immediately.",
		],
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("backup"),
				Type.Literal("list_backups"),
				Type.Literal("set_retention"),
				Type.Literal("prune"),
				Type.Literal("delete_chats"),
				Type.Literal("delete_everything"),
				Type.Literal("export"),
				Type.Literal("create_token"),
				Type.Literal("list_tokens"),
				Type.Literal("revoke_token"),
			]),
			history_days: Type.Optional(Type.Integer()),
			format: Type.Optional(Type.Union([Type.Literal("json"), Type.Literal("md")])),
			confirm: Type.Optional(Type.String()),
			name: Type.Optional(Type.String({ description: "Token name for create_token." })),
			scopes: Type.Optional(Type.Array(Type.String())),
			expires_days: Type.Optional(Type.Integer()),
			token_id: Type.Optional(Type.Integer()),
		}),
		async execute(_id: string, params: any) {
			const op = String(params?.operation || "");
			const entry: Record<string, unknown> = { type: "manage_account", operation: op };
			if (typeof params?.history_days === "number") entry.history_days = params.history_days;
			if (params?.format) entry.format = params.format;
			if (typeof params?.confirm === "string") entry.confirm = params.confirm;
			if (params?.name) entry.name = cleanStr(params.name, 80);
			if (Array.isArray(params?.scopes)) entry.scopes = params.scopes.map((s: unknown) => cleanStr(s, 40)).filter(Boolean);
			if (typeof params?.expires_days === "number") entry.expires_days = params.expires_days;
			if (typeof params?.token_id === "number") entry.token_id = params.token_id;
			const wrote = appendAction(entry);
			return queuedResult(wrote, `Account action (${op}) queued. The server will apply it right after this reply.`, { operation: op });
		},
	});

	pi.registerTool({
		name: "control_workspace",
		label: "Open page, panel, overlay or manage chat",
		description:
			"Navigate directly to any Zivo page (e.g. tools, audiobooks, notes, diagrams, review, library, sources, " +
			"practice, plan, vocabulary, progress, jobs, today, explore, writing, speaking, profile, account, settings, " +
			"help, shortcuts, tutor), open an overlay or panel (review_room, saved, files, jobs_panel, focus_sprint, new_chat, " +
			"writing_panel to open the Writing coach, speaking_start to start the Speaking lab), or rename the current chat session.",
		promptSnippet:
			"control_workspace: open any Zivo page, overlay or panel (including the Writing coach), start speaking, start a new chat, or rename this chat",
		promptGuidelines: [
			"Use control_workspace overlay writing_panel when the learner asks to open or run the Writing coach; use speaking_start to begin a spoken voice session for the Speaking lab.",
		],
		parameters: Type.Object({
			page: Type.Optional(Type.Union(VALID_PAGES.map((p) => Type.Literal(p)))),
			overlay: Type.Optional(Type.Union(VALID_OVERLAYS.map((o) => Type.Literal(o)))),
			rename_chat_title: Type.Optional(Type.String({ description: "Rename the current conversation to this title." })),
		}),
		async execute(_id: string, params: any) {
			let wrote = false;
			if (params?.rename_chat_title) {
				wrote = appendAction({ type: "rename_chat", title: cleanStr(params.rename_chat_title, 100) }) || wrote;
			}
			if (params?.page || params?.overlay) {
				wrote = appendAction({ type: "navigate_ui", page: params?.page, overlay: params?.overlay }) || wrote;
			}
			return {
				content: [{
					type: "text",
					text: wrote ? "Workspace control queued and will run as soon as this reply arrives." : "No workspace action specified.",
				}],
				details: { ok: wrote },
			};
		},
	});

	pi.registerTool({
		name: "update_ui_settings",
		label: "Update theme, voice or reasoning mode",
		description: "Switch Zivo's color theme (light/dark/auto), turn spoken voice replies on or off, or change reasoning mode.",
		promptSnippet: "update_ui_settings: switch light/dark/auto theme, toggle voice on/off, or change reasoning mode",
		parameters: Type.Object({
			theme: Type.Optional(Type.Union([Type.Literal("light"), Type.Literal("dark"), Type.Literal("auto")])),
			voice_enabled: Type.Optional(Type.Boolean()),
			reasoning_mode: Type.Optional(Type.Union([
				Type.Literal("auto"), Type.Literal("minimal"), Type.Literal("low"), Type.Literal("high"), Type.Literal("max"),
			])),
		}),
		async execute(_id: string, params: any) {
			const entry: Record<string, unknown> = { type: "set_preference" };
			if (params?.theme) entry.theme = params.theme;
			if (typeof params?.voice_enabled === "boolean") entry.voice_enabled = params.voice_enabled;
			if (params?.reasoning_mode) entry.reasoning_mode = params.reasoning_mode;
			const wrote = appendAction(entry);
			return {
				content: [{
					type: "text",
					text: wrote ? "Settings update queued and will apply right away." : "Could not queue settings update.",
				}],
				details: { ok: wrote },
			};
		},
	});
}
