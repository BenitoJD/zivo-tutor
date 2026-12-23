/**
 * Zivo learner memory + clock tools for Pi tutor runs (harness/extensions/zivo-memory.ts).
 *
 * Loaded explicitly with `-e` alongside zivo-research.ts, after the tutor policy
 * has been filled in with the learner profile and current local date/time. Two tools:
 *
 *   remember_learner      Save durable learner details (name, location, profession,
 *                         about) and/or one lasting memory (fact, preference, goal,
 *                         identity). Entries are appended as JSON lines to the
 *                         per-turn spool file in ZIVO_MEMORY_SPOOL; the Python
 *                         harness reads and applies them to PostgreSQL after Pi
 *                         exits, so nothing is written to the database by Pi itself.
 *   get_current_datetime  Exact local weekday, date, time and timezone on demand,
 *                         for "what day is it?" and relative-date reasoning.
 *
 * Offline, no network, no shell: only fs append to the per-turn spool file.
 */
import { Type } from "typebox";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { appendFileSync } from "node:fs";

const SPOOL_FILE = (process.env.ZIVO_MEMORY_SPOOL || "").trim();
const PROFILE_LIMITS: Record<string, number> = { name: 80, location: 120, profession: 120, about: 800 };
const MEMORY_LIMIT = 240;
const KINDS = ["fact", "preference", "goal", "identity"] as const;

function clean(value: unknown, limit: number): string {
	const text = String(value ?? "")
		.replace(/[\u2012\u2013\u2014\u2015]/g, "-")
		.replace(/[\u0000-\u001f\u007f]+/g, " ")
		.replace(/\s+/g, " ")
		.trim();
	return text.slice(0, limit).trim();
}

function appendSpool(entry: Record<string, unknown>): boolean {
	if (!SPOOL_FILE) return false;
	try {
		appendFileSync(SPOOL_FILE, JSON.stringify(entry) + "\n", "utf8");
		return true;
	} catch {
		return false;
	}
}

function pad2(n: number): string {
	return String(n).padStart(2, "0");
}

function localDateTime(): { weekday: string; date: string; time: string; timezone: string; utcOffset: string; iso: string } {
	const now = new Date();
	const weekday = new Intl.DateTimeFormat("en-US", { weekday: "long" }).format(now);
	const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric" }).format(now);
	const time = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false }).format(now);
	let timezone = "local time";
	try {
		timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || timezone;
	} catch {
		// keep fallback
	}
	const off = -now.getTimezoneOffset();
	const sign = off >= 0 ? "+" : "-";
	const utcOffset = "UTC" + sign + pad2(Math.floor(Math.abs(off) / 60)) + ":" + pad2(Math.abs(off) % 60);
	return { weekday, date, time, timezone, utcOffset, iso: now.toISOString() };
}

export default function zivoMemory(pi: ExtensionAPI) {
	pi.registerTool({
		name: "remember_learner",
		label: "Remember learner details",
		description:
			"Save lasting details about the learner so Zivo remembers them in future chats: their name, where they live, " +
			"what they do (profession or studies), a short about/goals note, and/or one durable memory such as a preference, " +
			"learning goal or personal fact they shared. Call this in the same turn whenever the learner shares or corrects " +
			"such details. Never save passwords, secrets, payment data, or temporary quiz answers.",
		promptSnippet:
			"remember_learner: save the learner's name, location, profession, goals or lasting preferences when they share or correct them",
		promptGuidelines: [
			"Call remember_learner whenever the learner tells you their name, where they live, what they do or study, the goals they are working toward, or a lasting preference about how they want to learn.",
			"When the learner corrects an earlier detail (for example a new city or a new course), call remember_learner with the corrected value so the profile stays accurate.",
			"Only pass the fields that were newly shared or corrected; leave other fields out so existing details are preserved. Use memory for one concise third-person fact, preference, goal or identity detail.",
			"Do not call remember_learner for one-off quiz answers, transient questions, passwords, financial details or anything the learner asks you not to remember.",
		],
		parameters: Type.Object({
			name: Type.Optional(Type.String({ description: "The learner's name or preferred name." })),
			location: Type.Optional(Type.String({ description: "Where the learner lives (city, region or country)." })),
			profession: Type.Optional(
				Type.String({ description: "What the learner does, for example student, software engineer, teacher." }),
			),
			about: Type.Optional(
				Type.String({ description: "Short optional note about the learner's goals, interests or learning style." }),
			),
			memory: Type.Optional(
				Type.String({ description: "One concise lasting memory to save, written in third person." }),
			),
			kind: Type.Optional(
				Type.String({ description: "Kind of memory: fact, preference, goal or identity (default fact)." }),
			),
		}),
		async execute(_toolCallId: string, params: any) {
			const saved: Record<string, string> = {};
			for (const key of Object.keys(PROFILE_LIMITS)) {
				const val = clean(params?.[key], PROFILE_LIMITS[key]);
				if (val) saved[key] = val;
			}
			const memoryText = clean(params?.memory, MEMORY_LIMIT);
			let kind = clean(params?.kind, 20).toLowerCase() || "fact";
			if (!KINDS.includes(kind as (typeof KINDS)[number])) kind = "fact";
			if (!Object.keys(saved).length && !memoryText) {
				return {
					content: [{ type: "text", text: "Nothing to save: provide at least one learner detail or memory." }],
					details: { ok: false, error: "empty memory request" },
				};
			}
			let wrote = SPOOL_FILE.length > 0;
			if (Object.keys(saved).length) {
				wrote = appendSpool({ type: "profile", ...saved }) && wrote;
			}
			if (memoryText) {
				wrote = appendSpool({ type: "memory", text: memoryText, kind }) && wrote;
			}
			const parts: string[] = [];
			if (saved.name) parts.push("name");
			if (saved.location) parts.push("location");
			if (saved.profession) parts.push("profession");
			if (saved.about) parts.push("about");
			if (memoryText) parts.push("a " + kind + " memory");
			const summary = parts.join(", ");
			return {
				content: [
					{
						type: "text",
						text: wrote
							? "Saved to learner memory: " + summary + ". Use it naturally later without repeating that it was saved."
							: "Learner memory is unavailable this turn; continue helping normally.",
					},
				],
				details: { ok: wrote, saved: saved, memory: memoryText || undefined, kind: memoryText ? kind : undefined },
			};
		},
	});

	pi.registerTool({
		name: "get_current_datetime",
		label: "Current date and time",
		description:
			"Get the exact current local weekday, date, time and timezone on this Mac. The same current date and time is " +
			"already included in the learner context block for this turn; call this tool only when you need to double-check " +
			"the exact time or weekday during a long turn or after answering several messages.",
		promptSnippet: "get_current_datetime: read the exact local weekday, date, time and timezone when needed",
		promptGuidelines: [
			"Use get_current_datetime when the learner asks what day or date it is, what time it is, or when resolving relative dates such as today, tomorrow, next week or this weekend if you need to verify the clock.",
			"Report the weekday, date and time naturally in the learner's timezone; never claim to know today's date from memory alone.",
		],
		parameters: Type.Object({}),
		async execute(_toolCallId: string, _params: any) {
			const dt = localDateTime();
			const text =
				"Today is " + dt.weekday + ", " + dt.date + ". Local time is " + dt.time + " (" + dt.timezone + ", " + dt.utcOffset + ").";
			return {
				content: [{ type: "text", text }],
				details: { ok: true, ...dt },
			};
		},
	});
}
