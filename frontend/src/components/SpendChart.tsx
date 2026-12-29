/** The worked example as a chart: spending steps up over the afternoon; access ends at 5:00 pm. */
const X0 = 70;
const X1 = 940;
const Y0 = 250; // $0
const Y5 = 50; // $5 cap
const t = (min: number) => X0 + ((X1 - X0) * min) / 180; // minutes after 2:00 pm
const d = (usd: number) => Y0 - ((Y0 - Y5) * usd) / 5;

const SPEND: [number, number][] = [
  [0, 0], [12, 0], [12, 0.35], [38, 0.35], [38, 0.9], [70, 0.9], [70, 1.7],
  [105, 1.7], [105, 2.45], [135, 2.45], [135, 3.1], [158, 3.1], [158, 3.6], [180, 3.6],
];

export default function SpendChart() {
  const path = SPEND.map(([m, u], i) => `${i ? "L" : "M"}${t(m).toFixed(1)} ${d(u).toFixed(1)}`).join(" ");
  const ticks = [0, 60, 120, 180];
  const tickLabel = ["2:00 pm", "3:00", "4:00", "5:00 pm"];

  return (
    <figure className="drawing">
      <div className="scroll">
        <svg viewBox="0 0 1000 330" role="img"
          aria-label="Example: Aman lends Riya $5 at 2:00 pm for 3 hours. Spending rises in steps to $3.60. At 5:00 pm the time limit ends access, with $1.40 of the budget unused.">
          {/* time's-up zone */}
          <rect x={t(180)} y={Y5 - 20} width={1000 - t(180)} height={Y0 - Y5 + 20} fill="#ffe600" />
          <text x={t(180) + 10} y={Y5 + 4} fontSize="15" fontWeight="700" fill="#111">Key</text>
          <text x={t(180) + 10} y={Y5 + 24} fontSize="15" fontWeight="700" fill="#111">stops</text>

          <g stroke="currentColor" fill="none">
            <line x1={X0} y1={Y0} x2={t(180)} y2={Y0} strokeWidth="2" />
            <line x1={X0} y1={Y5} x2={t(180)} y2={Y5} strokeWidth="1.5" strokeDasharray="6 6" />
            {ticks.map((m) => <line key={m} x1={t(m)} y1={Y0} x2={t(m)} y2={Y0 + 10} strokeWidth="2" />)}
            <path d={path} strokeWidth="3.5" strokeLinejoin="miter" />
          </g>
          <g fill="currentColor" fontSize="15">
            <text x={X0 - 10} y={Y5 + 5} textAnchor="end" fontWeight="700">$5 cap</text>
            <text x={X0 - 10} y={Y0 + 5} textAnchor="end">$0</text>
            {ticks.map((m, i) => (
              <text key={m} x={t(m)} y={Y0 + 32} textAnchor={i === 0 ? "start" : i === 3 ? "end" : "middle"}>{tickLabel[i]}</text>
            ))}
          </g>

          {/* annotations */}
          <g fill="currentColor" fontSize="15">
            <circle cx={t(0)} cy={Y0} r="6" />
            <text x={t(0) + 12} y={Y0 - 72}>Aman approves</text>
            <text x={t(0) + 12} y={Y0 - 54}>$5 for 3 h</text>
            <circle cx={t(135)} cy={d(3.1)} r="6" />
            <text x={t(135) - 12} y={d(3.1) - 16} textAnchor="end">4:15 pm · $3.10 used, 45 min left</text>
            <text x={t(180) - 12} y={d(3.6) + 62} textAnchor="end" fontWeight="700">$1.40 unused, never charged</text>
          </g>
        </svg>
      </div>
      <figcaption>
        Example. Whichever comes first — the money or the time — ends access. Here the clock wins at 5:00 pm.
      </figcaption>
    </figure>
  );
}
