import type { ChartPoint } from "@/types/platform";

export function adaptPreviewSeries(points: ChartPoint[], unit = "%") {
  return points.map((point) => ({
    label: point.label,
    value: point.value,
    displayValue: unit === "%" ? `${point.value}%` : `${point.value.toLocaleString()}`,
  }));
}
