/**
 * Zivo universal workspace tools for Pi tutor runs (harness/extensions/zivo-tools.ts).
 *
 * Lets the learner control every Zivo feature directly from the chat window:
 * inspect attached PDFs and saved items, generate audiobooks, audio lessons,
 * notes, revision sheets, flashcards, quizzes, diagrams, cartoon explainers,
 * and quiz packs, manage vocabulary, study plan items, saved items and jobs,
 * open any page or overlay, and toggle UI settings (theme, voice, reasoning).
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
	"diagrams", "library", "sources", "practice", "plan", "progress", "jobs",
	"vocabulary", "writing", "speaking", "profile", "account", "settings",
	"help", "shortcuts",
] as const;

const VALID_OVERLAYS = [
	"review_room", "saved", "files", "jobs_panel", "focus_sprint", "new_chat",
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

export default function zivoTools(pi: ExtensionAPI) {
	pi.registerTool({
		name: "get_workspace_state",
		label: "Check workspace state",
		description:
			"Inspect the learner's live Zivo workspace: PDFs/files attached to this turn, saved shelf sources, " +
			"recent notes, diagrams, audiobooks, audio lessons, background jobs, spaced review counts, vocabulary, " +
			"study plan items, and which generators (TTS/audiobooks, notes, diagrams, MCQ packs) are available.",
		promptSnippet:
			"get_workspace_state: check attached PDFs, sources, notes, diagrams, audiobooks, jobs, review due count, vocab, plan and server capabilities",
		promptGuidelines: [
			"Call get_workspace_state before referencing IDs of saved notes, diagrams, audiobooks, jobs, plan items or shelf sources, or when the learner asks what is in their workspace.",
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
		label: "Create notes, diagrams, flashcards or quizzes",
		description:
			"Generate studio assets right from chat: handwritten notes ('notes'), revision sheet ('revision'), " +
			"flashcard deck ('flashcards'), editable quiz ('quiz'), visual diagram ('diagram'), cartoon explainer ('cartoon'), " +
			"or bulk MCQ exam pack ('quiz_pack'). Accepts an attached/shelf document ('latest', id, or filename), " +
			"a YouTube URL (for notes/revision/flashcards/quiz), a saved note_id (for diagrams), or prompt/text.",
		promptSnippet:
			"create_study_material: generate notes, revision sheets, flashcards, quizzes, diagrams, cartoon explainers, or MCQ quiz packs from PDFs, YouTube URLs, notes, or prompts",
		promptGuidelines: [
			"Use create_study_material whenever the learner asks to create/generate notes, a revision sheet, flashcards, a quiz pack, a studio diagram, or a cartoon explainer from an attached PDF, YouTube link, or topic.",
			"Pass document_id: 'latest' when referring to the file just attached in chat.",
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
			]),
			document_id: Type.Optional(Type.String({ description: "'latest', shelf document_id, or filename substring." })),
			note_id: Type.Optional(Type.Integer({ description: "Saved note ID when building a diagram from a note." })),
			url: Type.Optional(Type.String({ description: "YouTube URL when creating notes/revision/flashcards/quiz from a video." })),
			prompt: Type.Optional(Type.String({ description: "Topic or description for diagram/cartoon." })),
			text: Type.Optional(Type.String({ description: "Source text for notes/revision/flashcards/quiz." })),
			title: Type.Optional(Type.String({ description: "Short title." })),
			topic: Type.Optional(Type.String({ description: "Topic label for quiz_pack." })),
			count: Type.Optional(Type.Integer({ description: "Question count (3-30) for quiz_pack." })),
			difficulty: Type.Optional(Type.Union([
				Type.Literal("easy"), Type.Literal("standard"), Type.Literal("hard"), Type.Literal("mixed"),
			])),
			diagram_type: Type.Optional(Type.String({ description: "Optional diagram type (e.g. flowchart, concept, architecture, sequence, mindmap)." })),
			style: Type.Optional(Type.String({ description: "Optional notes handwriting style." })),
			paper: Type.Optional(Type.String({ description: "Optional notes paper layout." })),
			mode: Type.Optional(Type.String({ description: "Optional notes mode." })),
			focus: Type.Optional(Type.String({ description: "Optional focus instruction." })),
		}),
		async execute(_id: string, params: any) {
			const kind = String(params?.kind || "notes");
			let entry: Record<string, unknown>;
			if (kind === "diagram" || kind === "cartoon") {
				entry = {
					type: "create_diagram",
					document_id: cleanStr(params?.document_id, 180) || undefined,
					note_id: typeof params?.note_id === "number" ? params.note_id : undefined,
					prompt: typeof params?.prompt === "string" ? params.prompt.slice(0, 6000) : undefined,
					diagram_type: cleanStr(params?.diagram_type, 40) || undefined,
					preset: kind === "cartoon" ? "cartoon" : undefined,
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
						? `Queued ${kind} creation. The server will start the background job right after this reply and display a live card with a link to open it.`
						: "Action queue unavailable this turn.",
				}],
				details: { ok: wrote, kind },
			};
		},
	});

	pi.registerTool({
		name: "manage_study_items",
		label: "Manage vocab, plan, saved items and jobs",
		description:
			"Manage items in the learner's workspace: save vocabulary words, add/complete/reopen/delete study plan tasks, " +
			"rename/retry/delete audiobooks, delete notes/diagrams/audio lessons/vocabulary, or cancel a running background job.",
		promptSnippet:
			"manage_study_items: save vocabulary, manage study plan tasks, rename/retry/delete saved assets, or cancel background jobs",
		parameters: Type.Object({
			operation: Type.Union([
				Type.Literal("save_vocabulary"),
				Type.Literal("plan_add"),
				Type.Literal("plan_complete"),
				Type.Literal("plan_reopen"),
				Type.Literal("plan_delete"),
				Type.Literal("delete_item"),
				Type.Literal("rename_audiobook"),
				Type.Literal("retry_audiobook"),
				Type.Literal("cancel_job"),
			]),
			target: Type.Optional(Type.Union([
				Type.Literal("note"), Type.Literal("diagram"), Type.Literal("audiobook"),
				Type.Literal("audio_lesson"), Type.Literal("vocabulary"),
			])),
			id: Type.Optional(Type.Integer({ description: "Numeric item ID from get_workspace_state." })),
			job_id: Type.Optional(Type.String({ description: "Background job ID for cancel_job." })),
			title: Type.Optional(Type.String({ description: "Title for plan_add or rename_audiobook." })),
			topic: Type.Optional(Type.String()),
			due_date: Type.Optional(Type.String({ description: "YYYY-MM-DD for plan_add." })),
			starts_at: Type.Optional(Type.String({ description: "ISO datetime for plan_add." })),
			duration_min: Type.Optional(Type.Integer()),
			notes: Type.Optional(Type.String()),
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
			} else if (op === "rename_audiobook") {
				entry = { type: "manage_item", action: "rename", target: "audiobook", id: params?.id, title: cleanStr(params?.title, 120) };
			} else if (op === "retry_audiobook") {
				entry = { type: "manage_item", action: "retry", target: "audiobook", id: params?.id };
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
		name: "control_workspace",
		label: "Open page, overlay or manage chat",
		description:
			"Navigate directly to any Zivo page (e.g. tools, audiobooks, notes, diagrams, review, library, sources, " +
			"practice, plan, vocabulary, progress, jobs, today, explore, writing, speaking, profile, account, settings, " +
			"help, shortcuts, tutor), open an overlay (review_room, saved, files, jobs_panel, focus_sprint, new_chat), " +
			"or rename the current chat session.",
		promptSnippet:
			"control_workspace: open any Zivo page or overlay, start a new chat, or rename this chat when asked",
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
