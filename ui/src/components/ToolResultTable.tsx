import { formatKopecks, isMoneyColumn } from "../format";
import type { Cell, ToolResult } from "../types";

const MAX_TEXT = 300;

function render(column: string, value: Cell): string {
  if (value === null) {
    return "—";
  }
  if (isMoneyColumn(column) && typeof value === "number" && Number.isInteger(value)) {
    return formatKopecks(value);
  }
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return text.length > MAX_TEXT ? `${text.slice(0, MAX_TEXT)}…` : text;
}

export function ToolResultTable({ result, highlight }: { result: ToolResult; highlight: Set<string> }) {
  if (result.rows.length === 0) {
    return <p className="muted">No rows.</p>;
  }
  return (
    <div className="result-table">
      <table>
        <thead>
          <tr>
            {result.columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, i) => {
            const marked = row.some((cell) => typeof cell === "string" && highlight.has(cell));
            return (
              <tr key={i} className={marked ? "marked" : undefined}>
                {row.map((cell, j) => (
                  <td key={j}>{render(result.columns[j] ?? "", cell)}</td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {result.truncated && <p className="muted">More rows exist; the agent saw only these.</p>}
    </div>
  );
}
