export function formatPercent(value: number): string;

export function replyShares(
  maintainer: number,
  contributor: number,
  bot: number,
): { maintainer: number; contributor: number; bot: number };

export function replyKindLabel(kind?: string | null): string;
