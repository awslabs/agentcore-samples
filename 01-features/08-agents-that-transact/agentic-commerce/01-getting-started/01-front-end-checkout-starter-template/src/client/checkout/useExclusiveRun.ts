/**
 * Runs one checkout action at a time in the page's single payment container.
 *
 * Starting an action aborts the previous one and waits for it to settle first. Two rules make
 * that necessary: the Buyer Approval SDK releases its container only once a capture settles,
 * and a mounted payment experience must be disposed before the container is reused. Errors from
 * a superseded action are ignored, because we caused them by aborting it.
 */
import { useEffect, useRef } from "react";
import type { MountedPaymentExperience } from "../../payments/core/index.js";

export type Run = {
  signal: AbortSignal;
  /** False once a newer action, `end()`, or unmount supersedes this one. */
  isCurrent: () => boolean;
  /** End this action now; its signal aborts, which tears down what it mounted. */
  end: () => void;
  /** Hand over a mounted payment experience, so the next action disposes it. */
  adopt: (mounted: MountedPaymentExperience) => Promise<void>;
};

export function useExclusiveRun(container: { current: HTMLElement | null }, onError: (err: unknown) => void) {
  const controllerRef = useRef<AbortController | null>(null);
  const settledRef = useRef<Promise<void>>(Promise.resolve());
  const mountedRef = useRef<MountedPaymentExperience | null>(null);

  useEffect(
    () => () => {
      controllerRef.current?.abort();
      void mountedRef.current?.dispose();
    },
    [],
  );

  return function start(task: (run: Run) => Promise<void>): void {
    const element = container.current;
    if (!element) return;

    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const isCurrent = () => controllerRef.current === controller && !controller.signal.aborted;
    const previous = settledRef.current;

    const run: Run = {
      signal: controller.signal,
      isCurrent,
      end: () => controller.abort(),
      async adopt(mounted) {
        if (isCurrent()) mountedRef.current = mounted;
        else await mounted.dispose();
      },
    };

    settledRef.current = (async () => {
      await previous;
      await mountedRef.current?.dispose();
      mountedRef.current = null;
      if (!isCurrent()) return;
      element.replaceChildren();
      try {
        await task(run);
      } catch (err) {
        if (isCurrent()) onError(err);
      }
    })().catch(() => {});
  };
}
