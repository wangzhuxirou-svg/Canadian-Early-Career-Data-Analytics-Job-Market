const DISPATCH_URL =
  "https://api.github.com/repos/wangzhuxirou-svg/Canadian-Early-Career-Data-Analytics-Job-Market/actions/workflows/collect-instagram.yml/dispatches";
const SLOT_HOURS = new Set([8, 12, 16, 20]);
const torontoHour = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/Toronto", hour: "numeric", hourCycle: "h23",
});

// The cron covers both EST and EDT, so half of its triggers are not slot times.
export function isSlot(timestamp) {
  return SLOT_HOURS.has(Number(torontoHour.format(new Date(timestamp))));
}

export async function dispatchCollection(token, fetcher = fetch) {
  if (!token) throw new Error("GITHUB_DISPATCH_TOKEN is not configured.");
  const response = await fetcher(DISPATCH_URL, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "User-Agent": "utsc-collection-scheduler",
    },
    body: JSON.stringify({ ref: "main", inputs: { full_collect: "true" } }),
  });
  if (!response.ok) throw new Error(`GitHub dispatch failed with HTTP ${response.status}.`);
}

export default {
  async scheduled(event, env) {
    if (isSlot(event.scheduledTime)) await dispatchCollection(env.GITHUB_DISPATCH_TOKEN);
  },
};
