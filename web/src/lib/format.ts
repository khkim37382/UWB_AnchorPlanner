export function formatCurrency(value: number, currency = "USD"): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(value);
  } catch {
    return `${value.toLocaleString()} ${currency}`;
  }
}

export function formatMeters(value: number, digits = 1): string {
  return `${value.toFixed(digits)} m`;
}

/** "p90" from a 90.0 percentile, dropping a trailing ".0". */
export function percentileLabel(p: number): string {
  return `p${Number.isInteger(p) ? p : p.toFixed(1)}`;
}
