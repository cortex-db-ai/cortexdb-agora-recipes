"use client";

import { useEffect, useState } from "react";

import { getMemory, type MemorySnapshot, type MemoryTurn } from "@/services/api";

type MemoryPanelProps = { agentId?: string; panelKey?: string };

const SOURCES: Record<string, string> = { caller: "Remembered", knowledge: "Knowledge" };

function callerLine(snapshot: MemorySnapshot): string {
	if (snapshot.mode === "knowledge") return "Company knowledge only";
	if (snapshot.known === null) return "Caller not identified";
	if (!snapshot.known) return "New caller";
	if (!snapshot.last_call_at) return "Returning caller";
	const when = new Date(snapshot.last_call_at);
	return Number.isNaN(when.getTime())
		? "Returning caller"
		: `Returning caller, last call ${when.toLocaleDateString(undefined, { dateStyle: "medium" })}`;
}

function Time({ label, value }: { label: string; value: number | null }) {
	if (value === null) return null;
	return (
		<span className="whitespace-nowrap">
			{label} <span className="tabular-nums text-foreground">{value} ms</span>
		</span>
	);
}

function Turn({ turn, number }: { turn: MemoryTurn; number: number }) {
	return (
		<li className="border-t border-border/60 py-2 first:border-t-0">
			<div className="flex flex-wrap gap-x-3 text-xs text-muted-foreground">
				<span>Turn {number}</span>
				<Time label="Memory" value={turn.recall_ms} />
				<Time label="Knowledge" value={turn.knowledge_ms} />
				<Time label="Model" value={turn.first_token_ms} />
			</div>
			{turn.items.map((item, index) => (
				<p key={`${item.source}-${index}`} className="mt-1 text-xs leading-5 text-foreground">
					<span className="text-muted-foreground">{SOURCES[item.source] ?? item.source}: </span>
					{item.text}
				</p>
			))}
		</li>
	);
}

export function MemoryPanel({ agentId, panelKey }: MemoryPanelProps) {
	const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null);

	useEffect(() => {
		if (!agentId || !panelKey) return;
		let live = true;
		const load = () =>
			getMemory(agentId, panelKey)
				.then((next) => {
					if (live) setSnapshot(next);
				})
				.catch(() => undefined); // The panel is extra: a miss waits for the next poll.
		void load();
		const timer = window.setInterval(load, 1000);
		return () => {
			live = false;
			window.clearInterval(timer);
		};
	}, [agentId, panelKey]);

	const turns = snapshot?.turns ?? [];
	return (
		<section
			className="flex h-full min-h-0 w-full flex-col overflow-hidden rounded-2xl border border-border bg-card/20"
			aria-label="CortexDB lookups"
		>
			<div className="flex shrink-0 items-baseline justify-between gap-3 border-b border-border px-4 py-3">
				<h2 className="text-sm font-semibold text-foreground">CortexDB</h2>
				<p className="truncate text-xs text-muted-foreground">
					{snapshot ? callerLine(snapshot) : "Waiting for the call"}
				</p>
			</div>
			<ol className="min-h-0 flex-1 overflow-y-auto px-4 py-1">
				{turns.length === 0 ? (
					<li className="py-2 text-xs text-muted-foreground">
						What the agent looks up, and how long each lookup takes, shows here.
					</li>
				) : (
					[...turns]
						.reverse()
						.map((turn, index) => (
							<Turn key={turns.length - index} turn={turn} number={turns.length - index} />
						))
				)}
			</ol>
		</section>
	);
}
