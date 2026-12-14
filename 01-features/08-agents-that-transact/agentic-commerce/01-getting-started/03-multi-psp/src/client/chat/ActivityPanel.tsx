/**
 * "Behind the scenes": what the merchant backend asked AgentCore, as it happens.
 *
 * The page polls `GET /api/activity`. Each row is one AgentCore call (or the agent offering the
 * payment methods): the operation, the method and PSP or wallet the merchant routed it to, the
 * status AgentCore returned, and the last four characters of the payment intent ID. That shows the
 * routing, the cancel when the buyer changes method, and where the final status comes from.
 * The backend never records approval links, client secrets or full IDs, so none can show here.
 */
import { useEffect, useRef, useState } from "react";
import { getActivity, type ActivityEntry } from "./api.js";

const POLL_MS = 1500;

const OPERATION_NOTES: Record<string, string> = {
  offer_payment_methods: "The agent asked the page to show the payment methods",
  CreatePaymentIntent: "Intent created on the connector for the buyer's method",
  CreateBuyerApprovalUrl: "Approval link issued to the page (not recorded)",
  InitiatePaymentIntent: "PSP or wallet session started after the buyer approved",
  AuthorizePaymentIntent: "The authoritative payment status",
  GetPaymentIntent: "Status read",
  CancelPaymentIntent: "Previous intent cancelled",
};

function time(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function Row({ entry }: { entry: ActivityEntry }) {
  const note = OPERATION_NOTES[entry.operation];
  return (
    <li className={`activity__row activity__row--${entry.outcome}`}>
      <div className="activity__head">
        <span className="activity__op">{entry.operation}</span>
        <time className="activity__time">{time(entry.at)}</time>
      </div>
      <div className="activity__chips">
        {entry.actor === "agent" && <span className="chip chip--agent">agent tool</span>}
        {entry.method && (
          <span className="chip chip--method">
            {entry.method}
            {entry.psp && entry.psp !== entry.method ? ` · ${entry.psp}` : ""}
          </span>
        )}
        {entry.methods && <span className="chip chip--method">{entry.methods.join(" · ")}</span>}
        {entry.status && <span className={`chip chip--status chip--${entry.status.toLowerCase()}`}>{entry.status}</span>}
        {entry.error && <span className="chip chip--error">{entry.error}</span>}
        {entry.intent && <span className="chip chip--intent">intent …{entry.intent}</span>}
        {entry.role === "backend only" && <span className="chip chip--role">backend only</span>}
      </div>
      {note && <p className="activity__note">{note}</p>}
    </li>
  );
}

export function ActivityPanel() {
  const [entries, setEntries] = useState<ActivityEntry[]>([]);
  const [offline, setOffline] = useState(false);
  const listRef = useRef<HTMLOListElement | null>(null);
  const lastSeq = entries.at(-1)?.seq ?? 0;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      if (document.visibilityState === "visible") {
        try {
          const result = await getActivity();
          if (!active) return;
          setEntries(result.entries);
          setOffline(false);
        } catch {
          if (active) setOffline(true);
        }
      }
      if (active) timer = setTimeout(poll, POLL_MS);
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, []);

  // Keep the newest call in view. This list scrolls inside the side column only.
  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [lastSeq]);

  return (
    <section className="card activity" aria-label="Behind the scenes">
      <h2 className="activity__title">Behind the scenes</h2>
      <p className="muted small">
        Every AgentCore Payments call the merchant backend makes. AgentCore has no feature that spans PSPs and
        wallets: the backend routes the buyer&apos;s method to one connector, and each intent lives on that
        connector. Approval links, client secrets and full IDs are never recorded.
      </p>
      {offline && <p className="muted small">Can&apos;t reach the backend.</p>}
      {entries.length === 0 ? (
        <p className="muted small">Nothing yet. Ask the assistant for something, then pay.</p>
      ) : (
        <ol ref={listRef} className="activity__list">
          {entries.map((entry) => (
            <Row key={entry.seq} entry={entry} />
          ))}
        </ol>
      )}
    </section>
  );
}
