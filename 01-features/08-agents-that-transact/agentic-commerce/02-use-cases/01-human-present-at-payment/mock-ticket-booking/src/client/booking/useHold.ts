/**
 * The buyer's hold, kept up to date for the page.
 *
 * The backend decides when a hold runs out; the page only counts down to the time the backend
 * gave it. While a hold is live (HELD or PAYING) the page asks the backend again every few
 * seconds and when the countdown reaches zero, so it shows the backend's answer, not its own.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { getHold, type HoldView } from "./api.js";

const POLL_MS = 4000;

export type HoldState = {
  hold: HoldView | null;
  /** Seconds left on the countdown, counted down locally between reads. */
  secondsLeft: number | null;
  /** Read the hold again now. */
  refresh: () => void;
  /** Show a hold the backend has just returned, for example after an agent run. */
  show: (hold: HoldView | null) => void;
};

const isLive = (hold: HoldView | null) => hold?.state === "HELD" || hold?.state === "PAYING";

export function useHold(): HoldState {
  const [hold, setHold] = useState<HoldView | null>(null);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const received = useRef({ at: 0, secondsLeft: null as number | null, readAtZero: false });
  const latestRead = useRef(0);
  const retry = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const show = useCallback((next: HoldView | null) => {
    // A read already in flight may have started before this hold existed, so it can't replace it.
    latestRead.current++;
    received.current = { at: Date.now(), secondsLeft: next?.secondsLeft ?? null, readAtZero: false };
    setHold(next);
    setSecondsLeft(next?.secondsLeft ?? null);
  }, []);

  const refresh = useCallback(() => {
    clearTimeout(retry.current);
    // Only the newest read is shown, so a slow response can't overwrite a newer one.
    const read = ++latestRead.current;
    getHold()
      .then((next) => {
        if (read === latestRead.current) show(next);
      })
      .catch(() => {
        // Keep showing the last answer and read again shortly. Polling runs only while a hold is
        // live, so without this a failed first read would leave the page without its hold.
        if (read === latestRead.current) retry.current = setTimeout(refresh, POLL_MS);
      });
  }, [show]);

  useEffect(() => {
    refresh();
    return () => {
      // A read still in flight is no longer the newest, so it can't schedule another one.
      latestRead.current++;
      clearTimeout(retry.current);
    };
  }, [refresh]);

  const live = isLive(hold);

  // Read again every few seconds while the hold is live.
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [live, refresh]);

  // Count down between reads, and read again once when the countdown reaches zero. If that read
  // fails, the retry and the regular poll keep trying every few seconds.
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(() => {
      const { at, secondsLeft: start, readAtZero } = received.current;
      if (start === null) return;
      const left = Math.max(0, start - Math.floor((Date.now() - at) / 1000));
      setSecondsLeft(left);
      if (left === 0 && !readAtZero) {
        received.current.readAtZero = true;
        refresh();
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [live, refresh]);

  return { hold, secondsLeft, refresh, show };
}

/** "9:05" for 545 seconds. */
export function formatCountdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function formatMoney(value: string, currency: string): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(Number(value));
}

/** "2 tickets", "1 ticket". */
export function ticketCount(quantity: number): string {
  return quantity === 1 ? "1 ticket" : `${quantity} tickets`;
}
