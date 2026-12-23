/**
 * Zivo research tools for Pi tutor runs (harness/extensions/zivo-research.ts).
 *
 * The tutor Pi process runs with --no-builtin-tools, so the model gets no bash,
 * read, write or web access by default. This extension registers exactly two
 * constrained tools on top of Pi's own tool loop:
 *
 *   web_research     Keyless public web search + page reading (web_research.py).
 *                    No API key, no MCP server, no paid connector.
 *   search_documents Keyword search over this turn's uploaded files (doc_retrieval.py).
 *                    Only registered when ZIVO_ATTACHMENTS_FILE is set for the turn.
 *   calculate        Deterministic safe arithmetic evaluator (stem_calc.py).
 *   convert_units    Deterministic unit converter across length/mass/volume/time/
 *                    data/speed/area/temperature (stem_calc.py).
 *
 * All tools run the local Python helpers through pi.exec (no shell) and return
 * compact evidence text plus structured details; the RPC layer forwards tool
 * execution events so Zivo's live trace and source chips stay in sync.
 */
import { Type } from "typebox";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync } from "node:fs";
import path from "node:path";

const REPO_ROOT = process.env.ZIVO_REPO_ROOT || process.cwd();
const PYTHON_BIN = process.env.ZIVO_PYTHON || path.join(REPO_ROOT, ".venv", "bin", "python");
const ATTACHMENTS_FILE = (process.env.ZIVO_ATTACHMENTS_FILE || "").trim();
const WEB_ENABLED = process.env.ZIVO_WEB_RESEARCH !== "0";

type JsonObject = Record<string, any>;

function tail(value: unknown, limit = 300): string {
	const text = String(value ?? "").replace(/\s+/g, " ").trim();
	return text.length > limit ? text.slice(0, limit - 3) + "..." : text;
}

function parseJsonOutput(stdout: string): JsonObject | null {
	const lines = stdout
		.split(/\r?\n/)
		.map((line) => line.trim())
		.filter(Boolean);
	for (let i = lines.length - 1; i >= 0; i--) {
		try {
			const parsed = JSON.parse(lines[i]);
			if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as JsonObject;
		} catch {
			// keep looking for the JSON line
		}
	}
	try {
		const parsed = JSON.parse(stdout.trim());
		if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as JsonObject;
	} catch {
		// not JSON
	}
	return null;
}

async function runHelper(
	pi: ExtensionAPI,
	script: string,
	request: JsonObject,
	timeoutMs: number,
	signal?: AbortSignal,
): Promise<JsonObject> {
	const scriptPath = path.join(REPO_ROOT, script);
	if (!existsSync(scriptPath)) {
		return { ok: false, error: `helper script missing: ${script}` };
	}
	let execResult: any;
	try {
		execResult = await pi.exec(PYTHON_BIN, [scriptPath, JSON.stringify(request)], {
			cwd: REPO_ROOT,
			timeout: timeoutMs,
			signal,
		});
	} catch (error: any) {
		return { ok: false, error: `helper could not start: ${tail(error?.message || error, 240)}` };
	}
	const stdout = String(execResult?.stdout ?? "");
	const stderr = String(execResult?.stderr ?? "");
	const data = parseJsonOutput(stdout);
	if (data) return data;
	if (execResult?.killed) {
		return { ok: false, error: `helper timed out or was stopped after ${Math.round(timeoutMs / 1000)}s` };
	}
	const detail = tail(stderr || stdout || `exit code ${execResult?.code ?? "unknown"}`, 300);
	return { ok: false, error: `helper returned no result (${detail})` };
}

function cleanSources(raw: unknown): JsonObject[] {
	if (!Array.isArray(raw)) return [];
	const out: JsonObject[] = [];
	for (const item of raw) {
		if (!item || typeof item !== "object") continue;
		const s = item as JsonObject;
		const url = String(s.url || "").trim();
		if (!/^https?:\/\//i.test(url)) continue;
		out.push({
			n: Number(s.n) || out.length + 1,
			title: tail(s.title || s.site || url, 200),
			url,
			site: tail(s.site || "", 120),
			published: tail(s.published || "", 40),
			fetched: s.fetched !== false,
			chars: Number(s.chars) || 0,
			excerpted: Boolean(s.excerpted),
		});
	}
	return out;
}

export default function zivoResearch(pi: ExtensionAPI) {
	// Turn-wide source numbers: later web_research calls continue numbering and reuse a URL's original number.
	const sourceNumbers = new Map<string, number>();
	let nextSource = 1;
	pi.on("turn_start", () => {
		// Source numbers are turn-wide, not process-wide (warm workers reuse one extension instance).
		sourceNumbers.clear();
		nextSource = 1;
	});
	if (WEB_ENABLED) {
		pi.registerTool({
			name: "web_research",
			label: "Web research",
			description:
				"Search the public web by keywords and/or read specific URLs without any API key or connector. " +
				"It searches the live web, fetches several readable pages in parallel, extracts their main text and " +
				"returns a compact evidence brief with numbered sources plus a structured source list for the interface. " +
				"Use it only when the answer needs current, live or verifiable external facts, when the learner explicitly " +
				"asks you to search or gives URLs, or when you are genuinely unsure and being wrong would mislead.",
			promptSnippet:
				"web_research: search the public web and read up to 6 pages, returning cited evidence (only when attached documents and your own knowledge are not enough, or the learner asks for a search)",
			promptGuidelines: [
				"Use web_research only after checking attached documents and your own reliable knowledge: choose it for current events, recent releases, prices, schedules, live or location-specific facts, URLs the learner shared, or when you are genuinely unsure and accuracy matters.",
				"Do not use web_research for greetings, quiz reactions, simple math, code explanations, pure reasoning, or stable facts you already know reliably; it costs several seconds.",
				"After web_research returns, base factual claims on that evidence, mention sources by name in your spoken text (for example 'according to the BBC') or by number like [2], and never invent URLs or details that are not in the evidence. Never read raw URLs aloud; the interface shows clickable source links.",
				"When the learner gives specific URLs, pass them in urls; keep query filled too when they also want a topic search, and leave query empty only when the URLs alone are the request.",
			],
			parameters: Type.Object({
				query: Type.Optional(
					Type.String({ description: "Search keywords or a question. Leave empty only when urls are provided." }),
				),
				urls: Type.Optional(
					Type.Array(Type.String(), { description: "Specific public http(s) URLs to read directly." }),
				),
				max_pages: Type.Optional(
					Type.Integer({ minimum: 1, maximum: 8, description: "How many readable pages to use (default 6)." }),
				),
			}),
			async execute(_toolCallId, params: any, signal?: AbortSignal) {
				const query = String(params?.query ?? "").trim();
				const urls = Array.isArray(params?.urls)
					? params.urls.map((u: unknown) => String(u)).slice(0, 8)
					: [];
				const maxPages = Math.max(1, Math.min(8, Number(params?.max_pages) || 6));
				if (!query && urls.length === 0) {
					return {
						content: [{ type: "text", text: "web_research needs a query or at least one URL." }],
						details: { ok: false, error: "empty request", query: "", sources: [] },
					};
				}
				const data = await runHelper(
					pi,
					"web_research.py",
					{ action: "research", query, urls, max_pages: maxPages },
					90000,
					signal,
				);
				if (!data.ok) {
					const error = tail(data.error || "web research failed", 300);
					return {
						content: [
							{
								type: "text",
								text: `Web research failed: ${error}. Answer from your own knowledge if you can and tell the learner you could not check the web.`,
							},
						],
						details: { ok: false, error, query, urls, sources: [], pages_read: 0 },
					};
				}
				const localSources = cleanSources(data.sources);
				let context = String(data.context || "").trim();
				const renumber = new Map<number, number>();
				const sources = localSources.map((s) => {
					const url = String(s.url || "");
					const key = url.split("#", 1)[0].replace(/\/+$/, "");
					let globalN = sourceNumbers.get(key);
					if (!globalN) {
						globalN = nextSource++;
						sourceNumbers.set(key, globalN);
					}
					const localN = Number(s.n) || 0;
					if (localN && localN !== globalN) renumber.set(localN, globalN);
					return { ...s, n: globalN };
				});
				// One-pass mapping over the original local numbers avoids chained replacements
				// corrupting references when global numbers overlap later local numbers.
				if (renumber.size && context) {
					context = context.replace(/\[Source (\d+)\]/g, (m, n) => {
						const mapped = renumber.get(Number(n));
						return mapped ? `[Source ${mapped}]` : m;
					});
				}
				const text = context || "Web research returned no readable content.";
				return {
					content: [{ type: "text", text }],
					details: {
						ok: true,
						query: String(data.query || query),
						engine: String(data.engine || ""),
						pages_read: Number(data.pages_read) || 0,
						snippets_only: Boolean(data.snippets_only),
						elapsed: Number(data.elapsed) || 0,
						sources,
						errors: Array.isArray(data.errors) ? data.errors.slice(0, 4).map((e: unknown) => tail(e, 160)) : [],
					},
				};
			},
		});
	}

	pi.registerTool({
		name: "calculate",
		label: "Calculate",
		description:
			"Evaluate a math expression safely and deterministically (arithmetic, powers, roots, trig, logs, " +
			"factorials, combinations/permutations, pi/e/tau and common functions). Use it for exact arithmetic, " +
			"unit-free math checks and worked-solution steps instead of guessing numbers.",
		promptSnippet: "calculate: evaluate a math expression exactly (arithmetic, roots, trig, logs, factorial, combinations)",
		promptGuidelines: [
			"Use calculate for exact arithmetic, percentages, powers, roots, trigonometry, logarithms and combinatorics rather than doing the arithmetic in your head.",
			"Show the learner the expression you evaluated and round the final answer sensibly for the question.",
		],
		parameters: Type.Object({
			expression: Type.String({ description: "Math expression, for example '2 ** 10', 'sqrt(144)', '15% of 80' is not supported: use 0.15 * 80, or '\frac{1}{4}'." }),
			precision: Type.Optional(Type.Integer({ minimum: 1, maximum: 15, description: "Significant digits for the display value (default 10)." })),
		}),
		async execute(_toolCallId, params: any, signal?: AbortSignal) {
			const expression = String(params?.expression ?? "").trim();
			if (!expression) {
				return {
					content: [{ type: "text", text: "calculate needs a math expression." }],
					details: { ok: false, error: "empty expression" },
				};
			}
			const precision = Math.max(1, Math.min(15, Number(params?.precision) || 10));
			const data = await runHelper(pi, "stem_calc.py", { tool: "calculate", expression, precision }, 8000, signal);
			if (!data.ok) {
				const error = tail(data.error || "calculation failed", 260);
				return {
					content: [{ type: "text", text: `Calculation failed: ${error}` }],
					details: { ok: false, error, expression },
				};
			}
			return {
				content: [{ type: "text", text: `${data.expression} = ${data.display}` }],
				details: { ok: true, expression: String(data.expression || expression), value: data.value, display: String(data.display || "") },
			};
		},
	});

	pi.registerTool({
		name: "convert_units",
		label: "Convert units",
		description:
			"Convert a value between compatible units deterministically: length, mass, volume, time, data, " +
			"speed, area and temperature (for example 3.5 km to miles, 100 C to F, 2 GiB to MB).",
		promptSnippet: "convert_units: convert values between units (length, mass, volume, time, data, speed, area, temperature)",
		promptGuidelines: [
			"Use convert_units for any unit conversion or unit-bearing arithmetic check instead of estimating the factor.",
			"Include both the original and converted units in the answer and keep the learner's significant figures reasonable.",
		],
		parameters: Type.Object({
			value: Type.Number({ description: "Numeric value to convert." }),
			from_unit: Type.String({ description: "Source unit, for example km, mi, kg, lb, C, F, l, gal, GB, GiB, km/h, mph." }),
			to_unit: Type.String({ description: "Target unit in the same category." }),
		}),
		async execute(_toolCallId, params: any, signal?: AbortSignal) {
			const value = Number(params?.value);
			const fromUnit = String(params?.from_unit ?? "").trim();
			const toUnit = String(params?.to_unit ?? "").trim();
			if (!Number.isFinite(value) || !fromUnit || !toUnit) {
				return {
					content: [{ type: "text", text: "convert_units needs a finite value, from_unit and to_unit." }],
					details: { ok: false, error: "invalid input" },
				};
			}
			const data = await runHelper(pi, "stem_calc.py", { tool: "convert_units", value, from: fromUnit, to: toUnit }, 8000, signal);
			if (!data.ok) {
				const error = tail(data.error || "conversion failed", 260);
				return {
					content: [{ type: "text", text: `Unit conversion failed: ${error}` }],
					details: { ok: false, error, value, from_unit: fromUnit, to_unit: toUnit },
				};
			}
			return {
				content: [{ type: "text", text: `${value} ${fromUnit} = ${data.display}` }],
				details: { ok: true, value, from_unit: fromUnit, to_unit: toUnit, converted: data.value, display: String(data.display || "") },
			};
		},
	});

	if (ATTACHMENTS_FILE && existsSync(ATTACHMENTS_FILE)) {
		pi.registerTool({
			name: "search_documents",
			label: "Search documents",
			description:
				"Keyword-search the full extracted text of the files the learner attached this turn and return the " +
				"best matching passages with file names and passage numbers. It uses a fast lexical BM25-style " +
				"search with no embedding index and no web access. Use it to find details anywhere in the uploaded " +
				"files, especially when the prompt only shows excerpts or a document map.",
			promptSnippet:
				"search_documents: keyword-search the full text of this turn's attached files (use new keywords when the prompt excerpts are not enough)",
			promptGuidelines: [
				"Attached documents always come first: when files are attached, ground the answer in them and name the file or section used before drawing on outside knowledge.",
				"Use search_documents whenever the learner asks about attached material and a detail may be missing from the prompt excerpts, or to verify a definition, number, quote or step inside the files. Try short, distinct keywords.",
				"search_documents only searches the uploaded files; it never uses the web.",
			],
			parameters: Type.Object({
				query: Type.String({ description: "Keywords or a short question to look for in the attached files." }),
				attachment: Type.Optional(
					Type.String({ description: "Optional filename fragment to search only matching attached files." }),
				),
				top_k: Type.Optional(
					Type.Integer({ minimum: 1, maximum: 14, description: "Maximum passages to return (default 8)." }),
				),
			}),
			async execute(_toolCallId, params: any, signal?: AbortSignal) {
				const query = String(params?.query ?? "").trim();
				const attachment = params?.attachment ? String(params.attachment).trim() : undefined;
				const topK = Math.max(1, Math.min(14, Number(params?.top_k) || 8));
				if (!query) {
					return {
						content: [{ type: "text", text: "search_documents needs a non-empty query." }],
						details: { ok: false, error: "empty query", matches: [], match_count: 0 },
					};
				}
				const data = await runHelper(
					pi,
					"doc_retrieval.py",
					{ mode: "search", query, attachment, top_k: topK, attachments_file: ATTACHMENTS_FILE },
					20000,
					signal,
				);
				if (!data.ok) {
					const error = tail(data.error || "document search failed", 300);
					return {
						content: [{ type: "text", text: `Document search failed: ${error}` }],
						details: { ok: false, error, query, matches: [], match_count: 0 },
					};
				}
				const matches = Array.isArray(data.matches) ? data.matches : [];
				return {
					content: [{ type: "text", text: String(data.text || "No matching passages.") }],
					details: {
						ok: true,
						query: String(data.query || query),
						match_count: Number(data.match_count) || matches.length,
						files_searched: Number(data.files_searched) || 0,
						matches,
					},
				};
			},
		});
	}
}
