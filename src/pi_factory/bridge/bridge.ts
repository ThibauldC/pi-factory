// pi-factory bridge: connects an interactive pi to the factory over a Unix socket.
// Protocol: JSON lines. See openspec/changes/local-visual-board/design.md (D5).
import net from "node:net";

type Usage = Record<string, Record<string, number>>;

export default function (pi: any) {
	pi.registerFlag("factory-bridge", { type: "string", description: "factory socket path" });

	let sock: net.Socket | null = null;
	let ctxRef: any = null;
	let pendingId: string | undefined;
	let usage: Usage = {};
	let last: any = null;
	let closing = false;

	const send = (obj: unknown) => {
		if (sock && !sock.destroyed) sock.write(JSON.stringify(obj) + "\n");
	};
	const text = (m: any): string =>
		typeof m?.content === "string"
			? m.content
			: (m?.content ?? []).filter((b: any) => b?.type === "text").map((b: any) => b.text).join("");
	const brief = (v: unknown) => {
		const s = typeof v === "string" ? v : JSON.stringify(v) ?? "";
		return s.replace(/\n/g, " ").slice(0, 160);
	};

	pi.on("session_start", async (_e: any, ctx: any) => {
		const path = pi.getFlag("factory-bridge");
		if (!path || sock) return;
		ctxRef = ctx;
		sock = net.createConnection(String(path));
		let buf = "";
		sock.on("connect", () =>
			send({
				type: "hello",
				session_id: ctx.sessionManager.getSessionId(),
				session_file: ctx.sessionManager.getSessionFile() ?? null,
				pid: process.pid,
			}),
		);
		sock.on("data", (d) => {
			buf += d.toString("utf8");
			let i: number;
			while ((i = buf.indexOf("\n")) >= 0) {
				const line = buf.slice(0, i);
				buf = buf.slice(i + 1);
				try {
					handle(JSON.parse(line));
				} catch {
					/* ignore malformed lines */
				}
			}
		});
		// The factory is gone: pi must not outlive its control.
		sock.on("close", () => {
			if (!closing) ctxRef?.shutdown();
		});
		sock.on("error", () => {});
	});

	function handle(msg: any) {
		if (msg.type === "prompt") {
			pendingId = String(msg.id);
			pi.sendUserMessage(String(msg.text), { deliverAs: "followUp" }).catch((e: any) => {
				send({ type: "settled", id: pendingId, ok: false, stop_reason: "error", error: String(e), text: "", usage });
				pendingId = undefined;
			});
		} else if (msg.type === "abort") ctxRef?.abort();
		else if (msg.type === "shutdown") ctxRef?.shutdown();
	}

	pi.on("message_end", async (e: any) => {
		const m = e.message;
		if (m?.role !== "assistant") return;
		last = m;
		const u = m.usage ?? {};
		const b = (usage[m.model ?? "unknown"] ??= { input: 0, output: 0, cache_read: 0, cache_write: 0, total: 0 });
		b.input += u.input ?? 0;
		b.output += u.output ?? 0;
		b.cache_read += u.cacheRead ?? 0;
		b.cache_write += u.cacheWrite ?? 0;
		b.total += u.totalTokens ?? 0;
		const t = text(m);
		if (t) send({ type: "activity", text: brief(t) });
	});
	pi.on("tool_execution_start", async (e: any) => send({ type: "activity", text: `> ${e.toolName} ${brief(e.args)}` }));
	pi.on("tool_execution_end", async (e: any) =>
		send({ type: "activity", text: `< ${e.toolName} ${e.isError ? "error" : "ok"} ${brief(e.result)}` }),
	);

	pi.on("agent_settled", async (e: any) => {
		const stop = last?.stopReason ?? null;
		const ok = !e.aborted && !!last && !["error", "aborted", "length"].includes(stop);
		send({
			type: "settled",
			id: pendingId,
			ok,
			stop_reason: e.aborted ? "aborted" : stop,
			error: last?.errorMessage ?? (last ? undefined : "pi produced no assistant message"),
			text: text(last),
			usage,
		});
		pendingId = undefined;
		usage = {};
		last = null;
	});

	pi.on("session_shutdown", async () => {
		closing = true;
		send({ type: "bye" });
		sock?.end();
	});
}
