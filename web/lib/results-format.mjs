export function formatPercent(value) {
  if (!Number.isFinite(value) || value <= 0) return "0%";
  return `${Math.round(value * 100)}%`;
}

export function replyShares(maintainer, contributor, bot) {
  const values = [maintainer, contributor, bot].map((value) =>
    Number.isFinite(value) && value > 0 ? value : 0,
  );
  const total = values.reduce((sum, value) => sum + value, 0);
  if (!total) return { maintainer: 0, contributor: 0, bot: 0 };
  return {
    maintainer: (values[0] / total) * 100,
    contributor: (values[1] / total) * 100,
    bot: (values[2] / total) * 100,
  };
}

export function replyKindLabel(kind) {
  if (kind === "maintainer") return "Maintainer";
  if (kind === "contributor") return "Contributor";
  if (kind === "bot") return "Bot";
  return "External reply";
}
