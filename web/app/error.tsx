"use client";

export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <section className="state-panel" role="alert">
      <p className="font-mono text-xs uppercase text-oxblood">Dashboard unavailable</p>
      <h1 className="mt-2 text-2xl">Mergepath could not load this screen.</h1>
      <p className="mt-2 text-sm text-gray-600">
        Check your connection, then retry. Live operational data is never served from an old page cache.
      </p>
      <button className="btn mt-5" type="button" onClick={reset}>
        Try again
      </button>
    </section>
  );
}
