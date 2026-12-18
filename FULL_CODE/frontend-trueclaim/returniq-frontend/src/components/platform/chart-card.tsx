import type { ChartPoint } from "@/types/platform";
import { adaptPreviewSeries } from "@/adapters/chart-adapter";

type Props = {
  title: string;
  description: string;
  points: ChartPoint[];
  kind?: "line" | "bars" | "donut";
  unit?: string;
  xLabel?: string;
  yLabel?: string;
  legend?: string;
  badge?: string;
  footnote?: string;
};

const palette = ["#2988c6", "#42afd1", "#8773c7", "#92bdd0", "#72a888"];

export default function ChartCard({
  title,
  description,
  points,
  kind = "bars",
  unit = "%",
  xLabel = "Category",
  yLabel = "Value",
  legend,
  badge = "LIVE DATA",
  footnote = "Computed from verified ReturnIQ AI backend records and model artifacts.",
}: Props) {
  const series = adaptPreviewSeries(points, unit);
  const max = Math.max(1, ...series.map((point) => point.value));
  const total = series.reduce((sum, point) => sum + point.value, 0) || 1;
  const radius = 48;
  const circumference = 2 * Math.PI * radius;
  return (
    <section className="chart-card" aria-label={title}>
      <header className="chart-header">
        <div><h3>{title}</h3><p>{description}</p></div>
        <span className="preview-chip">{badge}</span>
      </header>
      {!series.length ? (
        <div className="chart-empty"><span>⌁</span><strong>No data available</strong><p>Waiting for backend records to populate this chart.</p></div>
      ) : (
        <>
          {kind === "line" && (
            <div className="line-chart-wrap">
              <svg className="line-chart" viewBox="0 0 640 245" role="img" aria-label={`${title}. ${yLabel} by ${xLabel}.`}>
                {[0, 1, 2, 3].map((tick) => {
                  const y = 187 - tick * 48;
                  return <g key={tick}><line x1="56" x2="620" y1={y} y2={y} className="chart-grid-line" /><text x="44" y={y + 4} className="chart-tick" textAnchor="end">{Math.round((max / 3) * tick)}</text></g>;
                })}
                <polyline
                  points={series.map((point, index) => `${56 + (index * 564) / Math.max(1, series.length - 1)},${187 - (point.value / max) * 144}`).join(" ")}
                  className="chart-line"
                />
                {series.map((point, index) => {
                  const x = 56 + (index * 564) / Math.max(1, series.length - 1);
                  const y = 187 - (point.value / max) * 144;
                  const shortLabel = point.label.length > 7 ? point.label.slice(2) : point.label;
                  return <g key={point.label}><circle cx={x} cy={y} r="5" className="chart-point"><title>{`${point.label}: ${point.value} ${unit}`}</title></circle><text x={x} y="211" className="chart-tick" textAnchor="middle">{shortLabel}</text></g>;
                })}
                <text x="8" y="15" className="chart-axis-label">{yLabel}</text>
                <text x="614" y="238" className="chart-axis-label" textAnchor="end">{xLabel}</text>
              </svg>
              <div className="chart-legend"><span className="legend-dot blue" />{legend ?? `${title} (${unit})`}</div>
            </div>
          )}
          {kind === "bars" && (
            <div className="bar-chart" role="img" aria-label={`${title}. ${xLabel} and ${yLabel}.`}>
              <div className="bar-axis-label">{yLabel}</div>
              {series.map((point, index) => (
                <div className="bar-row" key={point.label}>
                  <span className="bar-category" title={point.label}>{point.label}</span>
                  <div className="bar-track" title={`${point.label}: ${point.value}${unit === "%" ? "%" : ` ${unit}`}`}><span style={{ width: `${(point.value / max) * 100}%`, background: palette[index % palette.length] }} /></div>
                  <strong>{point.displayValue}</strong>
                </div>
              ))}
              <div className="bar-x-axis">{xLabel} <span>·</span> {unit}</div>
              <div className="chart-legend"><span className="legend-dot blue" />{legend ?? `${unit} by ${xLabel.toLowerCase()}`}</div>
            </div>
          )}
          {kind === "donut" && (
            <div className="donut-layout">
              <svg className="donut-chart" viewBox="0 0 150 150" role="img" aria-label={`${title}. Distribution in ${unit}.`}>
                <circle cx="75" cy="75" r={radius} className="donut-track" />
                {series.map((point, index) => {
                  const length = (point.value / total) * circumference;
                  const offset = series.slice(0, index).reduce((sum, item) => sum + (item.value / total) * circumference, 0);
                  return <circle key={point.label} cx="75" cy="75" r={radius} className="donut-segment" stroke={palette[index % palette.length]} strokeDasharray={`${length} ${circumference - length}`} strokeDashoffset={-offset}><title>{`${point.label}: ${point.value}${unit === "%" ? "%" : ` ${unit}`}`}</title></circle>;
                })}
                <text x="75" y="72" className="donut-total" textAnchor="middle">{total > 999 ? `${(total / 1000).toFixed(1)}k` : total}</text>
                <text x="75" y="90" className="donut-label" textAnchor="middle">{unit}</text>
              </svg>
              <div className="donut-legend">{series.map((point, index) => <div key={point.label}><i style={{ background: palette[index % palette.length] }} /><span>{point.label}</span><strong>{point.displayValue}</strong></div>)}</div>
            </div>
          )}
        </>
      )}
      <div className="chart-footnote">{footnote}</div>
    </section>
  );
}
